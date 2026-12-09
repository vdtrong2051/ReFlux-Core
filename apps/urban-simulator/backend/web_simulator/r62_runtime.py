"""R6.2 live adapter. SUMO owns movement; verified R6.1-U binding owns display geometry.
Unbound vehicles are counted and explicitly reported, not invented or snapped to a road.
No source or static map writes. This is not a physical debt acceptance certificate.
"""
from __future__ import annotations
from pathlib import Path
from collections import Counter
from concurrent.futures import Future
import hashlib, json, math, os, queue, shutil, sys, threading, time, uuid, xml.etree.ElementTree as ET, gzip
import numpy as np
from pyproj import Transformer

MAPS=('m01','m02','m03','m04')
PROFILES=('low','normal','peak','saturated')
VERIFIED={'SOURCE_SURFACE_PASS','INTERNAL_SURFACE_PASS','UNIFIED_SURFACE_PASS','UNIFIED_INTERNAL_SURFACE_PASS','EXPORTED_MESH_SAMPLE_PASS'}
GEO=Transformer.from_crs(32649,4326,always_xy=True)

def read(path): return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def sha(path):
 with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def verify(path,digest):
 if not Path(path).is_file() or sha(path)!=digest:raise ValueError('Input checksum mismatch: '+str(path))

class LaneCurve:
 def __init__(self,row):
  self.points=np.asarray(row['xyz_utm49n'],float); self.s=np.asarray(row['sumo_station_m'],float); self.length=float(row['length_m'])
  if self.points.ndim!=2 or self.points.shape!=(len(self.s),3) or len(self.s)<2 or not np.isfinite(self.points).all() or not np.isfinite(self.s).all() or not math.isfinite(self.length) or self.length<=0 or abs(self.s[0])>.05 or abs(self.s[-1]-self.length)>.05 or np.any(np.diff(self.s)<=1e-8):raise ValueError('Invalid lane station/shape')
  if np.any(np.linalg.norm(np.diff(self.points[:,:2],axis=0),axis=1)<1e-8):raise ValueError('Degenerate lane tangent')
 def pose(self,front,length):
  front=float(front);length=float(length)
  if not math.isfinite(front) or not math.isfinite(length) or length<=0 or not -.05<=front<=self.length+.05:raise ValueError('Station outside declared lane')
  # SUMO station is front bumper; interpolate centre by physical arc length,
  # not by assuming that physical metres == SUMO metres after reconciliation.
  front=float(np.clip(front,self.s[0],self.s[-1]));i=int(np.clip(np.searchsorted(self.s,front,side='right')-1,0,len(self.s)-2));a,b=self.points[i:i+2];f=a+(b-a)*(front-self.s[i])/(self.s[i+1]-self.s[i]);left=length/2.;j=i
  while j>=0:
   a=self.points[j];d=f-a;n=float(np.linalg.norm(d))
   if n>1e-9 and left<=n:
    p=f-d*(left/n);v=self.points[j+1]-a;break
   left-=n;f=a;j-=1
  else:
   v=self.points[1]-self.points[0];p=self.points[0]-v/np.linalg.norm(v)*left
  overhang=j<0;heading=math.degrees(math.atan2(v[0],v[1]))%360;pitch=math.degrees(math.atan2(v[2],math.hypot(v[0],v[1])))
  return p,heading,pitch,overhang

class Bindings:
 def __init__(self,rows,allow_sample=False):
  self.curves={};self.rejected=Counter();self.rows={}
  for row in rows:
   k=row['lane_id']
   if k in self.rows:raise ValueError('Duplicate lane: '+k)
   self.rows[k]=row
   status=row.get('status');qa=row.get('surface_qa',{})
   if status not in VERIFIED or (status=='EXPORTED_MESH_SAMPLE_PASS' and not allow_sample) or qa.get('failed')!=0:
    self.rejected[status or 'NO_STATUS']+=1;continue
   try:self.curves[k]=LaneCurve(row)
   except (KeyError,ValueError,TypeError):self.rejected['INVALID_VERIFIED_CURVE']+=1

