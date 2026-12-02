"""180 s headless integration of real SUMO owner, D1 TCP/SQLite and D2 controller.
UI performance is verified separately by the unchanged D3 native benchmark.
No production runtime changes, safety overrides, or physical device actuation.
"""
import argparse, asyncio, contextlib, json, math, os, secrets, sqlite3, sys, time, traceback
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'scripts'),str(ROOT/'apps/urban-simulator/backend'),str(ROOT/'apps/command-center/backend')]

TICKS=1800

def need(ok,msg):
    if not ok:raise RuntimeError(msg)

def p95(v):
    need(bool(v) and all(math.isfinite(x) and x>=0 for x in v),'invalid latency samples')
    return sorted(v)[math.ceil(len(v)*.95)-1]

def write(p,data):p.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')

def validate_report(r):
    need(r['ticks']==TICKS and 178<=r['duration_s']<=190,'1800-tick pacing gate')
    need([w['tick'] for w in r['windows']]==[600,1200,1800] and all(w['mean_speed_mps']>=2 and w['moving_fraction']>=.5 and w['step_p95_ms']<=100 for w in r['windows']),'movement/step gate')
    need(r['minimum_count']==1000 and r['maximum_count']==1000,'load gate')
    need(r['ack_p95_ms']<=250 and r['decision_p95_ms']<=500,'command latency gate')
    need(len(r['checks'])==12 and set(r['checks'])=={'normal','duplicate','conflict','authority','expiry','manual_fallback','heartbeat_loss','reconciliation','periodic_control','reset','sqlite','shutdown'},'missing E gates')
    need(r['old_run']!=r['new_run'] and len(r['adapters'])==2 and all(x['exit']==0 and not x['forced'] and x['closed'] for x in r['adapters']),'reset/shutdown gate')
    need(r['fixture_before']==r['fixture_after'],'fixture changed')

