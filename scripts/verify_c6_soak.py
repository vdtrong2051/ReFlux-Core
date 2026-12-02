"""30-minute actual synthetic load, using unchanged C5 launchers and owner logic.
Test-only instrumentation adds route duration, safety oracle and bounded trace draining.
Windows Job containment and private commit sampling are performed by the parent.
"""
import argparse, asyncio, contextlib, ctypes, json, os, sys, threading, time, traceback
from pathlib import Path
from c6_checks import require, write, grow_routes, validate_soak, memory_gate, signal_digest

SECONDS=1800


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
    from urban_world.live import make_urban_load, signal_vector
    from benchmark_c3c2 import check_load_tick
    import run_simulator_ui as ui
    free(8766);free(8767)
    temp,project,godot,install,catalog=await setup_world(out)
    backend=Backend(out/'backend.log',out/'cc.sqlite3');browser=Browser(out/'browser',size=(1280,720));stop=threading.Event();rows=[];chunks=[];fault=[];session=[];task=None;report=None
    # The actual launcher remains the only owner of the TraCI session. This hook only
    # observes its successful step and checks the same safety gates used in C4.
    old_step=ui.WorkspaceController.step;old_init=ui.Observer.__init__;old_signal=ui.signal_vector
    trace=(out/'owner-ticks.jsonl').open('w',encoding='utf-8')
    def observer_init(self,*a,**kw):
        old_init(self,*a,**kw);session.append(self.session_id)
    def checked_step(self):
        try:
            frame=old_step(self);e=self.runtime.snapshot.engine;a=self.adapters[-1]
            check_load_tick(frame['tick'],len(e.vehicles),1000,len(e.arrived),len(e.unavailable),a.conn.simulation.getCollidingVehiclesNumber(),a.conn.simulation.getStartingTeleportNumber())
            row={k:frame[k] for k in ('tick','run_id','sent_ms','map_id','map_revision','map_hash','geometry_hash')};row.update(session=session[-1],count=len(e.vehicles),signals_sha256=signal_digest(signal_vector(self.heads,frame['signals'])))
            rows.append(row);trace.write(json.dumps(row,separators=(',',':'))+'\n')
            if frame['tick']%100==0:trace.flush()
            if frame['tick']==1:write(out/'running.json',{'monotonic':time.monotonic(),'tick':1,'run':frame['run_id']})
            return frame
        except BaseException as e:
            fault.append(repr(e));write(out/'safety-fault.json',{'status':'FAIL','error':repr(e),'last_tick':len(rows)});stop.set();raise
    ui.WorkspaceController.step=checked_step;ui.Observer.__init__=observer_init;ui.signal_vector=lambda heads,signals:signal_digest(signal_vector(heads,signals))
    async def drain():
        # Atomic snapshot and reset in one browser JS turn. Buffer cap 1500 / 12000:
        # a 30s window at 10Hz and 60fps stays far below both. Deduplicate at validation.
        snap=await browser.js("(()=>{const p=window.__refluxProbe;const s=p.snapshot();p.reset();return s;})()")
        require(isinstance(snap,dict) and len(snap['rows'])<1500 and len(snap['receipts'])<1500 and len(snap['intervals'])<12000 and len(snap['states'])<1000 and len(snap['visibility'])<1000 and len(snap['errors'])<1000,'browser trace buffer saturated')
        path=out/f'chunk-{len(chunks)+1:03d}.json';write(path,snap);chunks.append(path)
    def stdin_stop():
        os.read(0,1);stop.set()
    threading.Thread(target=stdin_stop,daemon=True).start()
    try:
        scenario=make_urban_load(out/'fixtures'/'soak1000',catalog['sandbox'][0],1000)
        write(out/'route-extension.json',grow_routes(scenario.config_file.parent/'sandbox.net.xml',scenario.config_file.parent/'routes.rou.xml',SECONDS))
        await asyncio.to_thread(backend.start);await browser.start();await browser.wait("window.__refluxProbe.view().state==='Standby'")
        async def prepare():
            await browser.prepare();await browser.js('window.__refluxProbe.reset()')
        # Manual server mode has no 600-tick stop; C5 autostart GUI starts itself,
        # and its private stop signal requests ordinary graceful WebSocket closure.
        task=asyncio.create_task(ui.serve_session(out/'simulator',project,godot,install,{**catalog,'sandbox':(scenario,catalog['sandbox'][1])},'manual','sandbox','1280x720',8766,before_owner=prepare,window_position='0,0',shutdown_event=stop,gui_mode='autostart'))
        deadline=time.monotonic()+120;next_drain=None
        while not rows:
            if task.done():await task;raise RuntimeError('owner stopped before soak')
            require(not stop.is_set() and time.monotonic()<deadline,'soak startup timeout or interrupted');await asyncio.sleep(.1)
        start=time.monotonic();next_drain=start+30;target=SECONDS*10
        while True:
            if task.done():await task;raise RuntimeError('owner exited before soak finished')
            require(not fault and not stop.is_set(),'owner failed or interrupted')
            require(time.monotonic()-start<=SECONDS+35,'soak time budget exceeded')
            if time.monotonic()>=next_drain:
                await drain();next_drain+=30
                print(f'[SOAK] {len(rows)}/{target} ticks, {time.monotonic()-start:.0f}s',flush=True)
            if len(rows)>=target:
                # Give canvas time to render the terminal tick before closing its owner.
                await asyncio.sleep(.25);await drain();break
            await asyncio.sleep(.15)
        stop.set();report=await asyncio.wait_for(task,35)
        require(not report['failures'] and report['godot_exit']==0 and bool(report['adapters']) and all(a['exit']==0 and not a['forced'] and a['process_closed'] for a in report['adapters']),'soak owner shutdown')
        require(not browser.errors,'browser exceptions during soak');result=validate_soak(rows,(json.loads(p.read_text(encoding='utf-8')) for p in chunks),report['counts'],report['steps_ms'],SECONDS)
        require(result['status']=='PASS','soak performance gate: '+str([w for w in result['windows'] if not w['pass']][:4]))
        await browser.screenshot(out/'post-soak.png');write(out/'worker_report.json',result)
    finally:
        stop.set()
        try:
            if task and not task.done():await asyncio.wait_for(task,35)
        finally:
            ui.WorkspaceController.step=old_step;ui.Observer.__init__=old_init;ui.signal_vector=old_signal;trace.close()
            try:await browser.stop()
            finally:
                try:await asyncio.to_thread(backend.stop)
                finally:temp.cleanup()


def parent(out):
    from reflux_process import Owned
    require(os.name=='nt','C6 soak requires actual Windows Job and GUI runtime');out.mkdir(parents=True,exist_ok=False)
    worker_dir=out/'run';worker_dir.mkdir();owned=Owned(sys.executable,Path(__file__).resolve(),['--worker','--output',worker_dir],out/'worker.log')
    memory=[];deadline=time.monotonic()+SECONDS+300;last_print=0;last_sample=0;cleanup=None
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
    require(cleanup['clean'] and cleanup['job_verified'] and cleanup['job_active_before_cleanup']==0,'soak Job shutdown not clean; inspect worker.log')
    report=json.loads((worker_dir/'worker_report.json').read_text(encoding='utf-8'));require(report['status']=='PASS','soak worker gate');mem=memory_gate(memory);write(out/'memory_gate.json',mem);require(mem['status']=='PASS','private memory trend gate')
    write(out/'soak_report.json',{'status':'PASS','runtime':report,'memory':mem,'shutdown':cleanup,'scope':'real 1000-vehicle SUMO + Godot C5 autostart + FastAPI + browser; 18000 ticks; C4 separate 600-tick Godot FPS gate retained; soak does not collect Godot frame timings'})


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
