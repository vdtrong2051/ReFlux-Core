"""Windows D3: real built UI, actual SUMO/Godot and original C4-B gates.
Browser-side command automation is armed before timing; no CDP in timed run.
Private credentials, DB and browser profile stay in runtime-private.
"""
import argparse,asyncio,contextlib,json,os,secrets,shutil,statistics,sys,time,traceback
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'scripts'),str(ROOT/'apps/command-center/backend'),str(ROOT/'apps/urban-simulator/backend')]
from verify_c4b_live import Browser,Backend,setup_world,layouts,free,check,write,make_urban_load,preflight_load,serve_session,percentile,hidden_overlaps,classify,STARTUP_TIMEOUT_S
from shared.contracts.control_v1 import COMMANDS,policy_from_registry
from cc_backend.storage import Store
from reflux_process import Owned
import reflux

# Test the actual DOM, including two-step confirmation. No test-only actuation API.
AUTOMATION=r'''(()=>{window.__d3Run={status:'RUNNING',rows:[]};const R=window.__d3Run;const el=n=>document.querySelector('[data-testid="d3-'+n+'"]');const sleep=n=>new Promise(r=>setTimeout(r,n));async function wait(f,ms=10000){const end=performance.now()+ms;while(performance.now()<end){if(f())return;await sleep(100);}throw Error('timeout '+String(f));}function choose(n,v){const e=el(n);if(!e||![...e.options].some(o=>o.value===v))throw Error('missing '+n+' '+v);e.value=v;e.dispatchEvent(new Event('change',{bubbles:true}));}function text(n,v){el(n).value=String(v);el(n).dispatchEvent(new Event('input',{bubbles:true}));}function read(){try{return JSON.parse(el('result').textContent)}catch{return null;}}async function send(action,expected,value){choose('action',action);if(value!==undefined)text('value',value);text('lease',30);await wait(()=>el('submit')&&!el('submit').disabled);const before=read()?.command_id;el('submit').click();if(action!=='INSPECT_TARGET'){await wait(()=>el('confirm')&&!el('confirm').hidden&&!el('confirm').disabled);if(read()?.command_id!==before)throw Error('command before confirmation');el('confirm').click();}await wait(()=>{const r=read();return r&&r.command_id!==before&&['APPLIED','REJECTED','UNKNOWN'].includes(r.state)});const r=read();if(r.state!==expected)throw Error(action+' '+JSON.stringify(r));R.rows.push({action,tick:window.__refluxProbe.view().tick,row:r});return r;}async function run(){await wait(()=>window.__refluxProbe.view().state==='Running'&&window.__refluxProbe.view().tick>=60&&el('submit')&&!el('submit').disabled,25000);choose('actor','edge');choose('target','J00_W0_0');const orig=await send('INSPECT_TARGET','APPLIED');const old=orig.result.detail.readback.speed_mps;const speed=await send('SET_SPEED_LIMIT','APPLIED',36);if(Math.abs(speed.result.detail.readback.speed_mps-10)>.02)throw Error('actual speed');await wait(()=>el('active').textContent.includes('J00_W0_0'));R.leaseSeen=true;await sleep(500);const restored=await send('RESTORE_DEFAULT','APPLIED');if(Math.abs(restored.result.detail.readback.speed_mps-old)>.02)throw Error('actual restore');const invalid=await send('SET_SPEED_LIMIT','REJECTED',99);if(invalid.result.code!=='SPEED_OUT_OF_BOUNDS')throw Error('wrong rejection');choose('actor','scout');choose('target','J00_W0_0');if([...el('action').options].some(o=>o.value!=='INSPECT_TARGET'))throw Error('scout capabilities');R.scoutFiltered=true;choose('actor','ioc');choose('target','simulator');const fb=await send('ACTIVATE_FALLBACK','APPLIED');if(fb.result.detail.readback.fallback!=='IOC_REQUEST')throw Error('fallback readback');await wait(()=>el('state').textContent.includes('IOC_REQUEST'));const end=await send('RESTORE_DEFAULT','APPLIED');if(end.result.detail.readback.fallback!==null)throw Error('fallback not cleared');await wait(()=>!el('state').textContent.includes('IOC_REQUEST'));R.status='PASS';}void run().catch(e=>{R.status='FAIL';R.error=String(e);});return true})()'''

