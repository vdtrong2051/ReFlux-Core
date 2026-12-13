"""Deterministic source topology. No inferred turn, native lane or survey claim."""
from __future__ import annotations
import hashlib, json, math, unicodedata
from collections import defaultdict, Counter
from pathlib import Path

SCHEMA = 1
ROAD = {'motorway','trunk','primary','secondary','tertiary','unclassified','residential','service','living_street','road','track','busway','bus_guideway'}

def require(ok, msg):
    if not ok: raise ValueError(msg)

def encoded(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)+'\n').encode('utf-8')

def digest(obj): return hashlib.sha256(encoded(obj)).hexdigest()

def sha(path):
    with Path(path).open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def save(path,obj):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.tmp'); tmp.write_bytes(encoded(obj)); tmp.replace(path)

def load(path): return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def norm(s):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFD',str(s).casefold().replace('đ','d')) if unicodedata.category(c)!='Mn').split())

def is_road(t): return t.get('highway','').removesuffix('_link') in ROAD and t.get('area')!='yes'

def intersects(coords,b):
    # Liang-Barsky rectangle clipping for selection only: never cut the way.
    for x,y in coords:
        if b[0]<=x<=b[2] and b[1]<=y<=b[3]: return True
    for (x,y),(u,v) in zip(coords,coords[1:]):
        lo,hi=0.,1.; dx,dy=u-x,v-y
        for p,q in [(-dx,x-b[0]),(dx,b[2]-x),(-dy,y-b[1]),(dy,b[3]-y)]:
            if not p:
                if q<0: break
            else:
                t=q/p
                if p<0: lo=max(lo,t)
                else: hi=min(hi,t)
                if lo>hi: break
        else: return True
    return False

def direction(t):
    v=t.get('oneway')
    if v in ('yes','1','true'): return ['forward'],'SOURCE_DERIVED'
    if v=='-1': return ['backward'],'SOURCE_DERIVED'
    if v in ('no','0','false'): return ['forward','backward'],'SOURCE_DERIVED'
    if v is not None: return [],'UNKNOWN_DIRECTION'
    if t.get('junction') in ('roundabout','circular') or t.get('highway') in ('motorway','motorway_link'):
        return ['forward'],'MODELED_OSM_DEFAULT'
    return ['forward','backward'],'MODELED_OSM_DEFAULT'

def layer(t):
    if 'layer' in t:
        try: return int(t['layer']),'SOURCE_DERIVED'
        except ValueError: return None,'UNKNOWN_LAYER'
    if t.get('bridge','no')!='no' and t.get('tunnel','no')!='no': return None,'UNKNOWN_LAYER'
    if t.get('bridge','no')!='no': return 1,'MODELED_OSM_DEFAULT'
    if t.get('tunnel','no')!='no': return -1,'MODELED_OSM_DEFAULT'
    return 0,'MODELED_OSM_DEFAULT'

def count(t,k):
    v=t.get(k,''); return int(v) if v.isdecimal() and 0<int(v)<=64 else None

def lane_intent(t,directions):
    total=count(t,'lanes'); f=count(t,'lanes:forward'); b=count(t,'lanes:backward'); both=count(t,'lanes:both_ways')
    if len(directions)==1 and total is not None:
        if directions[0]=='forward' and f is None: f=total
        if directions[0]=='backward' and b is None: b=total
    # A two-way total does not imply equal lanes; preserve uncertainty.
    return {'total':total,'forward':f,'backward':b,'both_ways':both,'native_lane_ids':[], 'state':'INTENT_NOT_COMPILED'}

def access_intent(t):
    keys=('access','vehicle','motor_vehicle','motorcar','motorcycle','bus','psv','hgv','goods','emergency','maxheight','maxweight','maxwidth','maxlength','maxaxleload','maxspeed','minspeed','turn','change','lanes')
    return {k:v for k,v in sorted(t.items()) if k.split(':')[0] in keys or k.startswith('oneway')}

def name_matches(t,name):
    n=norm(name)
    for k in ('name','name:vi','alt_name','official_name','ref','bridge:name','tunnel:name'):
        for val in t.get(k,'').split(';'):
            a=norm(val)
            # Match the actual named road, not Kiệt/Hẻm referring to it.
            if a.startswith('duong '): a=a[6:]
            if n.startswith('duong '): n=n[6:]
            if n and n==a: return True
    return False

def apply_overrides(raw, overrides, source_hash):
    require(overrides.get('schema_version')==1,'override schema')
    out=json.loads(encoded(raw)); by={w['id']:w for w in out['ways']}; seen=set(); ledger=[]
    for row in overrides.get('changes',[]):
        require(row['source_sha256']==source_hash,'override source digest mismatch')
        wid=str(row['way_id']); key=row['key']; ident=(wid,key)
        require(ident not in seen and wid in by,'duplicate or unknown override')
        require(row.get('reason') and row.get('reference') and row.get('confidence') in ('SOURCE_DERIVED','MODELED','SURVEYED'),'override provenance missing')
        tags=by[wid]['tags']; require(tags.get(key)==row.get('before'),'override precondition mismatch')
        require(row.get('after') is None or isinstance(row['after'],str),'override value must be text or null')
        if row.get('after') is None: tags.pop(key,None)
        else: tags[key]=row['after']
        seen.add(ident); ledger.append(row)
    return out,ledger

