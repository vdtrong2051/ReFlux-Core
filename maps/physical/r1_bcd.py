"""R1-B/C/D: source-preserving physical district compiler. No traffic runtime.

UTM 49N horizontal coordinates; prototype z is metres relative to local datum,
NOT surveyed road height or WGS84 ellipsoid height. Never modify source evidence.
"""
from __future__ import annotations
import argparse, ast, collections, hashlib, heapq, json, math, re, struct, sys, time, traceback, zipfile
from pathlib import Path
from datetime import datetime, timezone
import geopandas as gp
import numpy as np
import pandas as pd
import shapely as sh
from shapely.geometry import Point, LineString, Polygon, box, mapping
from shapely.ops import split
from pyproj import Transformer
import rasterio
from rasterio.warp import transform_bounds

CRS=32649
DISTRICT=(108.174,16.056,108.192,16.076)
FOCUS=(108.178844,16.062029)
OLD_FOCUS=(108.1819,16.0643)
DESIGN={"source":"https://tedi.vn/wp-content/uploads/2016/12/6-1.pdf","printed_page":43,"upper_approach_deck_m":17.0,"upper_main_deck_m":19.8,"upper_main_span_m":180.0,"upper_main_carriageway_m":16.0,"upper_max_grade":0.05,"approach_girder_m":1.45,"main_girder_center_m":1.8,"main_girder_edge_m":1.6,"slab_m":0.25,"cable_spacing_m":7.2,"tower_from_pilecap_m":61.255,"clearance_source":"https://drvn.gov.vn/upload/2006538/20260311/QD_277_in_d4a18.pdf","ground_vehicle_height_limit_m":4.0,"ring_vehicle_height_limit_m":4.75,"ring_width_m":15.0,"ring_diameter_m":150.0,"location_source":"https://www.wikidata.org/wiki/Q10831736"}
MOTOR={'motorway','trunk','primary','secondary','tertiary','residential','unclassified','service','living_street','road'}
WALK={'footway','pedestrian','cycleway','path','steps','corridor','track'}
DEFAULT_LANES={'motorway':2,'trunk':2,'primary':2,'secondary':2,'tertiary':2,'residential':2,'unclassified':2,'service':1,'living_street':1,'road':1,'track':1}
LANE_WIDTH={'motorway':3.5,'trunk':3.5,'primary':3.25,'secondary':3.25,'tertiary':3.0,'residential':2.75,'unclassified':2.75,'service':2.7,'living_street':2.5,'road':2.75,'track':2.5}
POLICY={'max_grade':0.05,'clearance_target_m':4.8,'deck_thickness_assumed_m':1.45,'ring_height_relative_m':6.5,'upper_height_relative_m':13.2,'structure_search_m':450.0,'core_radius_m':125.0,'halo_m':450.0,'reference_coverage_min':0.95,'geometry_conflict_area_m2':0.05}
TO_METRIC=Transformer.from_crs(4326,CRS,always_xy=True)
TO_GEO=Transformer.from_crs(CRS,4326,always_xy=True)

def log(*v):print(*v,flush=True)
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def sha(p):
    with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def dump(p,obj):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_name(p.name+'.tmp');tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False,default=lambda x:x.item() if isinstance(x,np.generic) else str(x)),encoding='utf-8');tmp.replace(p)
def digest_check(p,expected):
    if not expected or sha(p)!=expected:raise ValueError(f'Hash mismatch or absent receipt: {p}')
def tags(v):
    if isinstance(v,dict):return v
    try:
        x=json.loads(v);return x if isinstance(x,dict) else {}
    except (TypeError,ValueError):return {}
def truth(v):return str(v).lower() not in ('','no','false','none','0','nan')
def metric_bounds(b):
    return gp.GeoSeries([box(*b)],crs=4326).to_crs(CRS).iloc[0]
def frame(rows):return gp.GeoDataFrame(rows if rows else {'geometry':[]},geometry='geometry',crs=CRS)
def load_layer(path,layer,extent=None):
    # Use input CRS for bbox filtering; never assume Fix03 layers are EPSG:4326.
    import pyogrio
    info=pyogrio.read_info(path,layer=layer); crs=info['crs']
    if not crs:raise ValueError(f'Missing CRS: {layer}')
    kwargs={}
    if extent is not None:kwargs['bbox']=transform_bounds(f'EPSG:{CRS}',crs,*extent.bounds,densify_pts=21)
    g=gp.read_file(path,layer=layer,**kwargs).to_crs(CRS)
    return g[g.intersects(extent)].copy() if extent is not None else g

def parts(g,kind='Polygon'):
    if g is None or g.is_empty:return []
    if g.geom_type==kind:return [g]
    if hasattr(g,'geoms'):return [a for x in g.geoms for a in parts(x,kind)]
    return []
def polygon(g):
    p=parts(sh.make_valid(g) if not g.is_valid else g)
    return sh.union_all(p) if p else Polygon()
def finite(v):
    try:return float(v) if math.isfinite(float(v)) else None
    except (ValueError,TypeError):return None

def width_m(v):
    # Deliberately reject ranges, commas, feet, conditional or multivalue tags.
    m=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(?:m|metres?|meters?)?\s*',str(v),re.I)
    if not m:return None
    x=float(m.group(1));return x if 0.5<=x<=80 else None

def lane_int(v):
    return int(v) if re.fullmatch(r'[1-9]|1[0-2]',str(v).strip()) else None

def cross_section(t):
    h=str(t.get('highway',''));base=h.removesuffix('_link');one=str(t.get('oneway','')).lower() in ('yes','true','1','-1') or t.get('junction')=='roundabout' or base=='motorway'
    count=lane_int(t.get('lanes'));forward=lane_int(t.get('lanes:forward'));back=lane_int(t.get('lanes:backward'));both=lane_int(t.get('lanes:both_ways')) or 0
    if count is None and forward and back:count=forward+back+both;lane_src='OSM_DIRECTIONAL_LANES'
    elif count is not None:lane_src='OSM_LANES'
    elif base in WALK:count=0;lane_src='NOT_MOTOR_LANE'
    else:count=1 if one or h.endswith('_link') else DEFAULT_LANES.get(base,1);lane_src='CLASS_ESTIMATE'
    if base in WALK and base!='track':count=0;lane_src='NOT_MOTOR_LANE'
    w=width_m(t.get('width'));src='OSM_WIDTH_TAG' if w else 'CLASS_OR_LANE_ESTIMATE'
    if w is None:w=({'footway':1.8,'cycleway':2.0,'path':1.5,'steps':1.5,'pedestrian':3.0,'corridor':1.5}.get(base,2.5) if count==0 else count*LANE_WIDTH.get(base,2.75))
    # `width` may describe whole street. It is a source tag, not measured carriageway edges.
    return {'width_m':w,'width_source':src,'lanes':count,'lane_source':lane_src,'oneway':one,'reverse':str(t.get('oneway',''))=='-1','forward_lanes':forward,'backward_lanes':back,'both_ways_lanes':both,'lane_conflict':bool(forward and back and count!=forward+back+both)}

def level(t):
    raw=str(t.get('layer',''))
    if re.fullmatch(r'-?[0-9]',raw):return int(raw),'OSM_LAYER'
    if truth(t.get('tunnel','')):return -1,'TUNNEL_TAG_INFERENCE'
    if truth(t.get('bridge','')):return 1,'BRIDGE_TAG_INFERENCE'
    return 0,'SURFACE_DEFAULT'

def verify(root):
    root=Path(root);fix=root/'Fix03';r0=read(root/'R0_ACCEPTANCE.json');r3=read(fix/'R0_FIX03_ACCEPTANCE.json')
    if r0['gates']['osm_extraction']!='PASS':raise ValueError('R0 extraction not accepted')
    if any(r3['stages'].get(k,{}).get('status')!='COMPLETED' for k in ('verify_input','terrain','building_fusion','road_evidence')):raise ValueError('R0 Fix03 prerequisites missing')
    p=root/'fused/r0_sources.gpkg';f=fix/'r0_fix03.gpkg';d=fix/'terrain_dsm.tif';s=fix/'structure_evidence.json'
    digest_check(p,r0['artifact']['sha256']);digest_check(f,r3['artifact']['sha256']);digest_check(d,r3['terrain']['sha256'])
    if r3['input_sha256']!=r0['artifact']['sha256']:raise ValueError('Fix03 not bound to R0 input')
    structure=read(s)
    if structure!=r3['structure_evidence']:raise ValueError('Structure evidence differs from acceptance report')
    receipts={x['path'].replace('\\','/'):x['sha256'] for x in r0['cached_sources']}
    side={}
    for name in ('way_nodes.json','restrictions.json'):
        pp=root/'fused'/name; actual=sha(pp); hits=[v for k,v in receipts.items() if k.endswith('/'+name) and k.startswith('source/osm/extract-')]
        if actual not in hits:raise ValueError('Unverified topology sidecar '+name)
        side[name]=actual
    return p,f,d,structure,{'r0_gpkg':sha(p),'fix03_gpkg':sha(f),'dsm':sha(d),'structures':sha(s),**side}

def roads_from_source(g,way_nodes):
    out=[]; issues=[];seen=set()
    for r in g.itertuples():
        t=tags(r.tags);h=t.get('highway','');base=h.removesuffix('_link')
        if base not in MOTOR|WALK:continue
        sid=str(r.id);line=sh.force_2d(r.geometry);nodes=way_nodes.get(sid.removeprefix('way/'))
        if sid in seen:raise ValueError('Duplicate OSM road source ID '+sid)
        seen.add(sid)
        if line.geom_type!='LineString' or not line.is_valid or line.length<0.05 or not nodes or len(nodes)!=len(line.coords):
            issues.append({'id':sid,'reason':'LINE_OR_NODE_SEQUENCE_INVALID'});continue
        coords=list(line.coords);nn=[str(n) for n in nodes]
        # Preserve source order, including distinct IDs at equal XY. Zero-length segment is audited.
        if any(Point(a).distance(Point(b))<1e-5 for a,b in zip(coords,coords[1:])):issues.append({'id':sid,'reason':'ZERO_LENGTH_SOURCE_SEGMENT'})
        lv,ls=level(t)
        out.append({'road_id':sid,'name':t.get('name',''),'highway':h,'tags':json.dumps(t,ensure_ascii=False,sort_keys=True),'nodes':nn,'geometry':line,'layer':lv,'layer_source':ls,'bridge':truth(t.get('bridge','')),'tunnel':truth(t.get('tunnel','')),**cross_section(t)})
    return out,issues

def apply_overture_widths(roads,evidence):
    by={str(x.osm_id):x for x in evidence.itertuples()};used=[]
    for r in roads:
        e=by.get(r['road_id'])
        if e is None or r['width_source']!='CLASS_OR_LANE_ESTIMATE':continue
        if finite(getattr(e,'overlap_fraction',None)) is None or e.overlap_fraction<.85 or finite(getattr(e,'mid_distance_m',None)) is None or e.mid_distance_m>3 or getattr(e,'candidate_count',0)!=1:continue
        try:rules=ast.literal_eval(str(e.width_rules_json))
        except (ValueError,SyntaxError,TypeError):continue
        if not isinstance(rules,list) or len(rules)!=1 or not isinstance(rules[0],dict):continue
        rule=rules[0];span=rule.get('between')
        if span is not None and (not isinstance(span,(tuple,list)) or len(span)!=2 or span[0]!=0 or span[1]!=1):continue
        w=width_m(rule.get('value'))
        if w is None or (r['lanes'] and w/r['lanes']<2.0):continue
        r['width_m']=w;r['width_source']='OVERTURE_FULL_SPAN_WIDTH_CANDIDATE';r['width_evidence_id']=str(e.overture_id);used.append(r['road_id'])
    return used

def graph(roads):
    xy={};adj=collections.defaultdict(list);incident=collections.defaultdict(set)
    for r in roads:
        for n,p in zip(r['nodes'],r['geometry'].coords):
            if n in xy and math.dist(xy[n],p)>0.02:raise ValueError('OSM node coordinate mismatch '+n)
            xy[n]=p;incident[n].add(r['road_id'])
        for a,b in zip(r['nodes'],r['nodes'][1:]):
            if a!=b:
                d=math.dist(xy[a],xy[b]);adj[a].append((b,d,r['road_id']));adj[b].append((a,d,r['road_id']))
    return xy,adj,incident

def cycle_basis(g):
    # Fundamental cycles of an undirected graph with stable ordering.
    # Paton-style DFS; no geometric snapping or graph dependency.
    remaining=set(g);cycles=[]
    while remaining:
        root=min(remaining);stack=[root];pred={root:root};used={root:set()}
        while stack:
            z=stack.pop();zu=used[z]
            for nbr in sorted(g[z]):
                if nbr not in used:
                    pred[nbr]=z;stack.append(nbr);used[nbr]={z}
                elif nbr not in zu:
                    pn=used[nbr];cycle=[nbr,z];p=pred[z]
                    while p not in pn:
                        cycle.append(p);p=pred[p]
                    cycle.append(p);cycles.append(cycle);used[nbr].add(z)
        remaining.difference_update(pred)
    return cycles

