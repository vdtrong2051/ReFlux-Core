"""Repository-side R4-A acquisition and physical evidence reconstruction."""
import argparse,datetime,json,zipfile,hashlib,sys,traceback,csv,concurrent.futures
from pathlib import Path
from acquire import catalogue,osm,geofabrik_fallback,recover_cached_osm,cached_overpass
from reconcile import reconstruct
from osm_pbf import historical_audit

def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def write(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf8')
def main():
    a=argparse.ArgumentParser();a.add_argument('--inputs',type=Path,required=True);a.add_argument('--phase',type=Path,required=True);a.add_argument('--offline',action='store_true');a.add_argument('--resume-cache',action='store_true');x=a.parse_args();root=x.phase/'R4';cache=root/'Cache';cache.mkdir(parents=True,exist_ok=True);out=root/'Evidence'/('R4A_'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'));out.mkdir(parents=True);result={};rc=2
    try:
        scope=json.loads((x.inputs/'scope.json').read_text(encoding='utf8'));rows=None;ways={};acq={'offline':x.offline,'raw_inputs':{p.name:digest(p) for p in x.inputs.iterdir() if p.is_file()}}
        if not x.offline:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                f=pool.submit(catalogue,cache,x.inputs/'authority_road_catalogue.csv',x.phase/'Evidence'/'E1'/'MR-A'/'Reality'/'Cache'/'authority_streets')
                if x.resume_cache:
                    try:
                        fresh,acq['geofabrik']=recover_cached_osm(cache,scope)
                        ways,acq['osm']=cached_overpass(cache,scope)
                        ways={**fresh,**{str(k):v for k,v in ways.items()}}
                    except Exception as e:
                        acq['cache_recovery_error']=str(e)
                        ways,acq['osm']=osm(cache,scope)
                else:ways,acq['osm']=osm(cache,scope)
                rows,acq['municipal']=f.result()
            if 'geofabrik' not in acq and len(acq['osm']['map_receipts'])<4:
                try:
                    fresh,acq['geofabrik']=geofabrik_fallback(cache,scope);ways={**fresh,**{str(k):v for k,v in ways.items()}}
                except Exception as e:acq['geofabrik']={'status':'UNAVAILABLE','error':str(e)}
            write(out/'authority_acquired.json',rows);write(out/'fresh_osm_receipts.json',acq['osm'])
        write(out/'SOURCE_ACQUISITION.json',acq);result=reconstruct(x.inputs,out,rows,ways)
        result['gate_status']={'GT01':'PARTIAL','GT02':'NOT_ACCEPTED','GT03':'NO_WIDTH_OR_LANE_FALLBACK_IN_R4_INVENTORY','GT04':'INCOMPLETE','GT05':'INCOMPLETE','GT06':'SOURCE_EDGE_INVENTORY_PRESERVED','GT07':'NOT_REVALIDATED','GT08':'NOT_REVALIDATED','GT09':'NOT_REVALIDATED','GT10':'NOT_REBUILT'}
        historical_audit(x.inputs/'historical_reference.osm.pbf',out,x.inputs/'graphs.zip')
        result['native_status']='NOT_RUN_INCOMPLETE_PHYSICAL_CONTRACT';write(out/'R4A_ACCEPTANCE.json',result);rc=3
    except Exception:
        result={'status':'EXECUTION_ERROR','traceback':traceback.format_exc()};write(out/'R4A_ACCEPTANCE.json',result);print(result['traceback'],flush=True)
    finally:
        write(out/'checksums.json',{p.relative_to(out).as_posix():digest(p) for p in out.rglob('*') if p.is_file() and p.name!='checksums.json'});z=out.with_suffix('.zip')
        with zipfile.ZipFile(z,'w',zipfile.ZIP_DEFLATED,compresslevel=5) as f:
            for p in out.rglob('*'):
                if p.is_file():f.write(p,p.relative_to(out).as_posix())
        print('STATUS:',result.get('status'),flush=True);print('Evidence:',z,flush=True)
    return rc
if __name__=='__main__':sys.exit(main())
