"""Git-owned B4 orchestration. Migration and historical ApplyKits are never run here."""
from pathlib import Path
import importlib.metadata as md
import os,sys
from .artifacts import read,save,sha,verify,InvalidArtifact
from .identity import identity,implementation,DEPENDENCIES
from .runtime import Execution,using,StageReached


def manifest(setup,pin):
    folder=Path(setup)/'Data/Compiled'/pin['revision'];p=folder/'manifest.json'
    if sha(p)!=pin['manifest_sha256'] or sha(Path(setup)/'Data/Manifests'/(pin['revision']+'.json'))!=pin['manifest_sha256']:raise InvalidArtifact('manifest/index mismatch')
    doc=read(p)
    for name,h in doc['files'].items():
        member=(folder/name).resolve()
        if not member.is_relative_to(folder.resolve()) or sha(member)!=h:raise InvalidArtifact('manifest member mismatch: '+name)
    return folder,doc


def migration(workspace,marker):
    """Attest the already completed ST-A relocation once; no build-time mutation."""
    workspace=Path(workspace);marker=Path(marker)
    doc=read(workspace/'config/provenance/data_manifest.json')
    for row in doc['tracked_files']:
        if sha(workspace/row['path'])!=row['sha256']:raise InvalidArtifact('protected migration input changed')
    if any((workspace/p).exists() for p in ('scenarios/_c1_demand','scenarios/_c2_events')):raise ValueError('legacy relocation requires explicit migrate_map_layout tooling before execution')
    record={'migration':'scenario-layout-st-a','manifest_sha256':sha(workspace/'config/provenance/data_manifest.json'),'files':len(doc['tracked_files'])}
    if marker.exists():
        if read(marker)!=record:raise InvalidArtifact('migration attestation changed')
        return {'status':'ALREADY_APPLIED',**record}
    save(marker,record);return {'status':'RECORDED_EXISTING_MIGRATION',**record}


