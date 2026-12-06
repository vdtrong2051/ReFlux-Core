"""R4 evidence-first physical inventory, complete scope, no lane or class width defaults."""
import csv, json, zipfile, re, math, unicodedata, collections
from pathlib import Path
import networkx as nx
from shapely.geometry import LineString, Point, mapping, shape
from shapely.ops import transform, substring
from pyproj import Transformer
T=Transformer.from_crs(4326,32649,always_xy=True).transform
INV=Transformer.from_crs(32649,4326,always_xy=True).transform

def norm(x):
    x=re.sub(r'\s*\([^)]*\)\s*$', '', str(x or ''));x=unicodedata.normalize('NFD',x.lower().replace('đ','d'));x=''.join(c for c in x if unicodedata.category(c)!='Mn');x=re.sub(r'^duong\s+','',x);x=re.sub(r'\b(\d+)\s*[/\-]\s*(\d+)\b',r'\1 thang \2',x);return re.sub(r'[^a-z0-9]+',' ',x).strip()

def numeric(s):
    s=str(s or '').strip().replace(',','.');m=re.fullmatch(r'(\d+(?:\.\d+)?)(?:\s*m)?',s)
    if not m:return None
    v=float(m[1]);return v if math.isfinite(v) and v>0 else None

def width(s):
    # Preserve split form, and never treat variable/range widths as scalar.
    s=str(s or '').strip().replace(',','.');v=numeric(s)
    if v:return {'total_m':v,'parts_m':None}
    m=re.fullmatch(r'([2-9])\s*[xX*×]\s*(\d+(?:\.\d+)?)\s*(?:m)?',s)
    if m:return {'total_m':int(m[1])*float(m[2]),'parts_m':[float(m[2])]*int(m[1])}
    return None

def names(f):
    n=f['properties'].get('names') or {};return {norm(x) for x in [n.get('primary')]+[r.get('value') for r in n.get('rules') or []] if x}

def interval_key(e):return (e['segment'], frozenset((e['from'],e['to'])))

def authority_paths(segments,connectors,rows):
    byname=collections.defaultdict(list);cn=collections.defaultdict(set)
    for f in segments.values():
        if f['properties'].get('subtype')!='road':continue
        for n in names(f):byname[n].append(f)
        for c in f['properties'].get('connectors') or []:cn[c['connector_id']].update(names(f))
    graphs={};matches=collections.defaultdict(list);audit=[]
    for r in rows:
        n=norm(r['name']);start=norm(r['start']);end=norm(r['end']);dim=width(r.get('carriageway_width_m_raw'));length=numeric(r.get('length_km_raw'));rec={'record_no':r['record_no'],'name':r['name'],'source_url':r.get('source_url'),'width':dim,'sidewalk':width(r.get('sidewalk_raw')),'formation':width(r.get('formation_width_m_raw')),'raw_width':r.get('carriageway_width_m_raw'),'official_length_m':length*1000 if length else None,'status':'UNRESOLVED','paths':[]}
        if not n:
            rec['status']='UNNAMED_SOURCE_RECORD';audit.append(rec);continue
        if n not in graphs:
            g=nx.Graph()
            for f in byname[n]:
                line=transform(T,shape(f['geometry']));cs=sorted(f['properties'].get('connectors') or [],key=lambda v:v['at'])
                for a,b in zip(cs,cs[1:]):
                    u,v=a['connector_id'],b['connector_id'];d=(b['at']-a['at'])*line.length
                    if u==v or u not in connectors or v not in connectors or d<=0:continue
                    # A parallel geometry is an explicit ambiguity, not silently overwritten.
                    if g.has_edge(u,v):g[u][v]['parallel']=True
                    else:g.add_edge(u,v,weight=d,segment=f['id'],parallel=False)
            graphs[n]=g
        g=graphs[n];aa=[x for x in g if start and start!=n and start in cn[x]];bb=[x for x in g if end and end!=n and end in cn[x]]
        candidates={}
        if dim and length:
            for a in aa:
                for b in bb:
                    if a==b:continue
                    try:
                        p=nx.shortest_path(g,a,b,weight='weight');d=nx.path_weight(g,p,weight='weight')
                        if abs(d-1000*length)>max(25,1000*length*.20):continue
                        keys=tuple((g[u][v]['segment'],frozenset((u,v))) for u,v in zip(p,p[1:]))
                        if any(g[u][v]['parallel'] for u,v in zip(p,p[1:])):continue
                        candidates[frozenset(keys)]=(d,keys)
                    except (nx.NetworkXNoPath,nx.NodeNotFound):continue
        if len(candidates)==1:
            d,keys=next(iter(candidates.values()));rec.update(status='ENDPOINT_LENGTH_MATCH_CANDIDATE',matched_length_m=round(d,3),paths=[{'segment':a,'connectors':sorted(b)} for a,b in keys]);
            for k in keys:matches[k].append({k:v for k,v in rec.items() if k!='paths'})
        elif candidates:rec['status']='AMBIGUOUS_ENDPOINT_PATH'
        elif not g:rec['status']='NO_NAME_MATCH'
        elif not dim:rec['status']='WIDTH_UNPARSED_OR_MISSING'
        elif not aa or not bb:rec['status']='ENDPOINT_UNMATCHED'
        else:rec['status']='LENGTH_OR_TOPOLOGY_UNMATCHED'
        audit.append(rec)
    return matches,audit

