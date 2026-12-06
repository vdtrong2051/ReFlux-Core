"""MR-B2 native candidate compiler. Source graph remains immutable. No old PBF."""
from pathlib import Path
from collections import defaultdict, Counter
import json, math, hashlib, re, heapq, xml.etree.ElementTree as ET, shutil, time, subprocess, sys, csv
from shapely.geometry import LineString, Point
from shapely.strtree import STRtree
from pyproj import Transformer, CRS
ROOT=Path(__file__).resolve().parent
MAPS={'m01':'dn-urban-arterial','m02':'dn-hoaxuan-construction','m03':'dn-hanriver-event','m04':'dn-tuyloan-incident'}
CLASSES=('passenger','motorcycle','truck','bus')
PRIORITY={'motorway':6,'trunk':5,'primary':4,'secondary':3,'tertiary':2,'unclassified':1,'residential':1,'living_street':1,'service':0}
PROJ='+proj=utm +zone=49 +datum=WGS84 +units=m +no_defs'
T=Transformer.from_crs(4326,32649,always_xy=True)
TYPE_ID={'passenger':'car','motorcycle':'motorcycle','truck':'truck','bus':'bus'}
TYPES={'car':dict(vClass='passenger',length='4.5',width='1.8',height='1.5',minGap='2.5',accel='2.6',decel='4.5',maxSpeed='27.78'), 'motorcycle':dict(vClass='motorcycle',length='2.1',width='.8',height='1.35',minGap='1.2',accel='3',decel='5',maxSpeed='16.67'), 'truck':dict(vClass='truck',length='8.5',width='2.5',height='3.3',minGap='3',accel='1.2',decel='4',maxSpeed='22.22'), 'bus':dict(vClass='bus',length='10',width='2.5',height='3.2',minGap='3',accel='1.3',decel='4',maxSpeed='19.44')}
for v in TYPES.values(): v.update(sigma='0',speedFactor='1',speedDev='0',tau='1.0')
def req(b,m):
 if not b: raise ValueError(m)
def read(p): return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def write(p,v): Path(p).parent.mkdir(parents=True,exist_ok=True);Path(p).write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def xml(p,tag=None):
 raw=Path(p).read_bytes();req(b'<!DOCTYPE' not in raw.upper() and b'<!ENTITY' not in raw.upper(),'unsafe XML');r=ET.fromstring(raw);req(tag is None or r.tag==tag,'XML root '+str(p));return r
def dump(p,r): Path(p).parent.mkdir(parents=True,exist_ok=True);ET.indent(r);ET.ElementTree(r).write(p,encoding='utf-8',xml_declaration=True)
def allows(l,c): return (l.get('allow') is None or c in l.get('allow','').split() or 'all' in l.get('allow','').split()) and not {c,'all'}&set(l.get('disallow','').split())
def way(k): return k.lstrip('-').split('#',1)[0]
def clean(seq,tol=1e-9):
 out=[]
 for p in seq:
  q=tuple(map(float,p[:2]));req(all(math.isfinite(v) for v in q),'nonfinite position')
  if not out or math.dist(out[-1],q)>tol:out.append(q)
 req(len(out)>=2,'degenerate geometry');return out
def shape(points,prec=9):return ' '.join(','.join(f'{v:.{prec}f}' for v in q) for q in points)
def coords(s):return [tuple(map(float,x.split(','))) for x in s.split()]
def types_root(types=TYPES):
 r=ET.Element('routes')
 for k,v in types.items():ET.SubElement(r,'vType',id=k,**v)
 return r
def run(cmd,log,timeout=180,check=True):
 cmd=list(map(str,cmd));t=time.perf_counter();log=Path(log);log.parent.mkdir(parents=True,exist_ok=True)
 with log.open('w',encoding='utf-8') as f:
  f.write('COMMAND '+json.dumps(cmd)+'\n');f.flush()
  proc=subprocess.Popen(cmd,stdout=f,stderr=subprocess.STDOUT)
  try:rc=proc.wait(timeout=timeout)
  except subprocess.TimeoutExpired:
   if sys.platform=='win32':
    subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],stdout=f,stderr=subprocess.STDOUT,timeout=15,check=False)
   else:proc.kill()
   proc.wait(timeout=15);rc=124
 receipt={'command':cmd,'exit_code':rc,'seconds':round(time.perf_counter()-t,3),'log_sha256':sha(log)};write(log.with_suffix(log.suffix+'.json'),receipt)
 if check:req(rc==0,f'command failed {rc}: {log}')
 return receipt
class Guard:
 """Source transition history. Keep segment traversal state, do not ban terminal pair."""
 def __init__(self,rules):
  self.patterns=[];self.starts=defaultdict(list)
  for r in rules:
   cur=r['start'];pat=[]
   for i,(c,s) in enumerate(r['sequence']):pat.append((cur,r['heading'] if i==0 else None,c,s,r['final_heading'] if i==len(r['sequence'])-1 else None));cur=s
   if pat:self.starts[pat[0][0]].append(len(self.patterns));self.patterns.append(pat)
 def advance(self,state,a,b):
  if a['segment']==b['segment'] and a['heading']==b['heading']:return state
  t=(a['segment'],a['heading'],a['to'],b['segment'],b['heading']);active=[]
  for i,k in list(state)+[(i,0) for i in self.starts.get(t[0],[])]:
   p=self.patterns[i];pred=p[k]
   if all(x is None or x==y for x,y in zip(pred,t)):
    if k+1==len(p):return None
    active.append((i,k+1))
  return tuple(sorted(set(active)))
