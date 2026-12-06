"""Build R3 synthetic profiles from immutable MRB2 native evidence. No netconvert."""
from native_core import *
import argparse, random, zipfile, tempfile
ROOT=Path(__file__).resolve().parent
WEIGHTS={'m01':(30,62,6,2),'m02':(33,50,15,2),'m03':(32,63,3,2),'m04':(49,13,35,3)}
CASES={'m01':['demo','urban'],'m02':['construction'],'m03':['diff','flood'],'m04':['highway']}
EXPECTED_EVIDENCE='GD2MRB2_20261206T035818087033Z.zip'

def add(r,i,c,p,t,**kw):
 v=ET.SubElement(r,'vehicle',id=i,type=TYPE_ID[c],depart=f'{t:.3f}',departLane='best',**kw);ET.SubElement(v,'route',edges=' '.join(p));return v

def safe_endpoint(E,k,c):
 t=TYPES[TYPE_ID[c]];need=max(20.,float(t['length'])+float(t['minGap'])+5.)
 return any(allows(l,c) and float(l.get('length'))>=need for l in E[k].findall('lane'))

def trim_path(g,E,pairs,c,p,targets=None):
 starts=[i for i,k in enumerate(p) if safe_endpoint(E,k,c)];req(len(starts)>=2,'no insertion endpoints')
 q=p[starts[0]:starts[-1]+1];req(native_path_ok(g,E,pairs,c,q),'trimmed route illegal')
 if targets: req(bool(set(q)&set(targets)),'trim removed event exposure')
 return q

def verify_routes(g,E,pairs,r,expected=None):
 req(r.tag=='routes','route root');types={v.get('id'):v.get('vClass') for v in r.findall('vType')};seen=set();last=-1;counts=Counter();position=defaultdict(list);cache={}
 for v in r.findall('vehicle'):
  k=v.get('id');c=types[v.get('type')];p=v.find('route').get('edges').split();t=float(v.get('depart'));req(k not in seen and math.isfinite(t) and t>=last,'duplicate or time order '+str(k));seen.add(k);last=t;counts[c]+=1
  lane=v.get('departLane','best');idx=int(lane) if lane.isdecimal() else None;key=(c,tuple(p),idx)
  if key not in cache:cache[key]=native_path_ok(g,E,pairs,c,p,idx)
  req(cache[key],'illegal route '+k);req(safe_endpoint(E,p[0],c) and safe_endpoint(E,p[-1],c),'unsafe route endpoint '+k)
  if v.get('departPos') is not None:
   pos=float(v.get('departPos'));req(idx is not None and t==0 and v.get('departSpeed')=='0','invalid stress placement');length=float(E[p[0]].findall('lane')[idx].get('length'));req(12<=pos<=length-12+1e-6,'stress bounds');position[p[0],idx].append(pos)
 for pos in position.values():req(all(b-a>=12.999 for a,b in zip(sorted(pos),sorted(pos)[1:])),'stress overlap')
 if expected is not None:req(len(seen)==expected,'wrong route count')
 return {'vehicles':len(seen),'classes':dict(counts),'distinct_paths':len(cache),'last_depart_s':last,'stress_lanes':len(position)}

def stress(g,E,pairs,n):
 r=types_root();pool=defaultdict(list)
 for od in g.raw['locked_od']:
  if od['class']=='passenger':
   p=trim_path(g,E,pairs,'passenger',od['path'])
   for i,k in enumerate(p[:-1]):pool[k].append(p[i:])
 made=0
 for k,ps in sorted(pool.items(),key=lambda x:(-float(E[x[0]].find('lane').get('length')),x[0])):
  for i,l in enumerate(E[k].findall('lane')):
   p=next((p for p in ps if native_path_ok(g,E,pairs,'passenger',p,i)),None)
   if not p:continue
   x=float(l.get('length'))-12
   while x>=12 and made<n:
    v=add(r,f'S{made:05d}','passenger',p,0,departPos=f'{math.floor(x*1000)/1000:.3f}',departSpeed='0');v.set('departLane',str(i));made+=1;x-=13
   if made==n:return r
 req(False,f'only {made}/{n} stress slots')

