"""Actual Windows managed runtime acceptance; uses disposable state, no operator input."""
import argparse,contextlib,json,os,socket,sqlite3,subprocess,sys,time,traceback,zipfile,hashlib
from pathlib import Path
from reflux import ROOT, config, external, get, port_free, read, write, request, backup, diagnose, digest


def check(ok,msg):
    if not ok:raise AssertionError(msg)

def wait(f,timeout=35):
    until=time.monotonic()+timeout;last=None
    while time.monotonic()<until:
        try:
            last=f()
            if last:return last
        except (OSError,RuntimeError,ValueError):pass
        time.sleep(.2)
    raise AssertionError('condition timeout: '+str(last))

def main():
    p=argparse.ArgumentParser();p.add_argument('--output',required=True,type=Path);p.add_argument('--home',required=True,type=Path,help='Existing runtime home only for configuration and interpreter');a=p.parse_args();out=external(a.output);out.mkdir(parents=True,exist_ok=False);home=out/'isolated-home';home.mkdir();c,_=config(a.home);c.update(observer_port=8766,center_port=8767);write(home/'config.json',c);events=[];counter=0
    def cli(action,expect=True):
        nonlocal counter;counter+=1
        cmd=[sys.executable,str(ROOT/'scripts/reflux.py'),'--home',str(home),'--runtime-python',sys.executable,action]
        r=subprocess.run(cmd,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding='utf-8',errors='replace',timeout=360,env={**os.environ,'PYTHONUTF8':'1','PYTHONUNBUFFERED':'1'})
        (out/f'{counter:02d}-{action}.log').write_text(r.stdout,encoding='utf-8')
        events.append({'action':action,'exit':r.returncode,'expected_success':expect});check((r.returncode==0)==expect,f'{action} exit {r.returncode}: {r.stdout[-600:]}');return json.loads(r.stdout) if expect else r.stdout
    def attest(result):
        check(all(x['alive'] and x['job_verified'] and x['pid']==x['interpreter_pid'] and x['job_active']>= (1 if name=='backend' else 2) for name,x in result['services'].items()),'actual managed interpreter/GUI not in explicit Job')
    def state():return get(c['center_port'],'/api/v1/status')
    def connected():
        s=state();return s if s.get('state') in ('Connected','Running','Paused') else False
    def running():
        s=state();return s if s.get('state')=='Running' and (s.get('tick') or 0)>=10 else False
    def ports_free():
        port_free(c['observer_port']);port_free(c['center_port']);return True
    def clean(stop,names):
        check(stop['status']=='PASS' and set(stop['services'])==set(names),'missing shutdown services');check(all(x['clean'] and x['job_active_before_cleanup']==0 and not x['forced'] and x['job_verified'] and x['pid']==x['interpreter_pid'] for x in stop['services'].values()),'non-clean or unattested job shutdown');wait(lambda:not (home/'active').exists());wait(ports_free,15)
    sentinel=None;passed=False
    try:
        port_free(8766);port_free(8767)
        cli('doctor');bad=dict(c,center_port=c['observer_port']);write(home/'config.json',bad);cli('doctor',False);write(home/'config.json',c)
        sentinel=subprocess.Popen([sys.executable,'-c','import time;time.sleep(900)'])
        # Occupied external port: refusal without terminating the owner.
        with socket.socket() as occupied:
            occupied.bind(('127.0.0.1',8767));occupied.listen();cli('center',False);check(sentinel.poll() is None,'unrelated sentinel terminated');wait(lambda:not (home/'active').exists())
        # Center independently starts in standby; repeat start does not duplicate process.
        center=cli('center');attest(center);check(set(center['services'])=={'backend','browser'},'center independent launch');check(state()['state']=='Standby','center not standby');again=cli('center');check({k:v['pid'] for k,v in center['services'].items()}=={k:v['pid'] for k,v in again['services'].items()},'duplicate center processes');clean(cli('stop'),('backend','browser'))
        # Standalone simulator connects its own Godot owner; no backend.
        sim=cli('simulator');attest(sim);check(set(sim['services'])=={'simulator'},'simulator independent launch');clean(cli('stop'),('simulator',))
        reports=list(Path(sim['session']).glob('simulator-*/runtime/session/server.json'));check(len(reports)==1,'missing idle simulator shutdown report');idle=read(reports[0]);check(idle['clients']>=1 and idle['godot_exit']==0 and not idle['failures'] and not idle['adapters'],'idle simulator did not close cleanly');write(out/'idle-simulator-shutdown.json',idle)
        # Demo uses the local Godot Start button automation; stop while real SUMO runs.
        both=cli('demo');attest(both);check(set(both['services'])=={'backend','browser','simulator'},'combined launch');first=wait(running,60);check(cli('status')['services']['simulator']['job_active']>=3,'active SUMO descendant missing from simulator Job');old=both['services'];again=cli('start');check({k:v['pid'] for k,v in old.items()}=={k:v['pid'] for k,v in again['services'].items()},'duplicate combined processes')
        restarted=cli('restart-center');attest(restarted);check(restarted['services']['simulator']['pid']==old['simulator']['pid'] and restarted['services']['browser']['pid']==old['browser']['pid'] and restarted['services']['backend']['pid']!=old['backend']['pid'],'restart isolation');after=wait(running,60);check(after['run_id']==first['run_id'] and after['tick']>first['tick'],'same run did not recover')
        # Use an actual C4 registry database, then roundtrip a consistent backup into disposable restore DB.
        from urllib.request import Request,build_opener,ProxyHandler
        opener=build_opener(ProxyHandler({}));url='http://127.0.0.1:8767/api/v1/registry/c5-test-ioc';body={'kind':'IOC','name':'C5 test IOC','parent_id':None,'zone_id':None,'availability':'AVAILABLE','capabilities':[],'spatial':None}
        with opener.open(Request(url,data=json.dumps(body).encode(),method='PUT',headers={'Content-Type':'application/json','Origin':'http://127.0.0.1:8767'}),timeout=5) as r:check(r.status==200,'registry write failed')
        b=cli('backup');source=Path(b['backup']);check(digest(source)==b['sha256'],'backup checksum');restored=out/'restored-test.sqlite3'
        with contextlib.closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as src,contextlib.closing(sqlite3.connect(restored)) as dst:
            src.backup(dst);check(dst.execute('PRAGMA quick_check').fetchone()[0]=='ok' and dst.execute('PRAGMA foreign_key_check').fetchall()==[],'restore integrity');check(dst.execute("SELECT name FROM registry WHERE id='c5-test-ioc'").fetchone()==('C5 test IOC',),'restore data differs')
        stop=cli('stop');clean(stop,('backend','browser','simulator'));simreports=list(Path(both['session']).glob('simulator-*/runtime/session/server.json'));check(len(simreports)==1,'missing simulator clean shutdown report');sr=read(simreports[0]);check(sr['adapters'] and all(x['exit']==0 and not x['forced'] and x['process_closed'] for x in sr['adapters']) and not sr['failures'],'SUMO active shutdown not clean');write(out/'active-simulator-shutdown.json',sr)
        # Reopen after active stop; same persistent registry, no stale processes/ports.
        reopened=cli('start');attest(reopened);check(set(reopened['services'])=={'backend','browser','simulator'},'reopen combined');wait(connected,40);check(any(x['id']=='c5-test-ioc' for x in get(8767,'/api/v1/registry')),'registry persistence');clean(cli('stop'),('backend','browser','simulator'));check(sentinel.poll() is None,'unrelated process terminated')
        d=cli('diagnose');zpath=Path(d['file']);check(digest(zpath)==d['sha256'],'diagnostic checksum');with_zip=zipfile.ZipFile(zpath)
        with with_zip as z:
            check(z.testzip() is None,'diagnostic CRC');checks=json.loads(z.read('checksums.json'));check(checks and all(hashlib.sha256(z.read(k)).hexdigest()==h for k,h in checks.items()),'diagnostic file hash');check(not any(n.endswith(('.sqlite3','.db')) or 'profile/' in n or 'control.json' in n for n in z.namelist()),'private data included')
        write(out/'runtime_report.json',{'status':'PASS','events':events,'same_run_restart':True,'active_sumo_shutdown':True,'windows_job_zero':True,'explicit_job_attestation':True,'backup_restore':True,'diagnostic_checksums':True,'unrelated_process_preserved':True});passed=True
    except Exception as e:traceback.print_exc();write(out/'runtime_report.json',{'status':'FAIL','error':str(e),'events':events})
    finally:
        if (home/'active/control.json').exists():
            with contextlib.suppress(Exception):cli('stop')
        if sentinel and sentinel.poll() is None:sentinel.terminate();sentinel.wait(5)
    return 0 if passed else 1
if __name__=='__main__':sys.exit(main())