def _find_ring(roads,focus,tagged_only=False):
    """Select an actual closed source cycle. Never replace it with a synthetic circle."""
    eligible=[r for r in roads if r['geometry'].distance(focus)<300 and not r['tunnel'] and (r['layer']>0 or r['bridge']) and (not tagged_only or tags(r['tags']).get('junction') in ('roundabout','circular'))]
    # Use a node-edge graph; no nearest-neighbour or XY intersection connections.
    g=collections.defaultdict(set);edge_roads=collections.defaultdict(set);xy={}
    for r in eligible:
        for n,p in zip(r['nodes'],r['geometry'].coords):xy[n]=p
        for a,b in zip(r['nodes'],r['nodes'][1:]):
            if a!=b:g[a].add(b);g[b].add(a);edge_roads[frozenset((a,b))].add(r['road_id'])
    cycles=cycle_basis(g)
    # Find short alternative paths around exact OSM edges. This also recovers a
    # ring when a DFS fundamental cycle is split by a ramp/chord. No XY noding.
    seen={frozenset(frozenset(e) for e in zip(c,c[1:]+c[:1])) for c in cycles}
    for a in sorted(g):
        for b in sorted(g[a]):
            if a>=b:continue
            # geometric length budget rejects long loops through the district
            if Point(xy[a]).distance(focus)>220 or Point(xy[b]).distance(focus)>220:continue
            q=[(0.,a)];dist={a:0.};prev={}
            while q:
                d,n=heapq.heappop(q)
                if d>dist[n]+1e-8 or d>700:continue
                if n==b:break
                for k in g[n]:
                    if frozenset((n,k))==frozenset((a,b)):continue
                    v=d+math.dist(xy[n],xy[k])
                    if v<=700 and v<dist.get(k,float('inf')):dist[k]=v;prev[k]=n;heapq.heappush(q,(v,k))
            if b not in prev:continue
            c=[b]
            while c[-1]!=a:c.append(prev[c[-1]])
            key=frozenset(frozenset(e) for e in zip(c,c[1:]+c[:1]))
            if key not in seen:seen.add(key);cycles.append(c)
    options=[]
    for cycle in cycles:
        if len(cycle)<4:continue
        p=Polygon([xy[n] for n in cycle]);area=p.area
        if not p.is_valid or area<=0:continue
        diameter=2*math.sqrt(area/math.pi);circularity=4*math.pi*area/(p.length**2)
        if not 95<=diameter<=200 or circularity<0.55 or p.centroid.distance(focus)>140:continue
        edges=list(zip(cycle,cycle[1:]+cycle[:1]));ids=set().union(*(edge_roads[frozenset(e)] for e in edges))
        # A closed cycle must not accidentally identify a whole ramp way as ring.
        all_edges={frozenset(e) for e in edges};full={r['road_id'] for r in eligible if r['road_id'] in ids and all(frozenset(e) in all_edges for e in zip(r['nodes'],r['nodes'][1:]) if e[0]!=e[1])}
        score=abs(diameter-150)/150+(1-circularity)+p.centroid.distance(focus)/150+0.5*bool(ids-full)
        options.append((score,diameter,circularity,p,full,ids,cycle))
    if not options:return {'status':'RING_NOT_BOUND','road_ids':[],'cycle_nodes':[]}
    options.sort(key=lambda q:q[0]);_,diam,circ,p,full,ids,cyc=options[0]
    if ids-full:return {'status':'RING_PARTIAL_WAYS_REVIEW','road_ids':sorted(full),'partial_way_ids':sorted(ids-full),'cycle_nodes':cyc,'geometry':p,'equivalent_centerline_diameter_m':diam,'circularity':circ,'center_distance_m':p.centroid.distance(focus),'candidate_count':len(options)}
    return {'status':'CANDIDATE_SOURCE_CYCLE','road_ids':sorted(full),'partial_way_ids':sorted(ids-full),'cycle_nodes':cyc,'equivalent_centerline_diameter_m':diam,'circularity':circ,'center_distance_m':p.centroid.distance(focus),'candidate_count':len(options),'geometry':p}

def find_ring(roads,focus):
    # Roundabout tags first: approach links can create misleading fundamental cycles.
    a=_find_ring(roads,focus,True)
    return a if a['status'] in ('CANDIDATE_SOURCE_CYCLE','RING_PARTIAL_WAYS_REVIEW') else _find_ring(roads,focus,False)

def _parallel(a,b):
    ga,gb=a['geometry'],b['geometry'];p=ga.interpolate(.5,normalized=True);q=gb.interpolate(gb.project(p));dist=p.distance(q)
    if not 1.5<=dist<=22:return False
    def tangent(g,p):
        k=g.project(p);u=g.interpolate(max(0,k-8));v=g.interpolate(min(g.length,k+8));return np.array([v.x-u.x,v.y-u.y])
    u,v=tangent(ga,p),tangent(gb,q);n=np.linalg.norm(u)*np.linalg.norm(v)
    if n<1 or abs(np.dot(u,v)/n)<.92:return False
    return ga.intersection(gb.buffer(22)).length>=min(15,ga.length*.4)

def identify_structure(roads,focus,facts):
    ring=find_ring(roads,focus)
    if ring['status']=='RING_PARTIAL_WAYS_REVIEW':
        cycle=ring['cycle_nodes'];edges={frozenset(e) for e in zip(cycle,cycle[1:]+cycle[:1])};split_ids=set(ring['partial_way_ids']);pieces=[];split_map={};bound=list(ring['road_ids'])
        for r in roads:
            if r['road_id'] not in split_ids:pieces.append(r);continue
            ns=r['nodes'];cs=list(r['geometry'].coords);flags=[frozenset((a,b)) in edges for a,b in zip(ns,ns[1:])];start=0;ids=[]
            for end in range(1,len(flags)+1):
                if end<len(flags) and flags[end]==flags[start]:continue
                k=f'{r["road_id"]}:part{len(ids)}';q={**r,'road_id':k,'source_parent_road_id':r['road_id'],'nodes':ns[start:end+1],'geometry':LineString(cs[start:end+1])};pieces.append(q);ids.append(k)
                if flags[start]:bound.append(k)
                start=end
            split_map[r['road_id']]=ids
        roads[:]=pieces;ring.update(status='CANDIDATE_SOURCE_CYCLE',road_ids=sorted(bound),source_way_splits=split_map)
    rid=set(ring['road_ids']);center=ring['geometry'].centroid if 'geometry' in ring else focus
    by={r['road_id']:r for r in roads};_,_,inc=graph(roads)
    # Seed only elevated through roads at the bound ring, then extend through
    # source-node-connected bridge ways of the same layer and corridor.
    elevated=[r for r in roads if r['road_id'] not in rid and not r['tunnel'] and (r['bridge'] or r['layer']>0) and r['geometry'].distance(center)<=700 and r['lanes']>0]
    def crosses_ring(r):
        if 'geometry' not in ring:return False
        g=r['geometry'];p=ring['geometry'];hit=g.intersection(p.boundary)
        return len(parts(hit,'Point'))>=2 or (g.intersection(p).length>=50 and g.length>=60)
    seeds=[r for r in elevated if rid and r['layer']>=2 and r['geometry'].distance(center)<=100 and not r['highway'].endswith('_link')]
    if rid and not seeds:
        # Explicit bridge through the ring can have missing/wrong layer tag.
        # Do not classify a ring-connected ramp as the upper crossing.
        rn={n for k in rid for n in by[k]['nodes']}
        seeds=[r for r in elevated if r['bridge'] and not r['highway'].endswith('_link') and crosses_ring(r) and not rn.intersection(r['nodes']) and r['geometry'].distance(center)<65]
    upper={r['road_id'] for r in seeds};eligible={r['road_id'] for r in elevated}
    queue=list(upper)
    while queue:
        k=queue.pop();a=by[k]
        for n in a['nodes']:
            for j in inc[n]&eligible-upper:
                b=by[j]
                if b['highway'].endswith('_link') or b['layer']!=a['layer']:continue
                if a['name'] and b['name'] and a['name']!=b['name']:continue
                if not (a['bridge'] and b['bridge'] or a['layer']>=2):continue
                upper.add(j);queue.append(j)
    # Bind connected ramps only, not every bridge within a radius.
    ramps=set();queue=list(rid|upper)
    while queue:
        a=by[queue.pop()]
        for n in a['nodes']:
            for j in inc[n]&eligible-rid-upper-ramps:
                b=by[j]
                if not b['bridge'] and b['layer']<=0:continue
                if not b['highway'].endswith('_link') and b['layer']>=2:continue
                ramps.add(j);queue.append(j)
    pairs={};ambiguous=[]
    for k in sorted(upper):
        a=by[k]
        if not a['oneway']:continue
        cand=[j for j in sorted(upper-{k}) if by[j]['oneway'] and _parallel(a,by[j])]
        if cand:pairs[k]=cand
        else:ambiguous.append(k)
    contradictions=[]
    for r in roads:
        k=r['road_id'];r['structure_role']='GROUND' if r['layer']==0 and not (r['bridge'] or r['tunnel']) else 'OTHER_GRADE_SEPARATED';r['deck_width_m']=None;r['deck_width_source']=None
        if k in rid:
            r['structure_role']='HUE_RING';r['deck_width_m']=float(facts['ring_width_m']);r['deck_width_source']='PUBLISHED_RING_DECK_WIDTH_CANDIDATE'
        elif k in upper:
            r['structure_role']='HUE_UPPER'
            if not r['oneway'] or k in pairs:
                r['deck_width_m']=17.0/(2 if r['oneway'] else 1);r['deck_width_source']='TEDI_VARIABLE_DECK_SECTION_CANDIDATE';r['deck_partner_ids']=json.dumps(pairs.get(k,[]));r['section_center_xy']=json.dumps(list(center.coords[0]));r['width_m']=min(r['width_m'],16.0/(2 if r['oneway'] else 1)) if r['width_source']=='CLASS_OR_LANE_ESTIMATE' else r['width_m']
        elif k in ramps:
            r['structure_role']='HUE_APPROACH_CANDIDATE'
            # No published 8/16 m assignment without ramp-specific identity.
            r['deck_width_m']=r['width_m']+1.0;r['deck_width_source']='MODELLED_RAMP_DECK_NOT_MEASURED'
        if r['deck_width_m'] is not None and r['width_m']>r['deck_width_m']+.05:contradictions.append(k)
    return {**{k:v for k,v in ring.items() if k!='geometry'},'upper_ids':sorted(upper),'upper_pairs':pairs,'ambiguous_upper_ids':ambiguous,'width_contradictions':contradictions,'height_basis':'MODEL: ring 6.5m; upper 13.2m for nominal 4.8m+ girder clearance, not surveyed','approach_ids':sorted(ramps),'published_facts':facts,'design_reference':DESIGN,'center_metric':list(center.coords[0]),'focus_wgs84':FOCUS,'vertical_status':'MODELLED_NOT_SURVEYED','pier_positions':'MISSING_SOURCE_EVIDENCE_NOT_MODELED','deck_thickness_status':'TEDI_UPPER_GIRDER_VARIABLE_DEPTH_RING_AND_RAMPS_ASSUMED'},center

def ground_datum(dsm,roads,extent):
    """Relative datum estimated from low surface-road DSM samples. DSM is not DTM."""
    with rasterio.open(dsm) as ds:
        trans=Transformer.from_crs(CRS,ds.crs,always_xy=True)
        pts=[]
        for r in roads:
            if r['structure_role']=='GROUND' and r['geometry'].intersects(extent):
                q=r['geometry'].interpolate(.5,normalized=True);pts.append(trans.transform(q.x,q.y))
        if not pts:raise ValueError('No ground sample points')
        a=np.ma.array([v[0] for v in ds.sample(pts,masked=True)]).compressed();a=a[np.isfinite(a)]
        if not len(a):raise ValueError('No valid DSM samples')
        q=np.percentile(a,[10,50,90]);return {'datum_dsm_m':float(q[0]),'p10_p50_p90_m':q.tolist(),'samples':int(len(a)),'mode':'FLAT_LOCAL_GROUND_REFERENCE_DSM_P10_NOT_ROAD_ELEVATION','vertical_reference':'RELATIVE_TO_LOCAL_DSM_DATUM_NOT_ELLIPSOID'}

def densify_profiles(roads,step=10):
    for r in roads:
        if r['structure_role'] not in ('HUE_RING','HUE_UPPER','HUE_APPROACH_CANDIDATE'):continue
        r['original_nodes']=list(r['nodes']);r['original_coords']=list(r['geometry'].coords);c=list(r['geometry'].coords);ns=r['nodes'];coords=[c[0]];ids=[ns[0]]
        for i,(a,b) in enumerate(zip(c,c[1:])):
            length=math.dist(a,b);n=max(1,math.ceil(length/step))
            for j in range(1,n):
                u=j/n;coords.append(tuple(x+(y-x)*u for x,y in zip(a,b)));ids.append(f'profile:{r["road_id"]}:{i}:{j}')
            coords.append(b);ids.append(ns[i+1])
        r['nodes']=ids;r['geometry']=LineString(coords)

