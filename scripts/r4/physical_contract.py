"""Create a physical contract from reviewed GIS features, not road-class defaults.
All geometry inputs are WGS84 lon/lat + surveyed z (metres) on one vertical datum.
Supports explicit per-edge lane polygons/centre lines and independent road polygons.
Contract is a candidate until real native and source review gates succeed.
"""
from pathlib import Path
import json, math, hashlib, argparse, statistics, collections
from shapely.geometry import shape, LineString, Point
from shapely.geometry.polygon import orient
from shapely.ops import transform
from pyproj import Transformer
T=Transformer.from_crs(4326,32649,always_xy=True).transform
MAPS=('m01','m02','m03','m04')
CLASSES={'passenger','motorcycle','truck','bus'}
def req(b,m):
 if not b:raise ValueError(m)
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def write(p,v):
 p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf-8')
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def coords3(seq):
 req(len(seq)>=2 and all(len(x)==3 and all(type(v) in (int,float) and math.isfinite(v) for v in x) and -180<=x[0]<=180 and -90<=x[1]<=90 for x in seq),'expected valid XYZ lon/lat/elevation');return seq
def metric(g):return transform(T,shape(g))
def valid_poly(g):
 p=metric(g);req(p.geom_type=='Polygon' and p.is_valid and not p.is_empty and p.area>0,'invalid or non-simple polygon');return p

def measure_width(center,polygon,centered=True):
 """Intersect lane polygon with the local normal at five interior stations.
 Reject fragmented sections, off-centre measurements and variable width rather than flattening them.
 """
 req(center.length>0,'zero lane length');ws=[]
 for f in (.15,.325,.5,.675,.85):
  d=f*center.length;p=center.interpolate(d);h=min(.5,center.length*.02);a=center.interpolate(d-h);b=center.interpolate(d+h);dx=b.x-a.x;dy=b.y-a.y;n=math.hypot(dx,dy);req(n>0,'invalid lane tangent');nx,ny=-dy/n,dx/n
  chord=LineString([(p.x-50*nx,p.y-50*ny),(p.x+50*nx,p.y+50*ny)]);cut=polygon.intersection(chord)
  req(cut.geom_type=='LineString' and cut.distance(p)<.02 and cut.length>0 and cut.length<30,'ambiguous lane cross section')
  if centered:req(abs(cut.boundary.geoms[0].distance(p)-cut.boundary.geoms[1].distance(p))<=.5,'centre line not centered in lane polygon')
  ws.append(cut.length)
 w=statistics.median(ws);req(max(ws)-min(ws)<=max(.3,.1*w),'variable lane width: segment at measured change');return w,ws

def verified_source(p,registry):
 ids=p.get('sources');req(isinstance(ids,list) and ids and len(ids)==len(set(ids)),'missing/duplicate source references');req(all(s in registry for s in ids),'unknown source ID');return ids

def source_registry(folder):
 """Verify local evidence bytes and declared permitted use; never infer accuracy from file hash."""
 root=Path(folder).resolve();reg=read(root/'sources.json');req(isinstance(reg,dict) and reg,'missing evidence registry')
 for k,v in reg.items():
  p=(root/v['file']).resolve();req(p.is_relative_to(root) and p.is_file(),'missing/escaped source '+k)
  req(sha(p)==v['sha256'],'source checksum mismatch '+k)
  req(v.get('license') and v.get('observed_at') and v.get('lineage') and v.get('vertical_datum'),'missing provenance '+k)
  req(v.get('review_status')=='APPROVED' and v.get('reviewer') and v.get('method') in ('SURVEY','ORTHOPHOTO_MEASUREMENT','AS_BUILT','AUTHORITY_GIS','FIELD_OBSERVATION','DOCUMENTED_RULE'),'unapproved source '+k)
 return reg