async def worker(out,home):
    import reflux
    from traffic_engine.sumo_adapter import SumoAdapter,SumoInstallation
    from traffic_engine.runtime import SimulationRuntime
    from geometry_pipeline.network import read_network
    from urban_world import world
    from urban_world.live import CATALOG,MIX,add_types
    from benchmark_c3c2 import check_load_tick
    from c6_soak_fixture import scaled_definition,balanced_routes,fixture_hashes
    from shared.contracts.command_v1 import IDENTITY,now_ms
    from shared.contracts.control_v1 import COMMANDS,policy_from_registry
    from simulator_ui.control_engine import Controller
    from simulator_ui.command_gateway import managed_gateway
    from cc_backend.command_service import Channel,Dispatcher,Journal,heartbeat_loop
    from cc_backend.storage import Store
    private=out/'runtime-private';private.mkdir();cfg,env=reflux.config(home);os.environ.update(env)
    # Same C6 4x geometry and 1800-second route *length*, not 1800 s runtime.
    install=SumoInstallation(env['SUMO_HOME']);definition=scaled_definition(world.definition(),4)
    scenario=world.write_fixture(private/'network',install,definition)
    folder=scenario.config_file.parent
    plan=balanced_routes(folder/'sandbox.net.xml',folder/'routes.rou.xml',CATALOG,MIX,add_types,1800)
    cfgxml=ET.parse(scenario.config_file);proc=ET.SubElement(cfgxml.getroot(),'processing');ET.SubElement(proc,'eager-insert',value='true');cfgxml.write(scenario.config_file,encoding='utf-8',xml_declaration=True)
    net=read_network(folder/'sandbox.net.xml',scenario.map_id,scenario.map_revision)
    identity=dict(map_id=net.map.map_id,map_revision=net.map.revision,map_hash=net.map.content_hash(),geometry_hash=net.geometry_hash())
    target='J00_W0_0';need(target in {x['lane_id'] for x in net.map.to_dict()['lanes']},'fixture lane missing')
    # Off-perimeter approach deliberately used for lease safety/recovery tests;
    # D3 separate workload tests active traffic and browser/Godot rendering.
    db=private/'registry.sqlite3';store=Store(db)
    def put(i,k,parent=None,zone=None,caps=()):store.put(i,dict(kind=k,name=i,parent_id=parent,zone_id=zone,availability='AVAILABLE',capabilities=list(caps),spatial=None))
    put('ioc','IOC',caps=sorted(COMMANDS));put('west','ZONE','ioc');put('edge','EDGE_STATION','ioc','west',sorted(COMMANDS-{'ACTIVATE_FALLBACK'}));put('command','COMMAND_UAV','edge','west',['INSPECT_TARGET']);put('scout','SCOUT_UAV','command','west',['INSPECT_TARGET'])
    policy=policy_from_registry(store.list(),['ioc','edge','command','scout'],{target:{'kind':'LANE','zone':'west'}},identity,dict(min_speed_mps=2,max_speed_mps=13.89,min_green_s=5,max_green_s=60,max_lease_ms=30000,heartbeat_timeout_ms=3000))
    access=private/'d1-access.json';write(access,{'token':secrets.token_hex(32)});policyfile=private/'d2-policy.json';write(policyfile,policy);os.environ['REFLUX_D1_ACCESS']=str(access);os.environ['REFLUX_D2_POLICY']=str(policyfile)
    adapters=[]
    def factory(s):
        a=SumoAdapter(s,install,out/f'sumo-{len(adapters)+1}.log');adapters.append(a);return a
    runtime=SimulationRuntime(scenario,factory);session=secrets.token_hex(16)
    # Test-only headless observation projection; no mock engine/clock. Owner stays on one thread.
    class Observation:
        latest=None
        def safe_publish(self,workspace):
            snap=runtime.snapshot;active=runtime.status.value in ('RUNNING','PAUSED')
            self.latest={**identity,'session_id':session,'run_id':snap.session.run_id if snap and active else None,'tick':snap.session.tick if snap and active else None,'status':runtime.status.value,'frame':{'sent_ms':now_ms()} if active else None}
    observer=Observation();workspace=SimpleNamespace(runtime=runtime,close=runtime.stop)
    report={'status':'FAIL','scope':'real headless SUMO, actual TCP gateway and SQLite; synthetic C6 4x; off-loop control lane; no browser FPS or long-soak memory claim','fixture_before':fixture_hashes(scenario),'checks':[],'windows':[],'events':[],'ticks':0}
    write(out/'fixture-plan.json',{'identity':identity,'route_plan':plan,'files':report['fixture_before']})
    channel=Channel(access);dispatcher=Dispatcher(Journal(db),channel);heart=None;actions=None;steps=[];counts=[];movement=[];latencies=[]
    async def until_tick(n):
        deadline=time.monotonic()+40
        while (observer.latest or {}).get('tick',0)<n:
            need(runtime.status.value=='RUNNING' and time.monotonic()<deadline,'owner stopped or tick deadline');await asyncio.sleep(.05)
    async def wait_pred(fn,seconds=7):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            if await fn():return
            await asyncio.sleep(.15)
        raise RuntimeError('E recovery predicate timed out')
    def mark(name):report['checks'].append(name);print('[PASS] '+name,flush=True)
    async def send(action,target_=target,actor='edge',payload=None,expected='APPLIED',code=None,context=None):
        ctx=context or await channel.context();cmd=dict(schema_version=1,command_id='e-'+secrets.token_hex(12),issuer_id=actor,target_id=target_,command_type=action,issued_ms=now_ms(),ttl_ms=10000,payload=payload or {},**{k:ctx[k] for k in IDENTITY})
        row=await dispatcher.submit(cmd);report['events'].append({'command':cmd,'row':row})
        need(row['state']==expected and (code is None or row['result']['code']==code),f'{action}: {row}')
        times={e['state']:e['at_ms'] for e in row['events']};need(row['attempts']==1 and {'SENT','ACKNOWLEDGED',expected}<=set(times),'command lifecycle')
        latencies.append((times['ACKNOWLEDGED']-times['SENT'],times[expected]-times['SENT']))
        return cmd,row,(row.get('result') or {}).get('detail',{}).get('readback')
    async def inspect():return (await send('INSPECT_TARGET'))[2]
    async def scenario_actions(control):
        nonlocal heart,dispatcher
        await until_tick(60);original=await inspect();speed=min(10.,original['speed_mps']*.9);need(speed>=2,'native speed out of range')
        cmd,row,rb=await send('SET_SPEED_LIMIT',payload={'speed_mps':speed,'lease_ms':15000});need(abs(rb['speed_mps']-speed)<=.02,'readback');mark('normal')
        need(await dispatcher.submit(cmd)==row and len(control.leases)==1,'duplicate changed result');mark('duplicate')
        await send('SET_SPEED_LIMIT',actor='ioc',payload={'speed_mps':speed,'lease_ms':5000},expected='REJECTED',code='CONFLICTING_LEASE');mark('conflict')
        await send('SET_SPEED_LIMIT',actor='scout',payload={'speed_mps':speed,'lease_ms':5000},expected='REJECTED',code='AUTHORITY_DENIED');mark('authority')
        await send('RESTORE_DEFAULT');need(abs((await inspect())['speed_mps']-original['speed_mps'])<=.02,'restore')
        await send('SET_SPEED_LIMIT',payload={'speed_mps':speed,'lease_ms':1500})
        async def expired():return not (await channel.context())['d2']['active_leases']
        await wait_pred(expired);need(abs((await inspect())['speed_mps']-original['speed_mps'])<=.02,'expiry readback');mark('expiry')
        await until_tick(300);await send('SET_SPEED_LIMIT',payload={'speed_mps':speed,'lease_ms':15000});await send('ACTIVATE_FALLBACK','simulator','ioc');need((await channel.context())['d2']['fallback']=='IOC_REQUEST' and abs((await inspect())['speed_mps']-original['speed_mps'])<=.02,'manual fallback readback');await send('RESTORE_DEFAULT','simulator','ioc');mark('manual_fallback')
        await until_tick(600);cmd,row,_=await send('SET_SPEED_LIMIT',payload={'speed_mps':speed,'lease_ms':30000});before=await channel.context();heart.cancel();await asyncio.gather(heart,return_exceptions=True);heart=None
        async def lost():return (await channel.context())['d2']['fallback']=='HEARTBEAT_LOST'
        await wait_pred(lost,8);after=await channel.context();need(before['run_id']==after['run_id'] and after['tick']>before['tick'] and after['d2']['active_leases']==0 and abs((await inspect())['speed_mps']-original['speed_mps'])<=.02,'heartbeat restore');mark('heartbeat_loss')
        dispatcher=Dispatcher(Journal(db),Channel(access));need(await dispatcher.submit(cmd)==row,'journal reconciliation');heart=asyncio.create_task(heartbeat_loop());await send('RESTORE_DEFAULT','simulator','ioc');mark('reconciliation')
        for tick in (900,1200,1500):
            await until_tick(tick);await send('SET_SPEED_LIMIT',payload={'speed_mps':speed,'lease_ms':15000});await send('RESTORE_DEFAULT');need(abs((await inspect())['speed_mps']-original['speed_mps'])<=.02,'periodic restore')
        mark('periodic_control')
    try:
        runtime.start();observer.safe_publish(workspace)
        async with managed_gateway(observer,workspace) as control:
            need(control is not None,'control missing');heart=asyncio.create_task(heartbeat_loop());actions=asyncio.create_task(scenario_actions(control));start=time.monotonic();report['old_run']=observer.latest['run_id']
            for tick in range(1,TICKS+1):
                await asyncio.sleep(max(0,start+tick*.1-time.monotonic()))
                if actions.done():actions.result()
                t=time.perf_counter();snap=runtime.step();steps.append((time.perf_counter()-t)*1000);observer.safe_publish(workspace);e=snap.engine;conn=runtime.engine.conn
                check_load_tick(tick,len(e.vehicles),1000,len(e.arrived),len(e.unavailable),conn.simulation.getCollidingVehiclesNumber(),conn.simulation.getStartingTeleportNumber())
                if tick>=10:counts.append(len(e.vehicles))
                if tick>=10 and tick%10==0:
                    speeds=[v.speed_mps for v in e.vehicles];movement.append((sum(speeds)/len(speeds),sum(v>.1 for v in speeds)/len(speeds)))
                report['ticks']=tick
                if tick%600==0:
                    report['windows'].append({'tick':tick,'mean_speed_mps':sum(x[0] for x in movement)/len(movement),'moving_fraction':sum(x[1] for x in movement)/len(movement),'step_p95_ms':p95(steps[-600:])});movement.clear();print(f'[E] {tick}/{TICKS} ticks',flush=True)
            report['duration_s']=time.monotonic()-start;need(actions.done(),'scenario actions incomplete at terminal tick');actions.result();report.update(minimum_count=min(counts),maximum_count=max(counts))
            # New real SUMO run, same Gateway; unique new command ID with old context must fail.
            old=await channel.context();runtime.reset();observer.safe_publish(workspace);report['new_run']=observer.latest['run_id'];control.maintain();await send('SET_SPEED_LIMIT',context=old,payload={'speed_mps':5,'lease_ms':15000},expected='REJECTED',code='CONTEXT_MISMATCH');need(report['old_run']!=report['new_run'],'reset identity');mark('reset')
            heart.cancel();await asyncio.gather(heart,return_exceptions=True);heart=None
            report['controller_events']=list(control.events);need(control.fault is None and not control.leases,'controller fault or lease retained after reset')
        with contextlib.closing(sqlite3.connect(db)) as con:
            need(con.execute('PRAGMA quick_check').fetchone()[0]=='ok' and not con.execute('PRAGMA foreign_key_check').fetchall(),'SQLite integrity');need(con.execute('SELECT COUNT(*) FROM d1_commands').fetchone()[0]==len(report['events']),'journal count');mark('sqlite')
        runtime.stop();report['adapters']=[{'exit':a.exit_code,'forced':a.forced_shutdown,'closed':a.proc is None} for a in adapters];need(not access.with_name('d1-endpoint.json').exists(),'stale endpoint');mark('shutdown')
        report.update(ack_p95_ms=p95([x[0] for x in latencies]),decision_p95_ms=p95([x[1] for x in latencies]),fixture_after=fixture_hashes(scenario));validate_report(report);report['status']='PASS'
    finally:
        for task in (actions,heart):
            if task and not task.done():task.cancel();await asyncio.gather(task,return_exceptions=True)
        try:runtime.stop()
        finally:write(out/'report.json',report)

def main():
    p=argparse.ArgumentParser();p.add_argument('--source-home',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--worker',action='store_true');a=p.parse_args();out=a.output.resolve();need(os.name=='nt' and not out.is_relative_to(ROOT),'Windows external evidence required')
    if a.worker:asyncio.run(worker(out,a.source_home));return 0
    from reflux_process import Owned
    import reflux
    out.mkdir(parents=True,exist_ok=False);_,env=reflux.config(a.source_home);env.pop('REFLUX_D1_ACCESS',None);env.pop('REFLUX_D2_POLICY',None)
    child=Owned(sys.executable,Path(__file__),['--source-home',a.source_home,'--output',out,'--worker'],out/'worker.log',env)
    try:child.proc.wait(timeout=330)
    finally:row=child.stop(timeout=15);write(out/'shutdown.json',row)
    need(row['clean'] and row['job_verified'] and not row['forced'] and row['job_active_before_cleanup']==0,'native Job shutdown gate');r=json.loads((out/'report.json').read_text(encoding='utf-8'));need(r['status']=='PASS','E stability failed');validate_report(r);return 0
if __name__=='__main__':sys.exit(main())