def transitions(network):
 p=Path(network)
 with (gzip.open(p,'rb') if p.suffix=='.gz' else p.open('rb')) as f:root=ET.parse(f).getroot()
 index={(e.get('id'),l.get('index')):l.get('id') for e in root.findall('edge') for l in e.findall('lane')};pairs=set()
 for c in root.findall('connection'):
  a=index.get((c.get('from'),c.get('fromLane')));b=c.get('via') or index.get((c.get('to'),c.get('toLane')))
  if a and b:pairs.add((a,b))
 return pairs

class TransitionHistory:
 def __init__(self,allowed):self.allowed=allowed;self.last={};self.paths={}
 def update(self,records):
  seen=set()
  for v in records:
   k=v['id'];lane=v['lane'];seen.add(k);old=self.last.get(k)
   if old!=lane:self.paths[k]=([old]+self.paths.get(k,[]))[:8] if old and (old,lane) in self.allowed else []
   self.last[k]=lane
  for k in set(self.last)-seen:self.last.pop(k,None);self.paths.pop(k,None)

def supported_pose(bindings,curve,front,length,predecessors):
 p,h,pitch,overhang=curve.pose(front,length)
 if not overhang:return p,h,pitch,False
 rem=float(np.linalg.norm(p-curve.points[0]));start=curve.points[0]
 for k in predecessors:
  prev=bindings.curves.get(k)
  if prev is None:break
  end=prev.points[-1];gap=float(np.linalg.norm(end-start))
  if gap>.25:break
  if rem<=gap:
   v=start-end;pt=start-v*(rem/gap) if gap>1e-9 else start;return pt,h,pitch,False
  rem-=gap;p,h,pitch,overhang=prev.pose(prev.length,2*rem)
  if not overhang:return p,h,pitch,False
  rem=float(np.linalg.norm(p-prev.points[0]));start=prev.points[0]
 return p,h,pitch,True

def frame_from_records(bindings,records,signals,map_id,sim_time,tick,predecessors=None):
 records=list(records);out=[];missing=Counter();overhangs=0
 for v in records:
  lane=v['lane'];curve=bindings.curves.get(lane)
  if curve is None:missing[lane]+=1;continue
  try:
   p,h,pitch,overhang=supported_pose(bindings,curve,v['station'],v['length'],(predecessors or {}).get(v['id'],[]));
   if overhang:overhangs+=1;missing[lane]+=1;continue
   lon,lat=GEO.transform(float(p[0]),float(p[1]));z=float(p[2])
   if not all(map(math.isfinite,(lon,lat,z,h,pitch,float(v['speed'])))):raise ValueError('Nonfinite telemetry')
  except (ValueError,TypeError,OverflowError):missing[lane]+=1;continue
  out.append(dict(id=v['id'],lane=lane,position=[lon,lat,z],heading=h,pitch=pitch,type=v['type'],length=v['length'],width=v['width'],speed=v['speed'],front_station_m=v['station'],endpoint_overhang=overhang,quality='SAMPLED_SURFACE_BINDING_NOT_SWEPT_ENVELOPE'))
 return dict(map=map_id,simulation_ms=round(sim_time*1000),tick=tick,vehicle_count=len(records),vehicles=out,unrendered_count=sum(missing.values()),unrendered_lanes=dict(missing),endpoint_overhang_count=overhangs,signals=signals)

def signal_heads(poles):
 out=[]
 for p in poles:
  x,y,z=map(float,p['position_utm49n']);dx,dy=map(float,p['forward_xy']);n=math.hypot(dx,dy)
  if n<1e-9:raise ValueError('Invalid signal heading')
  dx/=n;dy/=n;links={}
  for l in p.get('signal_links',[]):
   idx=int(l['link_index']);links.setdefault(idx,[]).append(l)
  for i,(idx,ls) in enumerate(sorted(links.items())):
   # Direction-specific marker; never collapse protected turns into one green.
   lateral=(i-(len(links)-1)/2)*.26
   lon,lat=GEO.transform(x-dx*.22-dy*lateral,y-dy*.22+dx*lateral)
   out.append(dict(id=f"{p['pole_id']}:{idx}",pole_id=p['pole_id'],tls=p['tl_id'],index=idx,position=[lon,lat,z+4.55],directions=sorted({str(l.get('dir','')) for l in ls}),mode='MODELED_LINK_MARKER'))
 return out

