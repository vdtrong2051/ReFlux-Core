"""Automated D1 on actual managed SUMO/Godot/FastAPI/browser. Disposable external home.
No real traffic actuation; no token/config/database in shared evidence.
"""
import argparse, contextlib, json, os, secrets, sqlite3, subprocess, sys, time, traceback
from pathlib import Path
from urllib.request import build_opener, ProxyHandler, Request
from urllib.error import HTTPError
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from shared.contracts.command_v1 import IDENTITY, now_ms
import reflux as r


def need(ok,msg):
    if not ok:raise RuntimeError(msg)


def p95(values):return sorted(values)[max(0, (95*len(values)+99)//100-1)]


def main():
    p=argparse.ArgumentParser();p.add_argument('--source-home',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    out=a.output.resolve();need(not out.is_relative_to(ROOT),'external evidence required');out.mkdir(parents=True,exist_ok=False)
    home=out.parent/(out.name+'-private');home.mkdir();cfg,_=r.config(a.source_home);r.write(home/'config.json',cfg)
    # Tests use fixed C5 ports from the source configuration; never stop an unrelated process.
    for key in ('observer_port','center_port'):r.port_free(cfg[key])
    env={**os.environ,'PYTHONUTF8':'1','PYTHONUNBUFFERED':'1'};env.pop('REFLUX_D1_ACCESS',None)
    opener=build_opener(ProxyHandler({}));events=[];ack_ms=[];decision_ms=[];roundtrip=[];checks={};counter=0;session=None;credential=None
    report={'status':'FAIL','checks':checks,'events':events};started=False
    def cli(action):
        nonlocal counter
        counter+=1;proc=subprocess.run([sys.executable,str(ROOT/'scripts/reflux.py'),'--home',str(home),'--runtime-python',sys.executable,action],cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',timeout=360)
        # Supervisor outputs never include the D1 credential. Do not copy raw runtime dirs.
        (out/f'{counter:02d}-{action}.log').write_text(proc.stdout,encoding='utf-8');need(proc.returncode==0,f'{action} failed; see private runtime/console logs')
        return json.loads(proc.stdout)
    def http(path,expected=200,method='GET',body=None,auth=True):
        h={'Content-Type':'application/json'}
        if auth:h['X-Reflux-D1-Token']=credential
        req=Request(f'http://127.0.0.1:{cfg["center_port"]}'+path,data=json.dumps(body).encode() if body is not None else None,method=method,headers=h)
        try:
            with opener.open(req,timeout=35) as response:code=response.status;raw=response.read()
        except HTTPError as exc:code=exc.code;raw=exc.read()
        need(code==expected,f'{method} {path}: expected {expected}, got {code}');return json.loads(raw)
    def wait_context():
        end=time.monotonic()+60
        while time.monotonic()<end:
            try:
                c=http('/api/v1/d1/context');t=http('/api/v1/status',auth=False)
                if c.get('status')=='RUNNING' and c.get('tick',0)>=10 and t.get('state')=='Running' and c['run_id']==t['run_id']:return c
            except (OSError,RuntimeError,ValueError):pass
            time.sleep(.2)
        raise RuntimeError('live context/telemetry did not converge')
    def command(c,**kwargs):
        return dict(schema_version=1,command_id='d1-'+secrets.token_hex(10),issuer_id='test-operator',target_id='simulator',command_type='PROBE',issued_ms=now_ms(),ttl_ms=10000,payload={},**{k:c[k] for k in IDENTITY})|kwargs
    def submit(c):return http('/api/v1/d1/commands',method='POST',body=c)
    def rejected(c,code):
        x=submit(c);need(x['state']=='REJECTED' and x['result']['code']==code,f'expected {code}, got {x["state"]}/{x.get("result")}');return x
    def mark(key):checks[key]=True;print('[PASS] '+key,flush=True)
    def wait_ports():
        end=time.monotonic()+15
        while True:
            try:
                for key in ('observer_port','center_port'):r.port_free(cfg[key])
                return
            except OSError:
                if time.monotonic()>=end:raise
                time.sleep(.2)
    try:
        started=True;s=cli('center');need(set(s['services'])=={'backend','browser'},'center not independent');session=Path(s['session']);credential=r.read(session/'d1-access.json')['token'];need(len(credential)==64,'invalid local credential');http('/api/v1/d1/context',503);http('/api/v1/d1/context',403,auth=False);mark('independent_center_and_auth')
        # Start actual Godot/SUMO inside the same supervisor session.
        s=cli('demo');need(set(s['services'])=={'backend','browser','simulator'},'combined services missing');need(all(x['job_verified'] and x['alive'] for x in s['services'].values()),'managed Job membership');c=wait_context();mark('live_context_matches_telemetry')
        http('/api/v1/d1/commands',422,method='POST',body={});mark('schema_rejected')
        # 20 real round trips; ACK/decision timestamps are persisted by Command Center.
        for i in range(20):
            c=wait_context();q=command(c);t=time.monotonic();x=submit(q);roundtrip.append((time.monotonic()-t)*1000)
            need(x['state']=='APPLIED' and x['attempts']==1 and x['result']['detail']['traffic_mutated'] is False,'probe did not apply on first attempt')
            need(all(x['result']['detail'][k]==c[k] for k in IDENTITY),'result identity mismatch')
            states={e['state']:e['at_ms'] for e in x['events']};need(set(states)=={'QUEUED','SENT','ACKNOWLEDGED','APPLIED'},'invalid command lifecycle');ack_ms.append(states['ACKNOWLEDGED']-states['SENT']);decision_ms.append(states['APPLIED']-states['SENT']);need(min(ack_ms[-1],decision_ms[-1])>=0,'wall clock moved during measurement')
            events.append({'id':q['command_id'],'tick':x['result']['detail']['tick'],'ack_ms':ack_ms[-1],'decision_ms':decision_ms[-1],'roundtrip_ms':roundtrip[-1]})
            time.sleep(.1)
        need(p95(ack_ms)<=250 and p95(decision_ms)<=500,'command latency gate');mark('twenty_real_probe_commands_and_latency')
        duplicate=submit(q);need(duplicate==x,'duplicate result or journal changed');http('/api/v1/d1/commands',409,method='POST',body=q|{'issuer_id':'different'});mark('idempotency_and_conflict')
        c=wait_context();rejected(command(c,run_id='old-run'),'CONTEXT_MISMATCH');rejected(command(c,map_hash='f'*64),'CONTEXT_MISMATCH');rejected(command(c,issued_ms=now_ms()-11000),'EXPIRED');rejected(command(c,command_type='REQUEST_SIGNAL_PHASE'),'UNSUPPORTED_D1_COMMAND');rejected(command(c,command_type='CLOSE_LANE'),'UNSUPPORTED_D1_COMMAND');mark('old_context_expired_and_actuation_blocked')
        before=wait_context();old=s['services'];s2=cli('restart-center');after=wait_context();need(after['run_id']==before['run_id'] and after['tick']>=before['tick'],'backend restart changed SUMO run');need(s2['services']['simulator']['pid']==old['simulator']['pid'] and s2['services']['backend']['pid']!=old['backend']['pid'],'restart isolation');need(http('/api/v1/d1/commands/'+q['command_id'])==x and submit(q)==x,'journal lost on restart');mark('backend_restart_and_durable_journal')
        # Registry and new journal share only Command Center's own SQLite database.
        db=home/'data/registry.sqlite3'
        with contextlib.closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as con:
            need(con.execute('PRAGMA user_version').fetchone()[0]==2,'registry schema changed');need(con.execute('PRAGMA quick_check').fetchone()[0]=='ok' and not con.execute('PRAGMA foreign_key_check').fetchall(),'SQLite integrity failed');need(con.execute("SELECT COUNT(*) FROM d1_commands WHERE state='APPLIED'").fetchone()[0]==20,'duplicate execution journal count')
        mark('sqlite_integrity')
        report['latency']={'ack_p95_ms':p95(ack_ms),'decision_p95_ms':p95(decision_ms),'roundtrip_p95_ms':p95(roundtrip),'samples':len(ack_ms)}
    except Exception as exc:
        report['error']=str(exc);traceback.print_exc()
    finally:
        try:
            if started and (home/'active').exists():
                stopped=cli('stop');need(stopped['status']=='PASS' and all(x['clean'] and x['job_verified'] and not x['forced'] and x['job_active_before_cleanup']==0 for x in stopped['services'].values()),'unclean managed shutdown');need(not (session/'d1-endpoint.json').exists() if session else True,'stale command endpoint');mark('clean_shutdown')
            else:need(not started,'managed session disappeared before explicit shutdown')
            wait_ports()
        except Exception as exc:report['cleanup_error']=str(exc);traceback.print_exc()
        report['status']='PASS' if 'error' not in report and 'cleanup_error' not in report and len(checks)==9 else 'FAIL'
        # Only safe logs from managed sessions, exclude auth metadata/DB/browser profiles.
        if session and session.is_dir():
            for source in sorted(session.glob('*/console.log')):
                data=source.read_text(encoding='utf-8',errors='replace')
                if credential:data=data.replace(credential,'[REDACTED]')
                (out/(source.parent.name+'-console.log')).write_text(data,encoding='utf-8')
        r.write(out/'live_report.json',report)
    return 0 if report['status']=='PASS' else 1

if __name__=='__main__':sys.exit(main())
