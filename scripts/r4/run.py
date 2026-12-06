"""Resume verified R4 evidence and execute native stage only with complete contract.
Exit 2 execution failure; 3 blocked physical evidence; 4 native candidate,
not product installed. Never report acceptance on a candidate.
"""
import argparse, datetime, tempfile, traceback, sys, zipfile
from pathlib import Path
from spatial_reconcile import read,write,sha,extract,process

def main():
 if '--final' in sys.argv:
  from final_execution import main as execute_final
  return execute_final([x for x in sys.argv[1:] if x!='--final'])
 a=argparse.ArgumentParser();a.add_argument('--inputs',type=Path,required=True);a.add_argument('--phase',type=Path,required=True);a.add_argument('--resume-evidence',type=Path,required=True);a.add_argument('--contract-dir',type=Path);a.add_argument('--sumo-home',type=Path);a.add_argument('--r3-evidence',type=Path);x=a.parse_args();out=x.phase/'R4'/'Evidence'/('R4A_RECONCILED_'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'));out.mkdir(parents=True);result={};rc=2
 try:
  with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
   src=Path(tmp);count=extract(x.resume_evidence,src);result=process(src,out);result['input_evidence']={'name':x.resume_evidence.name,'sha256':sha(x.resume_evidence),'verified_files':count};result['acquisition_repeated']=False
   if x.contract_dir:
    if not x.sumo_home or not x.r3_evidence:raise ValueError('complete native contract requires SUMO and verified MRB3 evidence')
    from native_stage import compile_all
    result['native_results']=compile_all(src,x.contract_dir,out,x.inputs,x.sumo_home,x.r3_evidence);result.update(status='R4A_NATIVE_CANDIDATE_REVIEW_REQUIRED',native_networks_compiled=4);rc=4
   else:rc=3
   result['exit_code']=rc
 except Exception:
  result.update(status='EXECUTION_ERROR',exit_code=2,traceback=traceback.format_exc());print(result['traceback'],flush=True);rc=2
 finally:
  write(out/'R4A_ACCEPTANCE.json',result);write(out/'checksums.json',{p.relative_to(out).as_posix():sha(p) for p in out.rglob('*') if p.is_file() and p.name!='checksums.json'});z=out.with_suffix('.zip')
  with zipfile.ZipFile(z,'w',zipfile.ZIP_DEFLATED,compresslevel=5) as f:
   for p in out.rglob('*'):
    if p.is_file():f.write(p,p.relative_to(out).as_posix())
  print('STATUS:',result['status'],'| exit',rc,flush=True);print('Evidence:',z,flush=True)
 return rc
if __name__=='__main__':sys.exit(main())