def validate_command(msg):
 if not isinstance(msg,dict):raise ValueError('Invalid command')
 action=msg.get('action')
 if action=='start':
  if set(msg)-{'action','map','profile'} or msg.get('map') not in MAPS or msg.get('profile','normal') not in PROFILES:raise ValueError('Invalid map/profile')
  return dict(action=action,map=msg['map'],profile=msg.get('profile','normal'))
 if action=='speed':
  if set(msg)!={'action','speed'} or isinstance(msg['speed'],bool) or msg['speed'] not in (.5,1,2,5):raise ValueError('Invalid speed')
  return dict(msg)
 if action in ('pause','resume','reset','stop') and set(msg)=={'action'}:return dict(msg)
 raise ValueError('Invalid command')

def resolve_inputs(setup):
 parent=Path(setup).resolve()/'GD2-E/Evidence/E1/Reconstruction';a=read(parent/'R6.1/LATEST.json');u=read(parent/'R6.1-U/Incremental/LATEST.json');root=Path(a['root']).resolve();ar=read(a['report']);ur=read(u['report']);inp=read(Path(a['run'])/'INPUTS.json');dis=read(parent/'R5/Finalization/LATEST.json');nets=read(Path(dis['run'])/'NETWORK_DISCOVERY.json')['selected']
 if Path(u['root']).resolve()!=root:raise ValueError('Binding references different map baseline')
 result={}
 for mid in MAPS:
  manifest=root/mid/'CHECKSUMS.json';verify(manifest,ar['maps'][mid]['manifest_sha256']);net=Path(nets[mid]);verify(net,inp['networks'][mid]);bp=Path(u['binding_root'])/mid/'R61_LANE_BINDING.json';verify(bp,ur['maps'][mid]['binding_sha256']);bd=read(bp)
  if bd['network_sha256']!=inp['networks'][mid] or bd['baseline_manifest_sha256']!=ar['maps'][mid]['manifest_sha256']:raise ValueError('Binding provenance mismatch: '+mid)
  routes={}
  for p in PROFILES:
   rp=net.parent/'profiles'/f'{p}.rou.xml';expected=inp['route_receipts'][mid].get(str(rp));
   if not expected:raise ValueError('Route receipt missing '+str(rp))
   verify(rp,expected);routes[p]=rp
  infra=root/mid/'R61_INFRASTRUCTURE.json';verify(infra,read(manifest)['R61_INFRASTRUCTURE.json']);result[mid]=dict(network=net,routes=routes,route_sha256={p:inp['route_receipts'][mid][str(rp)] for p,rp in routes.items()},binding=bp,infra=infra,infra_sha256=read(manifest)['R61_INFRASTRUCTURE.json'],network_sha256=inp['networks'][mid],binding_sha256=ur['maps'][mid]['binding_sha256'])
 return root,result

def sumo_installation():
 exe=shutil.which('sumo');home=os.environ.get('SUMO_HOME')
 if not exe and home:
  for p in (Path(home)/'bin/sumo.exe',Path(home)/'bin/sumo'):
   if p.is_file():exe=str(p);break
 if not exe:raise RuntimeError('SUMO executable missing; set SUMO_HOME or PATH')
 if home and (Path(home)/'tools').is_dir():sys.path.insert(0,str(Path(home)/'tools'))
 try:import traci
 except ImportError as e:raise RuntimeError('TraCI missing in selected Python/SUMO_HOME') from e
 return exe,traci

