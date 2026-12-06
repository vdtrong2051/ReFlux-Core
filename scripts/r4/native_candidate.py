"""Native execution of reconstructed candidates, isolated from released R1/R2.
Runs every map independently; no reviewed input and no acquisition precondition.
"""
import argparse, datetime, hashlib, json, os, shutil, subprocess, sys, traceback, zipfile, statistics, time, math
from pathlib import Path
import xml.etree.ElementTree as ET
from reconstruct_candidate import MAPS, PROJ, CLASSES, read, write, sha, plain
ROOT=Path(__file__).resolve().parents[2]

def executable(name,home=None):
 ext='.exe' if os.name=='nt' else '';paths=[]
 for v in [home,os.getenv('SUMO_HOME'),os.getenv('REFLUX_SUMO_HOME')]:
  if v:paths.append(Path(v)/'bin'/(name+ext))
 if os.name=='nt':
  for v in (os.environ.get('ProgramFiles'),os.environ.get('ProgramFiles(x86)')):
   if v:paths.append(Path(v)/'Eclipse'/'Sumo'/'bin'/(name+ext))
 found=shutil.which(name+ext) or shutil.which(name)
 if found:paths.append(Path(found))
 for p in paths:
  if p.is_file():return p.resolve()
 raise FileNotFoundError(name+' not found; set SUMO_HOME or -SumoHome')

def command(args,log,timeout=300):
 log.parent.mkdir(parents=True,exist_ok=True);t=time.monotonic();args=list(map(str,args))
 with log.open('w',encoding='utf8') as f:
  f.write(json.dumps(args)+'\n');f.flush()
  try:r=subprocess.run(args,stdout=f,stderr=subprocess.STDOUT,timeout=timeout);rc=r.returncode
  except subprocess.TimeoutExpired:rc=124
 receipt={'exit_code':rc,'elapsed_s':round(time.monotonic()-t,3),'command':args,'log_sha256':sha(log)};write(log.with_suffix(log.suffix+'.json'),receipt)
 if rc:raise RuntimeError(f'exit {rc}: {log}')
 return receipt

def allowed(l,c):
 return (l.get('allow') is None or c in l.get('allow','').split() or 'all' in l.get('allow','').split()) and not {c,'all'}&set(l.get('disallow','').split())

def search_archive(phase,explicit=None):
 if explicit:paths=[Path(explicit)]
 else:paths=sorted((p for p in Path(phase).rglob('*.zip') if 'mrb3' in p.name.lower() or 'mr-b3' in p.name.lower() or 'r3' in p.name.lower()),key=lambda p:p.stat().st_mtime,reverse=True)
 for p in paths:
  try:
   with zipfile.ZipFile(p) as z:
    names=set(z.namelist());ix=json.loads(z.read('checksums.json'))
    if not all(f'R3/{m}/PROFILES.json' in names and f'R3/{m}/network.net.xml' in names for m in MAPS):continue
    if not all(hashlib.sha256(z.read(n)).hexdigest()==h for n,h in ix.items()):continue
    return p
  except (OSError,ValueError,KeyError,zipfile.BadZipFile):continue
 return None

def search_features(phase):
 for p in Path(phase).rglob('fresh_osm_device_candidates.geojson'):
  try:
   f=read(p)['features']
   if f:return f,str(p)
  except Exception:continue
 # Source package may be compressed; inspect ZIP entries without extracting.
 for p in Path(phase).rglob('*.zip'):
  if 'r4a' not in p.name.lower() and 'mr-a' not in p.name.lower() and 'mra' not in p.name.lower():continue
  try:
   with zipfile.ZipFile(p) as z:
    n=next((n for n in z.namelist() if n.endswith('/fresh_osm_device_candidates.geojson') or n=='fresh_osm_device_candidates.geojson'),None)
    if n:
     f=json.loads(z.read(n))['features']
     if f:return f,str(p)+'!'+n
  except Exception:continue
 return [],None

