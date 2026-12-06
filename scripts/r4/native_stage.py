"""Native continuation for explicitly reconciled four-map physical contracts.
No R3 lane model is accepted as R4 physical evidence. Existing demand/events
are reused only as synthetic workload definitions, and checked on new lanes.
"""
from native_core import *
from compile_network import require_contract,native_compile
from demand_r4 import profiles,verify_routes,validate_event,smoke,CASES
import zipfile,os

def native_connections(graph,net,E,contract):
 r=xml(net,'net');all_lanes={l.get('id'):l for e in r.findall('edge') for l in e.findall('lane')};pairs=defaultdict(list);got=set()
 for x in r.findall('connection'):
  a,b=x.get('from'),x.get('to')
  if a not in E or b not in E:continue
  i,j=int(x.get('fromLane')),int(x.get('toLane'));la=E[a].findall('lane')[i];lb=E[b].findall('lane')[j];via=x.get('via');v=all_lanes.get(via) if via else None
  req(not via or v is not None,'unresolved internal lane')
  for c in CLASSES:
   if allows(x,c) and allows(la,c) and allows(lb,c) and (v is None or allows(v,c)):
    pairs[a,b,c].append((i,j));got.add((a,b,i,j,c))
 want={(x['from'],x['to'],x['from_lane'],x['to_lane'],c) for x in contract['connections'] for c in x['classes']}
 req(got==want,f'native movement mismatch missing={len(want-got)} extra={len(got-want)}')
 for od in graph.raw['locked_od']:req(native_path_ok(graph,E,pairs,od['class'],od['path']),'locked OD not admitted on R4')
 return pairs,len(got)

def config(p,net,rou):
 r=ET.Element('configuration');i=ET.SubElement(r,'input');ET.SubElement(i,'net-file',value=net);ET.SubElement(i,'route-files',value=rou);dump(p,r)

def check_route(exe,net,rou,log):
 return run([exe,'--net-file',net,'--route-files',rou,'--route-steps','0','--begin','0','--end','0.1','--step-length','0.1','--ignore-route-errors','false','--time-to-teleport','-1','--no-step-log','true','--xml-validation','never'],log,timeout=60)

def event_rebuild(z,m,case,g,E,pairs,d,net):
 prefix=f'R3/{m}/events/{case}/';d.mkdir(parents=True,exist_ok=True);plan=json.loads(z.read(prefix+'plan.json'));old_actions=plan['actions'];byedge=defaultdict(list)
 for a in old_actions:byedge[a['lane_id'].rsplit('_',1)[0]].append(a)
 actions=[]
 # Full edge closure/speed cap may be rebound to every new lane. A partial lane
 # event needs a new physical lane mapping; don't silently change the experiment.
 oldnet=ET.fromstring(z.read(f'R3/{m}/network.net.xml'));oldedges={e.get('id'):e for e in oldnet.findall('edge') if not e.get('id','').startswith(':')}
 for k,acts in byedge.items():
  req(k in E and k in oldedges,'event edge absent')
  req({a['lane_id'] for a in acts}=={l.get('id') for l in oldedges[k].findall('lane')},'partial-lane event requires explicit R4 mapping '+k)
  base={x:y for x,y in acts[0].items() if x!='lane_id'};req(all({x:y for x,y in a.items() if x!='lane_id'}==base for a in acts),'mixed action on edge')
  actions.extend(dict(base,lane_id=l.get('id')) for l in E[k].findall('lane'))
 for arm in ('b0','event'):
  p=d/(arm+'.rou.xml');p.write_bytes(z.read(prefix+p.name));verify_routes(g,E,pairs,xml(p,'routes'),plan['inventory']['vehicles'])
 plan.update(actions=actions,revision='r4',origin='R3_SYNTHETIC_WORKLOAD_REBOUND_AND_VALIDATED_R4',network_sha256=sha(net),route_sha256={a:sha(d/(a+'.rou.xml')) for a in ('b0','event')});plan['inventory']=validate_event(g,E,pairs,d,plan);smoke(g,E,pairs,d,plan);write(d/'plan.json',plan);config(d/'b0.sumocfg','../../network.net.xml','b0.rou.xml');return plan['inventory']

def compile_all(src,contracts,out,inputs,home,r3,compiler=None):
 compiler = compiler or native_compile
 # Preflight all maps before native compilation. No partial product installation.
 gmap={};cmap={}
 for m in MAPS:
  p=src/m/'source_graph.json';c=read(contracts/(m+'.json'));req(c.get('source_graph_sha256')==sha(p),'contract graph mismatch '+m);g=Graph(read(p));require_contract(g.raw,c);gmap[m]=g;cmap[m]=c
 features=read(inputs/'fresh_osm_device_candidates.geojson')['features'];exe=home/'bin'/('sumo.exe' if os.name=='nt' else 'sumo');req(exe.is_file(),'SUMO executable missing')
 result={}
 with zipfile.ZipFile(r3) as z:
  ix=json.loads(z.read('checksums.json'))
  for n,h in ix.items():req(hashlib.sha256(z.read(n)).hexdigest()==h,'MRB3 evidence mismatch '+n)
  for m in MAPS:
   g=gmap[m];c=cmap[m];d=out/'R4'/m;d.mkdir(parents=True);net=d/'network.net.xml';E=compiler(g,c,features,d,home);pairs,n=native_connections(g,net,E,c)
   p=json.loads(z.read(f'R3/{m}/PROFILES.json'));inventory=[{'path':k+'.rou.xml','audited_route_count':v['vehicles']} for k,v in p.items()];ps=profiles(m,g,E,pairs,d,inventory);events={}
   for key in ps:config(d/'profiles'/(key+'.sumocfg'),'../network.net.xml',key+'.rou.xml')
   shutil.copyfile(d/'profiles'/'default.rou.xml',d/'demand.rou.xml');config(d/'simulation.sumocfg','network.net.xml','demand.rou.xml')
   for case in CASES[m]:events[case]=event_rebuild(z,m,case,g,E,pairs,d/'events'/case,net)
   files=list((d/'profiles').glob('*.rou.xml'))+[d/'events'/case/(arm+'.rou.xml') for case in CASES[m] for arm in ('b0','event')]
   for f in files:check_route(exe,net,f,d/'loader_checks'/('__'.join(f.relative_to(d).parts)+'.log'))
   result[m]={'network_sha256':sha(net),'native_movements':n,'locked_od':len(g.raw['locked_od']),'profiles':ps,'events':events,'loader_checks':len(files)}
   write(d/'NATIVE_ACCEPTANCE.json',result[m])
 req(sum(len(r['profiles']) for r in result.values())==32,'profile inventory mismatch');req(sum(len(r['events']) for r in result.values())==6,'event inventory mismatch');return result