def elevations(roads,xy,adj,incident,center):
    """Constrained longitudinal alignment on the source-node graph.

    Fixed core and ground tie-in anchors, hard grade bounds, bounded grade
    changes and L1 smoothness objective. Infeasible components are withheld,
    not flattened or accepted. The vertical datum remains a model candidate.
    """
    from scipy.optimize import linprog
    from scipy.sparse import coo_matrix
    by={r['road_id']:r for r in roads};anchor={};ground=set();eligible=set();unresolved=[]
    for r in roads:
        role=r['structure_role'];ns=r['nodes']
        if role=='GROUND':ground.update(ns)
        if role.startswith('HUE_'):eligible.add(r['road_id'])
        if role=='HUE_RING':
            for n in ns:anchor[n]=POLICY['ring_height_relative_m']
        if role=='HUE_UPPER':
            ds=[Point(xy[n]).distance(center) for n in ns];selected=[n for n,d in zip(ns,ds) if d<=DESIGN['upper_main_span_m']/2] or [ns[int(np.argmin(ds))]]
            for n in selected:anchor[n]=POLICY['upper_height_relative_m']
        if role=='OTHER_GRADE_SEPARATED':unresolved.append(r['road_id'])
    conflicts=sorted(ground & set(anchor));z={n:0.0 for n in xy};failed_nodes=set();solver_reports=[]
    # Use only explicit structure edges. Never propagate through a crossing XY.
    edges=collections.defaultdict(dict);triples=set()
    for r in roads:
        if r['road_id'] not in eligible:continue
        ns=r['nodes']
        for a,b in zip(ns,ns[1:]):
            d=math.dist(xy[a],xy[b]);edges[a][b]=d;edges[b][a]=d
        for a,b,c in zip(ns,ns[1:],ns[2:]):
            if len({a,b,c})==3:triples.add(min((a,b,c),(c,b,a)))
    for b,nb in edges.items():
        if len(nb)==2:
            a,c=sorted(nb);triples.add((a,b,c))
    def distances(seeds,component):
        d={n:0. for n in seeds};pq=[(0.,n) for n in d];heapq.heapify(pq)
        while pq:
            dist,n=heapq.heappop(pq)
            if dist>d[n]+1e-9:continue
            for v,w in edges[n].items():
                if v in component and dist+w<d.get(v,float('inf')):
                    d[v]=dist+w;heapq.heappush(pq,(dist+w,v))
        return d
    # Ground-under-deck clearance constraints only for independent axes that
    # really cross, never for source-node joins or adjacent parallel ways.
    # Use soft slack to retain the 5%/anchor hard constraints when clearance
    # is infeasible. Every residual is reported; no gate gets a false PASS.
    ground_roads=[r for r in roads if r['structure_role']=='GROUND' and r['lanes']>0]
    ground_geoms=np.array([r['geometry'] for r in ground_roads],dtype=object);gtree=sh.STRtree(ground_geoms);clearance_targets=[]
    for r in roads:
        if r['road_id'] not in eligible or r['deck_width_m'] is None:continue
        g=r['geometry'];cs=np.asarray(g.coords);stations=np.r_[0,np.cumsum(np.linalg.norm(np.diff(cs,axis=0),axis=1))];env=variable_deck_polygon(r,by) if r['structure_role']=='HUE_UPPER' else road_polygon(g,r['deck_width_m'])
        for idx in gtree.query(g,predicate='intersects'):
            q=ground_roads[int(idx)];hit=g.intersection(q['geometry'])
            if hit.is_empty or local_angle(g,q['geometry'],hit.representative_point())<20:continue
            shared=set(r['nodes'])&set(q['nodes'])
            if shared and any(hit.distance(Point(xy[n]))<.10 for n in shared):continue
            surface=tapered_road_polygon(q) if q.get('local_envelope_json') or q.get('corridor_sections_json') else road_polygon(q['geometry'],q['width_m']);overlap=polygon(env.intersection(surface))
            if overlap.area<POLICY['geometry_conflict_area_m2']:continue
            samples=[hit.representative_point()]+[Point(v) for pp in parts(sh.segmentize(overlap,2.)) for v in pp.exterior.coords]
            req=[]
            for point in samples:
                station=g.project(point);i=max(0,min(len(stations)-2,int(np.searchsorted(stations,station,side='right')-1)));seg=stations[i+1]-stations[i]
                if seg<1e-8:continue
                f=float(np.clip((station-stations[i])/seg,0,1));req.append((r['nodes'][i],r['nodes'][i+1],f,POLICY['clearance_target_m']+deck_depth(r,point)+.06))
            if req:clearance_targets.append({'road_id':r['road_id'],'ground_road_id':q['road_id'],'rows':req})
    clearance_residuals=[];remaining=set(edges)
    while remaining:
        start=min(remaining);component={start};todo=[start]
        while todo:
            for n in edges[todo.pop()]:
                if n not in component:component.add(n);todo.append(n)
        remaining-=component;ns=sorted(component);ix={n:i for i,n in enumerate(ns)};N=len(ns)
        high={n:anchor[n] for n in ns if n in anchor};ties=component&ground;row={'nodes':N,'core_anchors':len(high),'ground_ties':len(ties)}
        if not high or set(high)&ties:
            failed_nodes.update(component);solver_reports.append({**row,'status':'NO_ANCHOR_OR_CONFLICT'});continue
        fixed={**high,**{n:0. for n in ties}};dg=distances(ties,component);target=np.zeros(N)
        for h in sorted(set(high.values())):
            dh=distances([n for n,v in high.items() if v==h],component)
            for n,i in ix.items():
                # With no mapped tie-in, retain a bounded candidate and flag any elevated endpoint.
                t=min(1.,dh[n]/max(1e-9,dh[n]+dg[n])) if n in dg else min(1.,dh[n]/(1.5*h/POLICY['max_grade']))
                target[i]=max(target[i],h*(1-3*t*t+2*t*t*t))
        for n,h in fixed.items():target[ix[n]]=h
        # Each node has one shared z. Auxiliary variables model deviations and
        # absolute changes in grade (including source-way seams).
        rows=[];rhs=[];cost=[0.]*N+[1.]*N;bounds=[(fixed[n],fixed[n]) if n in fixed else (0.,max(high.values())) for n in ns]+[(0,None)]*N
        def add(coeff,limit):rows.append(coeff);rhs.append(limit)
        def pair(coeff,limit):add(coeff,limit);add({k:-v for k,v in coeff.items()},limit)
        for n,i in ix.items():
            add({i:1,N+i:-1},target[i]);add({i:-1,N+i:-1},-target[i])
            for m,d in edges[n].items():
                if n<m:pair({i:1,ix[m]:-1},POLICY['max_grade']*d)
                # Tangent at mapped ground tie-in or edge leaving a flat core.
                if n in ties and d>1e-8:pair({i:1,ix[m]:-1},min(POLICY['max_grade'],.0015*d)*d)
        for a,b,c in sorted(triples):
            if b not in component:continue
            l1,l2=edges[b][a],edges[b][c]
            if min(l1,l2)<1e-6:continue
            coeff={ix[a]:1/l1,ix[b]:-1/l1-1/l2,ix[c]:1/l2};aux=len(cost);cost.append(30.);bounds.append((0,None))
            add({**coeff,aux:-1},0.);add({**{k:-v for k,v in coeff.items()},aux:-1},0.)
            # Model vertical curvature, not a surveyed design K value.
            pair(coeff,.0025*(l1+l2)/2)
        slack_ids=[]
        for target_row in clearance_targets:
            if target_row['rows'][0][0] not in component:continue
            aux=len(cost);cost.append(2000.);bounds.append((0,None));slack_ids.append((aux,target_row))
            for a,b,f,h in target_row['rows']:
                add({ix[a]:-(1-f),ix[b]:-f,aux:-1},-h)
        rr=[];cc=[];vv=[]
        for j,r in enumerate(rows):
            for k,v in r.items():rr.append(j);cc.append(k);vv.append(v)
        A=coo_matrix((vv,(rr,cc)),shape=(len(rows),len(cost))).tocsr();result=linprog(cost,A_ub=A,b_ub=rhs,bounds=bounds,method='highs')
        row.update(status='FEASIBLE' if result.success else 'INFEASIBLE',solver_message=str(result.message),constraints=len(rows))
        if not result.success:failed_nodes.update(component)
        else:
            for n,i in ix.items():z[n]=float(result.x[i])
            row['max_grade']=max((abs(z[n]-z[m])/d for n in ns for m,d in edges[n].items() if d>1e-8),default=0.)
            for i,target_row in slack_ids:clearance_residuals.append({'road_id':target_row['road_id'],'ground_road_id':target_row['ground_road_id'],'required_slack_m':float(result.x[i]),'samples':len(target_row['rows'])})
        solver_reports.append(row)
    grade_issues=[];profiles=[]
    for r in roads:
        ns=r['nodes'];zz=[z[n] for n in ns]; role=r['structure_role']
        if role=='OTHER_GRADE_SEPARATED' or any(n in failed_nodes for n in ns) or (role=='HUE_APPROACH_CANDIDATE' and max(zz)<.1):
            r['vertical_status']='UNRESOLVED_NO_PROFILE';r['z']=None
            if r['road_id'] not in unresolved:unresolved.append(r['road_id'])
            continue
        r['z']=zz;r['vertical_status']='LOCAL_GROUND_MODEL' if role=='GROUND' else 'ASSUMED_GRADE_PROFILE'
        ds=[math.dist(xy[a],xy[b]) for a,b in zip(ns,ns[1:])];grades=[abs(b-a)/d for a,b,d in zip(zz,zz[1:],ds) if d>1e-8];mx=max(grades,default=0.)
        r['max_grade']=mx
        if mx>POLICY['max_grade']+1e-6:grade_issues.append({'road_id':r['road_id'],'grade':mx})
        for n,p,v in zip(ns,r['geometry'].coords,zz):profiles.append({'road_id':r['road_id'],'node_id':n,'z_rel_m':v,'role':role,'geometry':Point(p)})
    terminal=[]
    for r in roads:
        if r['road_id'] not in eligible or r['z'] is None:continue
        for i in (0,-1):
            n=r['nodes'][i];v=r['z'][i];connected=[k for k in incident[n] if k!=r['road_id'] and (k in eligible or by[k]['structure_role']=='GROUND')]
            if not connected and r['nodes'][0]!=r['nodes'][-1] and v>.25:terminal.append({'road_id':r['road_id'],'node_id':n,'z_rel_m':v,'issue':'UNBOUND_ELEVATED_ENDPOINT'})
    return profiles,{'terminal_issues':terminal,'anchor_conflicts':conflicts,'grade_issues':grade_issues,'unresolved_road_ids':sorted(unresolved),'profiled_roads':sum(r['z'] is not None for r in roads),'ground_nodes':len(ground),'anchors':len(anchor),'solver_components':solver_reports,'clearance_constraints':clearance_residuals,'solver_status':'INFEASIBLE_OR_UNBOUND' if failed_nodes else 'FEASIBLE','max_profile_grade':max((r.get('max_grade',0) for r in roads),default=0.)}

def road_polygon(line,w):
    # Flat caps retain junction topology and avoid bulbous end circles. Round joins
    # avoid sharp miter spikes; source centerline is unchanged.
    return polygon(line.buffer(w/2,cap_style='flat',join_style='round',quad_segs=6))

def z_at(r,pt):
    if r.get('z') is None:return None
    line=r['geometry'];c=np.array(line.coords);dist=np.r_[0,np.cumsum(np.linalg.norm(np.diff(c,axis=0),axis=1))];return float(np.interp(line.project(pt),dist,r['z']))

def corridor_sections(roads,incident):
    by={r['road_id']:r for r in roads};rows=[]
    for r in roads:
        if r['width_source']!='CLASS_OR_LANE_ESTIMATE' or r['lanes']<=0:continue
        g=r['geometry'];width=r['width_m'];changes=[]
        for i,n in enumerate((r['nodes'][0],r['nodes'][-1])):
            neighbors=[by[k] for k in incident[n] if k!=r['road_id'] and by[k]['structure_role']==r['structure_role'] and by[k]['lanes']>0 and by[k]['name']==r['name'] and r['name'] and by[k]['oneway']==r['oneway'] and n in (by[k]['nodes'][0],by[k]['nodes'][-1])]
            if len(neighbors)!=1:continue
            other=neighbors[0]
            if other['width_source']!='CLASS_OR_LANE_ESTIMATE':continue
            # Same source corridor, endpoint tangents should point opposite away from shared node.
            def away(q):
                a=q['geometry'];v=a.interpolate(min(5,a.length)) if q['nodes'][0]==n else a.interpolate(max(0,a.length-5));p=Point(g.coords[0 if i==0 else -1]);return np.array([v.x-p.x,v.y-p.y])
            a,b=away(r),away(other);norm=np.linalg.norm(a)*np.linalg.norm(b)
            if norm<.1 or np.dot(a,b)/norm>-.80:continue
            target=(width+other['width_m'])/2
            if abs(target-width)>.1:changes.append((i,target,min(25.,g.length/2)))
        if changes:
            r['corridor_sections_json']=json.dumps(changes)
            rows.append({'road_id':r['road_id'],'sections_json':r['corridor_sections_json'],'source':'SHARED_NODE_WIDTH_TRANSITION_MODEL','geometry':g})
    return rows

def _tapered_width(road,station):
    w=road['width_m'];length=road['geometry'].length
    for end,target,span in json.loads(road.get('corridor_sections_json','[]')):
        d=station if end==0 else length-station
        if span>0 and d<span:
            t=max(0,min(1,d/span));w+=(target-road['width_m'])*(1-t*t*(3-2*t))
    if road.get("local_envelope_json"):
        pairs=np.asarray(json.loads(road["local_envelope_json"]));w=min(w,float(np.interp(station,pairs[:,0],pairs[:,1])))
    return w

