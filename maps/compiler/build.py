from pathlib import Path
import argparse,traceback,time,sys,os,shutil,xml.etree.ElementTree as ET,re
from .common import *
from .extract import extract,export_osm
from .geometry import build as geometry
from .corrections import hue
from .native import compile_native,demand_events,smoke
from .surfaces import build as surfaces
def manifest(folder,key,source,report):
    files={}
    for p in folder.rglob('*'):
        if p.is_file() and (p.suffix in ('.json','.xml','.sumocfg','.osm','.geojson','.kml','.png') or p.name=='LICENSE.md') and p.name!='manifest.json':
            files[p.relative_to(folder).as_posix()]=sha(p)
    m=dict(schema_version=2,key=key,map_id=REGIONS[key]['id'],revision=REV,label={'m01':'Ngã ba Huế','m02':'Hòa Xuân','m03':'Sông Hàn','m04':'Túy Loan'}[key],quality='MODELED',source=source,scope='LOCAL_SIMULATION',files=files,report=report)
    write(folder/'manifest.json',m)
def use_prepared(folder, key, source, prepared):
    package=prepared/key
    receipt=read(package/'receipt.json')
    need(receipt['status']=='GEOMETRY_EXPORT_PASS' and receipt['map']==key,'prepared map identity')
    need(receipt['pbf_sha256']==source['sha256'],'prepared PBF identity mismatch')
    need(receipt['source_sha256']==sha(folder/'source.json'),'prepared source.json hash differs '+key)
    expected={'roads.osm','canonical.json','corrections.json'}
    need(set(receipt['files'])==expected,'prepared geometry inventory')
    for name in sorted(expected):
        need(sha(package/name)==receipt['files'][name],'prepared file checksum '+key+'/'+name)
    for name in sorted(expected):
        shutil.copyfile(package/name,folder/name)
    data=read(folder/'corrections.json')
    print('[PASS prepared geometry]',key,flush=True)
    return data['structure'],data['vertical']

COMPILER_VERSION='native-v4-demand-surface'
def native_network(folder,home,previous,key,old_osm_sha):
    """Reuse the exact native output from the successful prior import when
    prepared OSM is unchanged. Older reports did not hash native output:
    require the recorded post-NetConvert stage, success log, and generated
    configuration header, then record a new receipt for later resumes."""
    osm=folder/'roads.osm';net=folder/'network.net.xml';log=folder/'netconvert.log';receipt=folder/'native_import.json'
    osm_sha=sha(osm)
    old=(previous or {}).get('maps',{}).get(key,{})
    cached=False
    if net.is_file() and log.is_file() and old_osm_sha==osm_sha:
        try:
            if receipt.is_file():
                r=read(receipt)
                need(r['osm_sha256']==osm_sha and r['network_sha256']==sha(net),'native receipt digest changed')
            else:
                need(old.get('stage') in ('demand','surfaces','native_smoke','manifest') and (previous or {}).get('compiler_version')=='grade-v3-real','no previous native completion')
                need(log.read_text(encoding='utf-8',errors='replace').strip().endswith('Success.'),'netconvert did not report success')
                with net.open('rb') as f:header=f.read(16384).decode('utf-8','replace')
                need('Eclipse SUMO netconvert 1.28.0' in header and '<osm-files value=' in header and 'roads.osm' in header,'native import provenance mismatch')
            root=ET.parse(net).getroot()
            need(root.tag=='net' and root.find('location') is not None and root.find('edge') is not None,'invalid native XML')
            cached=True
        except Exception as exc:
            print('[REBUILD native]',key,repr(exc),flush=True)
    if not cached:root=compile_native(folder,home)
    text=log.read_text(encoding='utf-8',errors='replace')
    # Keep warnings separate from route/surface runtime results.
    warnings=[line for line in text.splitlines() if line.startswith('Warning:')]
    ignored=[line for line in warnings if 'Ignoring restriction relation' in line]
    grade=[line for line in warnings if 'has a grade of' in line]
    r=dict(osm_sha256=osm_sha,network_sha256=sha(net),origin='reused_previous_import' if cached else 'netconvert',warning_count=len(warnings),ignored_restriction_messages=ignored,grade_warnings=grade)
    write(receipt,r)
    print('[PASS cached native]' if cached else '[PASS native import]',key,flush=True)
    return root,r