def osm_evidence(e,ways):
    line=LineString(e['xy']);found=[]
    for wid in e['ways']:
        x=ways.get(str(wid),ways.get(int(wid) if str(wid).isdigit() else -1))
        if not x:continue
        geom=x.get('geometry') or [];coords=[T(p['lon'],p['lat']) for p in geom if 'lon' in p and 'lat' in p]
        if len(coords)<2:continue
        w=LineString(coords)
        if w.length<=0 or line.length<=0:continue
        samples=[line.interpolate(i/8,normalized=True) for i in range(9)];dist=[p.distance(w) for p in samples]
        if max(dist)>4:continue
        a,b=w.project(samples[0]),w.project(samples[-1]);
        if abs(b-a)<line.length*.65:continue
        forward=b>a;t=x.get('tags',{});one=t.get('oneway');direction='forward' if forward else 'backward';tag='lanes:'+direction
        count=numeric(t.get(tag));total=numeric(t.get('lanes'));ww=width(t.get('width'))
        if count is None and ((one in ('yes','1','true') and forward) or (one=='-1' and not forward)):count=total
        if count is None and total and one not in ('yes','1','true','-1'):
            other=numeric(t.get('lanes:'+('backward' if forward else 'forward')));middle=numeric(t.get('lanes:both_ways'))
            if other is not None and middle is not None:count=total-other-middle
        if count is not None and (count<=0 or count!=int(count)):count=None
        # width:lanes is explicit per-lane data, not total road width.
        arr=t.get('width:lanes:'+direction) or (t.get('width:lanes') if one in ('yes','1','true','-1') else None)
        ws=[numeric(v) for v in arr.split('|')] if arr else None
        if ws and (not all(ws) or count is None or len(ws)!=count):ws=None
        found.append({'way':str(wid),'version':x.get('version'),'timestamp':x.get('timestamp'),'direction':direction,'max_offset_m':max(dist),'tags':{k:v for k,v in t.items() if k.startswith(('lanes','width','turn:lanes','sidewalk','parking','oneway','access','maxweight','maxheight','bridge','tunnel','layer'))},'count':int(count) if count is not None else None,'lane_widths_m':ws,'width':ww,'oneway':one,'source':'CURRENT_OSM_SAME_LINEAGE'})
    return found