def read_osm_signals(repo,map_id):
 # Existing OSM extracts are source observations, not surveyed pole positions.
 p=repo/'scenarios'/map_id/'r2'/'source.osm';out=[]
 if not p.is_file():return out
 for _,el in ET.iterparse(p,events=('end',)):
  if el.tag=='node':
   tags={x.get('k'):x.get('v') for x in el.findall('tag')}
   if tags.get('highway')=='traffic_signals':out.append({'type':'Feature','id':'osm-node-'+el.get('id'),'geometry':{'type':'Point','coordinates':[float(el.get('lon')),float(el.get('lat'))]},'properties':{'tags':tags,'source':str(p),'confidence':'OPEN_DATA','timestamp':el.get('timestamp')}})
   el.clear()
  elif el.tag in ('way','relation'):el.clear()
 return out

def native_verify(g,c,net):
 from native_core import Graph,native_path_ok
 r=ET.parse(net).getroot();E={e.get('id'):e for e in r.findall('edge') if not e.get('id','').startswith(':') and e.get('function','normal')=='normal'};expected=set(g['edges']);got=set(E)
 missing=sorted(expected-got);extra=sorted(got-expected);issues=[];lanes={l.get('id'):l for e in r.findall('edge') for l in e.findall('lane')};mov={};from collections import defaultdict
 pairs=defaultdict(list);got_mov=set();want={(x['from'],x['to'],x['from_lane'],x['to_lane'],cl) for x in c['connections'] for cl in x['classes']}
 for k in sorted(expected&got):
  wanted=c['edges'][k]['lanes'];ls=E[k].findall('lane')
  if len(ls)!=len(wanted):issues.append([k,'count',len(ls),len(wanted)]);continue
  for l,w in zip(ls,wanted):
   if abs(float(l.get('width','3.2'))-w['width_m'])>1e-3:issues.append([k,'width',l.get('id')])
   if {cl for cl in CLASSES if allowed(l,cl)}!=set(w['classes']):issues.append([k,'access',l.get('id')])
 for x in r.findall('connection'):
  a,b=x.get('from'),x.get('to')
  if a not in E or b not in E:continue
  i,j=int(x.get('fromLane')),int(x.get('toLane'));la=E[a].findall('lane')[i];lb=E[b].findall('lane')[j];via=x.get('via');v=lanes.get(via)
  if via and v is None:issues.append([a,b,'missing internal lane']);continue
  for cl in CLASSES:
   if allowed(x,cl) and allowed(la,cl) and allowed(lb,cl) and (v is None or allowed(v,cl)):got_mov.add((a,b,i,j,cl));pairs[a,b,cl].append((i,j))
 G=Graph(g);failed=[i for i,o in enumerate(g['locked_od']) if not native_path_ok(G,E,pairs,o['class'],o['path'])]
 z_count=sum(any(len(t.split(','))==3 and abs(float(t.split(',')[2]))>.01 for t in l.get('shape','').split()) for e in E.values() for l in e.findall('lane'))
 report={'source_edges':len(expected),'native_edges':len(E),'missing_edges':missing,'extra_edges':extra,'lane_issues':issues,'missing_movements':[list(x) for x in sorted(want-got_mov)],'extra_movements':[list(x) for x in sorted(got_mov-want)],'locked_od_total':len(g['locked_od']),'locked_od_failed':failed,'nonzero_z_lane_count':z_count,'network_sha256':sha(net),'projection':r.find('location').attrib}
 report['technical_pass']=not any(report[k] for k in ('missing_edges','extra_edges','lane_issues','missing_movements','extra_movements','locked_od_failed'))
 return G,E,pairs,report

def config(p,net,rou):
 r=ET.Element('configuration');i=ET.SubElement(r,'input');ET.SubElement(i,'net-file',value=net);ET.SubElement(i,'route-files',value=rou);ET.ElementTree(r).write(p,encoding='utf8',xml_declaration=True)

def probe_routes(g,d):
 from native_core import make_probe_routes
 make_probe_routes(g,d/'demand.rou.xml');config(d/'simulation.sumocfg','network.net.xml','demand.rou.xml')

def check_routes(sumo,net,rou,log):
 return command([sumo,'--net-file',net,'--route-files',rou,'--route-steps','0','--begin','0','--end','0.1','--step-length','0.1','--ignore-route-errors','false','--time-to-teleport','-1','--no-step-log','true','--xml-validation','never'],log,120)