def canonicalize(raw,region,source_hash,overrides):
    raw,ledger=apply_overrides(raw,overrides,source_hash)
    ways=sorted(raw['ways'],key=lambda w:int(w['id'])); road=[w for w in ways if is_road(w['tags'])]
    nodes=raw['nodes']; inc=defaultdict(set); issues=[]; edges=[]; way_rows=[]
    for w in road:
        require(len(w['nodes'])>=2 and all(n in nodes for n in w['nodes']), 'missing road nodes '+w['id'])
        for n in w['nodes']: inc[n].add(w['id'])
    shared={n for n,ids in inc.items() if len(ids)>1}
    for w in road:
        t=w['tags']; wid=w['id']; refs=w['nodes']; dirs,ds=direction(t); lv,ls=layer(t)
        if not dirs or lv is None: issues.append({'kind':'UNRESOLVED_DIRECTION_OR_LAYER','way':wid})
        lane=lane_intent(t,dirs); structure={'bridge':t.get('bridge'),'tunnel':t.get('tunnel'),'layer':lv,'layer_provenance':ls,'ramp_candidate':t.get('highway','').endswith('_link'),'elevation_m':None}
        ids=[]; cuts=[0]+[i for i,n in enumerate(refs[1:-1],1) if n in shared or n==refs[0] or n==refs[-1]]+[len(refs)-1]
        occurrences=Counter()
        for a,b in zip(cuts,cuts[1:]):
            segment=refs[a:b+1]
            if len({(nodes[n]['lon'],nodes[n]['lat']) for n in segment})<2:
                issues.append({'kind':'ZERO_LENGTH_SEGMENT','way':wid,'nodes':segment}); continue
            for d in dirs:
                s=segment if d=='forward' else segment[::-1]; k=(s[0],s[-1],d); occurrences[k]+=1
                eid=f'osm:w:{wid}:{s[0]}:{s[-1]}:{d}:{occurrences[k]}'
                edges.append({'id':eid,'source_way':wid,'from_node':s[0],'to_node':s[-1],'shape_nodes':s,'direction':d,'lane_count_intent':lane[d],'native_ids':[]}); ids.append(eid)
        way_rows.append({'id':wid,'canonical_id':'osm:w:'+wid,'nodes':refs,'tags':t,'direction_provenance':ds,'directions':dirs,'structure':structure,'lanes':lane,'access_intent':access_intent(t),'edge_ids':ids})
    by={w['id']:w for w in way_rows}; junctions=[]
    for n in sorted(shared,key=int):
        ws=sorted(inc[n],key=int); levels={by[w]['structure']['layer'] for w in ws}
        if len(levels)==1 and None not in levels: state='SAME_LAYER_CANDIDATE'
        elif any(by[w]['structure']['ramp_candidate'] for w in ws): state='RAMP_TRANSITION_REVIEW'
        else: state='GRADE_CONFLICT_REVIEW'; issues.append({'kind':state,'node':n,'ways':ws})
        junctions.append({'source_node':n,'way_ids':ws,'state':state,'connectors':[]})
    restrictions=[]
    for r in sorted(raw['relations'],key=lambda r:int(r['id'])):
        if not r['tags'].get('type','').startswith('restriction'): continue
        members=r['members']; ends=[m for m in members if m['role'] in ('from','to') and m['type']=='w']
        if not any(m['ref'] in by for m in ends): continue
        missing=[m for m in members if (m['type']=='w' and m['ref'] not in by) or (m['type']=='n' and m['ref'] not in nodes) or m['type']=='r']
        roles={m['role'] for m in members}; internal=bool(ends) and all(m['ref'] in by for m in ends)
        state='COMPLETE_INTENT' if not missing and {'from','via','to'}<=roles else ('INTERNAL_REVIEW' if internal else 'BOUNDARY_REVIEW')
        restrictions.append({**r,'state':state,'missing_members':missing})
        if state=='INTERNAL_REVIEW': issues.append({'kind':state,'relation':r['id']})
    coverage={n:[w['id'] for w in road if name_matches(w['tags'],n)] for n in region['roads']}
    for label,aliases in region.get('road_alias_groups',{}).items():
        coverage[label]=[w['id'] for w in road if any(name_matches(w['tags'],n) for n in aliases)]
    if region.get('motorway_required'): coverage['motorway']=[w['id'] for w in road if w['tags'].get('highway')=='motorway']
    # Candidate approach/exit points, not yet proven routable.
    portals=[]; b=region['bbox']
    for w in road:
        pts=[nodes[n] for n in w['nodes']]; inside=[b[0]<=p['lon']<=b[2] and b[1]<=p['lat']<=b[3] for p in pts]
        if not all(inside) and intersects([(p['lon'],p['lat']) for p in pts],b): portals.append(w['id'])
    return {'schema_version':SCHEMA,'map_id':region['id'],'map_key':region['key'],'source_sha256':source_hash,'crs':{'horizontal':'EPSG:4326','axis_order':['lon','lat'],'native_projection':'DEFERRED_TO_NETCONVERT','local_origin_lon_lat':region['focus'],'vertical_datum':'UNKNOWN_UNTIL_TERRAIN_SOURCE'},'extent':region['bbox'],'nodes':nodes,'ways':way_rows,'edges':sorted(edges,key=lambda x:x['id']),'junctions':junctions,'restrictions':restrictions,'scene_ways':[w for w in ways if not is_road(w['tags'])],'scene_relations':[r for r in raw['relations'] if not r['tags'].get('type','').startswith('restriction')],'corrections':ledger,'coverage':coverage,'portal_way_candidates':portals,'issues':issues,'native_status':'NOT_COMPILED'}

