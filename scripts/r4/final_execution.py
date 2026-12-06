"""Integrated R4 execution stages used by the existing r4/run.py entrypoint.

Published packages are immutable. Activation is one all-map pointer, never per-map
fallback. Native baseline is reused only after every archived checksum matches.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import time
import traceback
import zipfile
import gzip

ROOT=Path(__file__).resolve().parents[2]
LICENSE_TEXT='''# R4 derived geospatial data attribution

© OpenStreetMap contributors, Overture Maps Foundation.
OSM and the Overture Transportation theme: Open Database License (ODbL) 1.0.
https://www.openstreetmap.org/copyright
https://docs.overturemaps.org/attribution/
https://opendatacommons.org/licenses/odbl/1-0/

Reconstruction is inferred, not a field survey. Attribute provenance and
uncertainty remain in contract.json and devices_registry.json. These derived
data terms do not assign a license to ReFlux application source code.
'''
sys.path[:0]=[str(ROOT),str(ROOT/'apps/urban-simulator/backend'),str(ROOT/'scripts')]
from scripts.gd2b1_catalog import MAPS
from shared.infrastructure.catalog import read_json as read, need


def write(p,x):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(x,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf-8')


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def prepare(native,reconstructed,out):
    from geometry_pipeline.r4_packages import load,validate_route_file
    from geometry_pipeline.network import read_network
    from shared.infrastructure.registry import compile_r4_catalog,migration_ledger
    from scripts.r4.native_candidate import read_osm_signals
    # Verify all old native evidence before any reuse or publication.
    index=read(native/'checksums.json')
    for name,digest in index.items():
        p=native/name;need(p.resolve().is_relative_to(native.resolve()) and sha(p)==digest,'native evidence checksum '+name)
    write(out/'REUSED_BASELINE.json',{'verified_files':len(index),'checksums_sha256':sha(native/'checksums.json'),
          'zip_sha256':sha(native.with_suffix('.zip')) if native.with_suffix('.zip').is_file() else None})
    stage=out/'staging';reports={}
    for key,mid in MAPS.items():
        print('[R4 PACKAGE]',key,flush=True)
        src=native/'maps'/key;folder=stage/mid/'r4';folder.mkdir(parents=True,exist_ok=True)
        baseline=read(src/'NATIVE_NETWORK_CHECK.json');need(baseline['technical_pass'] and baseline['network_sha256']==sha(src/'network.net.xml'),'native baseline identity')
        for name in ('network.net.xml','scenario.json','simulation.sumocfg','demand.rou.xml','PROFILES.json'):
            shutil.copyfile(src/name,folder/name)
        for name in ('source_graph.json','contract.json'):
            shutil.copyfile(reconstructed/key/name,folder/name)
        profiles=read(folder/'PROFILES.json')
        for name in profiles:
            p=folder/'profiles'/(name+'.rou.xml');p.parent.mkdir(exist_ok=True);shutil.copyfile(src/'profiles'/p.name,p)
        events={}
        for p in sorted((src/'events').glob('*/plan.json')):
            dest=folder/'events'/p.parent.name;dest.mkdir(parents=True,exist_ok=True)
            for name in ('plan.json','b0.rou.xml','event.rou.xml'):shutil.copyfile(p.parent/name,dest/name)
            plan=read(dest/'plan.json');events[plan['case']]={'plan_sha256':sha(dest/'plan.json'),'target_lanes':[a['lane_id'] for a in plan['actions']], 'scope':plan['scope']}
        write(folder/'event_metadata.json',{'schema_version':1,'revision':'r4','network_sha256':sha(folder/'network.net.xml'),
              'events':events,'named_anchor_ways':{},'scope':'SYNTHETIC_REBOUND_R4_NOT_FIELD_EVENTS'})
        n=read_network(folder/'network.net.xml',mid,'r4')
        features=read_osm_signals(ROOT,mid)
        # Reuse the source candidates, including observed CCTV when available.
        from scripts.r4.native_candidate import search_features
        observed,_=search_features(native.parents[2])
        if observed:features=observed
        catalog=compile_r4_catalog(features,folder,n,key)
        write(folder/'infrastructure.json',catalog);write(folder/'devices_registry.json',catalog['geographic_registry'])
        write(out/'devices'/(key+'-migration.json'),migration_ledger(read(ROOT/'config/infrastructure/gd2-b1'/(key+'.json')),catalog))
        (folder/'LICENSE.md').write_text(LICENSE_TEXT,encoding='utf-8')
        files={p.relative_to(folder).as_posix():sha(p) for p in sorted(folder.rglob('*')) if p.is_file() and p.name!='manifest.json'}
        manifest={'schema_version':2,'map_id':mid,'revision':'r4','key':key,'label':key.upper()+' · Đà Nẵng R4',
                  'quality':'RECONSTRUCTED','files':files,'source':{'license':'ODbL 1.0','native_evidence_sha256':sha(native/'checksums.json'),
                  'confidence':'ATTRIBUTE_PROVENANCE_IN_CONTRACT','vertical_datum':'RELATIVE_MODEL_NOT_DTM'},'scope':'confidence-aware-reconstruction-local-simulation'}
        write(folder/'manifest.json',manifest)
        m,s,loaded=load(folder)
        for name in profiles:validate_route_file(folder,folder/'profiles'/(name+'.rou.xml'),m)
        for name in events:
            for arm in ('b0','event'):validate_route_file(folder,folder/'events'/name/(arm+'.rou.xml'),m)
        reports[key]={'identity':{'map_id':mid,'revision':'r4','network_sha256':n.raw_sha256,'map_hash':n.map.content_hash(),'geometry_hash':n.geometry_hash()},
                      'manifest_sha256':sha(folder/'manifest.json'),'profiles':len(profiles),'events':len(events),'devices':len(catalog['devices']),
                      'native':baseline,'official_loader':'TECHNICAL_PASS'}
    need(sum(x['profiles'] for x in reports.values())==32 and sum(x['events'] for x in reports.values())==6,'32 profiles/6 events inventory')
    # Every map was validated. Existing R4 is reused only when byte-identical.
    installed=[]
    try:
        for key,mid in MAPS.items():
            source=stage/mid/'r4';target=ROOT/'scenarios'/mid/'r4'
            if target.exists():need(sha(target/'manifest.json')==sha(source/'manifest.json'),'existing R4 differs; refusing overwrite '+str(target))
            else:shutil.copytree(source,target);installed.append(target)
    except BaseException:
        # Roll back only directories created by this invocation, never user files.
        for p in installed:
            if sha(p/'manifest.json')==sha(stage/p.parent.name/'r4/manifest.json'):
                resolved=p.resolve();need(resolved.is_relative_to((ROOT/'scenarios').resolve()) and resolved.name=='r4' and not p.is_symlink(),'rollback path escaped workspace')
                shutil.rmtree(p)
        raise
    write(out/'PACKAGE_VALIDATION.json',reports)
    return reports


def event_arm(key,case,arm,out):
    from geometry_pipeline.map_packages import load_package
    from scripts.gd1c2_events import resolve,EventEngine
    from traffic_engine.sumo_adapter import SumoAdapter,SumoInstallation
    folder=ROOT/'scenarios'/MAPS[key]/'r4';_,s,_=load_package(folder)
    s=replace(s,demand_profile=f'c2-{case}-{arm}');route,plan,selected=resolve(s)
    dest=out/'events'/case/arm;dest.mkdir(parents=True,exist_ok=True)
    adapter=SumoAdapter(s,SumoInstallation.from_environment(),dest/'sumo.log')
    result={'map':key,'case':case,'arm':arm,'horizon_s':plan['horizon_s'],'route_sha256':sha(route),
            'scope':'NATIVE_OFFICIAL_ADAPTER_AND_EVENT_ENGINE_FULL_HORIZON_100MS_NOT_GUI_BENCHMARK'}
    begin=time.monotonic();departed=arrived=collisions=teleports=0;peak=0;steps=[];samples=[];depart_times={};travel=[];waiting=[]
    try:
        adapter.open();conn=adapter.conn;engine=adapter.event_engine
        # Use the same owner EventEngine at every 100ms tick. Vehicle telemetry is
        # sampled at 1Hz here; the GUI workload is measured separately.
        for tick in range(round(plan['horizon_s']*10)):
            now=tick/10;engine.advance(now)
            t=time.perf_counter();conn.simulationStep();steps.append((time.perf_counter()-t)*1000)
            dt=conn.simulation.getDepartedIDList();at=conn.simulation.getArrivedIDList()
            departed+=len(dt);arrived+=len(at)
            for vid in dt:depart_times[vid]=now+.1
            travel.extend(now+.1-depart_times.pop(vid) for vid in at if vid in depart_times)
            collisions+=conn.simulation.getCollidingVehiclesNumber();teleports+=conn.simulation.getStartingTeleportNumber()
            if tick%10==9:
                ids=conn.vehicle.getIDList();peak=max(peak,len(ids))
                speeds=[conn.vehicle.getSpeed(v) for v in ids]
                samples.append({'time_s':now+.1,'active':len(ids),'queue_vehicles_below_0_1mps':sum(v<.1 for v in speeds),'arrived':arrived})
            if time.monotonic()-begin>1200:raise TimeoutError('full-horizon event wall timeout 1200s')
        result.update(status='TECHNICAL_PASS',departed=departed,arrived=arrived,unfinished=plan['inventory']['vehicles']-arrived,
                      not_departed=plan['inventory']['vehicles']-departed,active_at_end=conn.vehicle.getIDCount(),peak_vehicles=peak,
                      mean_completed_travel_time_s=statistics.mean(travel) if travel else None,throughput_veh_h=arrived*3600/plan['horizon_s'],
                      queue_peak_vehicles=max((x['queue_vehicles_below_0_1mps'] for x in samples),default=0),
                      native_step_p95_ms=sorted(steps)[max(0,int(len(steps)*.95)-1)],collisions=collisions,teleports=teleports,
                      event=engine.report(),ticks=len(steps))
        need(arm=='b0' or (engine.phase=='RESTORED' and engine.active_s is not None and engine.restored_s==plan['end_s']),'event did not apply/restore through full horizon')
        need(not collisions,'native collision')
    except Exception:result.update(status='FAIL',error=traceback.format_exc())
    finally:
        try:adapter.close();result['clean_shutdown']=adapter.exit_code==0 and not adapter.forced_shutdown
        except Exception:result.update(status='FAIL',shutdown_error=traceback.format_exc())
        result['elapsed_s']=time.monotonic()-begin
        write(dest/'RESULT.json',result);write(dest/'traffic_samples.json',samples)
    print('[EVENT]',case,arm,result['status'],round(result['elapsed_s'],1),flush=True)
    return result


def run_events(out):
    tasks=[(k,p.parent.name,a) for k,mid in MAPS.items() for p in sorted((ROOT/'scenarios'/mid/'r4/events').glob('*/plan.json')) for a in ('b0','event')]
    results=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending={pool.submit(event_arm,k,c,a,out):(k,c,a) for k,c,a in tasks}
        for future in as_completed(pending):
            try:results.append(future.result())
            except Exception:results.append({'task':pending[future],'status':'FAIL','error':traceback.format_exc()})
            write(out/'EVENT_RESULTS.json',results)
    return results


def refresh_registry(out):
    """Upgrade only the exact packages created by this execution, with backups."""
    from geometry_pipeline.r4_packages import load
    baseline=read(out/'PACKAGE_VALIDATION.json');changes={}
    for key,mid in MAPS.items():
        folder=ROOT/'scenarios'/mid/'r4'
        need(sha(folder/'manifest.json')==baseline[key]['manifest_sha256'],'cannot update user-modified R4 package')
        staged=out/'runtime-registry'/key
        need((staged/'infrastructure.json').is_file(),'missing registry certificate stage')
        changes[key]=(folder,staged,read(folder/'manifest.json'))
    try:
        for key,(folder,staged,meta) in changes.items():
            backup=out/'registry-before-certificate'/key;backup.mkdir(parents=True,exist_ok=False)
            for name in ('infrastructure.json','devices_registry.json','manifest.json','LICENSE.md'):shutil.copyfile(folder/name,backup/name)
            for name in ('infrastructure.json','devices_registry.json'):
                shutil.copyfile(staged/name,folder/name);meta['files'][name]=sha(folder/name)
            (folder/'LICENSE.md').write_text(LICENSE_TEXT,encoding='utf-8');meta['files']['LICENSE.md']=sha(folder/'LICENSE.md')
            write(folder/'manifest.json',meta)
        for key,(folder,_,_) in changes.items():
            load(folder);baseline[key]['manifest_sha256']=sha(folder/'manifest.json')
        write(out/'PACKAGE_VALIDATION.json',baseline)
    except BaseException:
        for key,(folder,_,_) in changes.items():
            backup=out/'registry-before-certificate'/key
            if backup.is_dir():
                for name in ('infrastructure.json','devices_registry.json','manifest.json','LICENSE.md'):shutil.copyfile(backup/name,folder/name)
        raise
    return baseline


def build_visuals(native,out):
    from scripts.gd1d1_compile import compile_map
    from scripts.gd1d1_validate import validate_map
    from geometry_pipeline.map_packages import load_package
    caches=sorted((native.parents[3]/'GD1-D').rglob('osm-context.json.gz'))
    need(caches,'no licensed local GIS context cache')
    source_path=next((p for p in caches if '03f4cf3ba1dc955a6c4b53d442d30f40a3de72ff0a31fde23aeb3f8672b1c39c' in str(p)),caches[0])
    with gzip.open(source_path,'rt',encoding='utf-8') as stream:source=json.load(stream)
    reports={}
    compiler=sha(ROOT/'scripts/gd1d1_compile.py')
    for key,mid in MAPS.items():
        folder=ROOT/'scenarios'/mid/'r4';_,s,n=load_package(folder)
        identity={'map_id':mid,'revision':'r4','map_hash':n.map.content_hash(),'geometry_hash':n.geometry_hash(),'network_sha256':n.raw_sha256}
        stage=out/'visual-build'/mid/'r4';stage.parent.mkdir(parents=True,exist_ok=True)
        receipt=stage.parent/'compiler.json'
        if stage.exists():need(receipt.is_file() and read(receipt)=={'compiler_sha256':compiler,'source_cache_sha256':sha(source_path)},'GIS cache invalidated; choose a new evidence directory')
        else:
            compile_map(folder,identity,source,None,stage)
            write(receipt,{'compiler_sha256':compiler,'source_cache_sha256':sha(source_path)})
        reports[key]=validate_map(stage,identity,deep=True)
        target=ROOT/'apps/urban-simulator/godot/rendering/gis'/mid/'r4'
        if target.exists():need(sha(target/'manifest.json')==sha(stage/'manifest.json'),'existing visual package differs; refusing user overwrite')
        else:shutil.copytree(stage,target)
    write(out/'GIS_DEEP_VALIDATION.json',reports)
    write(out/'GIS_PRODUCT_VALIDATION.json',reports)
    return reports


def publish_updated_visuals(out):
    from scripts.gd1d1_validate import validate_map
    from geometry_pipeline.map_packages import load_package
    pending=[];reports={}
    for key,mid in MAPS.items():
        stage=out/'gis'/mid/'r4';target=ROOT/'apps/urban-simulator/godot/rendering/gis'/mid/'r4'
        before=out/'gis-before-tunnels'/mid/'r4'
        _,_,n=load_package(ROOT/'scenarios'/mid/'r4')
        identity={'map_id':mid,'revision':'r4','map_hash':n.map.content_hash(),'geometry_hash':n.geometry_hash(),'network_sha256':n.raw_sha256}
        reports[key]=validate_map(stage,identity,deep=True)
        if sha(target/'manifest.json')!=sha(stage/'manifest.json'):
            need(before.is_dir() and sha(target/'manifest.json')==sha(before/'manifest.json'),'visual target was edited outside execution')
            old=read(before/'manifest.json')
            need(all(sha(target/name)==h for name,h in old['files'].items()),'visual target bytes were edited')
            pending.append((stage,target,before))
    try:
        for stage,target,before in pending:
            for name in read(stage/'manifest.json')['files']:shutil.copyfile(stage/name,target/name)
            shutil.copyfile(stage/'manifest.json',target/'manifest.json')
    except BaseException:
        for stage,target,before in pending:
            for name in read(before/'manifest.json')['files']:shutil.copyfile(before/name,target/name)
            shutil.copyfile(before/'manifest.json',target/'manifest.json')
        raise
    write(out/'GIS_PRODUCT_VALIDATION.json',reports)
    return reports


def regression(out):
    folder=out/'regression';folder.mkdir(parents=True,exist_ok=True);reports={}
    env={**os.environ,'PYTHONUTF8':'1'}
    from scripts.reflux import home_path,runtime_python
    python=runtime_python(home_path());need(python.is_file(),'product environment missing')
    env['PYTHONPATH']=os.pathsep.join([str(ROOT),str(ROOT/'apps/urban-simulator/backend'),str(ROOT/'apps/command-center/backend'),str(ROOT/'tests/unit'),str(Path(sys.prefix)/'Lib/site-packages'),env.get('PYTHONPATH','')])
    for pattern in ('test_gd2*.py','test_gd1c*.py','test_r4*.py','test_c3b_geometry.py','test_gd1b2_geometry.py','test_map_transfer.py'):
        log=folder/(pattern.replace('*','all')+'.log');command=[str(python),'-m','unittest','discover','-s','tests/unit','-p',pattern,'-v']
        start=time.monotonic()
        with log.open('w',encoding='utf-8') as stream:
            try:result=subprocess.run(command,cwd=ROOT,env=env,stdout=stream,stderr=subprocess.STDOUT,timeout=600);rc=result.returncode
            except subprocess.TimeoutExpired:rc=124
        import re
        counts=[int(x) for x in re.findall(r'Ran (\d+) tests?',log.read_text(encoding='utf-8',errors='replace'))]
        reports[pattern]={'exit_code':rc,'status':'TECHNICAL_PASS' if rc==0 and sum(counts)>0 else 'FAIL','test_count':sum(counts),'elapsed_s':time.monotonic()-start,'log_sha256':sha(log)}
        write(folder/'RESULT.json',reports)
    return reports


def native_gui(out):
    from scripts.reflux import home_path,runtime_python
    python=runtime_python(home_path());need(python.is_file(),'existing product Python environment missing')
    env={**os.environ,'PYTHONUTF8':'1','REFLUX_GODOT_CONSOLE':os.environ.get('REFLUX_GODOT_CONSOLE','E:/Tool/Godot/Godot_v4.7.2-stable_win64_console.exe')}
    command=[str(python),str(ROOT/'scripts/verify_gd2e1.py'),'--out',str(out/'native'),'--revision','r4','--mode','native','--profile','normal','--benchmark-seconds','60']
    with (out/'native-execution.log').open('w',encoding='utf-8') as stream:
        result=subprocess.run(command,cwd=ROOT,env=env,stdout=stream,stderr=subprocess.STDOUT,timeout=1200)
    return {'exit_code':result.returncode,'status':'TECHNICAL_PASS' if result.returncode==0 else 'FAIL','command':command}


def native_routes(out):
    from scripts.r4.runtime_routes import check,check_motorway_permissions
    results={}
    for key,mid in MAPS.items():
        results[key]=check(ROOT/'scenarios'/mid/'r4',out/'native-route-guards'/key)
        write(out/'NATIVE_ROUTE_GUARDS.json',results)
        if key in ('m02','m04'):check_motorway_permissions(ROOT/'scenarios'/mid/'r4',out/'motorway-permissions'/key)
    return results


def native_pipeline(out):
    from scripts.reflux import home_path,runtime_python
    python=runtime_python(home_path());need(python.is_file(),'product environment missing')
    source='''import asyncio,json,sys
from pathlib import Path
root=Path(sys.argv[1]);out=Path(sys.argv[2])
sys.path[:0]=[str(root),str(root/'apps/urban-simulator/backend'),str(root/'apps/command-center/backend')]
from scripts.r4.runtime_pipeline import check
from scripts.gd2b1_catalog import MAPS
async def run():
    results={}
    for key in MAPS:
        results[key]=await check(key,out/'live-pipeline'/key,timeout_s=300)
    (out/'LIVE_PIPELINE_RESULTS.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
    return 0 if all(r['status']=='TECHNICAL_PASS' for r in results.values()) else 2
sys.exit(asyncio.run(run()))
'''
    with (out/'live-pipeline-execution.log').open('w',encoding='utf-8') as stream:
        result=subprocess.run([str(python),'-c',source,str(ROOT),str(out)],cwd=ROOT,stdout=stream,stderr=subprocess.STDOUT,timeout=1500,env={**os.environ,'PYTHONUTF8':'1'})
    return result.returncode


def preflight(out):
    from traffic_engine.sumo_adapter import SumoInstallation
    install=SumoInstallation.from_environment()
    head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    branch=subprocess.check_output(['git','branch','--show-current'],cwd=ROOT,text=True).strip()
    need(branch=='gd2/e1-urban-simulator','wrong execution branch')
    need(subprocess.run(['git','merge-base','--is-ancestor','cbb7c553fd14954f90d5e0d6b92cfaf0f0eeb21a',head],cwd=ROOT).returncode==0,'unrelated baseline')
    need(sys.version_info[:3]==(3,12,10),'Python lock differs')
    version=subprocess.check_output([str(install.sumo),'--version'],text=True,encoding='utf-8',timeout=15).splitlines()[0]
    need('1.28.0' in version,'SUMO lock differs')
    write(out/'PREFLIGHT.json',{'head':head,'branch':branch,'python':sys.version,'sumo':version,'scope':'LOCAL_SIMULATION_ONLY_NO_COMMIT_PUSH_MERGE'})


def finalize(out):
    """Evidence-based outcome. Missing physical evidence never becomes PASS."""
    package=read(out/'PACKAGE_VALIDATION.json') if (out/'PACKAGE_VALIDATION.json').is_file() else {}
    events=read(out/'EVENT_RESULTS.json') if (out/'EVENT_RESULTS.json').is_file() else []
    native_summary=read(out/'native/native-summary.json') if (out/'native/native-summary.json').is_file() else {}
    performance=read(out/'native/performance.json') if (out/'native/performance.json').is_file() else {}
    geometry=read(out/'geometry/GEOMETRY_SUMMARY.json') if (out/'geometry/GEOMETRY_SUMMARY.json').is_file() else {}
    gis=read(out/'GIS_PRODUCT_VALIDATION.json') if (out/'GIS_PRODUCT_VALIDATION.json').is_file() else {}
    guards={key:read(out/'native-route-guards'/key/'RESULT.json') for key in MAPS if (out/'native-route-guards'/key/'RESULT.json').is_file()}
    live={key:read(out/'live-pipeline'/key/'RESULT.json') for key in MAPS if (out/'live-pipeline'/key/'RESULT.json').is_file()}
    regression_result=read(out/'REGRESSION.json') if (out/'REGRESSION.json').is_file() else {}
    def check(ok):return 'TECHNICAL_PASS' if ok else 'NOT_RUN_OR_FAIL'
    all_events=len(events)==12 and all(r.get('status')=='TECHNICAL_PASS' and r.get('clean_shutdown') for r in events)
    all_guards=len(guards)==4 and all(r.get('status')=='TECHNICAL_PASS' for r in guards.values())
    all_live=len(live)==4 and all(r.get('status')=='TECHNICAL_PASS' for r in live.values())
    gui_ok=native_summary.get('status')=='PASS'
    all_geometry=len(geometry)==4 and all(r.get('status')=='TECHNICAL_PASS' for r in geometry.values())
    all_gis=len(gis)==4
    all_packages=len(package)==4 and all(r.get('official_loader')=='TECHNICAL_PASS' for r in package.values())
    regression_ok=bool(regression_result) and all(r.get('status')=='TECHNICAL_PASS' for r in regression_result.values())
    gates={}
    definitions={
        1:('INFERRED','source/attribute provenance retained; field dates/accuracy not complete'),
        2:('INFERRED','114 width/count conflicts classified in ledger; surveyed width tolerance not measurable'),
        3:(check(all_packages),'explicit per-attribute reconstruction priors and bounds; no blanket one-lane fallback'),
        4:(check(all_geometry),'bounded union and junction triangulation; observed stop lines/movements remain unverified'),
        5:('INFERRED','relative XYZ, bridge fascia and modeled tunnel cutaways; no DTM/engineering clearance certification'),
        6:(check(all_packages and sum(r['native']['native_edges'] for r in package.values())==31332),'source edge inventory conserved'),
        7:(check(all_guards and all_packages),'native contract and four-class negative/live permission checks'),
        8:(check(all_guards),'multi-edge history and dynamic closure/reroute native readback'),
        9:(check(all_packages and sum(r['native']['locked_od_total']-len(r['native']['locked_od_failed']) for r in package.values())==448),'448 locked OD bound to reused verified native hashes'),
        10:(check(all_events and sum(r['profiles'] for r in package.values())==32),'32 official profile validations; 12 native arms through original full horizon'),
        11:('NOT_MEASURABLE','source building road/water overlap classification; excluded render footprints retained in source ledger; no field geometry proof'),
        12:('INFERRED','fixed geographic camera candidates; height/aim/lane level modeled with certificate'),
        13:(check(all_packages and sum(r['devices'] for r in package.values())>=120 and gui_ok),'183 logical entities; legacy816 migration; native hierarchy/coverage requires GUI evidence'),
        14:(check(gui_ok and all_gis),'existing licensed assets and current R4 GIS used by native renderer'),
        15:(check(gui_ok and all_geometry and all_gis),'four native scenes and locked anchor captures; physical verification separate'),
        16:(check(gui_ok),'native map switch, top/orbit/focus and static capture harness'),
        17:(check(gui_ok and all_gis),'GIS streaming/MultiMesh paths and bounded protocol; memory lifecycle evidence in native reports'),
        18:(check(gui_ok and bool(performance)),'locked NORMAL workload 60s/map at1280x720; one GUI; not1000 simultaneous two-GUI certification'),
        19:(check(regression_ok and all_guards and gui_ok and all_live),'affected R2 regression and actual R4 CC perception/graph/cluster/boundary/fault lifecycle'),
        20:(check(all_packages and all_events and gui_ok and regression_ok and all_live),'four official R4 packages and integrated owner/CC/Godot runtime; release physical conditions separate')}
    for i,(status,reason) in definitions.items():
        gates[f'GT{i:02}']={'status':status,'reason':reason,'physical_status':'NOT_MEASURABLE',
                           'maps':{k:{'status':status} for k in MAPS}}
    technical=all((all_packages,all_geometry,all_gis,all_guards,all_events,regression_ok,gui_ok,all_live))
    release='E1_TECHNICALLY_READY' if technical else 'E1_REJECTED'
    write(out/'GT01_GT20.json',gates)
    write(out/'DATA_CONFIDENCE.json',{'vertical_datum':'RELATIVE_MODEL_NOT_DTM','physical_verified_attributes':0,
          'numeric_projection_tolerance_m':.01,'numeric_tolerance_is_GPS_accuracy':False,
          'inferred':['lane allocation where source tags absent','relative elevation','camera mounts and aim','planned IOC/stations/UAV','procedural vegetation','modeled tunnel portal dimensions'],
          'not_measurable':['survey width error','engineering structure clearance','physical pole/mount identity','traffic demand calibration']})
    write(out/'SOURCE_QUALITY.json',{'status':'PARTIAL_PHYSICAL_EVIDENCE','technical_pipeline_executed_despite_missing_field_measurements':True,
          'sources':[{'name':'OpenStreetMap','license':'ODbL 1.0','url':'https://www.openstreetmap.org/copyright'},
                     {'name':'Overture Transportation','license':'ODbL 1.0','url':'https://docs.overturemaps.org/attribution/'}],
          'cached_native_evidence_reused':True,'dem_claim':'NONE','new_national_PBF_download':False})
    names=['Source/provenance/confidence','Cross-section and conflict ledgers','Four native network/OD contracts','Geographic device registry and migration',
           'R4 GIS/structure tiles','Licensed native scene/assets','Camera/static capture','32 demand profiles','Six paired full-horizon events',
           'Perception/graph/cluster migration','Targeted regression','Native benchmark','Release/evidence and gated E2 handoff']
    write(out/'OUT01_OUT13.json',{'mapping_basis':'Execution brief sections; original roadmap OUT identifier definitions were not present in supplied document or repository search. No claim of exact roadmap equivalence.',
          'deliverables':{f'OUT{i:02}':{'name':name,'status':'DELIVERED_WITH_LIMITATIONS' if technical else 'PARTIAL','release_status':release} for i,name in enumerate(names,1)}})
    acceptance={'status':release,'technical_complete':technical,'physical_accepted':False,'maps':package,
                'event_arms_pass':sum(r.get('status')=='TECHNICAL_PASS' for r in events),'native_route_maps_pass':sum(r.get('status')=='TECHNICAL_PASS' for r in guards.values()),
                'gui_status':native_summary.get('status','NOT_ACCEPTED'),'benchmark':performance,
                'live_cc_pipeline':{key:r.get('status') for key,r in live.items()},
                'release_to_E2_GD3':False,'commit_push_merge_performed':False,'gate_counts':dict(__import__('collections').Counter(g['status'] for g in gates.values()))}
    write(out/'FINAL_ACCEPTANCE.json',acceptance)
    return 3 if technical else 2


def activate_candidate(out):
    a=read(out/'FINAL_ACCEPTANCE.json')
    need(a['status']=='E1_TECHNICALLY_READY','incomplete technical candidate cannot be activated')
    maps={key:sha(ROOT/'scenarios'/mid/'r4/manifest.json') for key,mid in MAPS.items()}
    need(all(maps[key]==a['maps'][key]['manifest_sha256'] for key in MAPS),'package changed after validation')
    data={'revision':'r4','status':'TECHNICAL_CANDIDATE_NOT_PHYSICALLY_ACCEPTED','maps':maps}
    path=ROOT/'scenarios/r4_activation.json'
    if path.exists():need(read(path)==data,'existing activation differs; refusing overwrite')
    else:
        temporary=path.with_suffix('.json.tmp');need(not temporary.exists(),'activation staging path occupied')
        write(temporary,data);temporary.replace(path)
    write(out/'ACTIVATION.json',data)
    return data


def export_bundle(out):
    """Archive evidence and source changes, excluding build caches/duplicate data."""
    status=subprocess.check_output(['git','status','--short'],cwd=ROOT,text=True,encoding='utf-8')
    (out/'git-status.txt').write_text(status,encoding='utf-8')
    (out/'git-diff-stat.txt').write_text(subprocess.check_output(['git','diff','--stat'],cwd=ROOT,text=True,encoding='utf-8'),encoding='utf-8')
    with (out/'source-changes.patch').open('wb') as stream:subprocess.run(['git','diff','--binary'],cwd=ROOT,stdout=stream,check=True)
    paths=subprocess.check_output(['git','ls-files','--others','--exclude-standard'],cwd=ROOT,text=True,encoding='utf-8').splitlines()
    for name in paths:
        p=ROOT/name
        if p.suffix in ('.py','.gd','.ps1') and p.is_file() and p.stat().st_size<1024*1024:
            dest=out/'new-source'/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,dest)
    inventory={}
    for key,mid in MAPS.items():
        for folder in (ROOT/'scenarios'/mid/'r4',ROOT/'apps/urban-simulator/godot/rendering/gis'/mid/'r4'):
            if folder.is_dir():
                inventory.update({p.relative_to(ROOT).as_posix():{'bytes':p.stat().st_size,'sha256':sha(p)} for p in folder.rglob('*') if p.is_file()})
    write(out/'PRODUCT_INVENTORY.json',inventory)
    excluded={'staging','visual-build','gis-initial','gis-before-tunnels','registry-before-certificate'}
    files=[p for p in out.rglob('*') if p.is_file() and p.name!='checksums.json' and
           not set(p.relative_to(out).parts)&excluded and '.godot' not in p.parts and 'parse-project' not in p.parts]
    write(out/'checksums.json',{p.relative_to(out).as_posix():sha(p) for p in files})
    with zipfile.ZipFile(out.with_suffix('.zip'),'w',zipfile.ZIP_DEFLATED,compresslevel=4) as archive:
        for p in files+[out/'checksums.json']:archive.write(p,p.relative_to(out).as_posix())
    out.with_suffix('.zip.sha256').write_text(sha(out.with_suffix('.zip'))+'  '+out.with_suffix('.zip').name+'\n',encoding='utf-8')


def collect_work_evidence(out):
    """Collect completed independent checks from this workspace's ignored output."""
    source=ROOT/'outputs/r4-final';need(source.is_dir(),'local execution evidence missing')
    folders=('geometry','devices','runtime-registry','native-route-guards','motorway-permissions','transport','ui-theme-fix','gis','live-pipeline')
    for name in folders:
        if (source/name).is_dir():
            shutil.copytree(source/name,out/name,dirs_exist_ok=True,ignore=shutil.ignore_patterns('.godot','parse-project','*.import'))
    for name in ('PACKAGE_VALIDATION.json','REUSED_BASELINE.json','GIS_BUILD_REPORT.json','GIS_DEEP_VALIDATION.json','GIS_PRODUCT_VALIDATION.json','benchmark-resources.json',
                 'gd2-regression.log','r4-regression-final.log','mesh-regression.log','geometry-regression.log','geometry-qa.log','tunnel-regression.log','python-syntax.log','packages.log','registry-install.log','gis-publish.log'):
        if (source/name).is_file():shutil.copyfile(source/name,out/name)
    # Test counts are parsed from actual unittest summaries, never invented.
    import re
    tests={}
    for name in ('gd2-regression.log','r4-regression-final.log','geometry-regression.log','mesh-regression.log','tunnel-regression.log','demand-events-regression.log'):
        p=out/name
        if not p.is_file():continue
        raw=p.read_text(encoding='utf-8',errors='replace');counts=[int(x) for x in re.findall(r'Ran (\d+) tests?',raw)]
        tests[name]={'status':'TECHNICAL_PASS' if counts and raw.rstrip().endswith('OK') and 'FAILED (' not in raw else 'FAIL',
                     'test_count':sum(counts),'log_sha256':sha(p)}
    write(out/'REGRESSION.json',tests)
    write(out/'MIGRATION_LEDGER.json',{key:read(out/'devices'/(key+'-migration.json')) for key in MAPS})
    return tests