def reconstruct(inputs,out,rows=None,ways=None):
    out=Path(out);out.mkdir(parents=True,exist_ok=True);ways=ways or {}
    with zipfile.ZipFile(inputs/'MR-A_Transportation.zip') as z:
        seg={f['id']:f for f in json.loads(z.read('segment.geojson'))['features']};conn={f['id']:f for f in json.loads(z.read('connector.geojson'))['features']}
    if rows is None:rows=list(csv.DictReader((inputs/'authority_road_catalogue.csv').read_text(encoding='utf-8-sig').splitlines()))
    matches,audit=authority_paths(seg,conn,rows)
    # Match sub-intervals created by access/level changes; endpoint-only joins lose them.
    ranges=collections.defaultdict(list)
    for (sid,nodes),rr in matches.items():
        at={c['connector_id']:c['at'] for c in seg[sid]['properties']['connectors']}
        if all(n in at for n in nodes):
            a,b=sorted(at[n] for n in nodes);ranges[sid].append((a,b,rr))
    by_road=collections.defaultdict(list)
    for r in rows:
        if not norm(r['name']):continue
        by_road[norm(r['name'])].append({'record_no':r['record_no'],'name':r['name'],'start':r['start'],'end':r['end'],'width':width(r.get('carriageway_width_m_raw')),'sidewalk':width(r.get('sidewalk_raw')),'source_url':r.get('source_url'),'status':'CORRIDOR_NAME_REFERENCE_NOT_ASSIGNED'})
    def save(p,v):p.write_text(json.dumps(v,ensure_ascii=False,allow_nan=False,separators=(',',':')),encoding='utf8')
    save(out/'authority_match.json',audit);summary={};docs=json.loads((inputs/'structure_dossiers.json').read_text(encoding='utf8'));struct=json.loads((inputs/'structure_intervals.geojson').read_text(encoding='utf8'))['features']
    # Dossier dimensions remain tied to specific levels, never assigned to entire named road.
    save(out/'structure_inventory.json',{'dossiers':docs,'source_intervals':struct,'documented_components':[{'structure':'Ngã ba Huế','level':0,'width_m':7,'lanes':2,'scope':'one-way service road','source':'https://danang.gov.vn/vi/web/dng/w/co-so-ha-tang-thanh-pho-da-nang-i'},{'structure':'Ngã ba Huế','level':1,'deck_width_m':15,'lanes':3,'motor_lanes':2,'roundabout_diameter_m':150,'source':'https://danang.gov.vn/vi/web/dng/w/co-so-ha-tang-thanh-pho-da-nang-i'},{'structure':'Ngã ba Huế','level':2,'deck_width_m':17,'lanes_per_direction':2,'source':'https://danang.gov.vn/vi/web/dng/w/co-so-ha-tang-thanh-pho-da-nang-i'},{'structure':'Hầm tây cầu Trần Thị Lý','level':-1,'reported_width_m':14.5,'lanes_per_direction':2,'edge_shoulder_m':.5,'source':'https://vnexpress.net/khanh-thanh-ham-chui-giua-trung-tam-da-nang-4444313.html'}],'status':'DOCUMENTED_DIMENSIONS_NOT_SURVEYED_GEOMETRY'})
    with zipfile.ZipFile(inputs/'graphs.zip') as z:
        for m in ('m01','m02','m03','m04'):
            g=json.loads(z.read(m+'/graph.json'));d=out/m;d.mkdir(exist_ok=True);model={};surface=[];axis=[];seen=set();junctions=collections.defaultdict(list);n=collections.Counter();corr=collections.defaultdict(collections.Counter)
            groups=collections.defaultdict(list)
            hue_ring=nx.DiGraph();hue_edges={};documented={}
            for k,e in g['edges'].items():
                groups[interval_key(e)].append(k)
                if norm(e['name'])=='cau vuot nga ba hue' and e['level']==1 and 'is_bridge' in e['flags']:
                    hue_ring.add_edge(e['from'],e['to']);hue_edges[e['from'],e['to']]=k
                if norm(e['name'])=='cau vuot nga ba hue' and e['level']==2 and 'is_bridge' in e['flags']:
                    documented[k]={'component':'Hue upper deck','reported_deck_total_m':17,'reported_lanes_per_direction':2,'direction_count':2,'source':'https://danang.gov.vn/vi/web/dng/w/co-so-ha-tang-thanh-pho-da-nang-i'}
                if norm(e['name'])=='ham chui dau cau tran thi ly' and e['level']==-1 and 'is_tunnel' in e['flags']:
                    documented[k]={'component':'Tran Thi Ly tunnel','reported_total_width_m':14.5,'reported_lanes_per_direction':2,'edge_shoulder_m':0.5,'source':'https://vnexpress.net/khanh-thanh-ham-chui-giua-trung-tam-da-nang-4444313.html'}
            # The elevated circular cycle is not the ramps or top deck.
            cycles=list(nx.simple_cycles(hue_ring))
            for cycle in cycles:
                ks=[hue_edges[a,b] for a,b in zip(cycle,cycle[1:]+cycle[:1])];length=sum(g['edges'][k]['length'] for k in ks)
                if len(cycle)>=3 and abs(length-150*math.pi)<150*math.pi*.25:
                    for k in ks:documented[k]={'component':'Hue elevated ring','reported_deck_width_m':15,'reported_total_lanes':3,'reported_motor_lanes':2,'reported_diameter_m':150,'source_cycle_length_m':length,'source':'https://danang.gov.vn/vi/web/dng/w/co-so-ha-tang-thanh-pho-da-nang-i'}

            for k,e in g['edges'].items():
                key=interval_key(e);f=seg[e['segment']];p=f['properties'];other=groups[key];aa=[r for a,b,rr in ranges.get(e['segment'],[]) if a<=e['a']+1e-8 and b>=e['b']-1e-8 for r in rr];oo=osm_evidence(e,ways);o_width=[r['value'] for r in p.get('width_rules') or [] if (r.get('between') or [0,1])[0]<=e['a']+1e-8 and (r.get('between') or [0,1])[1]>=e['b']-1e-8];ww={a['width']['total_m'] for a in aa};physical=next(iter(ww)) if len(ww)==1 and all(a['width']['parts_m'] is None for a in aa) and len(other)==2 else None
                # Width is whole road only if both directions use same centerline, NOT two times the width.
                # Separate carriageway and divided road values stay as source evidence until mapped.
                conflict=physical is not None and len(set(o_width))==1 and abs(o_width[0]-physical)>max(1,physical*.15)
                if conflict:physical=None
                lane_opts={(o['count'],tuple(o['lane_widths_m'] or [])) for o in oo if o['count'] is not None};count=None;lane_widths=None
                if len(lane_opts)==1:count,ws=next(iter(lane_opts));lane_widths=list(ws) or None
                if physical is None and not conflict and not ww and len(set(o_width))==1 and len(other)==2:physical=o_width[0]
                osm_widths={o['width']['total_m'] for o in oo if o.get('width') and o['width']['parts_m'] is None and (len(other)==2 or o['oneway'] in ('yes','1','true','-1'))}
                if len(osm_widths)==1:
                    ow=next(iter(osm_widths))
                    if physical is not None and abs(ow-physical)>max(1,physical*.15):conflict=True;physical=None
                    elif physical is None and not conflict and not ww:physical=ow
                elif len(osm_widths)>1:conflict=True;physical=None
                doc=documented.get(k);named=by_road.get(norm(e['name']),[])
                status='FULL_LANE_DIMENSIONS_REPORTED' if count and lane_widths else 'PARTIAL_EVIDENCE' if aa or oo or o_width or doc else 'NO_DIMENSION_EVIDENCE'
                v={'edge_id':k,'segment':e['segment'],'name':e['name'],'direction':e['heading'],'level':e['level'],'from':e['from'],'to':e['to'],'flags':e['flags'],'carriageway_width_total_m_candidate':physical,'lane_count':count,'lane_widths_m':lane_widths,'width_conflict':conflict,'median_m':None,'sidewalk_left_m':None,'sidewalk_right_m':None,'authority_evidence':aa,'authority_corridor_references':named,'structure_component_evidence':doc,'overture_width_rules_m':o_width,'fresh_osm_evidence':oo,'status':status,'road_class':e['class'],'source_refs':p.get('sources',[]),'same_axis_direction_ids':other}
                model[k]=v;n[status]+=1;n['authority_candidates']+=bool(aa);n['authority_name_references']+=bool(named);n['structure_components_matched']+=bool(doc);n['physical_width_candidates']+=physical is not None;n['osm_matched']+=bool(oo);n['directional_lane_counts']+=count is not None
                for label in ('duy tan','nguyen huu tho','2 thang 9','tran thi ly','nga ba hue','hoa xuan','tuy loan'):
                    if label in norm(e['name']):corr[label]['edges']+=1;corr[label]['authority']+=bool(aa);corr[label]['width_candidates']+=physical is not None;corr[label]['directional_lanes']+=count is not None;corr[label]['documented_structure']+=bool(doc);corr[label]['named_authority']+=bool(named)
                for node in (e['from'],e['to']):junctions[node].append({'edge':k,'level':e['level'],'flags':e['flags']})
                if key not in seen:
                    seen.add(key);line=LineString(e['xy']);prop={'segment':e['segment'],'edge_ids':other,'name':e['name'],'level':e['level'],'width_m':physical,'documented_structure':doc,'status':'WIDTH_PATH_CANDIDATE_NOT_FIELD_VERIFIED' if physical is not None else 'WIDTH_UNRESOLVED'};axis.append({'type':'Feature','geometry':mapping(transform(INV,line)),'properties':prop})
                    if physical is not None:surface.append({'type':'Feature','geometry':mapping(transform(INV,line.buffer(physical/2,cap_style=2,join_style=1))),'properties':prop})
            save(d/'road_cross_sections.json',model);save(d/'road_inventory.geojson',{'type':'FeatureCollection','features':axis});save(d/'road_surfaces_candidates.geojson',{'type':'FeatureCollection','features':surface});save(d/'junction_inventory.geojson',{'type':'FeatureCollection','features':[{'type':'Feature','geometry':{'type':'Point','coordinates':g['nodes'][k]},'properties':{'node':k,'incidence':v,'polygon_status':'NOT_MEASURED'}} for k,v in junctions.items()]});save(d/'source_graph.json',g)
            summary[m]={'edges':len(model),'axis_intervals':len(axis),'candidate_surfaces':len(surface),'junctions':len(junctions),'counts':dict(n),'corridors':{k:dict(v) for k,v in corr.items()},'scope_preserved':set(model)==set(g['edges']),'native_ready':False};print(m,summary[m]['counts'],flush=True)
    result={'status':'R4A_BLOCKED_PHYSICAL_EVIDENCE_INCOMPLETE','authority_rows':len(rows),'authority_path_status':dict(collections.Counter(x['status'] for x in audit)),'overture_segments':len(seg),'overture_connectors':len(conn),'maps':summary,'native_networks_compiled':0,'product_loader_installed':False,'reason':'No field-verified full cross-section inventory. Candidate widths are not accepted road geometry.'};save(out/'R4A_ACCEPTANCE.json',result);return result
