"""30-minute actual synthetic load, using unchanged C5 launchers and owner logic.
Test-only instrumentation adds route duration, safety oracle and bounded trace draining.
Windows Job containment and private commit sampling are performed by the parent.
"""
import argparse, asyncio, contextlib, ctypes, json, os, sys, threading, time, traceback, gc
from pathlib import Path
from c6_checks import require, write, validate_soak, memory_gate, signal_digest
from c6_soak_fixture import choose_fixture, fixture_hashes

SECONDS=1800


class BrowserLane:
    """CDP transport/JSON parsing gets its own event loop; no cross-loop sockets.
    The SUMO owner stays on its original event loop and thread.
    """
    def __init__(self,factory):
        self.factory=factory;self.browser=None;self.loop=None;self.ready=threading.Event();self.thread=threading.Thread(target=self._run,daemon=True,name='c6-cdp-lane');self.thread.start()
        require(self.ready.wait(5),'CDP lane did not start')
    def _run(self):
        with asyncio.Runner() as runner:
            self.loop=runner.get_loop();self.ready.set();self.loop.run_forever()
    async def call(self,method,*args):
        async def execute():
            if self.browser is None:self.browser=self.factory()
            if method=='errors':return list(self.browser.errors)
            return await getattr(self.browser,method)(*args)
        require(self.thread.is_alive(),'CDP lane is not running')
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(execute(),self.loop))
    async def close(self):
        try:
            if self.browser is not None:await self.call('stop')
        finally:
            if self.thread.is_alive():self.loop.call_soon_threadsafe(self.loop.stop)
            await asyncio.to_thread(self.thread.join,20)
            require(not self.thread.is_alive(),'CDP lane failed to stop')


def job_memory(job):
    """Read exact JobObjectBasicProcessIdList (class 3), then per-member PrivateUsage.
    Retry if a process changes between enumeration and sampling. Never use process names.
    """
    from ctypes import wintypes as w
    class Counters(ctypes.Structure):
        _fields_=[('cb',w.DWORD),('PageFaultCount',w.DWORD)]+[(n,ctypes.c_size_t) for n in ('PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage','QuotaPagedPoolUsage','QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage','PrivateUsage')]
    k=job.k;p=ctypes.WinDLL('psapi',use_last_error=True)
    k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
    p.GetProcessMemoryInfo.argtypes=[w.HANDLE,ctypes.POINTER(Counters),w.DWORD];p.GetProcessMemoryInfo.restype=w.BOOL
    def ids():
        buf=ctypes.create_string_buffer(8+ctypes.sizeof(ctypes.c_size_t)*1024)
        if not k.QueryInformationJobObject(job.handle,3,buf,len(buf),None):raise ctypes.WinError(ctypes.get_last_error())
        assigned,listed=(w.DWORD*2).from_buffer(buf);require(assigned==listed and 0<listed<=1024,'incomplete Job PID list')
        return set((ctypes.c_size_t*listed).from_buffer(buf,8))
    for _ in range(3):
        try:
            members=ids();rows=[]
            for pid in sorted(members):
                h=k.OpenProcess(0x0400|0x0010,False,pid)
                if not h:raise ctypes.WinError(ctypes.get_last_error())
                try:
                    member=w.BOOL();require(k.IsProcessInJob(h,job.handle,ctypes.byref(member)) and member.value,'PID left explicit Job')
                    c=Counters();c.cb=ctypes.sizeof(c)
                    if not p.GetProcessMemoryInfo(h,ctypes.byref(c),ctypes.sizeof(c)):raise ctypes.WinError(ctypes.get_last_error())
                    rows.append({'pid':pid,'private_bytes':c.PrivateUsage,'working_set_bytes':c.WorkingSetSize})
                finally:k.CloseHandle(h)
            require(ids()==members,'Job changed while sampling')
            return {'private_bytes':sum(r['private_bytes'] for r in rows),'members':rows}
        except (OSError,RuntimeError):time.sleep(.1)
    raise RuntimeError('stable explicit Job memory sample unavailable')