def build(g,review,registry,graph_sha):
 """Explicit references may cover multiple edges only when per-edge geometry is supplied.
 This validates geometry and contracts; human source approval must be independent of generation.
 """
 edges=g['edges'];nodes=g['nodes'];out={};seen=set();nrows={};mov=[];jrows={};groups=collections.defaultdict(list)
 req(review.get('coordinate_reference')=='EPSG:4326+Z_METRES','CRS mismatch');datum=review.get('vertical_datum');req(datum and all(r['vertical_datum']==datum for r in registry.values()),'inconsistent vertical datum')
 for p in review['nodes']:
  k=p['node_id'];req(k in nodes and k not in nrows,'unknown/duplicate node '+k);src=verified_source(p,registry);xyz=p['xyz'];coords3([xyz,xyz]);req(Point(T(*xyz[:2])).distance(Point(T(*nodes[k])))<=5,'node too far from source graph '+k)
  nrows[k]={'xyz':xyz,'sources':src,'type':p['type']};req(p['type'] in ('priority','traffic_light','right_before_left','allway_stop','zipper','dead_end'),'unknown junction type')
  if p.get('polygon'):
   poly=valid_poly(p['polygon']);req(poly.buffer(2).covers(Point(T(*xyz[:2]))),'junction polygon detached '+k);ring=list(orient(shape(p['polygon']),sign=1).exterior.coords);coords3(ring);jrows[k]={'polygon':p['polygon'],'shape_llz':ring[:-1],'sources':src}
 req(set(nrows)==set(nodes),'incomplete node inventory')
 for p in review['carriageways']:
  k=p['edge_id'];req(k in edges and k not in out,'unknown/duplicate carriageway '+k);e=edges[k];src=verified_source(p,registry);req(p['level']==e['level'],'incorrect road level '+k)
  axis=p['shape_llz'];coords3(axis);axisline=LineString([T(*q[:2]) for q in axis]);ref=LineString(e['xy']);req(axisline.length>0 and axisline.hausdorff_distance(ref)<=10,'edge axis inconsistent with source graph '+k)
  for q,node in zip((axis[0],axis[-1]),(e['from'],e['to'])):
   v=nrows[node]['xyz'];req(Point(T(*q[:2])).distance(Point(T(*v[:2])))<=5 and abs(q[2]-v[2])<=.5,'edge/node endpoint or z mismatch '+k)
  poly=valid_poly(p['polygon']);req(poly.buffer(.15).covers(axisline),'axis outside carriageway '+k)
  req(type(p['carriageway_width_m']) in (int,float) and math.isfinite(p['carriageway_width_m']) and p['carriageway_width_m']>0,'invalid physical width '+k)
  measured, samples=measure_width(axisline,poly,centered=False);req(abs(measured-p['carriageway_width_m'])<=.2,'declared carriageway differs from polygon '+k)
  out[k]={'sources':src,'geometry_status':'EVIDENCE_RECONCILED','carriageway_width_m':p['carriageway_width_m'],'shape_llz':axis,'polygon':p['polygon'],'level':p['level'],'lanes':[],'measured_width_samples_m':samples}
 req(set(out)==set(edges),'incomplete carriageway inventory')
 for p in review['lanes']:
  k=p['edge_id'];i=p['index'];req(k in out and type(i)==int and i>=0 and (k,i) not in seen,'invalid/duplicate lane');seen.add((k,i));src=verified_source(p,registry);req(p['level']==out[k]['level'],'lane level mismatch '+k);line=p['shape_llz'];coords3(line);l=LineString([T(*q[:2]) for q in line]);axis=LineString([T(*q[:2]) for q in out[k]['shape_llz']]);poly=valid_poly(p['polygon']);road=valid_poly(out[k]['polygon']);req(road.buffer(.15).covers(poly),'lane polygon outside carriageway '+k);req(poly.buffer(.05).covers(l),'lane centre outside polygon '+k)
  req(axis.project(Point(l.coords[0]))<axis.project(Point(l.coords[-1])),'lane reversed '+k);req(set(p['classes']) and set(p['classes'])<=set(edges[k]['classes']) and len(p['classes'])==len(set(p['classes'])),'lane rights conflict '+k)
  # Match lane elevations against the measured carriageway axis at projected stations.
  import numpy as np
  ax=out[k]['shape_llz'];ad=[0.]
  for aa,bb in zip(ax,ax[1:]):ad.append(ad[-1]+math.dist(T(*aa[:2]),T(*bb[:2])))
  for q in line:req(abs(q[2]-float(np.interp(axis.project(Point(T(*q[:2]))),ad,[v[2] for v in ax])))<=.5,'lane elevation differs from carriageway '+k)
  w,ws=measure_width(l,poly);groups[k].append((i,poly,{'width_m':round(w,4),'classes':p['classes'],'shape_llz':line,'polygon':p['polygon'],'sources':src,'measured_width_samples_m':ws}))
 for k,row in out.items():
  ls=sorted(groups[k]);req(ls and [i for i,_,_ in ls]==list(range(len(ls))),'missing lane or index gap '+k)
  for i,pa,la in ls:
   for j,pb,lb in ls[i+1:]:req(pa.intersection(pb).area<=.05,'overlapping lane polygons '+k)
  row['lanes']=[v for _,_,v in ls];req(sum(x['width_m'] for x in row['lanes'])<=row['carriageway_width_m']+.001,'lane widths exceed carriageway '+k);req(set().union(*(set(x['classes']) for x in row['lanes']))==set(edges[k]['classes']),'edge permissions differ '+k)
  # Right-to-left ordering for SUMO; compare signed offsets at common axis station.
  axis=LineString([T(*q[:2]) for q in row['shape_llz']]);a=axis.interpolate(.49,normalized=True);b=axis.interpolate(.51,normalized=True);mid=axis.interpolate(.5,normalized=True);dx=b.x-a.x;dy=b.y-a.y
  offsets=[]
  for l in row['lanes']:
   line=LineString([T(*q[:2]) for q in l['shape_llz']]);p=line.interpolate(line.project(mid));offsets.append(dx*(p.y-mid.y)-dy*(p.x-mid.x))
  req(all(a<b for a,b in zip(offsets,offsets[1:])),'SUMO lane index not right-to-left '+k)
 seen=set();got=set();expected={(a,b,c) for a,bs in g['adjacency'].items() for b in bs for c in set(edges[a]['classes'])&set(edges[b]['classes'])}
 for p in review['connections']:
  a,b,i,j=p['from'],p['to'],p['from_lane'],p['to_lane'];req(a in edges and b in g['adjacency'][a] and edges[a]['to']==edges[b]['from'],'unsupported movement');req(type(i)==int and type(j)==int and 0<=i<len(out[a]['lanes']) and 0<=j<len(out[b]['lanes']),'invalid connection lane');req((a,b,i,j) not in seen,'duplicate connection');seen.add((a,b,i,j));cs=set(p['classes']);req(cs and cs<=set(out[a]['lanes'][i]['classes'])&set(out[b]['lanes'][j]['classes']),'movement rights conflict');src=verified_source(p,registry);line=p['shape_llz'];coords3(line);node=edges[a]['to'];req(edges[a]['level']==edges[b]['level'] or p.get('verified_level_transition') is True,'unverified cross-level movement');req(node in jrows,'missing measured junction polygon '+node)
  req(valid_poly(jrows[node]['polygon']).buffer(.2).covers(LineString([T(*q[:2]) for q in line])),'movement outside junction '+node)
  for q,l in [(line[0],out[a]['lanes'][i]['shape_llz'][-1]),(line[-1],out[b]['lanes'][j]['shape_llz'][0])]:req(Point(T(*q[:2])).distance(Point(T(*l[:2])))<=.5 and abs(q[2]-l[2])<=.5,'movement geometry disconnected')
  got.update((a,b,c) for c in cs);mov.append(dict(p,sources=src))
 req(got==expected,'movement set conflicts with source graph; reconcile source before compiling')
 return {'source_graph_sha256':graph_sha,'vertical_datum':datum,'edges':out,'nodes':nrows,'junctions':jrows,'connections':mov,'source_registry':registry,'status':'REVIEWED_GIS_CONTRACT_CANDIDATE'}

def main():
 a=argparse.ArgumentParser();a.add_argument('--graphs',type=Path,required=True);a.add_argument('--reviewed',type=Path,required=True);a.add_argument('--out',type=Path,required=True);x=a.parse_args();registry=source_registry(x.reviewed);contracts={}
 for m in MAPS:
  g=x.graphs/m/'source_graph.json';contracts[m]=build(read(g),read(x.reviewed/(m+'.json')),registry,sha(g))
 for m,c in contracts.items():write(x.out/(m+'.json'),c)
 print('Four reviewed GIS contracts created; native and external accuracy acceptance pending.')
if __name__=='__main__':main()