class Graph:
 def __init__(self,g):
  self.raw=g;self.E=g['edges'];self.G=g['adjacency'];self.R=Guard(g['rules']);self.lines={k:LineString(clean(e['xy'])) for k,e in self.E.items()};self.byway=defaultdict(list);self.keys=sorted(self.E);self.tree=STRtree([self.lines[k] for k in self.keys]);self.cache={}
  for k,e in self.E.items():
   for w in e['ways']: self.byway[w].append(k)
 def legal(self,c,p,ban=frozenset()):
  if not p or any(k not in self.E or c not in self.E[k]['classes'] or k in ban for k in p):return False
  state=()
  for a,b in zip(p,p[1:]):
   if b not in self.G.get(a,[]):return False
   state=self.R.advance(state,self.E[a],self.E[b])
   if state is None:return False
  return True
 def path(self,c,a,b,ban=frozenset()):
  key=(c,a,b,ban)
  if key in self.cache:return self.cache[key]
  if any(k not in self.E or k in ban or c not in self.E[k]['classes'] for k in (a,b)):return None
  target=self.E[b]['xy'][-1];start=(a,());d={start:self.E[a]['length']};prev={};h=[(d[start]+math.dist(self.E[a]['xy'][-1],target),d[start],start)]
  while h:
   _,v,s=heapq.heappop(h)
   if v!=d[s]:continue
   u,st=s
   if u==b:
    p=[]
    while True:
     p.append(s[0])
     if s not in prev:break
     s=prev[s]
    self.cache[key]=p[::-1];return self.cache[key]
   for q in self.G.get(u,[]):
    if q in ban or c not in self.E[q]['classes']:continue
    st1=self.R.advance(st,self.E[u],self.E[q])
    if st1 is None:continue
    ns=(q,st1);cost=v+self.E[q]['length']
    if cost<d.get(ns,float('inf')):d[ns]=cost;prev[ns]=s;heapq.heappush(h,(cost+math.dist(self.E[q]['xy'][-1],target),cost,ns))
  self.cache[key]=None;return None

def tangent(line,at):
 a=line.interpolate(max(0,at-3));b=line.interpolate(min(line.length,at+3));return (b.x-a.x,b.y-a.y)
def cosine(a,b):
 den=math.hypot(*a)*math.hypot(*b);return (a[0]*b[0]+a[1]*b[1])/den if den else -1
class OldNet:
 """Only historical scenario model, not current geographic truth."""
 def __init__(self,p):
  self.path=Path(p);self.net=xml(p,'net');loc=self.net.find('location');req(loc is not None,'R2 georeference missing');self.offset=tuple(map(float,loc.get('netOffset').split(',')));self.transform=Transformer.from_crs(CRS.from_user_input(loc.get('projParameter')),32649,always_xy=True);self.edges={};self.lanes={};self.lines={};self.byway=defaultdict(list)
  for e in self.net.findall('edge'):
   k=e.get('id');ls=e.findall('lane')
   if k.startswith(':') or e.get('function','normal')!='normal' or not ls:continue
   self.edges[k]=e;self.byway[way(k)].append(k)
   for l in ls:
    self.lanes[l.get('id')]=(k,l)
   self.lines[k]=self.line(ls[len(ls)//2])
 def line(self,l):return LineString(clean([self.transform.transform(p[0]-self.offset[0],p[1]-self.offset[1]) for p in coords(l.get('shape'))]))
 def lane(self,k,index):return self.edges[k].findall('lane')[index]

def overlap(a,b,maxdist=15.):
 # fraction of a close to b and consistently oriented, evaluated at 9 points
 hits=0;dist=[]
 for i in range(9):
  pos=a.length*(i+.5)/9;p=a.interpolate(pos);s=b.project(p);d=p.distance(b);dist.append(d)
  if d<=maxdist and cosine(tangent(a,pos),tangent(b,s))>=.65:hits+=1
 return hits/9,sum(dist)/9

def tls_candidates(graph,features):
 indeg=defaultdict(set);outdeg=defaultdict(set)
 for k,e in graph.E.items():indeg[e['to']].add(e['segment']);outdeg[e['from']].add(e['segment'])
 eligible=sorted(n for n in graph.raw['nodes'] if len(indeg[n]|outdeg[n])>=3 and len(indeg[n])>=2 and len(outdeg[n])>=2)
 if not eligible:return {}
 points=[Point(T.transform(*graph.raw['nodes'][n])) for n in eligible];tree=STRtree(points);out=defaultdict(list)
 for f in features:
  tags=f['properties'].get('tags',{})
  if tags.get('highway')!='traffic_signals' or f['geometry']['type']!='Point':continue
  p=Point(T.transform(*f['geometry']['coordinates']));idx=tree.query(p,predicate='dwithin',distance=3.0)
  if len(idx)==1:out[eligible[int(idx[0])]].append(f['id'])
 return dict(out)

def native_path_ok(graph,E,pairs,c,p,start_lane=None):
 if not graph.legal(c,p) or any(k not in E for k in p):return False
 if start_lane is not None and (start_lane>=len(E[p[0]].findall('lane')) or not allows(E[p[0]].findall('lane')[start_lane],c)):return False
 lanes={start_lane} if start_lane is not None else {i for i,l in enumerate(E[p[0]].findall('lane')) if allows(l,c)}
 for a,b in zip(p,p[1:]):
  lanes={j for i,j in pairs.get((a,b,c),[]) if i in lanes}
  if not lanes:return False
 return bool(lanes)

def make_probe_routes(graph,output):
 r=types_root();forrows=[]
 for i,od in enumerate(graph.raw['locked_od']):
  req(graph.legal(od['class'],od['path']),'source locked path illegal');v=ET.SubElement(r,'vehicle',id=f'locked{i:04d}',type=TYPE_ID[od['class']],depart=f'{i*.1:.1f}',departLane='best');ET.SubElement(v,'route',edges=' '.join(od['path']));forrows.append(od)
 dump(output,r);return forrows