def policy_fixture(private,network,db):
    identity=dict(map_id=network.map.map_id,map_revision=network.map.revision,map_hash=network.map.content_hash(),geometry_hash=network.geometry_hash())
    ids={x['lane_id'] for x in network.map.to_dict()['lanes']};check('J00_W0_0' in ids,'benchmark lane missing')
    targets={'J00_W0_0':{'kind':'LANE','zone':'west'},'J10':{'kind':'SIGNAL','zone':'west'}}
    store=Store(db)
    def put(id_,kind,parent=None,zone=None,caps=()):store.put(id_,dict(kind=kind,name=id_,parent_id=parent,zone_id=zone,availability='AVAILABLE',capabilities=list(caps),spatial=None))
    put('ioc','IOC',caps=sorted(COMMANDS));put('west','ZONE','ioc');put('edge','EDGE_STATION','ioc','west',sorted(COMMANDS-{'ACTIVATE_FALLBACK'}));put('command','COMMAND_UAV','edge','west',['INSPECT_TARGET']);put('scout','SCOUT_UAV','command','west',['INSPECT_TARGET'])
    policy=policy_from_registry(store.list(),['ioc','edge','command','scout'],targets,identity,dict(min_speed_mps=2,max_speed_mps=13.89,min_green_s=5,max_green_s=60,max_lease_ms=30000,heartbeat_timeout_ms=3000));p=private/'d2-policy.json';write(p,policy);return p

async def open_workspace(b):
    await b.js("[...document.querySelectorAll('.sidebar nav button')].find(e=>e.textContent==='Điều hành').click()")
    await b.wait("!!document.querySelector('[data-testid=d3-submit]')")

async def preflight(out,private,port,obs):
    access=private/'d1-access.json';write(access,{'token':secrets.token_hex(32)});os.environ['REFLUX_D1_ACCESS']=str(access);os.environ.pop('REFLUX_D2_POLICY',None)
    backend=Backend(private/'backend.log',private/'cc.sqlite3',port,obs);b=None
    try:
        await asyncio.to_thread(backend.start);b=Browser(private/'browser',port=port);await b.start();await open_workspace(b)
        await b.wait("document.querySelector('[data-testid=d3-state]').textContent.includes('Chưa có policy')",timeout=20)
        check(await b.js("document.querySelector('[data-testid=d3-submit]').disabled"),'no-policy control enabled')
        await layouts(b,out);await open_workspace(b);await b.screenshot(out/'operator-standby.png');check(not b.errors,'browser preflight runtime errors')
        write(out/'report.json',{'status':'PASS','no_policy_disabled':True,'four_layouts':True,'scope':'actual built browser with real backend, simulator absent'})
    finally:
        try:
            if b:await b.stop()
        finally:await asyncio.to_thread(backend.stop)