def local_cross_sections(roads,buildings):
    """Local streets only: constrain an *unmeasured* envelope using repeated
    adjacent building evidence. Do not move axes, delete buildings, change tagged
    lane counts, or claim surveyed widths. A building intersecting the axis is
    a positional conflict, never an obstacle used to shrink the road.
    """
    geoms=np.asarray(buildings.geometry,dtype=object);tree=sh.STRtree(geoms);rows=[]
    for r in roads:
        if r['structure_role']!='GROUND' or r['highway'] not in ('residential','service','living_street','unclassified') or r['width_source']!='CLASS_OR_LANE_ESTIMATE' or r['lane_source']!='CLASS_ESTIMATE' or r['lanes']<2:continue
        g=r['geometry'];w=r['width_m'];length=g.length
        if length<18:continue
        samples=np.linspace(0,length,max(3,math.ceil(length/5)+1));raw=[]
        for d in samples:
            p=g.interpolate(d);a=g.interpolate(max(0,d-2));b=g.interpolate(min(length,d+2));v=np.array([b.x-a.x,b.y-a.y]);norm=np.linalg.norm(v)
            if norm<1e-7:raw.append(w/2);continue
            n=np.array([-v[1],v[0]])/norm;xy=np.array([p.x,p.y]);cross=LineString([xy-n*w/2,xy+n*w/2]);limits=[]
            for k in tree.query(cross,predicate='intersects'):
                f=geoms[int(k)]
                if f.is_empty or f.intersects(g):continue
                h=f.intersection(cross)
                if not h.is_empty:limits.append(h.distance(p))
            raw.append(max(1.375,min(w/2,min(limits,default=w/2)-.15)))
        # A single discrepant footprint is not sufficient. Require repeated
        # evidence over adjacent stations and bound changes spatially.
        raw=np.asarray(raw);reduced=raw<w/2-.25
        if not np.any(reduced[:-1]&reduced[1:]):continue
        vals=np.full(len(samples),w/2)
        for j in range(len(samples)):
            if reduced[j] and ((j and reduced[j-1]) or (j+1<len(samples) and reduced[j+1])):vals[j]=raw[j]
        # Taper reductions toward their neighbors (max 0.12 m lateral / m).
        for j in range(1,len(vals)):vals[j]=min(vals[j],vals[j-1]+.12*(samples[j]-samples[j-1]))
        for j in range(len(vals)-2,-1,-1):vals[j]=min(vals[j],vals[j+1]+.12*(samples[j+1]-samples[j]))
        r['local_envelope_json']=json.dumps([[float(d),float(2*v)] for d,v in zip(samples,vals)])
        rows.append({'road_id':r['road_id'],'source':'REPEATED_ADJACENT_FOOTPRINT_CONSTRAINED_ESTIMATE','minimum_width_m':float(2*vals.min()),'nominal_width_m':w,'geometry':g})
    return rows

def tapered_road_polygon(road):
    g=sh.segmentize(road['geometry'],3);cs=np.asarray(g.coords);left=[];right=[];dist=np.r_[0,np.cumsum(np.linalg.norm(np.diff(cs,axis=0),axis=1))]
    for i,p in enumerate(cs):
        d=cs[min(i+1,len(cs)-1)]-cs[max(0,i-1)];norm=np.linalg.norm(d)
        if norm<1e-8:continue
        n=np.array([-d[1],d[0]])/norm;w=_tapered_width(road,dist[i])/2;left.append(p+n*w);right.append(p-n*w)
    return polygon(Polygon(left+right[::-1])) if len(left)>1 else Polygon()

def section_width(road,point,deck=False):
    if not deck or road['structure_role']!='HUE_UPPER' or 'section_center_xy' not in road:return road['deck_width_m'] if deck else road['width_m']
    c=Point(json.loads(road['section_center_xy']));d=point.distance(c)
    # 180m main span; approximate radial station, 20m modeled transition.
    t=max(0.,min(1.,(d-90.)/20.));w=19.8+(17.-19.8)*(t*t*(3-2*t));return w/(2 if road['oneway'] else 1)

def variable_deck_polygon(road,by):
    g=sh.segmentize(road['geometry'],5);cs=np.asarray(g.coords);left=[];right=[]
    partners=[by[k]['geometry'] for k in json.loads(road.get('deck_partner_ids','[]')) if k in by]
    for i,p in enumerate(cs):
        d=cs[min(i+1,len(cs)-1)]-cs[max(0,i-1)];norm=np.linalg.norm(d)
        if norm<1e-8:continue
        n=np.array([-d[1],d[0]])/norm;q=Point(p);w=section_width(road,q,True);a=b=w/2
        if partners:
            other=min(partners,key=lambda x:x.distance(q));opp=other.interpolate(other.project(q));sep=float(np.dot(np.array(opp.coords[0])-p,n));total=w*2
            if 1.5<=abs(sep)<total-2 and abs(sep)>=other.distance(q)*.75:
                # inward half of separation, outward remainder of combined deck.
                a,b=(abs(sep)/2,(total-abs(sep))/2) if sep>0 else ((total-abs(sep))/2,abs(sep)/2)
        left.append(p+n*a);right.append(p-n*b)
    if len(left)<2:return Polygon()
    return polygon(Polygon(left+right[::-1]))

def deck_depth(road,pt):
    if road['structure_role']=='HUE_UPPER' and 'section_center_xy' in road:
        d=pt.distance(Point(json.loads(road['section_center_xy'])));t=max(0.,min(1.,(d-90.)/20.));return 1.8+(1.45-1.8)*(t*t*(3-2*t))
    return POLICY['deck_thickness_assumed_m']

def surface_rows(roads,district):
    out=[];d=[];by={r['road_id']:r for r in roads}
    for r in roads:
        for kind,w,src,dest in [('ROAD_CANDIDATE',r['width_m'],r['width_source'],out),('DECK_CANDIDATE',r['deck_width_m'],r['deck_width_source'],d)]:
            if w is None:continue
            p=polygon((variable_deck_polygon(r,by) if kind=='DECK_CANDIDATE' and r['structure_role']=='HUE_UPPER' else tapered_road_polygon(r) if kind=='ROAD_CANDIDATE' and ('corridor_sections_json' in r or 'local_envelope_json' in r) else road_polygon(r['geometry'],w)).intersection(district))
            if p.is_empty:continue
            dest.append({'road_id':r['road_id'],'role':r['structure_role'],'layer':r['layer'],'width_m':w,'width_source':src,'vertical_status':r['vertical_status'],'surface_adjustment':'FOOTPRINT_CONSTRAINED_ESTIMATE' if kind=='ROAD_CANDIDATE' and r.get('local_envelope_json') else 'NONE','geometry':p})
    return out,d

def partition_parallel_estimates(surfaces,roads,district):
    """Partition overlap only between plausible opposite parallel surface ways
    with estimated widths. Source axes are not moved; tagged widths are not cut.
    The bisector is a model candidate, never a measured curb or median.
    """
    by={r['road_id']:r for r in roads};eligible=[r for r in surfaces if r['role']=='GROUND' and r['width_source']=='CLASS_OR_LANE_ESTIMATE' and by[r['road_id']]['oneway'] and by[r['road_id']]['lanes']>0];geoms=np.array([r['geometry'] for r in eligible],dtype=object);changes=[]
    if not len(geoms):return changes
    tree=sh.STRtree(geoms)
    for i,j in zip(*tree.query(geoms,predicate='intersects')):
        i,j=int(i),int(j)
        if i>=j:continue
        a,b=eligible[i],eligible[j];ra,rb=by[a['road_id']],by[b['road_id']]
        if (ra['name']!=rb['name'] and not (ra['highway'].removesuffix('_link')==rb['highway'].removesuffix('_link') and ra['highway'].removesuffix('_link') in ('trunk','primary','secondary'))) or set(ra['nodes'])&set(rb['nodes']):continue
        ga,gb=ra['geometry'],rb['geometry'];da=np.array(ga.coords[-1])-np.array(ga.coords[0]);db=np.array(gb.coords[-1])-np.array(gb.coords[0]);norm=np.linalg.norm(da)*np.linalg.norm(db)
        if ra['reverse']:da=-da
        if rb['reverse']:db=-db
        if norm<1 or abs(np.dot(da,db)/norm)<.85:continue
        if ga.distance(gb)<.5:continue
        overlap=polygon(a['geometry'].intersection(b['geometry']))
        if overlap.area<.5:continue
        # Require locally parallel tangents, not merely similarly directed end vectors.
        p=overlap.representative_point()
        def tangent(g):
            k=g.project(p);u=g.interpolate(max(0,k-3));v=g.interpolate(min(g.length,k+3));return np.array([v.x-u.x,v.y-u.y])
        ta,tb=tangent(ga),tangent(gb);n=np.linalg.norm(ta)*np.linalg.norm(tb)
        if n<.01 or abs(np.dot(ta,tb)/n)<.92:continue
        clip=overlap.buffer(max(a['width_m'],b['width_m'])+5);sites=[];owners=[];seen=set()
        for k,g in enumerate((ga,gb)):
            for line in parts(g.intersection(clip),'LineString'):
                for xy in sh.segmentize(line,2).coords:
                    key=tuple(round(x,5) for x in xy)
                    if key not in seen:sites.append(Point(xy));owners.append(k);seen.add(key)
        if len(sites)<4 or len(set(owners))!=2:continue
        try:cells=sh.voronoi_polygons(sh.MultiPoint(sites),extend_to=overlap.envelope,ordered=True)
        except (sh.errors.GEOSException,TypeError):continue
        halves=[polygon(sh.union_all([cell.intersection(overlap) for cell,k in zip(cells.geoms,owners) if k==who])) for who in (0,1)]
        if any(h.is_empty for h in halves):continue
        old=[a['geometry'],b['geometry']];new=[polygon(g.difference(overlap).union(h)) for g,h in zip(old,halves)]
        if any(g.is_empty or not g.is_valid for g in new):continue
        if any(g.intersection(district).difference(nw.buffer(.02)).length>.1 for g,nw in zip((ga,gb),new)):continue
        if new[0].intersection(new[1]).area>.01:continue
        if sh.union_all(new).symmetric_difference(sh.union_all(old)).area>.05:continue
        a['geometry'],b['geometry']=new;a['surface_adjustment']=b['surface_adjustment']='PARALLEL_ESTIMATE_BISECTOR_CANDIDATE'
        changes.append({'road_a':a['road_id'],'road_b':b['road_id'],'overlap_partitioned_m2':overlap.area,'road_a_area_removed_m2':old[0].area-new[0].area,'road_b_area_removed_m2':old[1].area-new[1].area,'source':'ESTIMATED_WIDTH_OVERLAP_PARTITION_NOT_SURVEYED','geometry':overlap})
    return changes

def local_angle(a,b,point):
    def tangent(g):
        d=g.project(point);p=g.interpolate(max(0,d-4));q=g.interpolate(min(g.length,d+4));return np.array([q.x-p.x,q.y-p.y])
    u,v=tangent(a),tangent(b);den=np.linalg.norm(u)*np.linalg.norm(v)
    return float(np.degrees(np.arccos(np.clip(abs(u@v)/den,0,1)))) if den>1e-8 else 90.

def audit_overlaps(surfaces,roads):
    by={r['road_id']:r for r in roads};geoms=np.array([r['geometry'] for r in surfaces],dtype=object);tree=sh.STRtree(geoms);issues=[];cross=[]
    for i,j in zip(*tree.query(geoms,predicate='intersects')):
        i,j=int(i),int(j)
        if j<=i:continue
        a,b=surfaces[i],surfaces[j];p=polygon(a['geometry'].intersection(b['geometry']))
        if p.area<POLICY['geometry_conflict_area_m2']:continue
        ra,rb=by[a['road_id']],by[b['road_id']];ga,gb=ra['geometry'],rb['geometry'];shared=set(ra['nodes']) & set(rb['nodes']);pt=p.representative_point();za,zb=z_at(ra,pt),z_at(rb,pt)
        axis_hit=ga.intersection(gb).intersection(p.buffer(.05));angle=local_angle(ga,gb,axis_hit.representative_point() if not axis_hit.is_empty else pt)
        shared_points=[Point(v) for n,v in zip(ra['nodes'],ga.coords) if n in shared]
        # Only a local overlap wholly within the source-node join region is exempt.
        if shared_points and za is not None and zb is not None:
            near=sh.union_all([q.buffer(max(a['width_m'],b['width_m'])*1.5) for q in shared_points])
            if p.difference(near).area<.05 and abs(za-zb)<.75:continue
        row={'road_a':a['road_id'],'road_b':b['road_id'],'overlap_m2':p.area,'axis_crossing':not axis_hit.is_empty,'crossing_angle_deg':angle,'geometry':p}
        if za is None or zb is None:issues.append({**row,'issue':'UNRESOLVED_VERTICAL_OVERLAP'});continue
        if ra['layer']==rb['layer'] and abs(za-zb)<1.0:issues.append({**row,'issue':'SAME_LEVEL_UNCONNECTED_OVERLAP'});continue
        # Retain every non-join overlap: lateral envelope collisions are NOT
        # clearance tests of an actual crossing. They remain blocking findings.
        samples=[pt]
        for pp in parts(sh.segmentize(p,2.0)):
            samples.extend(Point(v) for v in pp.exterior.coords)
        gaps=[abs(z_at(ra,q)-z_at(rb,q))-deck_depth(ra if z_at(ra,q)>z_at(rb,q) else rb,q)-.06 for q in samples]
        gap=min(gaps);ok=gap>=POLICY['clearance_target_m']-1e-6
        genuine=not axis_hit.is_empty and angle>=20
        if not genuine:
            issues.append({**row,'issue':'LATERAL_OR_TANGENTIAL_ENVELOPE_REVIEW','min_candidate_clearance_m':gap});continue
        cross.append({**row,'min_candidate_clearance_m':gap,'status':'MODEL_CLEARANCE_OK' if ok else 'MODEL_CLEARANCE_FAIL'})
        if not ok:issues.append({**row,'issue':'CANDIDATE_CLEARANCE_BELOW_TARGET','min_candidate_clearance_m':gap})
    return issues,cross