def profiles(m,g,E,pairs,out,inventory):
 pools={c:[] for c in CLASSES}
 for od in g.raw['locked_od']:
  c=od['class'];p=od['path'];req(native_path_ok(g,E,pairs,c,p),'locked OD');pools[c].append(trim_path(g,E,pairs,c,p))
 for c in CLASSES:req(len(pools[c])>=4 and len({p[0] for p in pools[c]})>=3,'insufficient OD')
 summaries={}
 for row in inventory:
  name=Path(row['path']).name.replace('.rou.xml','');name='default' if name=='demand' else name;n=row['audited_route_count'];rng=random.Random(101);r=types_root()
  if name.startswith('stress'):r=stress(g,E,pairs,n)
  else:
   if name in ('default','probe'):cs=[CLASSES[i%4] for i in range(n)];duration=max(n*5,1)
   else:
    counts=[n*w//100 for w in WEIGHTS[m]];order=sorted(range(4),key=lambda i:(-(n*WEIGHTS[m][i]%100),i))
    for i in order[:n-sum(counts)]:counts[i]+=1
    cs=[c for c,count in zip(CLASSES,counts) for _ in range(count)];rng.shuffle(cs);duration=96 if name=='pilot' else 900
   idx=Counter();choices={c:sorted(pools[c],key=lambda p:tuple(p)) for c in CLASSES}
   for c in CLASSES:rng.shuffle(choices[c])
   for i,c in enumerate(cs):p=choices[c][idx[c]%len(choices[c])];idx[c]+=1;add(r,f'V{i:06d}',c,p,i*duration/n)
  report=verify_routes(g,E,pairs,r,n);p=out/'profiles'/(name+'.rou.xml');dump(p,r);summaries[name]={**report,'sha256':sha(p),'origin':'NEW_SYNTHETIC_R3','legacy_count_only':n}
 write(out/'PROFILES.json',summaries);return summaries

def length(g,p):return sum(g.E[k]['length'] for k in p)
def new_closure(m,g,E,pairs):
 term='Cầu Hòa Xuân' if m=='m02' else 'Cầu Sông Hàn';bridge=sorted(k for k,e in g.E.items() if e['name']==term and 'is_bridge' in e['flags']);req(len(bridge)==2,'bridge identity')
 paths=defaultdict(list)
 for od in g.raw['locked_od']:
  for i,k in enumerate(od['path'][1:-1],1):paths[k].append((od['class'],od['path'],i))
 def find(k,ban):
  found={}
  for c,p,i in paths[k]:
   if c in found:continue
   # keep endpoints away from the closure, and widen if local detour is unavailable
   for radius in (12,25,len(p)):
    left=[j for j in range(max(0,i-radius),i) if safe_endpoint(E,p[j],c) and p[j] not in ban];right=[j for j in range(i+1,min(len(p),i+radius+1)) if safe_endpoint(E,p[j],c) and p[j] not in ban]
    if not left or not right:continue
    q=p[left[0]:right[-1]+1]
    if not native_path_ok(g,E,pairs,c,q):continue
    alt=g.path(c,q[0],q[-1],frozenset(ban))
    if alt and len(set(alt))==len(alt) and native_path_ok(g,E,pairs,c,alt) and not set(alt)&set(ban):found[c]=(q,alt);break
  return found
 if m=='m02':
  # Actual bridge surfaces lack verified through-route in this R3. Use the
  # adjacent CMT8 construction model, explicitly not a bridge closure.
  pt=Point(g.E[bridge[0]]['xy'][len(g.E[bridge[0]]['xy'])//2]);opts=sorted((g.lines[k].distance(pt),k) for k in paths if 'Cách Mạng Tháng Tám' in g.E[k]['name'] and g.E[k]['length']>=40 and set(CLASSES)<=set(g.E[k]['classes']))
  for dist,k in opts:
   if dist>1000:break
   found=find(k,{k,*bridge})
   if set(found)==set(CLASSES):return [k],[(c,*found[c]) for c in CLASSES],{'anchor':g.E[k]['name'],'distance_to_bridge_sample_m':round(dist,2),'scope':'Synthetic CMT8 approach roadwork near Hòa Xuân, NOT bridge closure','unverified_bridge_edges':bridge}
 else:
  found=[]
  for k in bridge:
   rows=find(k,set(bridge));req('passenger' in rows and 'motorcycle' in rows,'bridge detour unavailable');found.extend((c,*rows[c]) for c in CLASSES if c in rows)
  return bridge,found,{'anchor':term,'scope':'Synthetic closure of both native bridge directions; not an official DIFF schedule'}
 raise ValueError('no verified nearby construction detour')

def closure_event(m,g,E,pairs,out):
 case='construction' if m=='m02' else 'diff';targets,options,anchor=new_closure(m,g,E,pairs);a=types_root();b=types_root();changes=[];ban=set(targets)
 # 2 background vehicles before the event, 24 paired diversions, 8 after.
 # Background vehicles use alternate path, so no pre-event route can be stranded.
 for i in range(34):
  c,p,q=options[i%len(options)]
  if i<2:t=i*3;p=q
  elif i<26:t=260+(i-2)*3.5
  else:t=380+(i-26)*5;q=p
  k=f'E{i:05d}';add(a,k,c,p,t);add(b,k,c,q,t)
  if p!=q:changes.append(k)
 actions=[{'kind':'class_close','lane_id':l.get('id'),'classes':list(CLASSES)} for k in targets for l in E[k].findall('lane')]
 plan={'schema_version':1,'case':case,'map_key':m,'map_id':MAPS[m],'revision':'r3','seed':101,'step_ms':100,'start_s':240,'end_s':360,'horizon_s':1200,'actions':actions,'queue_corridor':[],'diverted_vehicle_ids':changes,'teleport_wait_s':300,'full_closed_edges':sorted(targets),'preclosure_vehicle_ids':[],'scope':'UNCALIBRATED_SYNTHETIC_R3; paired same OD/class/departure; '+anchor['scope'],'anchor':anchor,'origin':'RECONSTRUCTED_R3'}
 dump(out/'b0.rou.xml',a);dump(out/'event.rou.xml',b);return plan

def validate_event(g,E,pairs,folder,plan):
 a=xml(folder/'b0.rou.xml','routes');b=xml(folder/'event.rou.xml','routes');n=plan['inventory']['vehicles'] if 'inventory' in plan else 34
 va=verify_routes(g,E,pairs,a,n);vb=verify_routes(g,E,pairs,b,n);lanes={l.get('id'):(k,l) for k,e in E.items() for l in e.findall('lane')};closed=set();seen=set();targets=set()
 for x in plan['actions']:
  l=x['lane_id'];req(l in lanes and l not in seen,'invalid event lane');seen.add(l);k,el=lanes[l];targets.add(k)
  if x['kind']=='class_close':req(set(x['classes'])==set(CLASSES),'class closure');closed.add(l)
  else:req(x['kind']=='speed_cap' and 0<x['speed_mps']<float(el.get('speed')),'invalid speed cap')
 full={k for k in targets if {l.get('id') for l in E[k].findall('lane')}<=closed};req(full==set(plan['full_closed_edges']),'full closure ledger');changes=[];before=[];hit=0
 for v,w in zip(a.findall('vehicle'),b.findall('vehicle')):
  p=v.find('route').get('edges').split();q=w.find('route').get('edges').split();t=float(v.get('depart'));req(v.attrib==w.attrib and (p[0],p[-1])==(q[0],q[-1]),'pair mismatch')
  if p!=q:req(plan['start_s']<=t<plan['end_s'] and bool(full&set(p)) and not full&set(q),'invalid diversion');changes.append(v.get('id'))
  if t<plan['start_s'] and full&set(q):before.append(v.get('id'))
  if plan['start_s']<=t<plan['end_s']:req(not full&set(q),'closed route')
  if set(p)&targets:hit+=1
 req(sorted(changes)==sorted(plan['diverted_vehicle_ids']) and sorted(before)==sorted(plan['preclosure_vehicle_ids']),'event ledger mismatch');req(hit>0,'no event exposure');corr=plan['queue_corridor'];clen=0
 if corr:
  req(native_path_ok(g,E,pairs,'passenger',corr) and len(set(corr))==len(corr) and not set(corr)&targets,'invalid queue corridor');clen=sum(float(E[k].find('lane').get('length')) for k in corr);req(clen>=4000,'short corridor')
 return {'vehicles':n,'diverted':len(changes),'targets':len(seen),'queue_corridor_m':round(clen,2),'baseline_target_exposure':hit,'baseline_classes':va['classes'],'event_classes':vb['classes']}

def smoke(g,E,pairs,folder,plan):
 # One live witness per case. For speed cap choose actual controlled lane and
 # a native continuous path from it. Closure uses an admitted paired detour.
 r=xml(folder/'event.rou.xml','routes');out=types_root();types={v.get('id'):v.get('vClass') for v in r.findall('vType')};full=set(plan['full_closed_edges']);actions=plan['actions'];chosen=None;witness=None
 if full:
  baseline={v.get('id'):v.find('route').get('edges').split() for v in xml(folder/'b0.rou.xml','routes').findall('vehicle')}
  for v in r.findall('vehicle'):
   if v.get('id') not in plan['diverted_vehicle_ids']:continue
   p=v.find('route').get('edges').split();c=types[v.get('type')]
   for i in range(max(0,len(p)-2)):
    q=p[i:]
    if q[0] not in baseline[v.get('id')] and safe_endpoint(E,q[0],c) and float(E[q[0]].find('lane').get('length'))>=30 and native_path_ok(g,E,pairs,c,q):chosen=(c,q,None);witness={'kind':'detour_suffix','paired_vehicle_id':v.get('id'),'start_index':i,'detour_edge':q[0]};break
   if chosen:break
 else:
  for act in actions:
   k,idx=act['lane_id'].rsplit('_',1);idx=int(idx);l=E[k].findall('lane')[idx]
   if float(l.get('length'))<18:continue
   for v in r.findall('vehicle'):
    p=v.find('route').get('edges').split();c=types[v.get('type')]
    if k not in p:continue
    p=p[p.index(k):]
    if native_path_ok(g,E,pairs,c,p,idx):chosen=(c,p,idx);witness={'kind':'speed_cap','lane_id':act['lane_id'],'paired_vehicle_id':v.get('id')};break
   if chosen:break
 req(chosen is not None,'no live witness');c,p,idx=chosen;v=add(out,'MRB3_SMOKE',c,p,2)
 if idx is not None:v.set('departLane',str(idx));v.set('departSpeed','0')
 dump(folder/'smoke.rou.xml',out);write(folder/'SMOKE.json',{'witness':witness,'route':p,'class':c,'start_s':1,'end_s':15,'horizon_s':25,'scope':'One controlled live witness; not full scenario performance'})
