"""One full libosmium scan, native OSM topology and restrictions preserved.
Selection uses fresh ways only; old R1/R2/R4 geometry is not read."""
from collections import defaultdict
import math,xml.etree.ElementTree as ET
from .common import *
MAIN={'motorway','trunk','primary','secondary'}
CLASSES=MAIN|{'tertiary','unclassified','residential','service','living_street'}
def intersects(points,b):
    x0,y0,x1,y1=b
    for a,c in zip(points,points[1:]):
        if max(a[0],c[0])>=x0 and min(a[0],c[0])<=x1 and max(a[1],c[1])>=y0 and min(a[1],c[1])<=y1:return True
    return False
def lane_total(t):
    try:return int(t['lanes'].split(';')[0])
    except (ValueError,KeyError):
        try:return int(t['lanes:forward'])+int(t['lanes:backward'])
        except (ValueError,KeyError):return 1 if t.get('oneway') in ('yes','1','-1') else 2
def is_road(t):return t.get('highway','').removesuffix('_link') in CLASSES and t.get('access') not in ('private','no') and t.get('motor_vehicle')!='no'
def select(t,region):
    h=t.get('highway','');base=h.removesuffix('_link')
    if not is_road(t):return False
    if base in MAIN or h.endswith('_link'):return True
    if any(match(t,n) for n in region['roads']):return True
    if base in ('tertiary','unclassified') and (t.get('name') or t.get('name:vi')) and lane_total(t)>=2:return True
    if base=='tertiary' and (t.get('bridge') not in (None,'no') or t.get('tunnel') not in (None,'no')):return True
    return False
def extract(pbf,out):
    import osmium
    # Collect only ways intersecting the four buffered AOIs; keep full original refs
    # for restrictions and avoid cuts across interchanges. No geospatial query to network.
    allways={k:{} for k in REGIONS};node_tags={};rels=[]
    class Scan(osmium.SimpleHandler):
        def node(self,n):
            if not n.location.valid():return
            lon,lat=n.location.lon,n.location.lat
            if any(b[0]-.025<=lon<=b[2]+.025 and b[1]-.025<=lat<=b[3]+.025 for b in (r['bbox'] for r in REGIONS.values())) and len(n.tags):
                node_tags[n.id]={t.k:t.v for t in n.tags}
        def way(self,w):
            tags={t.k:t.v for t in w.tags}
            if not is_road(tags):return
            try:coords=[(n.ref,n.lon,n.lat) for n in w.nodes]
            except osmium.InvalidLocationError:return
            if len(coords)<2:return
            xy=[x[1:] for x in coords]
            minx,miny=min(x[0] for x in xy),min(x[1] for x in xy);maxx,maxy=max(x[0] for x in xy),max(x[1] for x in xy)
            for key,region in REGIONS.items():
                a,b,c,d=region['bbox']
                if maxx<a or minx>c or maxy<b or miny>d:continue
                if intersects(xy,region['bbox']):
                    allways[key][w.id]={'id':w.id,'nodes':coords,'tags':tags}
        def relation(self,r):
            tags={t.k:t.v for t in r.tags}
            if tags.get('type')=='restriction':
                members=[(m.type,m.ref,m.role) for m in r.members]
                if any(m[0]=='w' and any(m[1] in w for w in allways.values()) for m in members):rels.append({'id':r.id,'members':members,'tags':tags})
    Scan().apply_file(str(pbf),locations=True,idx='flex_mem')
    result={}
    for key,region in REGIONS.items():
        candidates=allways[key];kept={i:w for i,w in candidates.items() if select(w['tags'],region)}
        need(kept,key+' no roads selected')
        # Short essential connectors only, joining selected roads at both ends;
        # never retain the whole residential network to join components.
        used={n[0] for w in kept.values() for n in w['nodes']}
        connectors=[]
        for i,w in candidates.items():
            if i in kept:continue
            ns=w['nodes']
            if ns[0][0] in used and ns[-1][0] in used and ns[0][0]!=ns[-1][0] and w['tags'].get('highway') in ('tertiary','unclassified','residential') and len(ns)<=12:
                # length approximation in metres; only short functional connectors.
                length=sum(math.hypot((b[1]-a[1])*106900,(b[2]-a[2])*110900) for a,b in zip(ns,ns[1:]))
                if length<=90:kept[i]=w;connectors.append(i)
        selected_nodes={n[0] for w in kept.values() for n in w['nodes']}
        # If a restriction's via way is the missing connector, preserve the actual way,
        # otherwise an omitted movement is not synthesized.
        retained=[];omitted=[]
        for r in rels:
            ws=[i for typ,i,role in r['members'] if typ=='w']
            ends=[i for typ,i,role in r['members'] if typ=='w' and role in ('from','to')]
            if not any(i in kept for i in ends):continue
            if all(i in kept or (role=='via' and i in candidates) for typ,i,role in r['members'] if typ=='w') and all(i in selected_nodes for typ,i,role in r['members'] if typ=='n'):
                for typ,i,role in r['members']:
                    if typ=='w' and i not in kept:kept[i]=candidates[i];connectors.append(i)
                retained.append(r)
            else:omitted.append(r['id'])
        coverage={n:[i for i,w in kept.items() if match(w['tags'],n)] for n in region['roads']}
        need(all(coverage.values()),f'{key}: missing mandatory named road(s): {[n for n,x in coverage.items() if not x]}')
        if key=='m04':
            need(any(w['tags']['highway'].startswith('motorway') for w in kept.values()),'m04 missing motorway')
            need(any(match(w['tags'],'14B') for w in kept.values()),'m04 missing QL14B')
        nodes={i:{'lon':x,'lat':y,'tags':node_tags.get(i,{})} for w in kept.values() for i,x,y in w['nodes']}
        payload={'map':key,'map_id':region['id'],'nodes':{str(i):v for i,v in nodes.items()},'ways':list(kept.values()),'restrictions':retained,'report':{'selected_ways':len(kept),'candidate_ways':len(candidates),'excluded_ways':len(candidates)-len(kept),'essential_connectors':connectors,'restrictions_retained':len(retained),'restrictions_outside_or_excluded':omitted,'named_roads':coverage}}
        folder=out/key;folder.mkdir(parents=True,exist_ok=True);write(folder/'source.json',payload);result[key]=payload['report']
    return result
