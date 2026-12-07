"""Own one local simulator and one isolated visible Edge workspace.
Map Review launches an independent static server; never starts SUMO."""
import argparse, json, os, pathlib, shutil, socket, subprocess, sys, threading, time, urllib.request, uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'apps/urban-simulator/backend'),str(ROOT/'apps/command-center/backend')]
SETUP=ROOT.parent/'_setup_ReFlux'
def settings():
    p=SETUP/'REBUILD-B'/'runtime.json'
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}
def ready(port, launch_id=None):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/ready',timeout=1) as r:
            data=json.load(r)
            return data.get('status')=='READY' and (launch_id is None or data.get('launch_id')==launch_id)
    except (OSError,ValueError):return False
def free_port():
    with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
def serve(a,frontend):
    from web_simulator.server import Owner,ReviewOwner,app_for
    import uvicorn
    os.environ['REFLUX_MAP_ROOT']=str(a.data)
    owner=ReviewOwner(a.data,a.web,a.logs) if a.review_mode else Owner(a.data,a.web,a.logs,a.observer_port)
    server=uvicorn.Server(uvicorn.Config(app_for(owner,frontend),host='127.0.0.1',port=a.port,workers=1,timeout_graceful_shutdown=6,ws_ping_interval=10))
    def stop():
        sys.stdin.readline()
        owner.stop_flag.set()
        server.should_exit=True
    if a.stdin_shutdown:threading.Thread(target=stop,daemon=True).start()
    interrupted=False
    try:server.run()
    except KeyboardInterrupt:interrupted=True
    finally:
        owner.stop_flag.set()
        if owner.thread.is_alive():owner.close()
    if not server.started:raise RuntimeError('Server failed to start')
    if owner.thread.is_alive():raise RuntimeError('Owner still active')
    if getattr(owner,'fatal',None):raise RuntimeError('Owner failure: '+owner.fatal)
    print('[STOPPED] local owner closed',flush=True)
    return 0

def desktop(a,frontend):
    from reflux_process import Owned
    node=shutil.which('node')
    if not node:raise RuntimeError('Node.js missing')
    evidence=a.logs
    if a.review and a.port==8770:a.port=free_port()
    # Refuse an occupied port, including non-ReFlux listeners.
    with socket.socket() as sock:
        if os.name=='nt':sock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        sock.bind(('127.0.0.1',a.port))
    launch_id=uuid.uuid4().hex
    child_env={**os.environ,'REFLUX_LAUNCH_ID':launch_id,'PYTHONUTF8':'1','PYTHONUNBUFFERED':'1'}
    child_env.pop('REFLUX_D1_ACCESS',None);child_env.pop('REFLUX_D2_POLICY',None)
    result={'status':'RUNNING','mode':'MAP_REVIEW' if a.review else 'SIMULATOR','port':a.port,'launch_id':launch_id}
    server=browser=None;interrupted=False;failure=None;browser_report=None
    args=['--no-browser','--stdin-shutdown','--data',str(a.data),'--web',str(a.web),'--logs',str(evidence),'--port',str(a.port),'--observer-port',str(a.observer_port)]
    if a.review:args+=['--review-mode']
    try:
        server=Owned(Path(sys.executable),Path(__file__).resolve(),args,evidence/'SERVER.log',child_env,isolate_console=True)
        deadline=time.monotonic()+45
        while not ready(a.port,launch_id):
            if server.proc.poll() is not None:raise RuntimeError('Server stopped before readiness. See SERVER.log')
            if time.monotonic()>deadline:raise RuntimeError('Server readiness timeout. See SERVER.log')
            time.sleep(.2)
        print(f'[READY] http://127.0.0.1:{a.port} — Edge isolated profile',flush=True)
        browser_args=[node,str(ROOT/'apps/urban-simulator/frontend/desktop.mjs'),str(evidence),f'http://127.0.0.1:{a.port}',a.review or 'normal']
        if a.keep_open:browser_args+=['keep-open']
        browser=Owned(Path(sys.executable),ROOT/'scripts/run_urban_browser.py',browser_args,evidence/'BROWSER.log',child_env,isolate_console=True)
        while browser.proc.poll() is None:
            if server.proc.poll() is not None:raise RuntimeError('Server stopped while browser was open')
            time.sleep(.25)
        name='VISUAL_REVIEW.json' if a.review else 'DESKTOP.json'
        if (evidence/name).is_file():browser_report=json.loads((evidence/name).read_text(encoding='utf-8'))
        if browser.proc.returncode or not browser_report or browser_report.get('status')=='FAIL':
            raise RuntimeError('Browser failed. See BROWSER.log and '+name)
    except KeyboardInterrupt:
        interrupted=True
        print('\\n[STOP] Closing owned Edge and server…',flush=True)
    except Exception as exc:failure=str(exc)
    finally:
        for label,owned in [('browser',browser),('server',server)]:
            try:
                row=owned.stop(timeout=35 if label=='browser' else 45) if owned else {'clean':True,'not_started':True}
                result[label+'_shutdown']=row
            except Exception as exc:result[label+'_shutdown']={'clean':False,'error':str(exc)}
        bad=[k for k in ('browser_shutdown','server_shutdown') if not result[k].get('clean')]
        status=browser_report.get('status') if browser_report else None
        result['status']='FAIL' if failure or bad else 'STOPPED_BY_USER' if interrupted or status=='STOPPED_BY_USER' else status or 'COMPLETE'
        if failure:result['error']=failure
        (evidence/'LIFECYCLE.json').write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
        print('[%s] Evidence: %s'%(result['status'],evidence),flush=True)
        if failure:print('[FAIL]',failure,flush=True)
    return 1 if result['status']=='FAIL' else 0
def main(argv=None):
    cfg=settings()
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,default=os.environ.get('REFLUX_MAP_ROOT') or cfg.get('data'));p.add_argument('--web',type=Path,default=os.environ.get('REFLUX_WEB_ROOT') or cfg.get('web'))
    p.add_argument('--logs',type=Path);p.add_argument('--port',type=int,default=8770);p.add_argument('--observer-port',type=int,default=8766)
    p.add_argument('--no-browser',action='store_true');p.add_argument('--stdin-shutdown',action='store_true')
    p.add_argument('--review',choices=['m01','m02','m03','m04','all']);p.add_argument('--review-mode',action='store_true',help=argparse.SUPPRESS);p.add_argument('--keep-open',action='store_true')
    a=p.parse_args(argv)
    try:
        if not a.data or not a.web:raise RuntimeError('Missing runtime.json; apply visual recovery once')
        a.data=a.data.resolve();a.web=a.web.resolve()
        if cfg.get('sumo_home'):os.environ.setdefault('SUMO_HOME',cfg['sumo_home'])
        frontend=ROOT/'apps/urban-simulator/frontend/dist'
        if not (frontend/'index.html').is_file():raise RuntimeError('Frontend build missing')
        if not a.logs:a.logs=a.web.parent/'Evidence'/((('VISUAL_' if a.review else 'DESKTOP_')+time.strftime('%Y%m%d_%H%M%S'))+'_'+str(os.getpid()))
        a.logs.mkdir(parents=True,exist_ok=True)
        return serve(a,frontend) if a.no_browser else desktop(a,frontend)
    except KeyboardInterrupt:
        print('\n[STOPPED] user cancelled',flush=True);return 0
    except Exception as e:
        print('[FAIL]',str(e),flush=True);return 1
if __name__=='__main__':sys.exit(main())