def junctions(roads,xy,incident,district,surface_map=None):
    by={r['road_id']:r for r in roads};out=[];marks=[];sidewalks=[];junction_nodes=set()
    for n,ids in incident.items():
        # Count incident segment ends, including a through-way at an internal node.
        degree=sum((i>0)+(i<len(by[k]['nodes'])-1) for k in ids for i,v in enumerate(by[k]['nodes']) if v==n)
        if degree<2 or len(ids)<2:continue
        p=Point(xy[n]);
        if not district.covers(p):continue
        rr=[by[k] for k in ids if by[k]['structure_role']=='GROUND' and by[k]['lanes']>0]
        if len(rr)<2:continue
        radius=max(r['width_m'] for r in rr)*1.5;pieces=[(surface_map.get(r['road_id'],Polygon()) if surface_map is not None else road_polygon(r['geometry'],r['width_m'])).intersection(p.buffer(radius)) for r in rr]
        # Fill the seam only at a real source node, bounded by the narrowest approach.
        seam=p.buffer(min(_tapered_width(r,r['geometry'].project(p)) for r in rr)/2,quad_segs=6)
        g=polygon(sh.union_all(pieces+[seam]).intersection(district));
        if degree>=3:junction_nodes.add(n)
        if not g.is_empty:out.append({'node_id':n,'degree':degree,'road_ids':json.dumps(sorted(r['road_id'] for r in rr)),'source':'OSM_SHARED_NODE_BUFFER_UNION_CANDIDATE','geometry':g})
    for r in roads:
        t=tags(r['tags']);g=r['geometry'];n=r['lanes'];w=r['width_m'];ln=g.length
        # Clear markings near explicitly connected junctions; avoid crossing junction polygons.
        blockers=[]
        for node,p in zip(r['nodes'],g.coords):
            if node in junction_nodes:blockers.append(Point(p).buffer(max(3,w*1.5)))
        mask=sh.union_all(blockers) if blockers else Polygon()
        for k in range(1,n):
            offset=w*(k/n-.5);curve=g if abs(offset)<1e-7 else sh.offset_curve(g,offset,join_style='round')
            curve=curve.intersection(district).difference(mask)
            for i,p in enumerate(parts(curve,'LineString')):
                if p.length>.5:marks.append({'road_id':r['road_id'],'marking_id':f'{r["road_id"]}:{k}:{i}','role':r['structure_role'],'source':'LANE_POSITION_ESTIMATE','geometry':p})
        if t.get('highway')=='footway' and t.get('footway')=='sidewalk':
            p=polygon(road_polygon(g,w).intersection(district))
            if not p.is_empty:sidewalks.append({'road_id':r['road_id'],'side':'separate','width_m':w,'source':'OSM_MAPPED_SIDEWALK_ESTIMATED_WIDTH','geometry':p})
        sw=str(t.get('sidewalk','')).lower();sides=[1,-1] if sw=='both' else [1] if sw=='left' else [-1] if sw=='right' else []
        for sign in sides:
            # Separate sidewalks already mapped as paths are not invented here.
            sw_width=width_m(t.get('sidewalk:width')) or 1.5;curve=sh.offset_curve(g,sign*(w/2+sw_width/2),join_style='round')
            p=polygon(curve.buffer(sw_width/2,cap_style='flat',join_style='round').intersection(district).difference(mask))
            if not p.is_empty:sidewalks.append({'road_id':r['road_id'],'side':'left' if sign>0 else 'right','width_m':sw_width,'source':'OSM_SIDEWALK_TAG_WIDTH_CANDIDATE','geometry':p})
    return out,marks,sidewalks

def median_candidates(roads,district):
    # Detect plausible divided-carriageway gaps only; no physical median asserted.
    rr=[r for r in roads if r['oneway'] and r['lanes']>0 and r['name'] and r['structure_role']=='GROUND'];geo=np.array([r['geometry'] for r in rr],dtype=object);out=[]
    if not len(rr):return out
    tree=sh.STRtree(geo)
    for i,a in enumerate(rr):
        ga=a['geometry'];mid=ga.interpolate(.5,normalized=True)
        for j in tree.query(mid,predicate='dwithin',distance=20):
            j=int(j)
            if j<=i:continue
            b=rr[j];gb=b['geometry']
            if a['name']!=b['name'] or set(a['nodes'])&set(b['nodes']):continue
            # Opposite heading and parallel overlap, measured between existing curves.
            da=np.array(ga.coords[-1])-np.array(ga.coords[0]);db=np.array(gb.coords[-1])-np.array(gb.coords[0]);norm=np.linalg.norm(da)*np.linalg.norm(db)
            if norm<1 or np.dot(da,db)/norm>-.8:continue
            if ga.intersection(gb.buffer(20)).length/ga.length<.65 or gb.intersection(ga.buffer(20)).length/gb.length<.65:continue
            dist=gb.distance(mid);gap=dist-(a['width_m']+b['width_m'])/2
            if not .7<=gap<=12:continue
            # candidate gap along overlapping parts, not an enclosing hull.
            p=polygon(ga.buffer(a['width_m']/2+gap*.7,cap_style='flat').intersection(gb.buffer(b['width_m']/2+gap*.7,cap_style='flat')).difference(sh.union_all([road_polygon(ga,a['width_m']),road_polygon(gb,b['width_m'])])).intersection(district))
            if p.area>1:out.append({'road_a':a['road_id'],'road_b':b['road_id'],'gap_at_mid_m':gap,'source':'DIVIDED_CARRIAGEWAY_GAP_CANDIDATE_NOT_VERIFIED_MEDIAN','geometry':p})
    return out

def output_frame(rows,district=None):
    clean=[]
    for r in rows:
        v={k:x for k,x in r.items() if k not in ('nodes','z')};g=v['geometry']
        if district is not None:
            g=g.intersection(district)
            if g.is_empty:continue
            v['geometry']=g
        if 'nodes' in r:v['source_nodes_json']=json.dumps(r.get('original_nodes',r['nodes']));v['profile_nodes_json']=json.dumps(r['nodes'])
        v.pop('original_nodes',None);v.pop('original_coords',None)
        if r.get('z') is not None:v['profile_vertex_z_rel_json']=json.dumps(r['z'])
        clean.append(v)
    return frame(clean)

def save(g,p,name):
    if len(g):g.to_file(p,layer=name,driver='GPKG',index=False)
    return len(g)

def read_rail(root,report,extent):
    """Read only railway ways from the already verified 4MB regional PBF."""
    import osmium
    f=root/'source/osm'/report['cropped_pbf']['file'];digest_check(f,report['cropped_pbf']['sha256'])
    rows=[]
    class Rail(osmium.SimpleHandler):
        def way(self,w):
            t=dict(w.tags)
            if t.get('railway') not in ('rail','light_rail','tram','narrow_gauge','subway'):return
            if len(w.nodes)<2 or not all(n.location.valid() for n in w.nodes):return
            g=LineString([TO_METRIC.transform(n.lon,n.lat) for n in w.nodes]);g=g.intersection(extent)
            if not g.is_empty:rows.append({'source_id':f'way/{w.id}','railway':t['railway'],'layer':level(t)[0],'tags':json.dumps(t,ensure_ascii=False),'geometry':g})
    Rail().apply_file(str(f),locations=True,idx='flex_mem');return frame(rows)

def rail_audit(rail,surfaces,roads):
    by={r['road_id']:r for r in roads};rows=[]
    for q in rail.itertuples():
        for r in surfaces:
            if not q.geometry.intersects(r['geometry']):continue
            g=q.geometry.intersection(r['geometry'])
            if g.is_empty:continue
            road=by[r['road_id']];p=g.representative_point();z=z_at(road,p);rail_level=getattr(q,'layer',0)
            # Rail z remains a model assumption, not actual railway clearance.
            if z is None or rail_level!=0:gap=None;status='RAIL_VERTICAL_UNKNOWN'
            elif road['structure_role']=='GROUND':gap=None;status='AT_GRADE_RAIL_ROAD_REVIEW'
            else:gap=z-deck_depth(road,p)-.06;status='RAIL_MODEL_CLEARANCE_OK' if gap>=POLICY['clearance_target_m'] else 'RAIL_MODEL_CLEARANCE_FAIL'
            rows.append({'rail_id':str(q.source_id),'road_id':r['road_id'],'candidate_clearance_m':gap,'status':status,'geometry':p})
    return rows

def ref_audit(road_polys,ref,roads):
    """Reference polygons are used only for comparison, not silent replacement.
    A supplied polygon is not necessarily an independently surveyed road edge.
    """
    if ref is None or ref.empty:return {'status':'MISSING','matched_roads':0,'coverage_fraction':0},[]
    p=[g for g in ref.geometry if g.geom_type in ('Polygon','MultiPolygon') and g.is_valid and not g.is_empty]
    if not p:return {'status':'NO_VALID_REFERENCE_POLYGONS','matched_roads':0,'coverage_fraction':0},[]
    tree=sh.STRtree(p);rows=[];num=0;den=0
    by={r['road_id']:r for r in roads}
    for r in road_polys:
        if r['role']!='GROUND' or by[r['road_id']]['lanes']==0:continue
        g=r['geometry'];den+=g.area;ids=tree.query(g,predicate='intersects')
        if not len(ids):continue
        u=sh.union_all([p[i] for i in ids]);inter=g.intersection(u).area;num+=inter
        rows.append({'road_id':r['road_id'],'candidate_covered_fraction':inter/g.area,'local_iou':inter/g.union(u).area,'source':'SUPPLIED_REFERENCE_UNVALIDATED','geometry':g})
    return {'status':'SUPPLIED_UNVALIDATED','matched_roads':len(rows),'candidate_area_overlap_fraction':num/den if den else 0},rows

def bind_osm_road_areas(areas,roads,district):
    # Preserve actually mapped road-area polygons as candidate surface patches.
    # A patch must overlap an explicitly surface-level line, and not claim a
    # bridge/tunnel area; does not replace named carriageway geometry globally.
    rr=[r for r in roads if r['structure_role']=='GROUND'];geoms=[r['geometry'] for r in rr];tree=sh.STRtree(geoms);out=[];review=[]
    for a in areas.itertuples():
        t=tags(a.tags);lv,_=level(t);p=polygon(a.geometry.intersection(district))
        if p.is_empty:continue
        ids=tree.query(p,predicate='intersects');matched=[rr[int(i)]['road_id'] for i in ids if geoms[int(i)].intersection(p).length>1.0]
        if lv!=0 or truth(t.get('bridge','')) or truth(t.get('tunnel','')) or not matched:
            review.append(str(a.id));continue
        out.append({'source_id':str(a.id),'matched_road_ids':json.dumps(sorted(matched)),'source':'OSM_AREA_HIGHWAY_CANDIDATE_NOT_INDEPENDENT','geometry':p})
    return out,review

def building_conflicts(buildings,ground,roads=None):
    polys=parts(ground) if not isinstance(ground,list) else ground
    if buildings.empty or not polys:return [],{'buildings':len(buildings),'conflicts':0,'intersection_m2':0.0}
    tree=sh.STRtree(polys);rows=[];total=0.;axes=[r for r in (roads or []) if r['structure_role']=='GROUND' and r['lanes']>0];axis_tree=sh.STRtree([r['geometry'] for r in axes])
    for r in buildings.itertuples():
        g=r.geometry
        if not g.is_valid or g.is_empty:continue
        hits=tree.query(g,predicate='intersects')
        if not len(hits):continue
        p=polygon(g.intersection(sh.union_all([polys[int(i)] for i in hits])))
        if p.area<.5:continue
        total+=p.area;hit=axis_tree.query(g,predicate='intersects');ids=[axes[int(i)]['road_id'] for i in hit];rows.append({'source_id':str(r.source_id),'source_layer':str(r.source_layer),'overlap_m2':p.area,'building_overlap_fraction':p.area/g.area,'axis_road_ids_json':json.dumps(sorted(ids)),'issue':'AXIS_INTERSECTS_FOOTPRINT' if ids else 'ENVELOPE_ONLY_CONFLICT','geometry':p})
    return rows,{'buildings':len(buildings),'conflicts':len(rows),'intersection_m2':total,'by_issue':dict(collections.Counter(r['issue'] for r in rows)),'by_source':dict(collections.Counter(r['source_layer'] for r in rows)),'overlap_ge_50pct':sum(r['building_overlap_fraction']>=.5 for r in rows)}

def to_geojson(g,p):
    if len(g):g.to_crs(4326).to_file(p,driver='GeoJSON',index=False)
    else:dump(p,{'type':'FeatureCollection','features':[]})

def mesh_triangles(poly,zfunc,origin):
    """Constrained Delaunay preserves holes, concave edges, and topology.
    GLB local axes: x=east, y=relative up, z=-north.
    """
    vertices=[]
    for part in parts(poly):
        if part.area<.00001:continue
        for t in sh.constrained_delaunay_triangles(part).geoms:
            if t.area<1e-9:continue
            pts=list(t.exterior.coords)[:3];p=[(x-origin[0],float(zfunc(Point(x,y))),-(y-origin[1])) for x,y in pts]
            if np.cross(np.subtract(p[1],p[0]),np.subtract(p[2],p[0]))[1]<0:p[1],p[2]=p[2],p[1]
            vertices.extend(p)
    arr=np.asarray(vertices,dtype='<f4').reshape(-1,3,3);n=np.cross(arr[:,1]-arr[:,0],arr[:,2]-arr[:,0]);return arr[np.abs(n[:,1])>1e-10].reshape(-1,3)

