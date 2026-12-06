"""SUMO PlainXML writer for measured GIS contracts, not guessed junctions or lanes.
Native readback is mandatory; no product installation here.
"""
from pathlib import Path
import math, os, xml.etree.ElementTree as ET
from shapely.geometry import LineString, Polygon, Point
from pyproj import Transformer
from physical_contract import req
T=Transformer.from_crs(4326,32649,always_xy=True).transform
PROJ='+proj=utm +zone=49 +datum=WGS84 +units=m +no_defs'
CLASSES=('passenger','motorcycle','truck','bus')
PRIORITY={'motorway':6,'trunk':5,'primary':4,'secondary':3,'tertiary':2,'unclassified':1,'residential':1,'living_street':1,'service':0}
def shp(seq):return ' '.join(','.join(f'{v:.9f}' for v in p) for p in seq)
def dump(p,r):ET.indent(r);ET.ElementTree(r).write(p,encoding='utf-8',xml_declaration=True)
def write_plain(g,contract,features,out):
 from compile_network import require_contract
 require_contract(g.raw,contract)
 out=Path(out);out.mkdir(parents=True,exist_ok=True);ns=ET.Element('nodes');es=ET.Element('edges');cs=ET.Element('connections')
 for k,p in sorted(contract['nodes'].items()):
  a,b,c=p['xyz'];v={'id':k,'x':str(a),'y':str(b),'z':str(c),'type':p['type']}
  if k in contract['junctions']:v['shape']=shp(contract['junctions'][k]['shape_llz'])
  ET.SubElement(ns,'node',**v)
 for k,e in sorted(g.E.items()):
  row=contract['edges'][k];lanes=row['lanes'];el=ET.SubElement(es,'edge',id=k,**{'from':e['from'],'to':e['to'],'numLanes':str(len(lanes)),'speed':str(e['speed']),'priority':str(PRIORITY[e['class']]+1),'shape':shp(row['shape_llz']),'spreadType':'center','allow':' '.join(e['classes']),'name':e['name'] or k})
  for i,l in enumerate(lanes):ET.SubElement(el,'lane',index=str(i),width=str(l['width_m']),allow=' '.join(l['classes']),shape=shp(l['shape_llz']))
  for key,val in [('reflux.segment',e['segment']),('reflux.level',e['level']),('reflux.lane_model','R4_REVIEWED_GIS')]:ET.SubElement(el,'param',key=key,value=str(val))
 for x in contract['connections']:ET.SubElement(cs,'connection',**{'from':x['from'],'to':x['to'],'fromLane':str(x['from_lane']),'toLane':str(x['to_lane']),'allow':' '.join(x['classes']),'shape':shp(x['shape_llz'])})
 for k,v in g.G.items():
  if not v:ET.SubElement(cs,'connection',**{'from':k})
 for name,r in [('nodes.nod.xml',ns),('edges.edg.xml',es),('connections.con.xml',cs)]:dump(out/name,r)

def readback(root,contract):
 """Compare georeferenced native geometry, rights and widths to contract.
 Native lane trimming may move endpoints; a mismatch is not auto-accepted.
 """
 def allows(l,c):return (l.get("allow") is None or c in l.get("allow","").split() or "all" in l.get("allow","").split()) and not {c,"all"}&set(l.get("disallow","").split())
 loc=root.find('location');req(loc is not None,'missing native projection');off=tuple(map(float,loc.get('netOffset').split(',')));req(len(off)==2,'unsupported offset')
 native_crs=loc.get('projParameter');req(native_crs not in (None,'!','-','.'),'native network lacks georeferencing');tr=Transformer.from_crs(native_crs,32649,always_xy=True)
 def metric_native(seq):
  p=[tuple(map(float,q.split(','))) for q in seq.split()];return [( *tr.transform(q[0]-off[0],q[1]-off[1]), q[2] if len(q)>2 else 0.) for q in p]
 def metric_contract(seq):return [(*T(*q[:2]),q[2]) for q in seq]
 def compare(p,q,label,tol=.5):
  a=LineString([x[:2] for x in p]);b=LineString([x[:2] for x in q]);req(a.hausdorff_distance(b)<=tol,'native shape drift '+label)
  # Interpolate z along the closest XY position, avoiding equal-fraction errors.
  import numpy as np
  for arr,other,line in [(p,q,b),(q,p,a)]:
   d=[0.]
   for i,j in zip(other,other[1:]):d.append(d[-1]+math.dist(i[:2],j[:2]))
   for xyz in arr:
    z=float(np.interp(line.project(Point(xyz[:2])),d,[v[2] for v in other]));req(abs(z-xyz[2])<=.5,'native elevation drift '+label)
 E={e.get('id'):e for e in root.findall('edge') if not e.get('id').startswith(':') and e.get('function','normal')=='normal'};req(set(E)==set(contract['edges']),'native edge inventory mismatch')
 for k,e in E.items():
  ls=e.findall('lane');wanted=contract['edges'][k]['lanes'];req(len(ls)==len(wanted),'native lane count changed '+k)
  for i,(l,w) in enumerate(zip(ls,wanted)):
   req(abs(float(l.get('width'))-w['width_m'])<=.001 and {c for c in CLASSES if allows(l,c)}==set(w['classes']),'native lane width/rights changed '+k)
   compare(metric_native(l.get('shape')),metric_contract(w['shape_llz']),k+'_'+str(i))
 J={j.get('id'):j for j in root.findall('junction')}
 for k,j in contract['junctions'].items():
  req(k in J and J[k].get('shape'),'native junction polygon absent '+k)
  a=Polygon([p[:2] for p in metric_native(J[k].get('shape'))]);b=Polygon([p[:2] for p in metric_contract(j['shape_llz'])]);req(a.is_valid and b.is_valid and a.hausdorff_distance(b)<=.5 and a.intersection(b).area/max(a.union(b).area,1e-9)>=.95,'native junction changed '+k)
 # Native connections and locked ODs are checked by native_stage.native_connections.
 return E

def native_compile(g,contract,features,out,sumo_home):
 from native_core import run,xml
 out=Path(out);exe=Path(sumo_home)/'bin'/('netconvert.exe' if os.name=='nt' else 'netconvert')
 write_plain(g,contract,features,out)
 run([exe,'--node-files',out/'nodes.nod.xml','--edge-files',out/'edges.edg.xml','--connection-files',out/'connections.con.xml','--output-file',out/'network.net.xml','--proj',PROJ,'--junctions.join','false','--geometry.remove','false','--no-turnarounds','true','--no-turnarounds.tls','true','--precision','6','--precision.geo','9','--output.street-names','true','--xml-validation','never'],out/'netconvert.log',timeout=180)
 return readback(xml(out/'network.net.xml','net'),contract)