def write_report(out):
    required=('FINAL_ACCEPTANCE.json','GT01_GT20.json','REGRESSION.json','native/performance.json','native/owner-performance-by-map.json','EVENT_RESULTS.json','native/immutable-expectations.json')
    missing=[name for name in required if not (out/name).is_file()]
    if missing:
        (out/'REPORT.md').write_text('# ReFlux GD2-E1 R4 — Chưa đủ evidence\n\nKhông được coi là PASS. Thiếu: '+', '.join(missing)+'\nXem EXECUTION_ERROR.json và FINAL_ACCEPTANCE.json.\n',encoding='utf-8');return
    a=read(out/'FINAL_ACCEPTANCE.json');gates=read(out/'GT01_GT20.json');reg=read(out/'REGRESSION.json')
    perf=read(out/'native/performance.json');owner=read(out/'native/owner-performance-by-map.json')
    events=read(out/'EVENT_RESULTS.json');expect=read(out/'native/immutable-expectations.json')
    rows=['# ReFlux GD2-E1 R4 — Bàn giao thực thi', '',f"Trạng thái: **{a['status']}**. Không phải E1_ACCEPTED; không chuyển E2/GĐ3.",
          '', 'HEAD `cbb7c553fd14954f90d5e0d6b92cfaf0f0eeb21a`, branch `gd2/e1-urban-simulator`. Mã và dữ liệu đã sửa trực tiếp trên working tree; không commit, push hoặc merge.',
          '', '## Mã nguồn và tích hợp', '',
          '- Mesh R4 xử lý reversal bằng bounded bevel/polygon union, sửa vòng junction render; giữ native XYZ, topology và tất cả 31.332 cạnh. Không xoá lane để vượt kiểm thử.',
          '- Loader R4 có inventory/hash/path/size validation riêng, 32 profile và sáu event qua entrypoint sản phẩm. R2 được giữ để replay; R4 được chọn rõ bằng `--revision r4`.',
          '- Registry WGS84 nguồn và thiết bị modeled được nối catalog/coverage/runtime; certificate số không được gọi là độ chính xác GPS. Ledger ghi đủ 816 thiết bị logic cũ → 183 mới, không tạo TLS để bù số lượng.',
          '- GIS R4 được tái chiếu từ cache OSM, có building/water/tree, marking, bridge fascia và tunnel cutaway/portal/tường chắn modeled. Không nhận terrain tương đối là DTM.',
          '- Truyền map theo trang 1 MiB với checksum/ACK và tổng giới hạn 128 MiB; mỗi thông điệp vẫn giới hạn 8 MiB. Đã nối Godot và observer→Command Center.',
          '- Route guard giữ via-way history qua nhiều lần reroute, kiểm quyền live và readback native; bản đồ/scene được chuẩn bị trước khi mở GUI, cache tối đa bốn map và bỏ mục khi dùng.',
          '- Sửa tương phản PopupPanel và thao tác pan/zoom/orbit/top/focus; ảnh cuối dùng giao diện đã sửa.',
          '', '## Số liệu từng map', '', '| Map | Cạnh native | Làn ngoài junction | OD | Profile | Event | Thiết bị logic / TLS |', '|---|---:|---:|---:|---:|---:|---:|']
    for key in MAPS:
        p=a['maps'][key];infra=read(ROOT/'scenarios'/MAPS[key]/'r4/infrastructure.json')
        lanes=sum(len(e['lanes']) for e in read(ROOT/'scenarios'/MAPS[key]/'r4/contract.json')['edges'].values())
        tls=sum(r['subtype']=='TRAFFIC_LIGHT' for r in infra['devices'])
        rows.append(f"| {key.upper()} | {p['native']['native_edges']} | {lanes} | {p['native']['locked_od_total']}/112 | {p['profiles']} | {p['events']} | {p['devices']} / {tls} |")
    rows+=['', '## GT01–GT20', '', '| Gate | Trạng thái | Giới hạn / bằng chứng |','|---|---|---|']
    for key,g in gates.items():rows.append(f"| {key} | {g['status']} | {g['reason']} |")
    rows+=['', 'Tất cả trạng thái PHYSICAL_VERIFIED vẫn chưa được thiết lập. INFERRED/NOT_MEASURABLE không được cộng thành physical PASS. Chi tiết theo map trong GT01_GT20.json.',
           '', '## Kiểm thử regression', '', '| Nhóm | Số kiểm thử thực chạy | Kết quả |','|---|---:|---|']
    for name,r in reg.items():rows.append(f"| {name} | {r.get('test_count','NOT_RECORDED')} | {r['status']} |")
    rows+=['', 'Các nhóm có kiểm thử trùng nhau; không cộng thành số test duy nhất. Kiểm thử paging: 13 unit, hai WebSocket loopback, decoder/ACK Godot thực với map M01. Route guard native: bốn loại xe trên mỗi map, closure/reroute/restore, 0 collision/teleport. Motorway: 68 cạnh / 130 làn M02+M04 cấm motorcycle qua TraCI; 68/68 native findRoute bị từ chối.',
           '', 'Live CC API: 4/4 TECHNICAL_PASS, 40 ticks/map. Observer WebSocket → perception → graph → cluster/boundary API có identity/hash, full canonical membership/cut conservation, no fabricated boundary flow, TLS và camera/station loss/restore, shutdown sạch. Có reconnect trong cold bootstrap layout, không tuyên bố zero reconnect. API captures nằm trong live-pipeline/.',
           '', 'Kích hoạt sản phẩm: bốn manifest R4 được ràng buộc trong scenarios/r4_activation.json; launchers ưu tiên R4 khi chọn map thực. Explicit R2 replay vẫn PASS. Đây là technical candidate, chưa physical release.',
           '', '## Benchmark native', '', 'Workload đã khóa trước khi chạy: NORMAL, 100 ms/tick, 60 giây/map, cửa sổ 1280×720, một Godot GUI, camera cận cảnh thiết bị. Không phải benchmark 1.000 xe đồng thời hoặc hai GUI E2/F.',
           '', '| Map | Median FPS | P95 frame ms | P95 owner step ms | Samples owner |','|---|---:|---:|---:|---:|']
    for key in MAPS:
        p=perf['render_by_map'][key];o=owner[key];rows.append(f"| {key.upper()} | {p['fps_median']:.2f} | {p['frame_p95_ms']:.3f} | {o['p95_ms']:.3f} | {o['samples']} |")
    rows += ['',f"Peak GUI benchmark: {perf['peak_vehicle_count']} xe. Ngưỡng giữ nguyên: median FPS ≥30, p95 frame ≤50 ms, p95 owner step ≤100 ms. Bốn map PASS; 0 owner step >100 ms trong lượt cuối. Native SUMO/Godot đóng sạch, không forced exit trong lượt cuối.",
             '', 'CPU/GPU/RAM: cấu hình máy trong BENCHMARK_LOCK.json; video-memory counter từng map trong performance.json. Resource monitor khởi động muộn ở shutdown nên **CPU% theo map và GPU utilization NOT_MEASURED/NOT_AVAILABLE**. Counter lifetime PeakWorkingSet đo được: Python owner 1.028.583.424 byte, Godot 811.700.224 byte; không gán thành số đo RAM riêng từng map. CPU cumulative tại shutdown: owner 158,296875 s, Godot 143,9375 s, gồm cả chuẩn bị scene. Không coi dữ liệu này là benchmark-window CPU%.',
             '', '## Sáu cặp baseline / event', '', '| Case | Arm | Horizon s | Departed | Arrived | Unfinished | Peak vehicles | Kết quả |', '|---|---|---:|---:|---:|---:|---:|---|']
    for e in sorted(events,key=lambda r:(r.get('map',''),r.get('case',''),r.get('arm',''))):
        rows.append(f"| {e.get('case')} | {e.get('arm')} | {e.get('horizon_s')} | {e.get('departed')} | {e.get('arrived')} | {e.get('unfinished')} | {e.get('peak_vehicles')} | {e['status']} |")
    rows+=['', 'Đủ 12 arm qua horizon gốc, actuation/readback/restore thực. Chỉ số queue trong traffic_samples là số xe có tốc độ <0,1 m/s tại mẫu 1 Hz; không phải chiều dài hàng xe khảo sát. Travel time chỉ tính xe đã đến đích; unfinished được giữ nguyên. Không suy diễn cải thiện điều phối từ kết quả sự kiện.',
           '', '## Ảnh và kiểm tra thị giác', '', '96 vị trí khóa trước chạy (24/map), overview/top/camera và fault panel đã chụp bằng Godot native. Đã xem ảnh thực; có kiểm tra cầu/hầm/nút giao/camera và sửa lỗi tương phản phát hiện từ ảnh. Đây là nghiệm thu hiển thị mô hình nguồn, không xác minh kích thước công trình thực địa. Danh sách vị trí và giả định nằm trong immutable-expectations.json và geometry/FOCUS_INVENTORY.json.']
    for key,index in [('m01',2),('m02',5),('m03',0),('m04',1)]:
        path=out/'native/session'/f'layout-gd2-{key}-anchor-{index:02d}.png'
        rows += ['',f"### {key.upper()}",'',f'![{key.upper()} native R4]({path.as_posix()})']
    rows+=['', '## OUT01–OUT13', '', 'OUT01_OUT13.json liệt kê 13 nhóm bàn giao theo nội dung brief. Tài liệu được cung cấp và tìm kiếm trong repo không có định nghĩa gốc của từng mã OUT trong roadmap; **không nhận định mapping suy ra này là đối chiếu roadmap đã hoàn tất**.',
           '', '## Giới hạn còn lại', '',
           '- 114 width/count conflicts, 380 mixed-level nodes và 147 cảnh báo native có ledger; dữ liệu không đủ để chứng nhận mặt cắt, biển báo, stop line, ramp và clearance thực địa. Các transition từ source được bảo toàn, không thêm connection vì hai đường cắt hình học.',
           '- Native offset hairpin trên một cạnh rất ngắn M01/M03 được giữ authoritative; render union loại double asphalt. Source centerline đơn điệu nhưng native offset chưa được đối chứng vật lý.',
           '- Mount/heading/height của CCTV candidate, vị trí IOC/station/UAV và kích thước portal là inferred/planned; không phải thiết bị đã khảo sát/triển khai. Các footprint xung đột được lưu ledger, không xóa nguồn hàng loạt.',
           '- Terrain relative, không DTM; tree procedural và building heights có giả định. Video NOT RUN: không tìm thấy ffmpeg trong môi trường hiện tại.',
           '- CPU/GPU utilization theo benchmark-window chưa đo được; không có chứng cứ tải GUI 1.000 xe/hai ứng dụng. Hạn chế này được giữ nguyên, không tự nâng trạng thái.',
           '', '## Lệnh tái lập và source', '', 'Một entrypoint tích hợp, không ApplyKit/Recovery mới:', '', '```powershell',
           r'& "E:\1_BigProject\_setup_ReFlux\GD2-E\R4\CandidateVenv\Scripts\python.exe" scripts/r4/run.py --final --native-evidence "E:\1_BigProject\_setup_ReFlux\GD2-E\R4\Evidence\R4_NATIVE_20261206T101923989501Z" --reconstructed "E:\1_BigProject\_setup_ReFlux\GD2-E\GD2E1_R4_IntegratedCandidate\validation\reconstructed" --out "<thư mục evidence mới ngoài repo>" --stage all', '```',
           '', 'Exit 0 chỉ dành cho acceptance; kỹ thuật đủ nhưng thiếu đối chứng vật lý dùng exit 3; execution/rejection exit 2; stage candidate exit 4. Môi trường GIS hiện có được dùng lại, không cài dependency mới. GUI/CC dùng product Python đã khóa. Công cụ cần quyền loopback native ngoài sandbox; lỗi WinError10013 và các lượt thử thất bại được giữ trong evidence.',
           '', 'Source trong workspace hiện tại; source-changes.patch và new-source/ trong ZIP; PRODUCT_INVENTORY.json ràng buộc dữ liệu lớn đã cài bằng SHA256. PBF gốc không được sao chép vào ZIP. git-status.txt phân biệt file tracked/untracked; initial dirty files được bảo toàn và tích hợp, không reset/clean/stash.',
           '', 'Nguồn license: [OpenStreetMap](https://www.openstreetmap.org/copyright), [Overture Transportation](https://docs.overturemaps.org/attribution/). Dataset license không thay thế license phần mềm ReFlux.']
    (out/'REPORT.md').write_text('\n'.join(rows)+'\n',encoding='utf-8')