class Owner:
 """A single thread owns all TraCI calls. HTTP requests do not step SUMO."""
 def __init__(self,inputs,logs,step=.2,installation=sumo_installation):
  self.inputs=inputs;self.logs=Path(logs);self.logs.mkdir(parents=True,exist_ok=True);self.step=step;self.installation=installation;self.commands=queue.Queue(maxsize=16);self.quit=threading.Event();self.lock=threading.Lock();self.thread=threading.Thread(target=self.loop,name='R62-TraCI-owner',daemon=True);self.conn=None;self.bindings=None;self.selection=None;self.status='NEW';self.speed=1.;self.tick=0;self.latest=None;self.heads=[];self.error=None;self.run_id=None;self.public={};self.publish()
 def publish(self):
  d=dict(status=self.status,map=self.selection['map'] if self.selection else None,profile=self.selection['profile'] if self.selection else None,speed=self.speed,frame=self.latest,heads=self.heads,run_id=self.run_id,error=self.error,validation_scope='DEVELOPMENT_PREVIEW')
  with self.lock:self.public=d
 def get(self):
  with self.lock:return self.public.copy()
 def request(self,msg):
  m=validate_command(msg);f=Future();self.commands.put_nowait((m,f));return f.result(timeout=25)
 def close_connection(self):
  c=self.conn;self.conn=None
  if c is not None:c.close()
 def start(self,msg):
  if self.status in ('RUNNING','PAUSED'):raise ValueError('Stop current run before starting another')
  self.close_connection();self.selection=dict(msg);self.error=None;self.latest=None;self.heads=[];self.tick=0;self.status='STARTING';self.publish();i=self.inputs[msg['map']];verify(i['network'],i['network_sha256']);verify(i['binding'],i['binding_sha256']);verify(i['routes'][msg['profile']],i['route_sha256'][msg['profile']]);verify(i['infra'],i['infra_sha256']);self.history=TransitionHistory(transitions(i['network']));self.bindings=Bindings(read(i['binding'])['lanes']);self.heads=signal_heads(read(i['infra'])['poles']);exe,traci=self.installation();self.run_id=uuid.uuid4().hex
  traci.start([exe,'--net-file',str(i['network']),'--route-files',str(i['routes'][msg['profile']]),'--step-length',str(self.step),'--seed','42','--time-to-teleport','-1','--collision.action','warn','--no-step-log','true','--log',str(self.logs/(self.run_id+'.log'))],label=self.run_id,numRetries=3,doSwitch=False);self.conn=traci.getConnection(self.run_id);self.status='RUNNING'
 def command(self,msg):
  a=msg['action']
  if a=='start':self.start(msg)
  elif a=='stop':self.close_connection();self.status='STOPPED';self.latest=None;self.error=None
  elif a=='reset':
   if self.selection is None:raise ValueError('No selected simulation')
   sel=dict(self.selection);self.close_connection();self.status='STOPPED';self.start(sel);self.status='PAUSED'
  elif a=='pause':
   if self.status!='RUNNING':raise ValueError('Not running')
   self.status='PAUSED'
  elif a=='resume':
   if self.status!='PAUSED' or self.conn is None:raise ValueError('Not paused')
   self.status='RUNNING'
  elif a=='speed':self.speed=float(msg['speed'])
  self.publish();return self.get()
 def advance(self):
  c=self.conn;c.simulationStep();self.tick+=1;v=c.vehicle;records=[]
  for k in v.getIDList():records.append(dict(id=k,lane=v.getLaneID(k),station=v.getLanePosition(k),length=v.getLength(k),width=v.getWidth(k),speed=v.getSpeed(k),type=v.getTypeID(k)))
  signals={k:c.trafficlight.getRedYellowGreenState(k) for k in c.trafficlight.getIDList()};self.history.update(records);self.latest=frame_from_records(self.bindings,records,signals,self.selection['map'],c.simulation.getTime(),self.tick,self.history.paths);self.latest.update(colliding_vehicles=list(c.simulation.getCollidingVehiclesIDList()),starting_teleports=list(c.simulation.getStartingTeleportIDList()),arrived=int(c.simulation.getArrivedNumber()))
  if c.simulation.getMinExpectedNumber()==0:self.status='FINISHED';self.close_connection()
  self.publish()
 def loop(self):
  deadline=time.monotonic()
  try:
   while not self.quit.is_set():
    try:m,f=self.commands.get(timeout=.02)
    except queue.Empty:m=None
    if m is not None:
     try:f.set_result(self.command(m))
     except Exception as e:
      self.error=str(e)
      if m['action'] in ('start','reset'):
       try:self.close_connection()
       except Exception:pass
       self.status='ERROR';self.latest=None
      self.publish();f.set_exception(e)
     deadline=time.monotonic()
    if self.status=='RUNNING' and time.monotonic()>=deadline:
     try:self.advance()
     except Exception as e:
      self.error=str(e);self.status='ERROR';self.latest=None;self.publish()
      try:self.close_connection()
      except Exception:pass
     deadline=max(deadline+self.step/self.speed,time.monotonic())
  finally:self.close_connection()
 def close(self):
  self.quit.set();self.thread.join(30)
  if self.thread.is_alive():raise RuntimeError('TraCI owner shutdown timed out')
