"""ReFlux A CLI and retained D1/D2 backend process ownership. No Godot."""
from pathlib import Path
import argparse, hashlib, json, os, secrets, socket, subprocess, sys, time
from urllib.request import build_opener, ProxyHandler
ROOT=Path(__file__).resolve().parents[1]
SCRIPTS=ROOT/'scripts'
FRONT=ROOT/'apps/command-center/frontend'
sys.path[:0]=[str(ROOT),str(SCRIPTS)]
from reflux_process import Owned
HTTP=build_opener(ProxyHandler({}))

def require(ok,msg):
    if not ok:raise RuntimeError(msg)
def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))
def write(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.'+secrets.token_hex(4)+'.tmp')
    try:
        tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def home_path():
    return Path(os.environ.get('REFLUX_HOME') or (Path(os.environ.get('LOCALAPPDATA',str(Path.home()/'.local/share')))/'ReFlux'/hashlib.sha256(str(ROOT).lower().encode()).hexdigest()[:12])).resolve()
def external(path):
    path=Path(path).resolve();require(not path.is_relative_to(ROOT),'runtime data must be outside repository');return path
def config(home):
    f=home/'config.json';raw=read(f) if f.is_file() else {}
    require(isinstance(raw,dict),'invalid config')
    # Accept previous home config; Godot/browser fields are retired.
    c={'observer_port':raw.get('observer_port',8766),'center_port':raw.get('center_port',8767)}
    for k,v in c.items():require(type(v) is int and 1024<=v<=65535,'invalid '+k)
    require(c['center_port']!=c['observer_port'],'ports must differ')
    env={**os.environ,'PYTHONUTF8':'1','PYTHONUNBUFFERED':'1'}
    if raw.get('sumo_home'):env['SUMO_HOME']=str(Path(raw['sumo_home']).expanduser().resolve())
    return c,env
def port_free(port):
    with socket.socket() as s:
        if os.name=='nt':s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        s.bind(('127.0.0.1',port))
def ready(port):
    try:
        with HTTP.open(f'http://127.0.0.1:{port}/ready',timeout=2) as r:
            return json.load(r).get('database_schema')==2
    except (OSError,ValueError):return False

class Supervisor:
    """Own only the retained Command Center backend during REBUILD-A.
    One validated policy decision per session; inherited control env is ignored.
    The simulator owner is implemented in REBUILD-B, not a legacy GUI.
    """
    def __init__(self,home,py,session):
        self.home,self.py,self.session=Path(home),Path(py),Path(session)
        self.c,self.env=config(self.home);self.services={};self.history=[]
        self.db=self.home/'data/registry.sqlite3';self.db.parent.mkdir(parents=True,exist_ok=True)
        self.frontend=FRONT/'dist' if (FRONT/'dist/index.html').is_file() else None
    def log(self,kind,**kw):
        row={'at':time.time(),'event':kind,**kw};self.history.append(row)
        with (self.session/'supervisor.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(row)+'\n')
    def launch(self,name,auto_start=False):
        require(name=='backend','Only the backend is available in REBUILD-A')
        if name in self.services:
            require(self.services[name].proc.poll() is None,name+' exited; stop first');return False
        port,obs=self.c['center_port'],self.c['observer_port'];port_free(port)
        folder=self.session/(name+'-'+secrets.token_hex(4));folder.mkdir()
        args=['--database',self.db,'--port',port,'--observer-port',obs,'--stdin-shutdown']
        if self.frontend is not None:args+=['--frontend',self.frontend]
        child_env=dict(self.env)
        child_env.pop('REFLUX_D1_ACCESS',None);child_env.pop('REFLUX_D2_POLICY',None)
        access=self.session/'d1-access.json'
        if not access.is_file():write(access,{'token':secrets.token_hex(32)})
        child_env['REFLUX_D1_ACCESS']=str(access)
        policy=self.session/'d2-policy.json';decision=self.session/'d2-policy-decision.json'
        if not decision.exists():
            require(not policy.exists(),'orphan policy snapshot; start a new session')
            source=self.home/'d2-policy.json'
            if source.is_file():
                require(source.stat().st_size<=65536,'D2 policy exceeds bound')
                from shared.contracts.control_v1 import validate_policy
                write(policy,validate_policy(read(source)))
            write(decision,{'enabled':policy.is_file(),'sha256':digest(policy) if policy.is_file() else None})
        d=read(decision)
        require(type(d.get('enabled')) is bool,'invalid D2 policy decision')
        if d['enabled']:
            require(policy.is_file() and digest(policy)==d['sha256'],'D2 policy snapshot missing or modified')
            child_env['REFLUX_D2_POLICY']=str(policy)
        owned=Owned(self.py,SCRIPTS/'run_command_center.py',args,folder/'console.log',child_env)
        self.services[name]=owned;self.log('launch',service=name,pid=owned.proc.pid)
        try:
            deadline=time.monotonic()+45
            while time.monotonic()<deadline:
                require(owned.proc.poll() is None,name+' exited during startup; inspect '+str(folder/'console.log'))
                if ready(port):self.log('ready',service=name);return True
                time.sleep(.15)
            raise RuntimeError(name+' readiness timeout')
        except BaseException:
            self.stop_one(name);raise
    def stop_one(self,name):
        owned=self.services.pop(name,None)
        if owned is None:return None
        row=owned.stop(timeout=45);self.log('shutdown',service=name,**row);return row
    def restart_center(self):
        require('backend' in self.services,'backend not running')
        require(self.stop_one('backend')['clean'],'backend not clean')
        return self.launch('backend')
def center(rest):
    p=argparse.ArgumentParser(prog='reflux command-center')
    p.add_argument('--home',type=Path,default=home_path());p.add_argument('--database',type=Path)
    p.add_argument('--port',type=int);p.add_argument('--observer-port',type=int);p.add_argument('--frontend',type=Path)
    p.add_argument('--backup',type=Path)
    a=p.parse_args(rest);home=external(a.home);home.mkdir(parents=True,exist_ok=True)
    if a.backup:
        db=external(a.database or home/'data/registry.sqlite3');backup=external(a.backup)
        env={**os.environ};env.pop('REFLUX_D1_ACCESS',None);env.pop('REFLUX_D2_POLICY',None)
        return subprocess.call([sys.executable,str(SCRIPTS/'run_command_center.py'),'--database',str(db),'--backup',str(backup)],cwd=ROOT,env=env)
    session=home/'runs'/(time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+secrets.token_hex(4));session.mkdir(parents=True)
    sup=Supervisor(home,Path(sys.executable),session)
    if a.database:sup.db=external(a.database)
    if a.frontend:
        require((a.frontend/'index.html').is_file(),'frontend production build missing');sup.frontend=a.frontend.resolve()
    if a.port is not None:sup.c['center_port']=a.port
    if a.observer_port is not None:sup.c['observer_port']=a.observer_port
    require(all(1024<=x<=65535 for x in sup.c.values()) and len(set(sup.c.values()))==2,'invalid ports')
    try:
        sup.launch('backend')
        print(f"[READY] http://127.0.0.1:{sup.c['center_port']} — Ctrl+C to stop; logs: {session}",flush=True)
        return sup.services['backend'].proc.wait()
    except KeyboardInterrupt:return 0
    finally:
        row=sup.stop_one('backend')
        if row is not None and not row['clean']:raise RuntimeError('backend shutdown not clean: '+str(row))
def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['doctor','build-maps','test','verify-maps','command-center','simulator']);a,rest=p.parse_known_args()
    if a.command=='doctor':
        from maps.compiler.common import sumo_home,binary
        from importlib.metadata import version
        home=sumo_home()
        print(subprocess.check_output([str(binary(home,'sumo')),'--version'],text=True).splitlines()[0])
        for n in ('osmium','numpy','scipy','shapely','pyproj','networkx','matplotlib','fastapi','websockets'):print(n,version(n))
        return 0
    if a.command=='command-center':return center(rest)
    if a.command=='simulator':
        from run_urban_simulator import main as urban_main
        return urban_main(rest)
    if a.command=='build-maps':cmd=['-m','maps.compiler.build',*rest]
    elif a.command=='verify-maps':cmd=['-m','maps.compiler.integration',*rest]
    else:cmd=['-m','unittest','discover','-s','tests/unit','-p','test_*.py','-v']
    env=dict(os.environ)
    env['PYTHONPATH']=os.pathsep.join([str(ROOT),str(ROOT/'apps/urban-simulator/backend'),str(ROOT/'apps/command-center/backend'),env.get('PYTHONPATH','')])
    return subprocess.call([sys.executable,*cmd],cwd=ROOT,env=env)
if __name__=='__main__':raise SystemExit(main())