def export_osm(source,path,heights,shapes):
    r=ET.Element('osm',version='0.6',generator='ReFlux Road Compiler')
    nodes=source['nodes']
    for id,n in nodes.items():
        attrs={'id':id,'lon':str(n['lon']),'lat':str(n['lat']),'version':'1'}
        e=ET.SubElement(r,'node',attrs)
        tags={**n['tags'],'ele':f'{heights[int(id)]:.5f}'}
        for k,v in tags.items():ET.SubElement(e,'tag',k=k,v=v)
    # Synthetic geometry points inserted only between original refs; IDs of all
    # junctions and turn-restriction members remain unchanged.
    new=-1
    way_elements=[]
    for w in source['ways']:
        e=ET.Element('way',id=str(w['id']),version='1');way_elements.append(e)
        refs=shapes[w['id']]
        for ref,lon,lat,z in refs:
            if ref is None:
                ref=new;new-=1
                n=ET.SubElement(r,'node',id=str(ref),lon=f'{lon:.10f}',lat=f'{lat:.10f}',version='1')
                ET.SubElement(n,'tag',k='ele',v=f'{z:.5f}')
            ET.SubElement(e,'nd',ref=str(ref))
        for k,v in w['tags'].items():ET.SubElement(e,'tag',k=k,v=v)
    r.extend(way_elements)
    for rel in source['restrictions']:
        e=ET.SubElement(r,'relation',id=str(rel['id']),version='1')
        for t,ref,role in rel['members']:ET.SubElement(e,'member',type={'n':'node','w':'way','r':'relation'}[t],ref=str(ref),role=role)
        for k,v in rel['tags'].items():ET.SubElement(e,'tag',k=k,v=v)
    ET.ElementTree(r).write(path,encoding='utf-8',xml_declaration=True)
