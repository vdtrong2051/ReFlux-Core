"""C6 stage coordinator; every runtime stage in an explicit C5 owned Job.
Resume only with identical tree/manifest/doctor/config key and verified prior reports/files.
"""
import argparse,hashlib,json,os,sys,time,traceback,re
from pathlib import Path
from c6_checks import ROOT,require,write,sha
from reflux import config,doctor,port_free
from reflux_process import Owned

STAGES=[
 ('audit','verify_c6_audit.py',[], 'audit_report.json',300),
 ('regression','reflux.py',['test'], 'static_report.json',900),
 ('c6-unit','verify_c6_unit.py',[], 'unit_report.json',120),
 ('managed','verify_c5_runtime.py',[], 'runtime_report.json',1200),
 ('functional','verify_c4b_live.py',['--auto-ui'], 'manual_report.json',600),
 ('benchmark','verify_c4b_live.py',[], 'live_report.json',1500),
 ('slow-observer','verify_c4a_live.py',[], 'live_report.json',1200),
 ('reliability','verify_c6_reliability.py',[], 'reliability_report.json',3600),
 ('fix-unit','verify_c6_unit.py',['--fix-only'], 'unit_report.json',120),
 ('soak','verify_c6_soak.py',[], 'soak_report.json',7200),
]


def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))


def safe_evidence(path):
    # No profile, fixture, database, config, control token or dependency contents.
    parts=path.parts
    if any(x in parts for x in ('profile','fixtures','sandbox','data','active','backups','node_modules','.godot','venv','managed-control')) or any(x.startswith('load-') or x=='soak1000' for x in parts):return False
    if path.suffix.lower() not in ('.json','.jsonl','.log','.txt','.png','.md'):return False
    if 'isolated-home' in parts and path.name not in ('supervisor.log','supervisor.jsonl','startup.json','shutdown.json','console.log','console.log.job.json','server.json','browser_shutdown.json','environment-preflight.json','godot.log','import.log','browser.log') and not path.name.startswith('sumo-'):return False
    return path.name not in ('config.json','control.json','reservation.json','ready.json')


def evidence_map(root):
    return {p.relative_to(root).as_posix():sha(p) for p in sorted(root.rglob('*')) if p.is_file() and not p.is_symlink() and safe_evidence(p.relative_to(root)) and p.name!='stage-result.json'}


def verify_report(report,stage):
    d=read(report);require(d['status']=='PASS','report not PASS: '+stage)
    for path,h in d.get('evidence_files',{}).items():
        p=(report.parent/path).resolve();require(p.is_relative_to(report.parent.resolve()) and p.is_file() and sha(p)==h,'internal evidence checksum mismatch '+path)
    if stage=='regression':require(d['total']==305 and d['python']['c5']==27,'C5 baseline regression count')
    if stage=='c6-unit':require(d['tests']==22 and d['failures']==0,'new C6 unit count')
    if stage=='fix-unit':require(d['tests']==12 and d['failures']==0 and d['architecture']=='PASS','Fix01 targeted test/static audit gate')
    if stage=='benchmark':require([r['load'] for r in d['benchmarks']]==[200,500,1000] and all(r['status']=='PASS' for r in d['benchmarks']),'integrated load coverage')
    if stage=='slow-observer':require([r['expected'] for r in d['benchmarks']]==[200,500,1000] and all(r['slow_observer_present'] and all(r['gates'].values()) for r in d['benchmarks']),'slow observer coverage')
    if stage=='reliability':require((d['cycles'],d['backend_restarts'],d['actual_sumo_resets'])==(10,5,5) and d['clean_shutdown'],'reliability coverage')
    if stage=='soak':require(d['runtime']['ticks']==18000 and len(d['runtime']['movement_windows'])==30 and all(x['mean_speed_mps']>=2 and x['moving_fraction']>=.5 for x in d['runtime']['movement_windows']) and d['memory']['status']=='PASS' and d['shutdown']['clean'] and d['shutdown']['job_active_before_cleanup']==0,'soak coverage')
    return d