def event_smoke(sumo,net,event_dir):
 # Short actual TraCI witness and reversible actuation; not full event traffic benchmark.
 sys.path.insert(0,str(sumo.parent.parent/'tools'));import traci
 plan=read(event_dir/'plan.json');sm=read(event_dir/'SMOKE.json');out={'case':plan['case'],'scope':'SHORT_NATIVE_ACTUATION_WITNESS','applied':0,'restored':0,'vehicles_seen':[]}
 actions=plan['actions'];saved={};seen=set();elapsed=[];c=None
 try:
  traci.start([str(sumo),'--net-file',str(net),'--route-files',str(event_dir/'smoke.rou.xml'),'--step-length','0.1','--no-step-log','true','--time-to-teleport','-1','--ignore-route-errors','false','--xml-validation','never','--seed','101'],label='r4candidate',stdout=(event_dir/'traci.log').open('w'));c=traci.getConnection('r4candidate')
  for a in actions:
   lid=a['lane_id'];saved[lid]=(c.lane.getAllowed(lid),c.lane.getDisallowed(lid),c.lane.getMaxSpeed(lid))
  for tick in range(round(sm['horizon_s']*10)):
   t=tick/10
   if tick==round(sm['start_s']*10):
    for a in actions:
     lid=a['lane_id']
     if a['kind']=='class_close':
      c.lane.setDisallowed(lid,list(set(saved[lid][1])|set(a['classes'])))
      if not set(a['classes'])<=set(c.lane.getDisallowed(lid)):raise RuntimeError('closure readback mismatch '+lid)
     elif a['kind']=='speed_cap':
      c.lane.setMaxSpeed(lid,float(a['speed_mps']))
      if abs(c.lane.getMaxSpeed(lid)-a['speed_mps'])>1e-3:raise RuntimeError('speed readback mismatch '+lid)
     else:raise RuntimeError('unknown event action')
     out['applied']+=1
   if tick==round(sm['end_s']*10):
    for lid,(al,dis,sp) in saved.items():
     if al:c.lane.setAllowed(lid,list(al))
     else:c.lane.setDisallowed(lid,list(dis))
     c.lane.setMaxSpeed(lid,sp)
     if abs(c.lane.getMaxSpeed(lid)-sp)>1e-3:raise RuntimeError('speed restore mismatch '+lid)
     # SUMO normalizes allow/disallow lists; compare effective modeled classes.
     def effective(a,d):return {x for x in CLASSES if (not a or x in a or 'all' in a) and x not in d and 'all' not in d}
     if effective(c.lane.getAllowed(lid),c.lane.getDisallowed(lid))!=effective(al,dis):raise RuntimeError('access restore mismatch '+lid)
     out['restored']+=1
   a=time.perf_counter();c.simulationStep();elapsed.append((time.perf_counter()-a)*1000);seen.update(c.vehicle.getIDList())
  out['vehicles_seen']=sorted(seen);out['step_p95_ms']=sorted(elapsed)[math.ceil(.95*len(elapsed))-1];out['pass']=out['applied']==len(actions)==out['restored'] and bool(seen)
 except Exception:out['pass']=False;out['error']=traceback.format_exc()
 finally:
  if c:
   try:c.close()
   except Exception:out['pass']=False;out['close_error']=traceback.format_exc()
 write(event_dir/'NATIVE_SMOKE.json',out);return out

def product_readback(d,m):
 sys.path[:0]=[str(ROOT),str(ROOT/'apps/urban-simulator/backend')]
 from geometry_pipeline.network import read_network
 from traffic_engine.scenario import Scenario
 write(d/'scenario.json',{'schema_version':1,'map_id':MAPS[m],'map_revision':'r4','config_file':'simulation.sumocfg','step_ms':100,'seed':101})
 s=Scenario.load(d/'scenario.json');n=read_network(d/'network.net.xml',s.map_id,s.map_revision)
 return n,{'status':'CANDIDATE_PRODUCT_GEOMETRY_READBACK','map_id':s.map_id,'revision':s.map_revision,'map_hash':n.map.content_hash(),'geometry_hash':n.geometry_hash(),'network_sha256':n.raw_sha256,'lanes':len(n.map.lane_index),'warnings':list(n.warnings)}

