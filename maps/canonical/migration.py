"""Read-only inventory of old map-bound inputs. Candidate IDs are not bindings."""
from __future__ import annotations
from collections import Counter
import re, xml.etree.ElementTree as ET
from .model import require, sha, load

CASES={'urban':'m01','demo':'m01','construction':'m02','diff':'m03','flood':'m03','highway':'m04'}

def source_ids(edge):
    vals=[edge.get('id','')]+[v for p in list(edge.findall('param'))+[p for l in edge.findall('lane') for p in l.findall('param')] if p.get('key')=='origId' for v in re.split(r'[,\s]+',p.get('value',''))]
    return sorted({m.group(1) for val in vals if (m:=re.fullmatch(r'-?(\d+)(?:[#.].*)?',val))})

def region_extent(workspace,regions):
    """Union configured ROI with old R2 geographic boundary (if parseable), no clipping."""
    def flatten(x):
        if isinstance(x,list):
            if len(x)>=2 and all(isinstance(v,(float,int)) for v in x[:2]): yield x[:2]
            else:
                for y in x: yield from flatten(y)
        elif isinstance(x,dict):
            for k in ('coordinates','geometry','features','geometries'):
                if k in x: yield from flatten(x[k])
    out={}
    for k,r in regions.items():
        boundary=workspace/'scenarios'/r['id']/'r2/boundary.geojson'; points=list(flatten(load(boundary)))
        require(points and all(107<x<110 and 15<y<18 for x,y in points),'R2 boundary CRS or missing points '+k)
        old=[min(x for x,y in points),min(y for x,y in points),max(x for x,y in points),max(y for x,y in points)]
        a,b,c,d=r['bbox']; x,y,u,v=old
        out[k]={**r,'configured_bbox':r['bbox'],'r2_boundary_bbox':old,'bbox':[min(a,x),min(b,y),max(c,u),max(d,v)],'boundary_sha256':sha(boundary)}
    return out

def inventory(workspace,k,canonical):
    pkg=workspace/'scenarios'/canonical['map_id']/'r2'; net=ET.parse(pkg/'network.net.xml').getroot(); by={w['id']:w for w in canonical['ways']}
    edges={}; lanes={}
    for e in net.findall('edge'):
        eid=e.get('id'); internal=eid.startswith(':') or e.get('function','normal')!='normal'
        ids=source_ids(e); candidates=[i for i in ids if i in by]
        edges[eid]={'source_way_ids':ids,'canonical_way_candidates':candidates,'state':'INTERNAL_RECOMPILE' if internal else 'SOURCE_ID_CANDIDATE' if len(candidates)==1 else 'AMBIGUOUS' if candidates else 'UNMAPPED','native_ids':[]}
        for l in e.findall('lane'): lanes[l.get('id')]=eid
    def lane_ref(lid): return {'old_lane_id':lid,'old_edge_id':lanes.get(lid),'candidate':edges.get(lanes.get(lid))}
    routes={}; refs=Counter(); file_hashes={}
    route_files=[pkg/'demand.rou.xml',*sorted((workspace/'scenarios/_c1_demand'/k).glob('*.rou.xml'))]
    for case,mapkey in CASES.items():
        if mapkey==k: route_files+=sorted((workspace/'scenarios/_c2_events'/case).glob('*.rou.xml'))
    require(len(route_files)>1,'missing demand profiles '+k)
    for p in route_files:
        rel=p.relative_to(workspace).as_posix(); file_hashes[rel]=sha(p); root=ET.parse(p).getroot(); rows=[]; freq=Counter(tuple(x.get('edges','').split()) for x in root.iter('route') if x.get('edges'))
        for route,n in sorted(freq.items()):
            missing=[e for e in route if edges.get(e,{}).get('state')!='SOURCE_ID_CANDIDATE']; refs.update(missing)
            rows.append({'old_edges':route,'old_od':[route[0],route[-1]],'occurrences':n,'unresolved_edges':missing})
        routes[rel]={'route_definitions':sum(freq.values()),'unique_routes':rows}
    event_rows=[]
    for case,mapkey in CASES.items():
        if k!=mapkey: continue
        p=workspace/'scenarios/_c2_events'/case/'plan.json'; data=load(p); file_hashes[p.relative_to(workspace).as_posix()]=sha(p)
        for action in data['actions']: event_rows.append({'case':case,'kind':action['kind'],'target':lane_ref(action['lane_id'])})
    catalog_path=workspace/'config/infrastructure/gd2-b1'/f'{k}.json'; c=load(catalog_path); file_hashes[catalog_path.relative_to(workspace).as_posix()]=sha(catalog_path); devices=[]
    for d in c['devices']:
        ids={s['lane_id'] for s in d.get('lane_segment_refs',[]) if s.get('lane_id')}; anchor=d.get('anchor') or {}
        if anchor.get('lane_id'): ids.add(anchor['lane_id'])
        devices.append({'device_id':d['device_id'],'source_provenance':d.get('provenance'),'old_position_xyz_m':d.get('position_xyz_m'),'old_anchor':anchor,'old_tls':d.get('native_tls_id'),'lane_refs':[lane_ref(i) for i in sorted(ids)],'state':'NEEDS_NATIVE_REMAP'})
    od=workspace/'scenarios/_c1_demand'/k/'od.json'; file_hashes[od.relative_to(workspace).as_posix()]=sha(od)
    # Record OD source content; preserve all fields for later re-generation.
    return {'map_key':k,'old_network_sha256':sha(pkg/'network.net.xml'),'old_map_revision':'r2','edge_candidates':edges,'route_inventory':routes,'unresolved_route_edge_counts':dict(refs),'event_targets':event_rows,'devices':devices,'od_source':load(od),'input_sha256':file_hashes,'status':'INVENTORY_ONLY_NATIVE_REMAP_DEFERRED'}