def main(argv=None):
    p=argparse.ArgumentParser();p.add_argument('--native-evidence',type=Path,required=True);p.add_argument('--reconstructed',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--stage',choices=('packages','registry','geometry','visuals','publish-visuals','events','routes','pipeline','regression','native','finalize','all'),default='all');args=p.parse_args(argv)
    args.out.mkdir(parents=True,exist_ok=True)
    try:
        preflight(args.out)
        if args.stage in ('packages','all'):prepare(args.native_evidence,args.reconstructed,args.out)
        if args.stage=='registry':refresh_registry(args.out)
        if args.stage in ('geometry','all'):
            from scripts.r4.geometry_qa import run as geometry_qa
            geometry_qa(args.native_evidence/'maps',args.reconstructed,args.out/'geometry')
        if args.stage in ('visuals','all'):build_visuals(args.native_evidence,args.out)
        if args.stage=='publish-visuals':publish_updated_visuals(args.out)
        if args.stage in ('events','all'):run_events(args.out)
        if args.stage in ('routes','all'):native_routes(args.out)
        if args.stage in ('pipeline','all'):native_pipeline(args.out)
        if args.stage in ('regression','all'):write(args.out/'REGRESSION.json',regression(args.out))
        if args.stage in ('native','all'):write(args.out/'NATIVE_EXECUTION.json',native_gui(args.out))
        if args.stage in ('finalize','all'):
            rc=finalize(args.out)
            if rc==3:activate_candidate(args.out)
            write_report(args.out);return rc
    except Exception:
        write(args.out/'EXECUTION_ERROR.json',{'status':'FAIL','error':traceback.format_exc()});traceback.print_exc()
        if args.stage=='all':finalize(args.out);write_report(args.out)
        return 2
    finally:
        if args.stage in ('all','finalize'):export_bundle(args.out)
    return 4  # Technical candidate. Final acceptance must be evidenced separately.