def cache_valid(folder,record,key,stage,rel):
    try:
        if record['status']!='PASS' or record['key']!=key:return False
        require(record['evidence']==evidence_map(folder),'cached evidence changed')
        verify_report(folder/'output'/rel,stage)
        return record['shutdown']['clean'] and record['shutdown']['job_verified'] and record['shutdown']['job_active_before_cleanup']==0
    except (OSError,ValueError,RuntimeError,KeyError,TypeError):return False


def run_stage(work,stage,script,extra,rel,timeout,home,key,env):
    stage_root=work/'stages'/stage;stage_root.mkdir(parents=True,exist_ok=True)
    for folder in sorted(stage_root.glob('attempt-*'),reverse=True):
        marker=folder/'stage-result.json'
        if stage=='audit' or not marker.is_file():continue
        try:record=read(marker)
        except (OSError,ValueError):continue
        if cache_valid(folder,record,key,stage,rel):
            print('[REUSE]',stage,folder.name,flush=True);return {'status':'PASS','attempt':folder.relative_to(work).as_posix(),'reused':True,'report_sha256':sha(folder/'output'/rel)}
    folder=stage_root/('attempt-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+f'-{time.time_ns()%1000000:06d}');folder.mkdir();log=folder/'console.log';output=folder/'output';owned=None;stop=None;error=None
    args=list(extra)
    if stage=='regression':args=['--home',str(home),'test']
    elif stage in ('managed','reliability'):args=['--home',str(home)]
    args+=['--output',str(output)]
    print('[RUN C6]',stage,flush=True)
    try:
        if stage not in ('audit','regression','c6-unit'):port_free(8766);port_free(8767)
        owned=Owned(sys.executable,ROOT/'scripts'/script,args,log,env)
        deadline=time.monotonic()+timeout;last=0;pos=0
        while owned.proc.poll() is None:
            require(time.monotonic()<deadline,'stage deadline expired')
            if time.monotonic()-last>=5:
                with log.open('rb') as f:f.seek(pos);b=f.read();pos=f.tell()
                if b:print(b.decode('utf-8',errors='replace'),end='',flush=True)
                last=time.monotonic()
            time.sleep(.25)
        stop=owned.stop();owned=None
        require(stop['job_verified'] and stop['job_active_before_cleanup']==0 and not stop['forced'],'stage process cleanup failed')
        require(stop['exit']==0,'stage execution failed; process cleanup succeeded; inspect output/failure.json and console.log')
        verify_report(output/rel,stage)
    except Exception as e:error=repr(e)
    finally:
        if owned:
            try:stop=owned.stop(timeout=30)
            except Exception as e:error=(error or '')+'; cleanup: '+repr(e)
        if log.is_file():
            with log.open('rb') as f:f.seek(locals().get('pos',0));tail=f.read().decode('utf-8',errors='replace')
            if tail:print(tail,end='',flush=True)
    status='PASS' if not error else 'FAIL';record={'stage':stage,'status':status,'key':key,'shutdown':stop,'error':error,'evidence':evidence_map(folder)};write(folder/'stage-result.json',record)
    print('['+status+'] '+stage+(' '+error if error else ''),flush=True)
    return {'status':status,'attempt':folder.relative_to(work).as_posix(),'reused':False,'report_sha256':sha(output/rel) if (output/rel).is_file() else None,'error':error}


def editor_diagnostics(work,results):
    logs=[];warnings=[]
    for stage in ('managed','functional','benchmark','reliability','soak'):
        row=results.get(stage,{})
        if not row.get('attempt'):continue
        folder=work/row['attempt']
        for p in folder.rglob('*.log'):
            if p.name not in ('import.log','godot-import.log'):continue
            logs.append(p.relative_to(work).as_posix())
            for line in p.read_text(encoding='utf-8',errors='replace').splitlines():
                if re.search(r'ObjectDB instances leaked|resources? still in use|RID.*leak|resource.*leaked',line,re.I):warnings.append({'path':p.relative_to(work).as_posix(),'line':line[:300]})
    return {'status':'PASS' if logs and not warnings else 'REVIEW_REQUIRED','import_logs':logs,'resource_warnings':warnings,'scope':'headless import exit diagnostics; no absolute proof of zero resource leaks'}


def main():
    p=argparse.ArgumentParser();p.add_argument('--home',required=True,type=Path);p.add_argument('--work',required=True,type=Path);p.add_argument('--key',required=True);p.add_argument('--resume',required=True,type=Path);a=p.parse_args();home=a.home.resolve();work=a.work.resolve();require(os.name=='nt','actual Windows required');require(not home.is_relative_to(ROOT) and not work.is_relative_to(ROOT),'external runtime/evidence required')
    c,env=config(home);d=doctor(home,Path(sys.executable));write(work/'doctor.json',d)
    prior=read(a.resume)
    write(work/'suite_report.json',{'status':'INCOMPLETE','candidate':a.key,'stages':{},'reason':'Fix01 prior evidence validation in progress'})
    def scoped_key(candidate):
        return hashlib.sha256(json.dumps({'candidate':candidate,'config':c,'doctor':d,'interpreter':sys.executable,'native_tools':{n:env.get(n) for n in ('SUMO_HOME','REFLUX_GODOT_CONSOLE','REFLUX_BROWSER')}},sort_keys=True).encode()).hexdigest()
    key=scoped_key(a.key);old_key=scoped_key(prior['prior_candidate'])
    require(d==prior['prior_doctor'] and old_key==prior['prior_suite_key'],'prior runtime/config fingerprint differs; no silent rerun or reuse')
    # Validate all eight prior stages before running any new checks. Original
    # raw local evidence must match the record SHA pinned from the uploaded ZIP.
    results={}
    for stage,script,extra,rel,timeout in STAGES:
        if stage not in prior['prior_stages']:continue
        old=prior['prior_stages'][stage];folder=(work/old['attempt']).resolve();require(folder.is_relative_to(work.resolve()),'unsafe prior evidence path')
        marker=folder/'stage-result.json';require(sha(marker)==old['record_sha256'],'prior stage record mismatch '+stage)
        record=read(marker);require(cache_valid(folder,record,old_key,stage,rel),'prior stage evidence mismatch '+stage)
        require(sha(folder/'output'/rel)==old['report_sha256'],'prior report mismatch '+stage)
        results[stage]={'status':'PASS','attempt':folder.relative_to(work).as_posix(),'reused':True,'report_sha256':old['report_sha256'],'source_candidate':prior['prior_candidate_tree']}
        print('[REUSE VERIFIED]',stage,flush=True)
    require(len(results)==8,'expected eight verified PASS groups')
    for stage,script,extra,rel,timeout in STAGES:
        if stage in results:continue
        if stage=='soak' and results['fix-unit']['status']!='PASS':
            results[stage]={'status':'NOT_RUN','reason':'Fix01 targeted unit/static gate failed'}
        else:
            try:results[stage]=run_stage(work,stage,script,extra,rel,timeout,home,key,env)
            except Exception as e:results[stage]={'status':'FAIL','error':repr(e)};traceback.print_exc()
        write(work/'suite_report.json',{'status':'PASS' if len(results)==len(STAGES) and all(v['status']=='PASS' for v in results.values()) else 'INCOMPLETE','key':key,'stages':results,'candidate':a.key})
    editor=editor_diagnostics(work,results);write(work/'editor-diagnostics.json',editor)
    ok=all(v['status']=='PASS' for v in results.values()) and editor['status']=='PASS';write(work/'suite_report.json',{'status':'PASS' if ok else 'FAIL','key':key,'stages':results,'candidate':a.key,'editor_diagnostics':editor['status']});return 0 if ok else 1
if __name__=='__main__':sys.exit(main())