def validate_benchmark(snap,report,runpath):
    rows=snap['rows'];intervals=snap['intervals'];owner=json.loads((runpath/'observer-identity.json').read_text());signal_trace=json.loads((runpath/'signal-trace.json').read_text());counts=report['counts']
    ticks=[r['tick'] for r in rows];check(ticks==sorted(set(ticks)) and all(1<=t<=600 for t in ticks),'browser tick order')
    check(all(r['session']==owner['session_id'] and r['run']==owner['run_id'] and all(r[k]==owner[k] for k in ('map_id','map_revision','map_hash','geometry_hash')) for r in rows),'browser map/run identity')
    check(all(r['count']==counts[r['tick']-1] and r['signals']==signal_trace[str(r['tick'])] for r in rows),'browser count or signal mismatch')
    check(all(r['state']=='Running' or r['tick']==600 and r['state']=='Paused' for r in rows),'false stale/paused')
    check(not snap['errors'],'browser probe errors');faults=[r for r in snap['states'] if r['run']==owner['run_id'] and (r['state'] in ('Stale','Error','Disconnected') or r['state']=='Resynchronizing' and r['tick']!=0 or r['state']=='Running' and r['tick']==0)]
    startup=owner['timed_start_ms']-owner['startup_tick0_ms'];receipts=snap['receipts'];rt=[r['tick'] for r in receipts]
    check(rt==sorted(set(rt)) and all(1<=t<=600 for t in rt),'browser receipt tick order');check(all(r['session']==owner['session_id'] and r['run']==owner['run_id'] for r in receipts),'receipt identity');check(set(ticks)<=set(rt),'draw without receipt')
    hidden=hidden_overlaps(snap['visibility'],owner['timed_start_ms'],owner['timed_end_ms'])
    def p95(v):return percentile(v,.95) if v else None
    metrics={'vehicles':1000,'ticks':600,'received':len(rt),'drawn':len(ticks),'drop_pct':100*(600-len(ticks))/600,'receipt_p95_ms':p95([r['receipt_ms'] for r in receipts]),'drawn_receipt_p95_ms':p95([r['receipt_ms'] for r in rows]),'draw_p95_ms':p95([r['draw_ms'] for r in rows]),'browser_fps_median':1000/statistics.median(intervals) if intervals and min(intervals)>0 else None,'browser_frame_p95_ms':p95(intervals),'godot':report['metrics'],'startup_ms':startup,'state_faults':faults,'hidden_overlaps':hidden}
    def le(k,n):return metrics[k] is not None and metrics[k]<=n
    rg={'startup_and_state':not faults and 0<=startup<=STARTUP_TIMEOUT_S*1000,'terminal_receipt':600 in rt,'receipt_drop':len(rt)>=570,'receipt_p95':le('receipt_p95_ms',250)}
    dg={'terminal_draw':600 in ticks,'drop':metrics['drop_pct']<=5,'drawn_receipt_p95':le('drawn_receipt_p95_ms',250),'draw_p95':le('draw_p95_ms',250),'fps':metrics['browser_fps_median'] is not None and metrics['browser_fps_median']>=30,'frame_p95':le('browser_frame_p95_ms',50),'interval_evidence':len(intervals)>=600 and min(intervals,default=0)>0}
    metrics.update(status=classify(rg,dg,hidden),receipt_gates=rg,draw_gates=dg);return metrics