async def worker(out):
    from verify_c4b_live import setup_world, Backend, Browser, free
    from urban_world.live import signal_vector
    from urban_world import world
    from benchmark_c3c2 import check_load_tick
    import run_simulator_ui as ui
    free(8766);free(8767)
    temp,project,godot,install,catalog=await setup_world(out)
    backend=Backend(out/'backend.log',out/'cc.sqlite3');browser=BrowserLane(lambda:Browser(out/'browser',size=(1280,720)));stop=threading.Event();rows=[];chunks=[];fault=[];session=[];task=None;report=None
    # The actual launcher remains the only owner of the TraCI session. This hook only
    # observes its successful step and checks the same safety gates used in C4.
    old_step=ui.WorkspaceController.step;old_init=ui.Observer.__init__;old_signal=ui.signal_vector
    old_world=world.build_world;old_publish=ui.Observer.safe_publish
    timing=[];publish_timing=[];loop_gaps=[];drain_timing=[];gc_gaps=[];last_step=None;gc_started={};movement=[];movement_samples=[]
    def gc_probe(phase,info):
        gen=info['generation'];now=time.perf_counter()
        if phase=='start':gc_started[gen]=now
        elif gen in gc_started:
            delta=(now-gc_started.pop(gen))*1000
            if delta>=10:gc_gaps.append({'tick':len(rows),'ms':delta,'generation':gen})
    def measured_publish(self,*a,**kw):
        t=time.perf_counter();r=old_publish(self,*a,**kw)
        publish_timing.append({'tick':len(rows),'ms':(time.perf_counter()-t)*1000});return r
    async def monitor():
        last=time.perf_counter()
        while not stop.is_set():
            await asyncio.sleep(.05);now=time.perf_counter();gap=(now-last)*1000;last=now
            if gap>=150:loop_gaps.append({'tick':len(rows),'ms':gap})
    monitor_task=None
    def write_rows(path,batch):
        with path.open('a',encoding='utf-8') as f:
            f.writelines(json.dumps(r,separators=(',',':'))+'\n' for r in batch)
    flushed=0
    async def flush_rows():
        nonlocal flushed
        end=len(rows)
        if end>flushed:
            await asyncio.to_thread(write_rows,out/'owner-ticks.jsonl',rows[flushed:end]);flushed=end
    def observer_init(self,*a,**kw):
        old_init(self,*a,**kw);session.append(self.session_id)
    def checked_step(self):
        nonlocal last_step
        try:
            start=time.perf_counter();frame=old_step(self);step_end=time.perf_counter();e=self.runtime.snapshot.engine;a=self.adapters[-1]
            check_load_tick(frame['tick'],len(e.vehicles),1000,len(e.arrived),len(e.unavailable),a.conn.simulation.getCollidingVehiclesNumber(),a.conn.simulation.getStartingTeleportNumber())
            row={k:frame[k] for k in ('tick','run_id','sent_ms','map_id','map_revision','map_hash','geometry_hash')};row.update(session=session[-1],count=len(e.vehicles),signals_sha256=signal_digest(signal_vector(self.heads,frame['signals'])))
            if frame['tick']>=10 and frame['tick']%10==0:
                speeds=[v.speed_mps for v in e.vehicles];movement_samples.append((sum(speeds)/len(speeds),sum(v>.1 for v in speeds)/len(speeds)))
            if frame['tick']%600==0:
                row_motion={'tick':frame['tick'],'mean_speed_mps':sum(x[0] for x in movement_samples)/len(movement_samples),'moving_fraction':sum(x[1] for x in movement_samples)/len(movement_samples)};movement.append(row_motion);movement_samples.clear()
                require(row_motion['mean_speed_mps']>=2 and row_motion['moving_fraction']>=.5,'GUI sustained movement gate '+str(row_motion))
            rows.append(row);now=time.perf_counter();timing.append({'tick':frame['tick'],'core_step_ms':(step_end-start)*1000,'oracle_ms':(now-step_end)*1000,'start_gap_ms':None if last_step is None else (start-last_step)*1000});last_step=start
            if frame['tick']==1:write(out/'running.json',{'monotonic':time.monotonic(),'tick':1,'run':frame['run_id']})
            return frame
        except BaseException as e:
            fault.append(repr(e));write(out/'safety-fault.json',{'status':'FAIL','error':repr(e),'last_tick':len(rows)});stop.set();raise
    ui.WorkspaceController.step=checked_step;ui.Observer.__init__=observer_init;ui.signal_vector=lambda heads,signals:signal_digest(signal_vector(heads,signals));ui.Observer.safe_publish=measured_publish
    async def drain():
        # Atomic snapshot and reset in one browser JS turn. Buffer cap 1500 / 12000:
        # a 5s window at 10Hz and 60fps minimizes synchronous CDP parsing. Deduplicate at validation.
        started=time.perf_counter();snap=await browser.call('js',"(()=>{const p=window.__refluxProbe;const s=p.snapshot();p.reset();return s;})()")
        require(isinstance(snap,dict) and len(snap['rows'])<1500 and len(snap['receipts'])<1500 and len(snap['intervals'])<12000 and len(snap['states'])<1000 and len(snap['visibility'])<1000 and len(snap['errors'])<1000,'browser trace buffer saturated')
        cdp_ms=(time.perf_counter()-started)*1000;path=out/f'chunk-{len(chunks)+1:03d}.json';await asyncio.to_thread(write,path,snap);chunks.append(path);await flush_rows();drain_timing.append({'tick':len(rows),'cdp_ms':cdp_ms,'total_ms':(time.perf_counter()-started)*1000})
        if rows:
            state_faults=[r for r in snap['states'] if r['run']==rows[0]['run_id'] and (r['state'] in ('Stale','Error','Disconnected','Paused') or (r['state']=='Resynchronizing' and r['tick']!=0))]
            if state_faults:
                write(out/'freshness-fault.json',{'status':'FAIL','states':state_faults,'tick':len(rows),'last_drain':drain_timing[-1]});raise RuntimeError('active-run freshness gate failed; inspect freshness-fault.json and soak-timing.json')
    def stdin_stop():
        os.read(0,1);stop.set()
    threading.Thread(target=stdin_stop,daemon=True).start()
    try:
        scenario,network,definition,preflight=await asyncio.to_thread(choose_fixture,out/'soak-fixture',install,SECONDS)
        require(not stop.is_set(),'soak interrupted before GUI')
        require(fixture_hashes(scenario)==preflight['fixture'],'fixture bytes differ from headless proof')
        world.build_world=lambda n,d=None:old_world(n,definition if n.map.revision==scenario.map_revision else d)
        write(out/'fixture-attestation.json',{'status':'PASS','revision':scenario.map_revision,'headless_ticks':preflight['ticks'],'files':preflight['fixture']})
        await asyncio.to_thread(backend.start);await browser.call('start');await browser.call('wait',"window.__refluxProbe.view().state==='Standby'")
        async def prepare():
            await browser.call('prepare');await browser.call('js','window.__refluxProbe.reset()')
        # Manual server mode has no 600-tick stop; C5 autostart GUI starts itself,
        # and its private stop signal requests ordinary graceful WebSocket closure.
        gc.callbacks.append(gc_probe);monitor_task=asyncio.create_task(monitor())
        task=asyncio.create_task(ui.serve_session(out/'simulator',project,godot,install,{**catalog,'sandbox':(scenario,network)},'manual','sandbox','1280x720',8766,before_owner=prepare,window_position='0,0',shutdown_event=stop,gui_mode='autostart'))
        deadline=time.monotonic()+120;next_drain=None
        while not rows:
            if task.done():await task;raise RuntimeError('owner stopped before soak')
            require(not stop.is_set() and time.monotonic()<deadline,'soak startup timeout or interrupted');await asyncio.sleep(.1)
        start=time.monotonic();next_drain=start+5;target=SECONDS*10
        while True:
            if task.done():await task;raise RuntimeError('owner exited before soak finished')
            require(not fault and not stop.is_set(),'owner failed or interrupted')
            require(time.monotonic()-start<=SECONDS+35,'soak time budget exceeded')
            if time.monotonic()>=next_drain:
                await drain();next_drain+=5
                if len(chunks)%12==0:print(f'[SOAK] {len(rows)}/{target} ticks, {time.monotonic()-start:.0f}s',flush=True)
            if len(rows)>=target:
                # Give canvas time to render the terminal tick before closing its owner.
                await asyncio.sleep(.25);await drain();break
            await asyncio.sleep(.15)
        stop.set();report=await asyncio.wait_for(task,35)
        require(not report['failures'] and report['godot_exit']==0 and bool(report['adapters']) and all(a['exit']==0 and not a['forced'] and a['process_closed'] for a in report['adapters']),'soak owner shutdown')
        require(fixture_hashes(scenario)==preflight['fixture'],'fixture changed during GUI soak')
        require(not await browser.call('errors'),'browser exceptions during soak');result=validate_soak(rows,(json.loads(p.read_text(encoding='utf-8')) for p in chunks),report['counts'],report['steps_ms'],SECONDS)
        require(result['status']=='PASS','soak performance gate: '+str([w for w in result['windows'] if not w['pass']][:4]))
        require(len(movement)>=SECONDS//60,'incomplete live movement windows');result['movement_windows']=movement[:SECONDS//60];result['fixture']=preflight['fixture'];result['fixture_revision']=scenario.map_revision
        await browser.call('screenshot',out/'post-soak.png');write(out/'worker_report.json',result)
    finally:
        stop.set()
        try:
            if task and not task.done():await asyncio.wait_for(task,35)
        finally:
            ui.WorkspaceController.step=old_step;ui.Observer.__init__=old_init;ui.signal_vector=old_signal;ui.Observer.safe_publish=old_publish;world.build_world=old_world
            if gc_probe in gc.callbacks:gc.callbacks.remove(gc_probe)
            if monitor_task:
                monitor_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):await monitor_task
            await flush_rows()
            await asyncio.to_thread(write,out/'soak-timing.json',{'owner':timing,'observer_publish':publish_timing,'event_loop_gaps':loop_gaps,'cdp_drains':drain_timing,'gc_gaps':gc_gaps,'movement_windows':movement})
            try:await browser.close()
            finally:
                try:await asyncio.to_thread(backend.stop)
                finally:temp.cleanup()