def profile_triangles(poly,road,origin,offset=0,z_transform=None):
    # A continuous station field on miter cross-sections prevents nearest-axis
    # projection from producing different z values on very close corner vertices.
    coords=np.asarray(road['geometry'].coords,dtype=float);zz=np.asarray(road['z'],dtype=float);ds=np.linalg.norm(np.diff(coords,axis=0),axis=1)
    if not callable(offset) and z_transform is None and np.ptp(zz)<1e-10:return mesh_triangles(poly,lambda _:float(zz[0])+offset,origin)
    stations=np.r_[0,np.cumsum(ds)];dirs=np.divide(np.diff(coords,axis=0),ds[:,None],out=np.zeros((len(ds),2)),where=ds[:,None]>1e-8)
    tangents=np.vstack([dirs[0],dirs[:-1]+dirs[1:],dirs[-1]]);norm=np.linalg.norm(tangents,axis=1);tangents=np.divide(tangents,norm[:,None],out=np.zeros_like(tangents),where=norm[:,None]>1e-8)
    pieces=parts(poly);reach=max(road['width_m'],road.get('deck_width_m') or 0)*3+5
    for i in range(1,len(coords)-1):
        t=tangents[i];n=np.array([-t[1],t[0]])*reach
        if np.linalg.norm(n)<1e-8:continue
        cut=LineString([coords[i]-n,coords[i]+n]);nxt=[]
        for p in pieces:
            if p.intersects(cut):nxt.extend(parts(split(p,cut)))
            else:nxt.append(p)
        pieces=nxt
    arr=[]
    for p in pieces:
        station=road['geometry'].project(p.representative_point());i=max(0,min(len(ds)-1,int(np.searchsorted(stations,station,side='right')-1)))
        def height(q):
            v=np.array([q.x,q.y]);d0=float((v-coords[i])@tangents[i]);d1=float((coords[i+1]-v)@tangents[i+1]);den=d0+d1
            t=float(np.clip(d0/den,0,1)) if den>1e-8 else 0.;z=float(zz[i]+t*(zz[i+1]-zz[i]));return z_transform(q,z) if z_transform else z+(offset(q) if callable(offset) else offset)
        arr.append(mesh_triangles(p,height,origin))
    return np.concatenate(arr) if arr else np.empty((0,3),dtype='<f4')

def deck_walls(poly,zfunc,origin,thickness):
    vertices=[]
    for p in parts(sh.segmentize(poly,5.0)):
        for ring in [p.exterior,*p.interiors]:
            for a,b in zip(ring.coords,list(ring.coords)[1:]):
                u=(a[0]-origin[0],zfunc(Point(a)),-(a[1]-origin[1]));v=(b[0]-origin[0],zfunc(Point(b)),-(b[1]-origin[1]));uu=(u[0],u[1]-(thickness(Point(a)) if callable(thickness) else thickness),u[2]);vv=(v[0],v[1]-(thickness(Point(b)) if callable(thickness) else thickness),v[2]);vertices.extend((u,uu,v,v,uu,vv))
    return np.asarray(vertices,dtype='<f4').reshape(-1,3)

def deck_solid(poly,road,origin):
    top=profile_triangles(poly,road,origin,z_transform=lambda p,z:max(0.,z-.06));bottom=top.copy()
    for i,v in enumerate(top):
        q=Point(float(v[0])+origin[0],origin[1]-float(v[2]));bottom[i,1]=max(0.,float(v[1])-deck_depth(road,q))
    # Side faces along outer/hole boundaries, using the *same* triangulated
    # vertices and elevations. Never extrude the abutment below modeled ground.
    boundary=poly.boundary;walls=[];seen=set()
    for i in range(0,len(top),3):
        for a,b in ((i,i+1),(i+1,i+2),(i+2,i)):
            u,v=top[a],top[b];xy1=(float(u[0])+origin[0],origin[1]-float(u[2]));xy2=(float(v[0])+origin[0],origin[1]-float(v[2]));key=tuple(sorted((tuple(u),tuple(v))))
            if key in seen:continue
            line=LineString([xy1,xy2]);length=line.length
            if length<1e-6 or not boundary.buffer(.003).covers(line):continue
            seen.add(key);walls.extend((u,bottom[a],v,v,bottom[a],bottom[b]))
    return [top,bottom.reshape(-1,3,3)[:,[0,2,1],:].reshape(-1,3),np.asarray(walls,dtype='<f4').reshape(-1,3)]

def audit_glb(path):
    """Read exported bytes, not in-memory metrics. Distinguish road normal slope
    from longitudinal profile grade; crossfall and corner geometry differ."""
    data=Path(path).read_bytes();magic,version,size=struct.unpack_from('<4sII',data);assert magic==b'glTF' and version==2 and size==len(data)
    n,kind=struct.unpack_from('<I4s',data,12);assert kind==b'JSON';j=json.loads(data[20:20+n]);length,kind=struct.unpack_from('<I4s',data,20+n);assert kind==b'BIN\0';buf=data[28+n:28+n+length];assert len(buf)==length
    groups={};bad=0
    def read_attr(i):
        a=j['accessors'][i];v=j['bufferViews'][a['bufferView']];assert a['componentType']==5126 and a['type']=='VEC3';return np.frombuffer(buf,dtype='<f4',offset=v.get('byteOffset',0)+a.get('byteOffset',0),count=a['count']*3).reshape(-1,3)
    for mesh in j['meshes']:
        for primitive in mesh['primitives']:
            pos=read_attr(primitive['attributes']['POSITION']);normal=read_attr(primitive['attributes']['NORMAL']);t=pos.reshape(-1,3,3).astype(float);norm=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]);area=np.linalg.norm(norm,axis=1)/2;finite=bool(np.isfinite(pos).all() and np.isfinite(normal).all());deg=int(np.count_nonzero(area<=5e-9));invalid_norm=int(np.count_nonzero(np.abs(np.linalg.norm(normal,axis=1)-1)>1e-4));bad+=deg+invalid_norm+int(not finite);row={'triangles':len(t),'finite':finite,'degenerate_3d':deg,'invalid_normals':invalid_norm,'z_min':float(pos[:,1].min()),'z_max':float(pos[:,1].max())}
            if mesh['name'] in ('ground_road','HUE_RING','HUE_UPPER','HUE_APPROACH_CANDIDATE','sidewalk','lane_marking'):
                planar=np.abs(norm[:,1]);slope=np.divide(np.linalg.norm(norm[:,[0,2]],axis=1),planar,out=np.full(len(t),np.inf),where=planar>1e-10);row.update(projected_degenerate=int((planar<=1e-10).sum()),normal_slope_over_5pct=int((slope>.05001).sum()),max_finite_normal_slope=float(slope[np.isfinite(slope)].max()) if np.isfinite(slope).any() else None,over_5pct_projected_area_m2=float(planar[slope>.05001].sum()/2))
                bad+=row['projected_degenerate']
            groups[mesh['name']]=row
    return {'status':'PASS_FORMAT_FINITE_AND_NONDEGENERATE' if bad==0 else 'FAIL_MESH_INTEGRITY','sha256':sha(path),'triangles':sum(x['triangles'] for x in groups.values()),'groups':groups,'bad_count':bad,'note':'Surface normal slope is diagnostic, not longitudinal grade. No surveyed elevation or structural load validation.'}

def export_glb(path,groups,origin):
    """Standard GLB with local positions, normals, and materials. No external deps."""
    mats=[];meshes=[];views=[];accessors=[];chunks=[];off=0;total=0
    for name,arrays,color in groups:
        nonempty=[a for a in arrays if len(a)]
        if not nonempty:continue
        p=np.concatenate(nonempty).astype('<f4');p=p.reshape(-1,3);t=p.reshape(-1,3,3);n=np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]);l=np.linalg.norm(n,axis=1);ok=l>1e-8;t=t[ok];n=n[ok]/l[ok,None]
        p=t.reshape(-1,3).astype('<f4');n=np.repeat(n,3,axis=0).astype('<f4');
        if not len(p):continue
        attr={}
        for sem,a in [('POSITION',p),('NORMAL',n)]:
            raw=a.tobytes();views.append({'buffer':0,'byteOffset':off,'byteLength':len(raw),'target':34962});off+=len(raw);chunks.append(raw)
            accessors.append({'bufferView':len(views)-1,'componentType':5126,'count':len(a),'type':'VEC3',**({'min':a.min(axis=0).astype(float).tolist(),'max':a.max(axis=0).astype(float).tolist()} if sem=='POSITION' else {})});attr[sem]=len(accessors)-1
        mats.append({'name':name,'pbrMetallicRoughness':{'baseColorFactor':color,'metallicFactor':0,'roughnessFactor':.95},'doubleSided':True})
        meshes.append({'name':name,'primitives':[{'attributes':attr,'material':len(mats)-1,'mode':4}]});total+=len(p)//3
    if not meshes:raise ValueError('No renderable physical mesh')
    buf=b''.join(chunks);d={'asset':{'version':'2.0','generator':'ReFlux R1 physical candidate','extras':{'origin_utm49n':list(origin),'vertical_reference':'LOCAL_RELATIVE_NOT_ELLIPSOID'}},'scene':0,'scenes':[{'nodes':list(range(len(meshes)))}],'nodes':[{'mesh':i} for i in range(len(meshes))],'meshes':meshes,'materials':mats,'buffers':[{'byteLength':len(buf)}],'bufferViews':views,'accessors':accessors}
    j=json.dumps(d,separators=(',',':'),allow_nan=False).encode();j+=b' '*((-len(j))%4);buf+=b'\0'*((-len(buf))%4)
    path.write_bytes(struct.pack('<4sII',b'glTF',2,12+8+len(j)+8+len(buf))+struct.pack('<I4s',len(j),b'JSON')+j+struct.pack('<I4s',len(buf),b'BIN\0')+buf)
    return {'triangles':total,'materials':len(mats),'sha256':sha(path)}

def mesh_groups(road_surfaces,decks,roads,ground,junction_surfaces,sidewalks,markings,origin):
    by={r['road_id']:r for r in roads};a=collections.defaultdict(list)
    # One ground union prevents coplanar z-fighting. Distinct physical footprints
    # and overlap findings remain in GPKG. No inferred traffic connections.
    a['ground_road'].append(mesh_triangles(ground,lambda _:0,origin))
    for r in road_surfaces:
        road=by[r['road_id']]
        if road['structure_role']=='GROUND' or road['z'] is None:continue
        # The deck mesh is separately offset below the roadway surface.
        a[road['structure_role']].append(profile_triangles(r['geometry'],road,origin))
    for r in decks:
        road=by[r['road_id']]
        if road['z'] is None:continue
        a['deck'].extend(deck_solid(r['geometry'],road,origin))
    for r in sidewalks:
        road=by[r['road_id']]
        if road['z'] is not None:a['sidewalk'].append(profile_triangles(r['geometry'],road,origin,.04))
    for r in markings:
        road=by[r['road_id']]
        if road['z'] is not None:a['lane_marking'].append(profile_triangles(r['geometry'].buffer(.055,cap_style='flat'),road,origin,.025))
    colors={'ground_road':[.18,.21,.24,1],'HUE_RING':[.20,.29,.39,1],'HUE_UPPER':[.32,.25,.18,1],'HUE_APPROACH_CANDIDATE':[.30,.31,.34,1],'deck':[.52,.53,.55,1],'sidewalk':[.63,.61,.57,1],'lane_marking':[.87,.87,.78,1]}
    return [(k,v,colors.get(k,[.3,.3,.3,1])) for k,v in a.items()]

def structure_concept(roads,center,origin,out):
    """Separate schematic overlay: published TEDI dimensions, assumed siting.
    Never merge unverified support positions into the physical map/clearance gate.
    """
    upper=[r for r in roads if r['structure_role']=='HUE_UPPER' and r.get('z') is not None]
    result={'status':'UNBOUND','reference':DESIGN['source'],'printed_page':43,'role':'CONCEPT_ONLY_NOT_PHYSICAL_GEOMETRY','assumptions':{'pilecap_z_rel_m':0.,'tower_center':'intersection center inferred from bound ring; not surveyed','tower_transverse_shape':'parabolic twin-leg concept; base spacing and leg path modeled','cable_radius_m':.09,'pier_sizes':'model only; site and clearance not verified'}}
    if not upper:dump(out/'structure_concept.json',result);return result
    # Estimate longitudinal direction from a bound upper axis near the source ring.
    line=upper[0]['geometry'];st=line.project(center);a=line.interpolate(max(0,st-30));b=line.interpolate(min(line.length,st+30));u=np.array([b.x-a.x,b.y-a.y]);u=u/np.linalg.norm(u);v=np.array([-u[1],u[0]]);c=np.array([center.x,center.y]);top=DESIGN['tower_from_pilecap_m'];deckz=POLICY['upper_height_relative_m'];groups=[];tower=[];cables=[];piers=[]
    def local(x,y,z):
        q=c+u*x+v*y;return np.array([q[0]-origin[0],z,-(q[1]-origin[1])])
    def beam(a,b,rx,ry=None,segments=8):
        # Parametric closed tube; supports are intentionally schematic.
        d=b-a;d=d/np.linalg.norm(d);h=np.array([0.,1.,0.]) if abs(d[1])<.95 else np.array([1.,0.,0.]);e=np.cross(d,h);e=e/np.linalg.norm(e);f=np.cross(d,e);ry=rx if ry is None else ry;angles=np.arange(segments)*2*np.pi/segments;ring=np.array([rx*np.cos(t)*e+ry*np.sin(t)*f for t in angles]);out=[]
        for i in range(segments):
            j=(i+1)%segments;out.extend((a+ring[i],b+ring[i],a+ring[j],a+ring[j],b+ring[i],b+ring[j],a,a+ring[i],a+ring[j],b,b+ring[j],b+ring[i]))
        return np.asarray(out,dtype='<f4').reshape(-1,3)
    for side in (-1,1):
        zz=np.linspace(0,top,25);yy=side*9.15*np.sqrt(np.maximum(0.,1-zz/top));ps=[local(0,y,z) for y,z in zip(yy,zz)]
        for a,b in zip(ps,ps[1:]):tower.append(beam(a,b,1.25,1.9,8))
        for direction in (-1,1):
            for k in range(11):
                x=direction*(12+7.2*k);anchor_z=deckz+2.5+(top-deckz-6)*k/10;anchor_y=side*9.15*math.sqrt(max(0,1-anchor_z/top));cables.append(beam(local(0,anchor_y,anchor_z),local(x,side*9.15,deckz),.09,segments=6))
    # Published span families, not as-built pier coordinates. The overlay is
    # separate so a modeled support cannot silently block a real road or rail.
    for side,spans in ((-1,[30,35,35,30,30]),(1,[30,35,30,30,30,30,30])):
        st=90.
        for span in spans:
            if st<=300:
                q=Point(*(c+u*(side*st)));r=min(upper,key=lambda r:r['geometry'].distance(q));height=max(0.,z_at(r,q)-DESIGN['approach_girder_m']);
                if height>1:piers.append(beam(local(side*st,0,0),local(side*st,0,height),.8,segments=8))
            st+=span
    groups=[('concept_tower',tower,[.7,.72,.75,1]),('concept_stays',cables,[.8,.82,.86,1]),('concept_piers',piers,[.5,.52,.55,1])];mesh=export_glb(out/'structure_concept.glb',groups,origin);qa=audit_glb(out/'structure_concept.glb');result.update(status='CONCEPT_MESH_ONLY',mesh=mesh,mesh_qa=qa,cable_count=len(cables),pier_candidates=len(piers),tower_height_from_assumed_pilecap_m=top,main_span_m=180.,cable_spacing_m=7.2,center_utm49n=list(c),axis_east_north=u.tolist(),warning='Do not integrate into physical scene until support sites and pilecap datum are verified.');dump(out/'structure_concept.json',result);return result