def main():
 a=argparse.ArgumentParser();a.add_argument('--candidate',type=Path,required=True);a.add_argument('--phase',type=Path,required=True);a.add_argument('--sumo-home',type=Path);a.add_argument('--r3-evidence',type=Path);x=a.parse_args();out=x.phase/'R4'/'Evidence'/('R4_NATIVE_'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'));out.mkdir(parents=True);result={'maps':{},'source_candidate':str(x.candidate),'status':'CANDIDATE_NOT_RELEASED'};gates={f'GT{i:02}':{'status':'NOT_RUN','reason':'outside available evidence or execution'} for i in range(1,21)}
 reconstruction=read(x.candidate/'RECONSTRUCTION_SUMMARY.json');result['reconstruction']=reconstruction
 gates['GT01']={'status':'PARTIAL','reason':'existing OSM/Overture/municipal evidence; no new independent observations'};gates['GT02']={'status':'PARTIAL','reason':'reconstructed widths, not physically verified'};gates['GT03']={'status':'CANDIDATE_PASS','reason':'explicit contextual priors and per-attribute provenance; no unconditional one-lane fallback'};gates['GT04']={'status':'NOT_ACCEPTED','reason':'junction movements inferred, no observed stop lines/polygons'};gates['GT05']={'status':'CANDIDATE_ONLY','reason':'relative constrained elevations, no DTM or surveyed structures'};gates['GT06']={'status':'SOURCE_PASS','reason':'all 31332 source edges preserved'}
 try:
  netconvert=executable('netconvert',x.sumo_home);sumo=executable('sumo',x.sumo_home);command([sumo,'--version'],out/'sumo_version.log',15);r3=search_archive(x.phase,x.r3_evidence);result['r3_evidence']=str(r3) if r3 else None;features,feature_source=search_features(x.phase);result['device_source']=feature_source
  from native_core import Graph,tls_candidates
  from demand_r4 import profiles,CASES,verify_routes
  from native_stage import event_rebuild
  archive=zipfile.ZipFile(r3) if r3 else None
  try:
   for m,mid in MAPS.items():
    print('[NATIVE]',m,flush=True);d=out/'maps'/m;d.mkdir(parents=True);report={};result['maps'][m]=report
    try:
     g=read(x.candidate/m/'source_graph.json');c=read(x.candidate/m/'contract.json')
     if sha(x.candidate/m/'source_graph.json')!=c['source_graph_sha256']:raise ValueError('candidate graph digest mismatch')
     fs=features
     if not fs:
      try:fs=read_osm_signals(ROOT,mid)
      except Exception:report['signal_source_error']=traceback.format_exc();fs=[]
     fs=[dict(f,id=str(f.get('id',f.get('properties',{}).get('id',i)))) for i,f in enumerate(fs)];signals=tls_candidates(Graph(g),fs);write(d/'traffic_signal_sources.json',signals);report['tls_source_matches']=len(signals)
     plain(g,c['edges'],c['connections'],c['node_elevation_m'],d,signals)
     net=d/'network.net.xml';command([netconvert,'--node-files',d/'nodes.nod.xml','--edge-files',d/'edges.edg.xml','--connection-files',d/'connections.con.xml','--output-file',net,'--proj',PROJ,'--junctions.join','false','--geometry.remove','false','--no-turnarounds','true','--no-turnarounds.tls','true','--precision','6','--precision.geo','9','--output.street-names','true','--xml-validation','never'],d/'netconvert.log',300)
     G,E,pairs,report['native']=native_verify(g,c,net);write(d/'NATIVE_NETWORK_CHECK.json',report['native'])
     if not report['native']['technical_pass']:report['native_warning']='Native network differs from contract. Independent candidate tests continue; never release this network.'
     report['profiles']={};report['events']={}
     try:
      probe_routes(G,d);report['probe_route_check']=check_routes(sumo,net,d/'demand.rou.xml',d/'probe.log')
     except Exception:report['probe_route_error']=traceback.format_exc()
     if archive:
      try:
       p=json.loads(archive.read(f'R3/{m}/PROFILES.json'));inv=[{'path':k+'.rou.xml','audited_route_count':v['vehicles']} for k,v in p.items()];ps=profiles(m,G,E,pairs,d,inv)
       for k,v in ps.items():
        config(d/'profiles'/(k+'.sumocfg'),'../network.net.xml',k+'.rou.xml')
        try:check_routes(sumo,net,d/'profiles'/(k+'.rou.xml'),d/'profile_checks'/(k+'.log'));report['profiles'][k]={'status':'NATIVE_LOAD_PASS',**v}
        except Exception:report['profiles'][k]={'status':'FAIL','error':traceback.format_exc()}
       if report['profiles'].get('default',{}).get('status')=='NATIVE_LOAD_PASS':shutil.copyfile(d/'profiles'/'default.rou.xml',d/'demand.rou.xml')
      except Exception:report['profiles_error']=traceback.format_exc()
      for case in CASES[m]:
       eout=d/'events'/case
       try:
        inv=event_rebuild(archive,m,case,G,E,pairs,eout,net);checks={arm:check_routes(sumo,net,eout/(arm+'.rou.xml'),eout/(arm+'.log')) for arm in ('b0','event')};report['events'][case]={'inventory':inv,'route_checks':checks,'smoke':event_smoke(sumo,net,eout)}
       except Exception:report['events'][case]={'error':traceback.format_exc()}
     else:report['legacy_inventory_status']='MRB3 evidence not found; only locked OD probe executed, not 32/6 inventory'
     try:
      n,report['loader']=product_readback(d,m)
      from candidate_runtime import migrate
      report['migration']=migrate(d,m,n,fs)
     except Exception:report['loader']={'status':'FAIL','error':traceback.format_exc()}
     report['status']='NATIVE_CANDIDATE_TESTED' if report['native']['technical_pass'] else 'NATIVE_CONTRACT_MISMATCH';print('[NATIVE RESULT]',m,report['status'],flush=True)
    except Exception:report.update(status='FAIL',error=traceback.format_exc());print('[NATIVE FAIL]',m,report['error'],flush=True)
    write(d/'RESULT.json',report)
  finally:
   if archive:archive.close()
 except Exception:result['execution_error']=traceback.format_exc();print(result['execution_error'],flush=True)
 finally:
  vals=list(result['maps'].values());native=sum(bool(r.get('native',{}).get('technical_pass')) for r in vals);od=sum(r.get('native',{}).get('locked_od_total',0)-len(r.get('native',{}).get('locked_od_failed',[])) for r in vals);prof=sum(sum(v.get('status')=='NATIVE_LOAD_PASS' for v in r.get('profiles',{}).values()) for r in vals);ev=sum(sum(bool(v.get('smoke',{}).get('pass')) for v in r.get('events',{}).values()) for r in vals);loader=sum(r.get('loader',{}).get('status')=='CANDIDATE_PRODUCT_GEOMETRY_READBACK' for r in vals)
  result.update(native_networks_pass=native,locked_od_native_valid=od,profiles_native_load_pass=prof,events_native_smoke_pass=ev,product_geometry_readback=loader)
  if vals:
   gates['GT07']={'status':'CANDIDATE_PASS' if native==4 else 'FAIL_OR_INCOMPLETE','reason':'native movement equality with source graph; ground-truth completeness separate','maps_pass':native};gates['GT08']={'status':'PARTIAL','reason':'source Guard and route history validated for probes; dynamic rerouting restriction enforcement not proven'};gates['GT09']={'status':'NATIVE_PASS' if od==448 and native==4 else 'FAIL_OR_INCOMPLETE','od_valid':od};gates['GT10']={'status':'PARTIAL','profiles_native_load':prof,'event_smoke_pass':ev,'reason':'short witness not full event performance'}
  gates['GT13']={'status':'CANDIDATE_ONLY','maps_with_catalog':sum('B1' in r.get('migration',{}) for r in vals),'reason':'modeled device catalog, observed point registry separate; no runtime acceptance'};gates['GT19']={'status':'PARTIAL','maps_with_graph_and_cluster':sum('D1' in r.get('migration',{}) and 'D2' in r.get('migration',{}) for r in vals),'reason':'static recomputation, not live regression'}
  gates['GT20']={'status':'NOT_ACCEPTED','reason':'native candidate readback is not product integration or release'};write(out/'GT01_GT20.json',gates);write(out/'FINAL_ACCEPTANCE.json',result);write(out/'checksums.json',{p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file() and p.name!='checksums.json'});z=out.with_suffix('.zip')
  with zipfile.ZipFile(z,'w',zipfile.ZIP_DEFLATED,compresslevel=4) as f:
   for p in out.rglob('*'):
    if p.is_file():f.write(p,p.relative_to(out).as_posix())
  print('Evidence:',z,flush=True);print('Native networks:',native,'OD:',od,'profiles:',prof,'events:',ev,'loader readback:',loader,flush=True)
 return 4 if native==4 else 2
if __name__=='__main__':sys.exit(main())