def validate(data):
    require(data['schema_version']==1 and data['native_status']=='NOT_COMPILED','schema/native status')
    ns=data['nodes']; ids=set(); by={w['id']:w for w in data['ways']}
    for n,p in ns.items(): require(math.isfinite(p['lon']) and math.isfinite(p['lat']) and -180<=p['lon']<=180 and -90<=p['lat']<=90,'invalid coordinate '+n)
    for e in data['edges']:
        require(e['id'] not in ids and e['source_way'] in by,'duplicate or orphan edge'); ids.add(e['id'])
        require(e['from_node']==e['shape_nodes'][0] and e['to_node']==e['shape_nodes'][-1] and all(n in ns for n in e['shape_nodes']),'invalid directed shape')
        require(not e['native_ids'],'premature native ID')
    for j in data['junctions']: require(j['source_node'] in ns and not j['connectors'],'premature connector')
    require(all(set(w['edge_ids'])<=ids for w in by.values()),'orphan mapping')
    return {'roads':len(by),'edges':len(ids),'nodes':len(ns),'restrictions':len(data['restrictions']),'scene_ways':len(data['scene_ways']),'issues':len(data['issues'])}


def m01_structure_evidence(data):
    """Find elevated ring topology from source node connectivity; do not draw a guessed ring."""
    ws=data['ways']; nodes=data['nodes']; candidates=[w for w in ws if w['structure']['layer']==1 and (w['tags'].get('junction') in ('roundabout','circular') or name_matches(w['tags'],'Ngã ba Huế'))]
    parent={}; cyclic=set(); seen_edges=set()
    def root(a):
        parent.setdefault(a,a)
        while parent[a]!=a:
            parent[a]=parent[parent[a]]; a=parent[a]
        return a
    for w in candidates:
        for a,b in zip(w['nodes'],w['nodes'][1:]):
            if a==b: continue
            key=tuple(sorted((a,b)))
            if key in seen_edges: continue
            seen_edges.add(key); x,y=root(a),root(b)
            if x==y: cyclic.add(a)
            else: parent[x]=y
    cycle_roots={root(n) for n in cyclic}; groups=defaultdict(set)
    for n in parent:
        if root(n) in cycle_roots: groups[root(n)].add(n)
    if not groups: return {'ring_candidates':[],'flyover_candidates':[],'ramp_candidates':[],'ready':False}
    # Prefer the named ring if there are multiple elevated circles.
    named={n for w in candidates if name_matches(w['tags'],'Ngã ba Huế') for n in w['nodes']}
    group=max(groups.values(),key=lambda g:(len(g&named),len(g),sorted(g)))
    lon=sum(nodes[n]['lon'] for n in group)/len(group); lat=sum(nodes[n]['lat'] for n in group)/len(group)
    def near(w,r):
        # Segment-to-focus metric, not a vertex count or physical survey.
        xscale=111320*math.cos(math.radians(lat)); yscale=110574
        xy=[((nodes[n]['lon']-lon)*xscale,(nodes[n]['lat']-lat)*yscale) for n in w['nodes']]
        for (x,y),(u,v) in zip(xy,xy[1:]):
            dx,dy=u-x,v-y; l=dx*dx+dy*dy; t=max(0,min(1,-(x*dx+y*dy)/l)) if l else 0
            if math.hypot(x+t*dx,y+t*dy)<=r: return True
        return False
    ring=[w['id'] for w in candidates if any(n in group for n in w['nodes'])]
    fly=[w['id'] for w in ws if w['structure']['layer'] is not None and w['structure']['layer']>=2 and not w['structure']['ramp_candidate'] and near(w,250)]
    ramps=[w['id'] for w in ws if w['structure']['ramp_candidate'] and near(w,300)]
    return {'ring_candidates':ring,'flyover_candidates':fly,'ramp_candidates':ramps,'focus_lon_lat':[lon,lat],'ready':bool(ring and fly and ramps),'scope':'source-backed structural candidates; final grade, ramp connectivity and shape in B2'}