def route_profiles(roads,center,out):
    import matplotlib.pyplot as plt
    rr=[r for r in roads if r['structure_role'].startswith('HUE_') and r.get('z') is not None];by={r['road_id']:r for r in rr};xy,adj,incident=graph(rr);upper=[r for r in rr if r['structure_role']=='HUE_UPPER'];paths=[]
    def extend(r,node,used):
        result=[];cur=node
        while True:
            choices=[by[k] for k in incident[cur] if k not in used and by[k]['structure_role']=='HUE_APPROACH_CANDIDATE' and cur in (by[k]['nodes'][0],by[k]['nodes'][-1])]
            if len(choices)!=1:break
            q=choices[0];used.add(q['road_id']);forward=q['nodes'][0]==cur;ns=q['nodes'] if forward else q['nodes'][::-1];zs=q['z'] if forward else q['z'][::-1];result.extend(zip(ns[1:],zs[1:]));cur=ns[-1]
        return result
    for r in upper:
        used={r['road_id']};left=extend(r,r['nodes'][0],used);right=extend(r,r['nodes'][-1],used);seq=list(reversed(left))+list(zip(r['nodes'],r['z']))+right;st=[0.]
        for (a,_),(b,_) in zip(seq,seq[1:]):st.append(st[-1]+math.dist(xy[a],xy[b]))
        paths.append({'upper_road_id':r['road_id'],'way_ids':sorted(used),'node_ids':[n for n,z in seq],'station_m':st,'z_rel_m':[z for n,z in seq],'max_grade':max((abs(b[1]-a[1])/(st[i+1]-st[i]) for i,(a,b) in enumerate(zip(seq,seq[1:])) if st[i+1]-st[i]>1e-8),default=0.)})
    dump(out/'continuous_upper_profiles.json',paths)
    fig,axs=plt.subplots(2,1,figsize=(12,7),sharex=False)
    for row in paths:
        st=np.asarray(row['station_m']);z=np.asarray(row['z_rel_m']);axs[0].plot(st,z,label=row['upper_road_id']);ds=np.diff(st);grade=np.divide(np.diff(z),ds,out=np.zeros_like(ds),where=ds>1e-8)*100;axs[1].plot((st[1:]+st[:-1])/2,grade,label=row['upper_road_id'])
    if paths:axs[0].legend();axs[1].legend()
    else:axs[0].text(.5,.5,'BLOCKED: no bound upper through routes',transform=axs[0].transAxes,ha='center')
    axs[0].set_ylabel('Relative z (m)');axs[0].set_title('Continuous upper-deck alignments incl. connected approaches | model only');axs[1].axhline(5,color='r',ls='--');axs[1].axhline(-5,color='r',ls='--');axs[1].set_ylabel('Signed longitudinal grade (%)');axs[1].set_xlabel('Station along each continuous route (m)')
    for ax in axs:ax.grid(alpha=.2)
    fig.tight_layout();fig.savefig(out/'hue_continuous_profiles.png',dpi=150);plt.close(fig);return paths

def previews(out,extent,center,roads,surfaces,decks,buildings,issues,cross,rail,ground,groups,origin):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    def plot(ax,rows,**kw):
        if len(rows):
            g=rows if isinstance(rows,gp.GeoDataFrame) else frame(rows);g.plot(ax=ax,**kw)
    def limits(ax,b):ax.set_xlim(b.bounds[0],b.bounds[2]);ax.set_ylim(b.bounds[1],b.bounds[3]);ax.set_aspect('equal');ax.set_axis_off()
    core=center.buffer(320).envelope
    fig,ax=plt.subplots(figsize=(12,12));plot(ax,buildings,color='#b9b4ac',linewidth=0);plot(ax,frame([{'geometry':ground}]),color='#3c4550',linewidth=0)
    plot(ax,[r for r in surfaces if r['role']!='GROUND'],color='#7993aa',edgecolor='#435b75',linewidth=.25);plot(ax,rail,color='#ba7948',linewidth=1.0);limits(ax,extent);ax.set_title('R1 district | physical candidates + unchanged building footprints\nNo surveyed road boundaries; colour is model classification');fig.tight_layout();fig.savefig(out/'district_physical_review.png',dpi=150);plt.close(fig)
    fig,axs=plt.subplots(1,2,figsize=(15,7));colors={'GROUND':'#5d6770','HUE_RING':'#2871b8','HUE_UPPER':'#dc7e3c','HUE_APPROACH_CANDIDATE':'#8d6bb6','OTHER_GRADE_SEPARATED':'#a0a0a0'}
    for ax in axs:
        plot(ax,buildings[buildings.intersects(core)],color='#ddd8d0',linewidth=0)
        for role,c in colors.items():plot(ax,[r for r in surfaces if r['role']==role and r['geometry'].intersects(core)],color=c,linewidth=0,alpha=.9)
        plot(ax,rail,color='#a45120',linewidth=1.1);limits(ax,core)
    plot(axs[1],[r for r in issues if r['geometry'].intersects(core)],color='#c92838',alpha=.85,linewidth=.2);plot(axs[1],[r for r in cross if r['geometry'].intersects(core)],facecolor='none',edgecolor='#1f9a83',linewidth=.8)
    from matplotlib.patches import Patch
    axs[0].legend(handles=[Patch(color=c,label=k) for k,c in colors.items()],loc='upper right',fontsize=7)
    axs[0].set_title('Layer candidates: ground / ring / upper / approaches');axs[1].set_title('Geometry conflicts (red) / grade crossings (outline)');fig.suptitle('Nga Ba Hue — modelled, not surveyed');fig.tight_layout();fig.savefig(out/'hue_topology_review.png',dpi=170);plt.close(fig)
    fig=plt.figure(figsize=(12,9));ax=fig.add_subplot(111,projection='3d');cx=center.x-origin[0];cy=-(center.y-origin[1]);hue_box=np.array([cx,cy]);shown=0
    for name,arrays,c in groups:
        for a in arrays:
            if not len(a):continue
            t=a.reshape(-1,3,3);low=t[:,:,[0,2]].min(axis=1);high=t[:,:,[0,2]].max(axis=1);t=t[np.all((high>=hue_box-330)&(low<=hue_box+330),axis=1)]
            if len(t):
                ax.add_collection3d(Poly3DCollection(t[:,:,[0,2,1]]*np.array([1,-1,1]),facecolors=c,edgecolors='none'));shown+=len(t)
    ax.set_xlim(cx-330,cx+330);ax.set_ylim(-cy-330,-cy+330);ax.set_zlim(-1,18);ax.set_zticks([0,5,10,15]);ax.set_box_aspect((660,660,150));ax.view_init(elev=28,azim=-60);ax.set_title(f'Nga Ba Hue physical prototype | relative heights, vertical exaggeration ~8x | {shown:,} triangles');ax.set_xlabel('East (m)');ax.set_ylabel('North (m)');ax.set_zlabel('Relative z (m)');fig.tight_layout();fig.savefig(out/'hue_oblique_review.png',dpi=170);plt.close(fig)
    fig,ax=plt.subplots(figsize=(12,5));plotted=0;shown_roles=set()
    for r in roads:
        if r['structure_role'] not in ('HUE_RING','HUE_UPPER','HUE_APPROACH_CANDIDATE') or r['z'] is None:continue
        c=np.asarray(r['geometry'].coords);dist=np.r_[0,np.cumsum(np.linalg.norm(np.diff(c,axis=0),axis=1))];ax.plot(dist,r['z'],color=colors[r['structure_role']],alpha=.75,label=r['structure_role'] if r['structure_role'] not in shown_roles else None);shown_roles.add(r['structure_role']);plotted+=1
    if not plotted:ax.text(.5,.5,'BLOCKED: no structure profiles bound',transform=ax.transAxes,ha='center',fontsize=16)
    else:ax.set_ylim(-.5,max(14,max(max(r['z']) for r in roads if r['z'] is not None)+1));ax.legend(loc='best',fontsize=8)
    ax.set_xlabel('Local station along each OSM way (m)');ax.set_ylabel('Relative model elevation (m)');ax.set_title('Grade candidate profiles (not a surveyed longitudinal profile)');ax.grid(alpha=.2);fig.tight_layout();fig.savefig(out/'hue_profile_review.png',dpi=150);plt.close(fig)