def execute(workspace,setup,map_key,stage,run,native_input=None):
    from maps.native_compiler import pipeline as p,structure_candidate
    from maps.road_model import native_adapter,source_model
    from maps.urban_scene import reconstruct
    workspace,setup,run=map(Path,(workspace,setup,run));run.mkdir(parents=True,exist_ok=True)
    cfg=read(setup/'Environment/config/reflux.local.json');home=Path(cfg['sumo_home'])
    if Path(sys.executable).resolve()!=Path(cfg['python']).resolve():raise ValueError('use the shared Python environment')
    if sha(workspace/'locks/s1/requirements.lock.txt')!=cfg['foundation_lock_sha256']:raise InvalidArtifact('foundation lock changed')
    os.environ['SUMO_HOME']=str(home)
    request={'workspace':str(workspace),'setup':str(setup),'map':map_key,'stage':stage,'run':str(run)}
    if native_input is not None:
        if stage not in ('native_geometry','carriageways','junction_domains','semantic_domains','road_surface','road_details','terrain','environment','scene_manifest','camera_qa'):
            raise ValueError('native adoption requires native_geometry or a scene boundary')
        request['native_input']=str(Path(native_input).resolve())
        request['native_input_sha256']=sha(native_input)
    request_path=run/'request.json'
    if request_path.exists() and read(request_path)!=request:raise ValueError('run request differs; use a distinct run directory')
    save(request_path,request)
    execution=Execution(workspace,setup/'Cache/Execution',run/'checkpoint.json')
    def sub(name):
        folder=run/name;folder.mkdir(exist_ok=True);return folder
    def check(name,fn,detail=lambda x:x):
        result=fn();save(run/(name+'.json'),{'status':'PASS','detail':detail(result)});return result
    try:
        with using(execution):
            b1,bm,_=p.b1_inputs(setup,workspace);cf=b1/map_key/'canonical.json';data=read(cf)
            data,corrections=native_adapter.project_lane_corrections(data)
            catalog=read(workspace/'config/maps/catalog.json')['maps'];widths=None;width_hash=None
            if map_key=='m01':
                nf,nm=manifest(setup,catalog['m01']['native']);width_hash=nm['geometry_sha256'];widths=native_adapter.native_widths(read(nf/'geometry/native_geometry.json'))
            versions={n:md.version(n) for n in ('numpy','scipy','shapely','pyproj')}
            model_inputs=identity(workspace,'source_model',{'canonical':sha(cf),'width_reference':width_hash},versions,{'corrections':corrections})
            def fit(folder):
                plan=source_model.build_plan(data,widths)
                if plan['errors'] or plan['missing_segments'] or plan['chains']!=plan['chains_pass'] or any(r['status']!='PASS' for r in plan['rings']):raise ValueError('source model rejected: '+str(plan['errors'][:6]))
                save(folder/'plan.json',plan);return {k:plan[k] for k in ('chains','chains_pass','directed_edges','errors','missing_segments')}
            folder,receipt=execution.store.run('source_model',model_inputs,fit);execution.stop=stage;execution.record('source_model',folder,receipt);plan=read(folder/'plan.json')
            # Base compilation has an existing smoke/export sequence. Only its
            # final structure export satisfies a requested native_geometry stage.
            execution.stop=stage if stage in ('osm_materialization','native_import','native_compilation') else None
            if native_input is not None:
                from maps.native_compiler.local_repair import build as adopt_native
                st,stm=adopt_native(workspace,setup,home,execution,map_key,native_input,cf,plan)
            else:
                candidate=p.pipeline(workspace,setup,home,sub('native'),True,check,map_key=map_key,road_plan=plan)
                old,oldm=manifest(setup,{'revision':candidate['revision'],'manifest_sha256':candidate['sha256']})
                execution.stop='structure_recovery' if stage=='structure_recovery' else None
                st,stm,_,_=structure_candidate.build_candidate(workspace,setup,home,sub('structure'),b1,old,oldm,implementation(workspace,'structure_recovery'))
            execution.stop=stage
            if stage=='native_geometry':
                execution.record('native_geometry',st/'geometry',verify(st/'geometry'))
            if stage=='scenario_remap':
                from maps.native_compiler.scenario_remap import derive
                scenario_files={p.relative_to(workspace).as_posix():sha(p) for root in ('scenarios/demand','scenarios/events','config/infrastructure') for p in sorted((workspace/root).rglob('*')) if p.is_file()}
                inputs=identity(workspace,stage,{'native_manifest':sha(st/'manifest.json'),'scenario_files':scenario_files,'canonical':sha(cf)},versions)
                dest,r=execution.store.run(stage,inputs,lambda tmp:derive(workspace,setup,st,stm,read(cf),tmp));execution.record(stage,dest,r)
            dem=[setup/'Data/Sources/Terrain/Copernicus-GLO30'/(tile['name']+'.tif') for tile in bm['terrain']]
            for tile,path in zip(bm['terrain'],dem):
                if sha(path)!=tile['sha256']:raise InvalidArtifact('DEM checksum mismatch')
            cameras=None
            if map_key=='m01':
                old_scene,_=manifest(setup,catalog[map_key]['scene']);cameras=read(old_scene/'scene.json')['cameras']
            sc,report=reconstruct.build_model_scene(workspace,setup,home,st,stm,cf,dem,sub('scene'),plan,reference_cameras=cameras)
            save(run/'scene_result.json',report)
            if stage=='scene_manifest':
                save(run/'checkpoint.json',{'status':'PASS','completed':execution.completed,'request':request,'scene':str(sc)});return
            if stage=='camera_qa':reconstruct.camera_qa(workspace,sc,run/'camera_qa',report['pose_tiers'])
            if stage=='simulation':
                from core.simulation import native_session
                inputs=identity(workspace,'simulation',{'native_manifest':sha(st/'manifest.json'),'scene_manifest':sha(sc/'manifest.json')},{**versions,'sumo':sha(p.binary(home,'sumo'))},{'seed':101,'step_ms':500,'mode':'core_native_probes'})
                # Runtime contains absolute paths. It has a stable identity-bound
                # location, while only the finished smoke evidence is published.
                runtime=setup/'Data/Runtime/Execution'/map_key/receipt['key']
                runtime.mkdir(parents=True,exist_ok=True)
                def smoke(tmp):
                    doc=native_session.prepare(workspace,st,stm,runtime)
                    return native_session.smoke(runtime,doc,sc,tmp/'live.json')
                dest,r=execution.store.run('simulation',inputs,smoke);execution.record('simulation',dest,r)
        save(run/'checkpoint.json',{'status':'PASS','completed':execution.completed,'request':request})
    except StageReached:
        save(run/'checkpoint.json',{'status':'PASS','completed':execution.completed,'request':request,'boundary':stage})
    except BaseException as exc:
        save(run/'checkpoint.json',{'status':'INTERRUPTED' if isinstance(exc,(KeyboardInterrupt,SystemExit)) else 'FAIL','error':repr(exc),'completed':execution.completed,'request':request});raise


def resume(checkpoint):
    row=read(checkpoint);request=read(Path(checkpoint).parent/'request.json')
    for item in row.get('completed',{}).values():
        if sha(Path(item['path'])/'receipt.json')!=item['receipt_sha256']:raise InvalidArtifact('checkpoint receipt changed')
        verify(Path(item['path']))
    if request.get('native_input') is not None:
        return execute(request['workspace'],request['setup'],request['map'],request['stage'],request['run'],request['native_input'])
    return execute(request['workspace'],request['setup'],request['map'],request['stage'],request['run'])