async def benchmark(out,private,port,obs):
    temp,project,godot,install,catalog=await setup_world(private)
    b=None;backend=None
    try:
        scenario=make_urban_load(private/'fixtures'/'urban-1000',catalog['sandbox'][0],1000);await asyncio.to_thread(preflight_load,private/'preflight-1000',install,scenario,1000)
        access=private/'d1-access.json';write(access,{'token':secrets.token_hex(32)});os.environ['REFLUX_D1_ACCESS']=str(access)
        db=private/'cc.sqlite3';os.environ['REFLUX_D2_POLICY']=str(policy_fixture(private,catalog['sandbox'][1],db))
        backend=Backend(private/'backend.log',db,port,obs);await asyncio.to_thread(backend.start);b=Browser(private/'browser',port=port,size=(1920,1080));await b.start();await open_workspace(b)
        async def prepare_owner():
            await b.prepare();await b.js('window.__refluxProbe.reset()');check(await b.js(AUTOMATION),'browser scenario arm failed')
        runpath=private/'integrated';report=await serve_session(runpath,project,godot,install,{**catalog,'1000':(scenario,catalog['sandbox'][1])},'bench','1000','1920x1080',obs,before_owner=prepare_owner,window_position='0,0')
        snap=await b.snapshot();write(out/'browser-trace.json',snap);actions=await b.js('window.__d3Run');write(out/'operator-actions.json',actions);metrics=validate_benchmark(snap,report,runpath);write(out/'benchmark.json',metrics)
        check(actions and actions['status']=='PASS' and actions.get('leaseSeen') and actions.get('scoutFiltered'),'UI workflow failed: '+str(actions));check(len(actions['rows'])==6,'command count');check(len({x['row']['command_id'] for x in actions['rows']})==6,'duplicate UI command id');check(all(1<=x['tick']<600 for x in actions['rows']),'command outside measured ticks');check(report['ui']['d3_seen'].get('J00_W0_0')=='SET_SPEED_LIMIT','Godot did not observe verified lease');check(not b.errors,'browser runtime errors');check(metrics['status']=='PASS','integrated performance '+str(metrics['status']))
        latency=[]
        for x in actions['rows']:
            events={e['state']:e['at_ms'] for e in x['row']['events']};check(all(k in events for k in ('SENT','ACKNOWLEDGED',x['row']['state'])),'command lifecycle incomplete');latency.append({'ack':events['ACKNOWLEDGED']-events['SENT'],'decision':events[x['row']['state']]-events['SENT']})
        check(min(x['ack'] for x in latency)>=0 and min(x['decision'] for x in latency)>=0 and percentile([x['ack'] for x in latency],.95)<=250 and percentile([x['decision'] for x in latency],.95)<=500,'command latency gate')
        write(out/'command-latency.json',latency);await b.screenshot(out/'operator-after.png');write(out/'report.json',{'status':'PASS','metrics':metrics,'ui_actions':6,'godot_lease':report['ui']['d3_seen'],'scope':'actual 1000 vehicles, 600 ticks, real UI mutations, no timed CDP'})
    finally:
        try:
            if b:await b.stop()
        finally:
            try:
                if backend:await asyncio.to_thread(backend.stop)
            finally:temp.cleanup()


def collect(out,private):
    # Only explicit test evidence; never export profiles, policy access, or DB.
    allowed={'backend.log','browser.log','browser_shutdown.json','environment-preflight.json','browser-launch.json','godot-import.log','godot.log','server.json','ui.json','signal-trace.json','observer-identity.json','process-resources.json','sumo.log','sumo-1.log','preflight.json','layout-urban-overview.png','layout-urban-close.png'}
    target=out/'native-evidence';target.mkdir(exist_ok=True)
    for p in private.rglob('*'):
        if p.is_file() and p.name in allowed and 'profile' not in p.parts:
            d=target/p.relative_to(private);d.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,d)


def worker(out,home,mode):
    private=out/'runtime-private';private.mkdir();cfg,env=reflux.config(home);os.environ.update(env);port,obs=cfg['center_port'],cfg['observer_port'];free(port);free(obs)
    try:asyncio.run((preflight if mode=='preflight' else benchmark)(out,private,port,obs))
    except BaseException as exc:
        traceback.print_exc();write(out/'failure.json',{'status':'FAIL','error':repr(exc)});raise
    finally:collect(out,private)


def main():
    p=argparse.ArgumentParser();p.add_argument('--source-home',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--mode',choices=('preflight','benchmark'),required=True);p.add_argument('--worker',action='store_true');a=p.parse_args();out=a.output.resolve();check(os.name=='nt','native Windows required');check(not out.is_relative_to(ROOT),'external evidence required')
    if a.worker:worker(out,a.source_home,a.mode);return 0
    out.mkdir(parents=True,exist_ok=False);_,env=reflux.config(a.source_home);env.pop('REFLUX_D1_ACCESS',None);env.pop('REFLUX_D2_POLICY',None)
    proc=Owned(sys.executable,Path(__file__),['--source-home',a.source_home,'--output',out,'--mode',a.mode,'--worker'],out/'worker.log',env)
    try:proc.proc.wait(timeout=900 if a.mode=='benchmark' else 180)
    finally:
        row=proc.stop(timeout=15);write(out/'shutdown.json',row)
    check(row['clean'] and row['job_verified'] and row['job_active_before_cleanup']==0,'owned native Job failed; inspect worker.log');check(json.loads((out/'report.json').read_text())['status']=='PASS','live result not PASS');return 0
if __name__=='__main__':sys.exit(main())