def parent(out):
    from reflux_process import Owned
    require(os.name=='nt','C6 soak requires actual Windows Job and GUI runtime');out.mkdir(parents=True,exist_ok=False)
    worker_dir=out/'run';worker_dir.mkdir();owned=Owned(sys.executable,Path(__file__).resolve(),['--worker','--output',worker_dir],out/'worker.log')
    memory=[];deadline=time.monotonic()+SECONDS+3500;last_print=0;last_sample=0;cleanup=None
    try:
        while owned.proc.poll() is None:
            now=time.monotonic();require(now<deadline,'soak process timed out')
            marker=worker_dir/'running.json'
            if marker.is_file() and now-last_sample>=10:
                elapsed=now-json.loads(marker.read_text(encoding='utf-8'))['monotonic']
                if elapsed<=1815:
                    try:row=job_memory(owned.job);row.update(elapsed_s=elapsed,phase='running')
                    except (OSError,RuntimeError) as e:row={'phase':'sampling_error','elapsed_s':elapsed,'error':str(e)}
                    memory.append(row);write(out/'job-memory.json',memory);last_sample=now
                if now-last_print>=60:
                    print(f'[SOAK] actual runtime {elapsed:.0f}s / 1800s; memory samples {len(memory)}',flush=True);last_print=now
            time.sleep(.25)
    finally:
        cleanup=owned.stop(timeout=60);write(out/'shutdown.json',cleanup)
    require(cleanup['job_verified'] and cleanup['job_active_before_cleanup']==0 and not cleanup['forced'],'soak process cleanup FAIL; inspect shutdown.json')
    require(cleanup['exit']==0,'soak execution FAIL; process cleanup succeeded; inspect run/failure.json, preflight.json or safety-fault.json')
    report=json.loads((worker_dir/'worker_report.json').read_text(encoding='utf-8'));require(report['status']=='PASS','soak worker gate');mem=memory_gate(memory);write(out/'memory_gate.json',mem);require(mem['status']=='PASS','private memory trend gate')
    write(out/'soak_report.json',{'status':'PASS','runtime':report,'memory':mem,'shutdown':cleanup,'scope':'capacity-expanded synthetic perimeter cycles, headless-qualified exact fixture; 1000 vehicles, 18000 ticks; original C4/C5 city benchmark retained separately; no real corridor claim'})


def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--worker',action='store_true',help=argparse.SUPPRESS);a=p.parse_args();out=a.output.resolve()
    require(not out.is_relative_to(Path(__file__).resolve().parents[1]),'output must be external')
    try:
        if a.worker:asyncio.run(worker(out))
        else:parent(out)
        return 0
    except BaseException as e:
        traceback.print_exc();out.mkdir(parents=True,exist_ok=True);write(out/'failure.json',{'status':'FAIL','error':repr(e)});return 1
if __name__=='__main__':sys.exit(main())