def compile_district(root,out,report,extent=DISTRICT):
    p,f,dsm,structure,inputs=verify(root);report['inputs']=inputs
    district=metric_bounds(extent);halo=district.buffer(POLICY['halo_m']);focus=Point(*TO_METRIC.transform(*FOCUS));origin=(float(district.centroid.x),float(district.centroid.y));report['origin_utm49n']=origin
    fact=next(x for x in structure['structures'] if x['id']=='nga-ba-hue');facts=fact['facts'];report['structure_source_urls']=fact['source_urls']
    r0=read(root/'R0_ACCEPTANCE.json');nodes=read(root/'fused/way_nodes.json');restrictions=read(root/'fused/restrictions.json')
    def stage(name,func):
        log('[START]',name);t=time.monotonic()
        try:
            v=func();report['stages'][name]={'status':'COMPLETED','seconds':round(time.monotonic()-t,3)};log('[DONE]',name);return v
        except Exception as e:
            report['stages'][name]={'status':'FAILED','error':str(e),'seconds':round(time.monotonic()-t,3)};raise
        finally:dump(out/'R1_BCD_ACCEPTANCE.json',report)
    raw=stage('B_source_roads',lambda:load_layer(p,'roads',halo));roads,source_issues=roads_from_source(raw,nodes)
    if not roads:raise ValueError('No valid source roads in district')
    xy,adj,incident=graph(roads);ids={r['road_id'].removeprefix('way/') for r in roads}
    relevant=[r for r in restrictions if any(m['type']=='w' and str(m['ref']) in ids for m in r['members'])]
    # Complete source ways are kept in the canonical graph; district clip is only for physical rendering.
    dump(out/'source_topology.json',{'scope':'source topology; no SUMO routing and no inferred crossings','roads':[{k:v for k,v in r.items() if k not in ('geometry',)} for r in roads],'nodes':[{'id':n,'xy_m':xy[n]} for n in sorted(xy)],'restrictions':relevant,'source_issues':source_issues})
    evidence=stage('B_road_evidence',lambda:load_layer(f,'road_evidence',halo));report['overture_width_used']=apply_overture_widths(roads,evidence);buildings=stage('B_building_context',lambda:load_layer(f,'building_candidates',district));rail=stage('B_railway_context',lambda:read_rail(root,r0,district))
    layers=set(gp.list_layers(p)['name']);road_areas=load_layer(p,'road_areas',district) if 'road_areas' in layers else frame([]);landuse=load_layer(p,'landuse',district) if 'landuse' in layers else frame([]);water=load_layer(p,'water',district) if 'water' in layers else frame([])
    structure_report,center=stage('D_structure_binding',lambda:identify_structure(roads,focus,facts));datum=stage('D_ground_datum',lambda:ground_datum(dsm,roads,district));densify_profiles(roads);xy,adj,incident=graph(roads);transitions=stage('C_corridor_width_transitions',lambda:corridor_sections(roads,incident));local_sections=stage('C_local_cross_sections',lambda:local_cross_sections(roads,buildings));profiles,vertical=stage('D_candidate_profiles',lambda:elevations(roads,xy,adj,incident,center));report['structure']=structure_report;report['datum']=datum;report['vertical']=vertical;dump(out/'hue_binding_diagnostics.json',{'design':DESIGN,'old_focus_wgs84':OLD_FOCUS,'focus_wgs84':FOCUS,'roads':[{'road_id':r['road_id'],'name':r['name'],'tags':tags(r['tags']),'layer':r['layer'],'role':r['structure_role'],'distance_m':r['geometry'].distance(center),'nodes':r.get('original_nodes',r['nodes']),'coords_wgs84':[TO_GEO.transform(*q) for q in r.get('original_coords',r['geometry'].coords)],'profile_nodes':r['nodes'],'profile_coords_wgs84':[TO_GEO.transform(*q) for q in r['geometry'].coords],'z_rel_m':r.get('z')} for r in roads if r['geometry'].distance(center)<700 and (r['bridge'] or r['layer']!=0 or r['structure_role']!='GROUND')]})
    surfaces,decks=stage('C_road_surfaces',lambda:surface_rows(roads,district));raw_surfaces=[dict(r) for r in surfaces];partitions=stage('C_parallel_width_reconciliation',lambda:partition_parallel_estimates(surfaces,roads,district));junc,marks,sw=stage('C_junctions_and_lanes',lambda:junctions(roads,xy,incident,district,{r['road_id']:r['geometry'] for r in surfaces}));corrected={r['road_id']:r['geometry'] for r in surfaces};marks=[{**r,'geometry':p} for r in marks if r['road_id'] in corrected for p in parts(r['geometry'].intersection(corrected[r['road_id']]),'LineString') if p.length>.5];med=stage('C_median_candidates',lambda:median_candidates(roads,district));deck_by_id={r['road_id']:r for r in decks};envelopes=[deck_by_id.get(r['road_id'],r) if deck_by_id.get(r['road_id'],r)['width_m']>=r['width_m'] else r for r in surfaces];issues,cross=stage('C_overlap_clearance_audit',lambda:audit_overlaps(envelopes,roads))
    rail_cross=stage('D_rail_clearance_review',lambda:rail_audit(rail,envelopes,roads));patches,unbound=bind_osm_road_areas(road_areas,roads,district);report['osm_area_review_ids']=unbound;ground=polygon(sh.union_all([r['geometry'] for r in surfaces if r['role']=='GROUND']+[r['geometry'] for r in junc]+[r['geometry'] for r in patches]));motor_ids={r['road_id'] for r in roads if r['lanes']>0};motor=[r['geometry'] for r in surfaces if r['role']=='GROUND' and r['road_id'] in motor_ids]
    bc,bmetric=stage('C_building_road_conflicts',lambda:building_conflicts(buildings,motor,roads));ref_layers=set(gp.list_layers(f)['name']);refs=[]
    for name in ('reference_roads_input','authority_roads_input'):
        if name in ref_layers:refs.append(load_layer(f,name,district))
    ref=gp.GeoDataFrame(pd.concat(refs,ignore_index=True),crs=CRS) if refs else None;refstats,refrows=ref_audit(surfaces,ref,roads)
    # Road geometry with full source IDs and original tags; do not hide unresolved roads in GPKG.
    gpkg=out/'physical_district.gpkg';tables={
        'source_roads':output_frame(roads),'corridor_width_transitions':frame(transitions),'local_cross_section_candidates':frame(local_sections),'road_surface_candidates':frame(surfaces),'raw_road_surface_candidates':frame(raw_surfaces),'parallel_width_partitions':frame(partitions),'deck_candidates':frame(decks),'deck_section_samples':frame([{'road_id':r['road_id'],'station_m':float(r['geometry'].project(Point(q))),'section_width_m':section_width(r,Point(q),True),'depth_m':deck_depth(r,Point(q)),'z_rel_m':z_at(r,Point(q)),'geometry':Point(q)} for r in roads if r['deck_width_m'] is not None and r['z'] is not None for q in r['geometry'].coords]),'junction_candidates':frame(junc),'lane_marking_candidates':frame(marks),'sidewalk_candidates':frame(sw),'median_gap_candidates':frame(med),'grade_profile_nodes':frame(profiles),'road_overlap_issues':frame(issues),'grade_crossings':frame(cross),'building_road_conflicts':frame(bc),'building_context_candidates':buildings,'overture_road_evidence':evidence,'railway_context':rail,'rail_crossing_review':frame(rail_cross),'osm_road_areas':road_areas,'osm_road_area_patches':frame(patches),'landuse_context':landuse,'water_context':water,'road_reference_comparison':frame(refrows),'ground_render_union':frame([{'geometry':ground}])}
    def write():
        counts={}
        for name,g in tables.items():log('[GPKG]',name,len(g));counts[name]=save(g,gpkg,name)
        return counts
    counts=stage('B_C_D_export_gpkg',write);report['layers']=counts
    # Compact JSON and georeferenced mesh for later Cesium integration; no SUMO or frontend edits.
    groups=stage('D_physical_mesh',lambda:mesh_groups(surfaces,decks,roads,ground,junc,sw,marks,origin));mesh=export_glb(out/'physical_candidate.glb',groups,origin);mesh_qa=stage('D_exported_mesh_audit',lambda:audit_glb(out/'physical_candidate.glb'));dump(out/'GLB_AUDIT.json',mesh_qa);report['mesh_qa']=mesh_qa;report['structure_concept']=stage('D_structure_concept',lambda:structure_concept(roads,center,origin,out));lon,lat=TO_GEO.transform(*origin)
    dump(out/'physical_scene_manifest.json',{'schema_version':1,'horizontal_crs':'EPSG:32649','bbox_wgs84':list(extent),'origin_utm49n':list(origin),'origin_lonlat':[lon,lat],'vertical_reference':datum,'mesh_axes':'east,relative_up,-north','mesh_file':'physical_candidate.glb','mesh':mesh,'render_policy':'unresolved vertical structures excluded from mesh; retain in GPKG','source_input_hashes':inputs,'structure':structure_report,'license':'source provenance and restrictions retained; not licensed as a new independent survey'})
    stage('C_D_previews',lambda:previews(out,district,center,roads,surfaces,decks,buildings,issues,cross,rail,ground,groups,origin));report['continuous_upper_profiles']=[{k:v for k,v in r.items() if k not in ('station_m','z_rel_m','node_ids')} for r in stage('D_continuous_profiles',lambda:route_profiles(roads,center,out))]
    report['metrics']={'source_roads':len(roads),'source_roads_filtered':int(len(raw)-len(roads)),'source_issues':len(source_issues),'source_nodes':len([n for n in xy if not n.startswith('profile:')]),'profile_only_nodes':len([n for n in xy if n.startswith('profile:')]),'restriction_relations':len(relevant),'surface_candidates':len(surfaces),'corridor_width_transitions':len(transitions),'local_cross_sections':len(local_sections),'parallel_overlap_partitions':len(partitions),'parallel_overlap_partitioned_m2':sum(r['overlap_partitioned_m2'] for r in partitions),'deck_candidates':len(decks),'width_sources':dict(collections.Counter(r['width_source'] for r in roads)),'lane_sources':dict(collections.Counter(r['lane_source'] for r in roads)),'lane_tag_conflicts':sum(r['lane_conflict'] for r in roads),'roles':dict(collections.Counter(r['structure_role'] for r in roads)),'road_overlap_issues':dict(collections.Counter(r['issue'] for r in issues)),'crossings':dict(collections.Counter(r['status'] for r in cross)),'building_conflicts':bmetric,'road_reference':refstats,'mesh':mesh,'railways':len(rail),'rail_crossings':dict(collections.Counter(r['status'] for r in rail_cross))}
    valid=all(g.is_valid.all() for g in [tables['road_surface_candidates'],tables['deck_candidates'],tables['junction_candidates']]);report['gates']={'input_integrity':'PASS','source_topology':'PASS' if not source_issues else 'REVIEW_REQUIRED','valid_surface_polygons':'PASS' if valid else 'FAIL','ring_binding':structure_report['status'],'upper_binding':'CANDIDATE_BOUND' if structure_report['upper_ids'] else 'MISSING','structure_profile':'MODELLED_REVIEW_REQUIRED','grade_clearance':'MODEL_ISSUES' if vertical['grade_issues'] or vertical['anchor_conflicts'] or vertical['solver_status']!='FEASIBLE' or any(r['status']=='MODEL_CLEARANCE_FAIL' for r in cross) or any(r['status']=='RAIL_MODEL_CLEARANCE_FAIL' for r in rail_cross) else 'NO_DETECTED_MODEL_ISSUES_NOT_SURVEYED','road_edges':refstats['status'],'building_road_overlap':'REVIEW_REQUIRED' if bc else 'NO_DETECTED_CONFLICTS','visual_acceptance':'REVIEW_REQUIRED','traffic_integration':'DEFERRED_R6'}
    core_ids=set(structure_report['road_ids'])|set(structure_report['upper_ids']);core_decks={r['road_id'] for r in decks if r['road_id'] in core_ids and next((q['z'] for q in roads if q['road_id']==r['road_id']),None) is not None}
    core_cross=[r for r in cross if r['road_a'] in core_ids or r['road_b'] in core_ids]
    ring_ids=set(structure_report['road_ids']);upper_ids=set(structure_report['upper_ids']);ring_upper_cross=[r for r in core_cross if (r['road_a'] in ring_ids and r['road_b'] in upper_ids) or (r['road_b'] in ring_ids and r['road_a'] in upper_ids)]
    binding_ok=bool(structure_report['status']=='CANDIDATE_SOURCE_CYCLE' and structure_report['road_ids'] and structure_report['upper_ids'] and not structure_report['ambiguous_upper_ids'] and core_ids<=core_decks and vertical['anchors']>0)
    report['metrics']['core_deck_count']=len(core_decks);report['metrics']['core_clearance_checks']=len(core_cross);report['metrics']['ring_upper_clearance_checks']=len(ring_upper_cross)
    if not binding_ok or not ring_upper_cross:report['gates']['grade_clearance']='NOT_EVALUABLE_MISSING_STRUCTURE_OR_CROSSINGS'
    elif vertical['terminal_issues']:report['gates']['grade_clearance']='MODEL_ENDPOINT_ISSUES'
    elif any(r['status']=='MODEL_CLEARANCE_FAIL' for r in cross) or any(r['issue']=='LATERAL_OR_TANGENTIAL_ENVELOPE_REVIEW' for r in issues):report['gates']['grade_clearance']='MODEL_ISSUES'
    report['gates']['structure_profile']='CANDIDATE_PROFILE_PRESENT' if binding_ok else 'FAIL_MISSING_BOUND_STRUCTURE_PROFILE'
    report['gates']['structure_geometry']='PASS_MODEL_CANDIDATE' if binding_ok and ring_upper_cross and not vertical['grade_issues'] and not vertical['anchor_conflicts'] and not vertical['terminal_issues'] and not structure_report['width_contradictions'] and not any(r['status']=='MODEL_CLEARANCE_FAIL' for r in cross) and not any(r['issue']=='LATERAL_OR_TANGENTIAL_ENVELOPE_REVIEW' for r in issues) else 'REVIEW_REQUIRED'
    report['gates']['mesh_integrity']=mesh_qa['status'];report['gates']['vertical_alignment']='PASS_MODEL_PROFILE' if vertical['solver_status']=='FEASIBLE' and not vertical['grade_issues'] and not vertical['terminal_issues'] and not vertical['anchor_conflicts'] else 'FAIL_MODEL_PROFILE';report['gates']['structure_support_sites']='REVIEW_REQUIRED_CONCEPT_ONLY';report['status']='FAIL_GEOMETRY' if not valid or mesh_qa['bad_count'] else 'BLOCKED_STRUCTURE_BINDING_OR_CLEARANCE' if not binding_ok or not ring_upper_cross else 'CANDIDATE_REVIEW_REQUIRED';return report

def main(argv=None):
    p=argparse.ArgumentParser();p.add_argument('--r0',required=True,type=Path);p.add_argument('--out',required=True,type=Path);a=p.parse_args(argv);root=a.r0.resolve();base=a.out.resolve();base.mkdir(parents=True,exist_ok=True)
    if base==root or root in base.parents:raise ValueError('R1 output must be outside the R0 evidence tree')
    run=base/('Run-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'));run.mkdir();report={'status':'RUNNING','scope':'R1-B/C/D physical geometry candidate; no surveyed ground truth and no traffic execution','stages':{},'policy':POLICY,'bbox':DISTRICT,'started':datetime.now(timezone.utc).isoformat(),'compiler_sha256':sha(Path(__file__))}
    try:
        compile_district(root,run,report);report['artifacts']={x.name:{'sha256':sha(x),'bytes':x.stat().st_size} for x in sorted(run.iterdir()) if x.is_file() and x.name!='R1_BCD_ACCEPTANCE.json'};code=0 if report['status']=='CANDIDATE_REVIEW_REQUIRED' else 2
    except Exception as e:
        report['status']='FAIL_EXECUTION';report['error']=str(e);(run/'ERROR.log').write_text(traceback.format_exc(),encoding='utf-8');log('[FAIL]',e);code=1
    finally:
        dump(run/'R1_BCD_ACCEPTANCE.json',report)
        evidence=base/('R1_BCD_Fix02_'+run.name+'.zip')
        with zipfile.ZipFile(evidence,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
            for x in sorted(run.iterdir()):
                if x.is_file() and x.suffix.lower() in ('.json','.png','.gpkg','.log','.glb'):z.write(x,x.name)
        dump(base/'LATEST.json',{'run':str(run),'report':str(run/'R1_BCD_ACCEPTANCE.json'),'evidence_zip':str(evidence),'status':report['status'],'exit':code})
    log('[RESULT]',report['status'],run/'R1_BCD_ACCEPTANCE.json');return code
if __name__=='__main__':sys.exit(main())