def main():
    p=argparse.ArgumentParser();p.add_argument('--pbf',required=True,type=Path);p.add_argument('--out',required=True,type=Path);p.add_argument('--resume',action='store_true');p.add_argument('--prepared',type=Path);a=p.parse_args()
    out=a.out.resolve();need(not out.is_relative_to(ROOT),'data must be outside repository')
    report={'status':'RUNNING','maps':{},'gates':{},'scope':'REBUILD-A native compilation and modeled geometry'}
    previous=None
    if a.resume:
        need((out/'ACCEPTANCE.json').is_file(),'resume report missing')
        previous=read(out/'ACCEPTANCE.json')
    else:out.mkdir(parents=True,exist_ok=False)
    try:
        source=verify_pbf(a.pbf);report['source']=source;report['gates']['fresh_pbf']=True
        home=sumo_home()
        print('[PASS] Fresh PBF',source,flush=True)
        if a.resume:
            need(previous.get('source')==source,'resume source differs from verified PBF')
            need(set(previous.get('extraction',{}))==set(REGIONS),'resume extraction incomplete')
            # The failed build's source.json files are reused, not older maps.
            # Compare metadata and selected way counts; original extraction
            # did not record content hashes, so this is not a full hash proof.
            for key,region in REGIONS.items():
                d=read(out/key/'source.json')
                need(d['map']==key and d['map_id']==region['id'] and d['report']==previous['extraction'][key] and len(d['ways'])==d['report']['selected_ways'],'resume extraction identity mismatch '+key)
                nodes=d['nodes']
                need(all(str(n[0]) in nodes and nodes[str(n[0])]['lon']==n[1] and nodes[str(n[0])]['lat']==n[2] for w in d['ways'] for n in w['nodes']),'resume node coordinates mismatch '+key)
            report['extraction']=previous['extraction']
            report['resumed_extraction']=True
            write(out/('ACCEPTANCE.previous-'+str(time.time_ns())+'.json'),previous)
            print('[PASS] Reuse four extracted source.json files',flush=True)
        else:report['extraction']=extract(a.pbf,out)
        report['extraction_sha256']={key:sha(out/key/'source.json') for key in REGIONS}
        if previous and previous.get('extraction_sha256'):
            need(previous['extraction_sha256']==report['extraction_sha256'],'resume source.json digest changed')
        write(out/'ACCEPTANCE.json',report)
        for key,region in REGIONS.items():
            st=time.monotonic();folder=out/key;stage='geometry'
            print('[MAP]',key,flush=True)
            try:
                # Reuse already-completed packages from a retry of this compiler only.
                if previous and previous.get('compiler_version')==COMPILER_VERSION and key in previous.get('maps',{}) and previous['maps'][key].get('status')=='NATIVE_PASS_VISUAL_REVIEW_REQUIRED':
                    from .packages import verify
                    try:
                        verify(folder)
                    except Exception as exc:print('[REBUILD]',key,repr(exc),flush=True)
                    else:
                        report['maps'][key]=previous['maps'][key]
                        print('[PASS cached]',key,flush=True);continue
                (folder/'manifest.json').unlink(missing_ok=True)
                old_osm_sha=sha(folder/'roads.osm') if (folder/'roads.osm').is_file() else None
                d=read(folder/'source.json')
                structure=hue(d) if key=='m01' else None
                if a.prepared:
                    structure,profile=use_prepared(folder,key,source,a.prepared.resolve())
                else:
                    z,shapes,profile=geometry(d);write(folder/'corrections.json',dict(structure=structure,vertical=profile))
                    export_osm(d,folder/'roads.osm',z,shapes)
                    write(folder/'canonical.json',dict(schema_version=1,map_id=region['id'],revision=REV,crs='EPSG:32649',source=source,ways=[dict(source_way=w['id'],tags=w['tags'],coordinates=[[lon,lat,z] for _,lon,lat,z in shapes[w['id']]]) for w in d['ways']],restrictions=d['restrictions']))
                stage='netconvert';print('[STAGE]',key,stage,flush=True);net,import_report=native_network(folder,home,previous,key,old_osm_sha)
                stage='demand';print('[STAGE]',key,stage,flush=True);traffic=demand_events(folder,net,key,d)
                stage='surfaces';print('[STAGE]',key,stage,flush=True);render=surfaces(folder,net,d,structure)
                stage='native_smoke';print('[STAGE]',key,stage,flush=True);native=smoke(folder,home)
                stage='manifest'
                (folder/'LICENSE.md').write_text('Derived from OpenStreetMap contributors, ODbL 1.0. https://www.openstreetmap.org/copyright\nModeled geometry, not surveyed dimensions.\n',encoding='utf-8')
                row=dict(status='NATIVE_PASS_VISUAL_REVIEW_REQUIRED',vertical=profile,native_import=import_report,traffic=traffic,render=render,native=native,elapsed_s=round(time.monotonic()-st,3))
                manifest(folder,key,source,row);report['maps'][key]=row
            except Exception as exc:
                report['maps'][key]={'status':'FAIL','stage':stage,'error':repr(exc),'traceback':traceback.format_exc(),'elapsed_s':round(time.monotonic()-st,3)}
                print('[FAIL]',key,stage,repr(exc),flush=True)
            finally:
                report['compiler_version']=COMPILER_VERSION
                write(out/'ACCEPTANCE.json',report)
        report['gates']['all_four_native']=all(report['maps'].get(key,{}).get('status')=='NATIVE_PASS_VISUAL_REVIEW_REQUIRED' for key in REGIONS)
        report['gates']['visual_review']=False
        report['status']='NATIVE_COMPLETE_VISUAL_REVIEW_REQUIRED' if report['gates']['all_four_native'] else 'FAIL'
    except BaseException as e:
        report['status']='FAIL';report['error']=repr(e);report['traceback']=traceback.format_exc();raise
    finally:write(out/'ACCEPTANCE.json',report)
    if not report['gates']['all_four_native']:raise SystemExit(1)
if __name__=='__main__':main()
