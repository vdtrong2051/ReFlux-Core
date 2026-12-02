"""Repeat managed lifecycle and actual SUMO resets; no manual window actions."""
import argparse, asyncio, contextlib, json, os, sys, time, traceback
from pathlib import Path
from c6_checks import require,write
from reflux import Supervisor,config,external,port_free,get


def wait(fn,timeout=30):
    until=time.monotonic()+timeout;last=None
    while time.monotonic()<until:
        try:
            last=fn()
            if last:return last
        except (OSError,ValueError,RuntimeError):pass
        time.sleep(.2)
    raise RuntimeError('condition timeout '+str(last))


def attest(status,names):
    require(set(status['services'])==set(names),'missing service')
    require(all(v['alive'] and v['job_verified'] and v['pid']==v['interpreter_pid'] and v['job_active']>=1 for v in status['services'].values()),'unattested or dead service')


def cycles(out,source):
    home=out/'isolated-home';home.mkdir();c,_=config(source);c.update(observer_port=8766,center_port=8767);write(home/'config.json',c)
    events=[];names=('backend','browser','simulator')
    def active():
        s=get(8767,'/api/v1/status');return s if s['state']=='Running' and (s['tick'] or 0)>=10 else None
    def free():port_free(8766);port_free(8767);return True
    for i in range(1,11):
        wait(free,15);session=home/'runs'/f'cycle-{i:02d}';session.mkdir(parents=True);s=Supervisor(home,Path(sys.executable),session)
        print(f'[CYCLE] {i}/10',flush=True);report=None
        try:
            state=s.start('demo');attest(state,names);first=wait(active,60);restarts=[]
            if i==1:
                for j in range(1,6):
                    old=s.status();attest(old,names);before=wait(active)
                    new=s.restart_center();attest(new,names);after=wait(active,60)
                    require(after['run_id']==first['run_id']==before['run_id'] and after['tick']>before['tick'],'restart did not retain advancing run')
                    require(new['services']['backend']['pid']!=old['services']['backend']['pid'] and all(new['services'][n]['pid']==old['services'][n]['pid'] for n in ('browser','simulator')),'restart process isolation')
                    restarts.append({'index':j,'run':after['run_id'],'before':before['tick'],'after':after['tick'],'backend_pid':new['services']['backend']['pid']});write(out/'restarts.json',restarts)
            report={'cycle':i,'start':state,'run_id':first['run_id'],'restarts':restarts}
        finally:
            stop=s.shutdown();write(out/f'shutdown-{i:02d}.json',stop)
            require(stop['status']=='PASS' and set(stop['services'])==set(names) and all(v['clean'] and not v['forced'] and v['job_verified'] and v['job_active_before_cleanup']==0 for v in stop['services'].values()),'unclean managed cycle '+str(i))
        reports=list(session.glob('simulator-*/runtime/session/server.json'));require(len(reports)==1,'missing owner shutdown report');r=json.loads(reports[0].read_text(encoding='utf-8'))
        require(r['godot_exit']==0 and not r['failures'] and bool(r['adapters']) and all(a['exit']==0 and not a['forced'] and a['process_closed'] for a in r['adapters']),'SUMO shutdown not clean');wait(free,15)
        report['shutdown']=stop;events.append(report);write(out/'cycles.json',events)
    require(len(events)==10 and len(events[0]['restarts'])==5,'cycle/restart coverage')
    return events


async def resets(out):
    from run_simulator_ui import fixture_catalog,SumoInstallation,SumoAdapter,WorkspaceController,Observer
    from verify_c4b_live import Backend,free
    out.mkdir();free(8766);free(8767);install=SumoInstallation.from_environment();catalog=await asyncio.to_thread(fixture_catalog,out/'fixtures',install)
    ctrl=WorkspaceController(catalog,lambda s,n:SumoAdapter(s,install,out/f'sumo-{n}.log'),'sandbox');obs=Observer();obs.publish(ctrl);backend=Backend(out/'backend.log',out/'cc.sqlite3');seq=0;runs=[];trace=[]
    def action(name):
        nonlocal seq
        seq+=1;ctrl.command({'kind':'control','action':name,'request_id':str(seq)});obs.publish(ctrl)
    async def state(predicate,timeout=15):
        until=time.monotonic()+timeout
        while time.monotonic()<until:
            s=await asyncio.to_thread(get,8767,'/api/v1/status')
            if predicate(s):return s
            await asyncio.sleep(.05)
        raise RuntimeError('reset state timeout')
    try:
        await asyncio.to_thread(backend.start)
        async with obs.listen(8766):
            await state(lambda s:s['state']=='Connected')
            for i in range(6):
                action('start' if i==0 else 'reset');run=ctrl.frame['run_id'];require(run not in runs and ctrl.frame['tick']==0,'reset identity');runs.append(run)
                await state(lambda s:s['run_id']==run and s['tick']==0 and s['state']=='Resynchronizing')
                for _ in range(5):ctrl.step();obs.publish(ctrl);await asyncio.sleep(.1)
                x=await state(lambda s:s['run_id']==run and s['tick']==5 and s['state']=='Running');action('pause');await state(lambda s:s['state']=='Paused' and s['run_id']==run and s['tick']==5)
                await asyncio.sleep(.4);trace.append({'reset_index':i,'run':run,'tick':x['tick']});write(out/'reset-trace.json',trace)
            action('stop');await state(lambda s:s['state']=='Connected' and s['run_id'] is None)
        await state(lambda s:s['state']=='Disconnected')
    finally:
        try:ctrl.close()
        finally:await asyncio.to_thread(backend.stop)
    require(len(runs)==6 and len(ctrl.adapters)==6 and all(a.exit_code==0 and not a.forced_shutdown and a.proc is None for a in ctrl.adapters),'reset shutdown/coverage');return trace


def main():
    p=argparse.ArgumentParser();p.add_argument('--home',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();out=external(a.output);out.mkdir(parents=True,exist_ok=False)
    try:
        c=cycles(out,a.home);r=asyncio.run(resets(out/'resets'));write(out/'reliability_report.json',{'status':'PASS','cycles':len(c),'backend_restarts':len(c[0]['restarts']),'actual_sumo_resets':len(r)-1,'reset_scope':'actual headless SUMO owner + FastAPI observer; Godot UI reset covered by existing acceptance','clean_shutdown':True});return 0
    except BaseException as e:traceback.print_exc();write(out/'failure.json',{'status':'FAIL','error':repr(e)});return 1
if __name__=='__main__':sys.exit(main())
