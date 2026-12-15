"""Real small-network preflight; no native executable or publication mocks.

Set REFLUX_PREFLIGHT_RUN to preserve receipts and native logs outside Git.
Fixture source is generated here and contains no downloaded map data.
"""
import copy
import math
import os
from pathlib import Path
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET

import numpy as np
from maps.canonical import model
from maps.execution.artifacts import StageStore, verify, sha, read, save, InvalidArtifact
from maps.execution.runtime import Execution, using, StageReached
from maps.execution.identity import identity, implementation
from maps.native_compiler import pipeline, native
from maps.urban_scene import build, mesh, reconstruct, replay

ROOT=Path(__file__).resolve().parents[2]
HOME=Path(os.environ.get('SUMO_HOME',r'E:\Tool\SUMO'))
NATIVE_AVAILABLE=all((HOME/'bin'/(name+('.exe' if os.name=='nt' else ''))).is_file() for name in ('sumo','netconvert'))


def publication_context(root):
    from maps.urban_scene.build import Reference
    geo={'map_key':'fixture','network_sha256':'fixture-network',
         'native_location':{'projParameter':'EPSG:32649','netOffset':'-500000,-1770000','convBoundary':'0,0,100,100'},
         'junctions':[], 'lanes':[], 'structure_registry':{'rings':[],'bridges':{},'tunnels':{}}}
    ref=Reference(geo['native_location']);out=root/'Data/Compiled/scene-fixture';out.mkdir(parents=True)
    folders={name:out/name for name in ('roads','terrain','environment','replay')}
    for folder in folders.values():folder.mkdir()
    tri=((0.,0.,0.),(10.,0.,0.),(0.,10.,0.))
    for name,layers in (('roads',('roads','overview_roads')),('terrain',('terrain','overview_terrain')),('environment',())):
        writer=mesh.Tiles(ref,folders[name]/'tiles')
        for layer in layers:writer.add(layer,tri)
        model.save(folders[name]/'tiles.json',writer.write())
    model.save(folders['replay']/'replay.json',{'tier_examples':{}})
    geoh=model.digest(geo)
    nm={'map_key':'fixture','revision':'native-fixture','network_sha256':'fixture-network','geometry_sha256':geoh}
    ident={**nm,'native_revision':nm['revision'],'versions':{}}
    return dict(workspace=ROOT,setup=root,out=out,rev=out.name,geo=geo,ref=ref,report={'junctions':[],'stats':{}},
                roads=folders['roads'],terrain=folders['terrain'],environment=folders['environment'],rep=folders['replay'],
                reference_cameras=None,native_manifest=nm,identity=ident,net=nm['network_sha256'],geoh=geoh,
                checks={},island_qa={},repdoc={'tier_examples':{}})


class ScenePublicationTests(unittest.TestCase):
    def test_publication_writes_verified_scene_manifest_and_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);ctx=publication_context(root)
            ex=Execution(ROOT,root/'cache',root/'checkpoint.json')
            with using(ex):folder,result=reconstruct.publish_scene(ctx)
            man=reconstruct.verified_manifest(root,folder,result['manifest_sha256'])
            doc=model.load(folder/'scene.json')
            for field in ('map_key','native_revision','network_sha256','geometry_sha256'):
                self.assertEqual(man[field],doc[field])
            self.assertEqual(man['map_key'],'fixture')
            receipt=verify(Path(ex.completed['scene_manifest']['path']))
            self.assertEqual(receipt['detail']['scene_sha256'],man['scene_sha256'])
            if os.environ.get('REFLUX_PREFLIGHT_RUN'):
                save(Path(os.environ['REFLUX_PREFLIGHT_RUN'])/'PF02.json',{'gate':'PF02','status':'PASS','result':result,'receipt':receipt,'manifest':man})

    def test_publication_rejects_mismatched_native_binding(self):
        for field in ('map_key','native_revision','network_sha256','geometry_sha256'):
            with self.subTest(field=field),tempfile.TemporaryDirectory() as td:
                ctx=publication_context(Path(td));ctx['identity'][field]='wrong'
                with self.assertRaises(ValueError):reconstruct.publish_scene(ctx)
                self.assertFalse((ctx['out']/'manifest.json').exists())


def real_fixture(root):
    """Source PlainXML -> real netconvert/native export and SUMO receipts."""
    from pyproj import Transformer
    store=StageStore(root/'cache');calls=[]
    ll=Transformer.from_crs(32649,4326,always_xy=True)
    def source(folder):
        calls.append('source');nodes=ET.Element('nodes');edges=ET.Element('edges')
        positions={'w':(0,50,0),'c':(50,50,0),'e':(100,50,0),'s':(50,0,0),'n':(50,100,0),
                   'f0':(50,-20,13),'f1':(50,50,13),'f2':(50,140,13)}
        ring=[]
        for i in range(16):
            a=math.pi+i*2*math.pi/16;positions['r'+str(i)]=(200+35*math.cos(a),50+35*math.sin(a),0)
            ring.append([500000+positions['r'+str(i)][0],1770000+positions['r'+str(i)][1]])
        positions['exit']=(200,140,0)
        for name,(x,y,z) in positions.items():
            lon,lat=ll.transform(500000+x,1770000+y)
            ET.SubElement(nodes,'node',id=name,x=str(lon),y=str(lat),z=str(z),type='priority')
        rows=[('1','w','c'),('2','c','e'),('3','s','c'),('4','c','n'),('5','e','r0'),
              ('6','r12','exit'),('7','f0','f1'),('8','f1','f2')]
        rows += [(str(100+i),'r'+str(i),'r'+str((i+1)%16)) for i in range(16)]
        for eid,a,b in rows:
            ET.SubElement(edges,'edge',id=eid,**{'from':a,'to':b},numLanes='2',speed='8',priority='3' if int(eid)>=100 else '1')
        ET.ElementTree(nodes).write(folder/'source.nod.xml',encoding='utf8',xml_declaration=True)
        ET.ElementTree(edges).write(folder/'source.edg.xml',encoding='utf8',xml_declaration=True)
        model.save(folder/'plan.json',{'rings':[{'id':'fixture-ring','ways':[str(100+i) for i in range(16)],
            'status':'PASS','kind':'source-polygon','points':ring+[ring[0]]}]})
        building_nodes={}
        for i,(x,y) in enumerate(((120,-10),(140,-10),(140,10),(120,10))):
            lon,lat=ll.transform(500000+x,1770000+y);building_nodes['b'+str(i)]={'lon':lon,'lat':lat}
        model.save(folder/'canonical.json',{'nodes':building_nodes,'scene_relations':[],
            'scene_ways':[{'id':'building','tags':{'building':'yes'},'nodes':['b0','b1','b2','b3','b0']}]})
        return {'nodes':len(positions),'edges':len(rows),'multilane':True,'roundabout':True,'separate_level_m':13}
    src,sr=store.run('fixture_source',{'schema':2,'fixture':'multilane-junction-ring-flyover-building'},source)
    def compile_build(folder):
        calls.append('netconvert')
        pipeline.run_native([pipeline.binary(HOME,'netconvert'),'--node-files',src/'source.nod.xml','--edge-files',src/'source.edg.xml',
            '--proj.utm','true','--output-file',folder/'network.net.xml','--no-turnarounds','true','--precision','6'],folder,folder/'netconvert.log',60)
        return {'network_sha256':sha(folder/'network.net.xml')}
    comp,cr=store.run('fixture_native',{'source':sha(src/'receipt.json'),'netconvert':sha(pipeline.binary(HOME,'netconvert'))},compile_build)
    net=native.read_net(comp/'network.net.xml');net_hash=sha(comp/'network.net.xml')
    def export(folder):
        calls.append('geometry')
        geo=native.geometry_export(net,{'height_policy':{'datum':'synthetic fixture metres'}},{'map_key':'fixture'})
        geo['network_sha256']=net_hash
        geo['structure_registry']={'rings':[],'edge_roles':{'7':'bridge','8':'bridge'},'merge_junctions':[],'tunnels':{},'bridges':{}}
        model.save(folder/'native_geometry.json',geo);return {'lanes':len(geo['lanes'])}
    gf,gr=store.run('fixture_geometry',identity(ROOT,'native_geometry',{'network':net_hash}),export)
    geo=model.load(gf/'native_geometry.json');ref=build.Reference(geo['native_location']);plan=model.load(src/'plan.json')
    routes=[{'class':'passenger','edges':['1','2','5','100','101','102','103','104','105','106','107','108','109','110','111','6']},
            {'class':'bus','edges':['3','4']},{'class':'truck','edges':['7','8']}]
    def smoke_build(folder):
        calls.append('sumo');inv=native.write_routes(folder/'probe.rou.xml',routes);model.save(folder/'route_inventory.json',inv)
        pipeline.write_smoke_config(folder,comp/'network.net.xml',net_hash)
        pipeline.run_native([pipeline.binary(HOME,'sumo'),'-c',folder/'probe.sumocfg','--seed','101','--step-length','0.5','--end','180',
            '--no-step-log','true','--fcd-output',folder/'fcd.xml','--fcd-output.attributes','id,x,y,z,angle,type,speed,lane,pos',
            '--precision','6','--tripinfo-output',folder/'tripinfo.xml','--summary-output',folder/'summary.xml'],folder,folder/'sumo.log',60)
        return native.verify_smoke(folder/'tripinfo.xml',folder/'summary.xml',inv)
    sm,smr=store.run('native_smoke',identity(ROOT,'native_smoke',{'network':net_hash,'routes':routes},{'sumo':sha(pipeline.binary(HOME,'sumo'))}),smoke_build)
    native_folder=root/'native';native_folder.mkdir(exist_ok=True)
    store.bind(comp,native_folder/'compile');store.bind(sm,native_folder/'smoke')
    # Published config executes successfully after both atomic rename and binding.
    replay_run=root/'published_config';replay_run.mkdir(exist_ok=True)
    pipeline.run_native([pipeline.binary(HOME,'sumo'),'-c',native_folder/'smoke/probe.sumocfg','--seed','101','--end','180','--no-step-log','true'],
                        replay_run,replay_run/'sumo.log',60)
    return dict(store=store,calls=calls,src=src,comp=comp,geo=geo,geometry=gf,ref=ref,plan=plan,smoke=sm,native=native_folder,smoke_receipt=smr)


@unittest.skipUnless(NATIVE_AVAILABLE,'real SUMO and netconvert installation required')
class RealFixtureTests(unittest.TestCase):
    def test_real_native_surface_publication_and_pose_cold_warm_resume(self):
        base=os.environ.get('REFLUX_PREFLIGHT_RUN')
        with tempfile.TemporaryDirectory(dir=ROOT) as td:
            root=Path(base)/'fixture-final' if base else Path(td);root.mkdir(parents=True,exist_ok=True)
            f=real_fixture(root)
            if base:save(Path(base)/'PF03.json',{'gate':'PF03','status':'PASS','smoke_receipt':f['smoke_receipt'],'published_config':str(f['native']/'smoke/probe.sumocfg')})
            ex=Execution(ROOT,root/'scene_cache',root/'checkpoint.json',stop='semantic_domains')
            first=root/'interrupted_roads';first.mkdir(exist_ok=True)
            with using(ex),self.assertRaises(StageReached):build.build_model_roads(f['geo'],f['ref'],first,f['plan'])
            before=copy.deepcopy(ex.completed);ex.stop=None
            out=root/'Data/Compiled/scene-fixture-e2e';out.mkdir(parents=True,exist_ok=True)
            roads=out/'roads';roads.mkdir(exist_ok=True)
            with using(ex):report=build.build_model_roads(f['geo'],f['ref'],roads,f['plan'])
            for name,row in before.items():self.assertEqual(row,ex.completed[name])
            import rasterio
            from rasterio.transform import from_bounds
            dem=root/'fixture-dem.tif'
            with rasterio.open(dem,'w',driver='GTiff',width=8,height=8,count=1,dtype='float32',crs='EPSG:4326',transform=from_bounds(110,15,112,17,8,8)) as ds:ds.write(np.zeros((8,8),dtype='f4'),1)
            terrain=out/'terrain';terrain.mkdir(exist_ok=True)
            build.build_terrain(f['ref'],[dem],roads/'road_triangles.npy',terrain,roads/'tunnel_roof_triangles.npy')
            environment=out/'environment';environment.mkdir(exist_ok=True)
            build.build_environment(model.load(f['src']/'canonical.json'),f['ref'],roads/'road_triangles.npy',terrain/'terrain.npz',environment,roads/'signal_heads.json')
            rep=out/'replay';rep.mkdir(exist_ok=True)
            poses=replay.record(f['native'],HOME,f['ref'],roads/'road_triangles.npy',rep,f['smoke'],required_tiers=('ground','flyover'))
            from maps.geometry import finishing
            checks=finishing.verify(finishing.Repair(finishing.Index(np.load(roads/'road_triangles.npy'))),f['geo'],{'samples':[]},model.load(rep/'replay.json'),require_crossings=False)
            nm={'map_key':'fixture','revision':'native-fixture','network_sha256':sha(f['comp']/'network.net.xml'),'geometry_sha256':sha(f['geometry']/'native_geometry.json')}
            ctx=dict(workspace=ROOT,setup=root,out=out,rev=out.name,geo=f['geo'],ref=f['ref'],roads=roads,terrain=terrain,environment=environment,rep=rep,
                report=model.load(roads/'junction_reconstruction.json'),reference_cameras=None,native_manifest=nm,
                identity={**nm,'native_revision':nm['revision'],'versions':{}},net=nm['network_sha256'],geoh=nm['geometry_sha256'],checks=checks,island_qa={},repdoc=model.load(rep/'replay.json'))
            with using(ex):folder,result=reconstruct.publish_scene(ctx)
            reconstruct.verified_manifest(root,folder,result['manifest_sha256'])
            warm=real_fixture(root);self.assertEqual(warm['calls'],[])
            warmroads=root/'warm_roads';warmroads.mkdir(exist_ok=True)
            with using(ex):build.build_model_roads(f['geo'],f['ref'],warmroads,f['plan'])
            self.assertEqual(sha(roads/'road_triangles.npy'),sha(warmroads/'road_triangles.npy'))
            result={'status':'PASS','source':verify(f['src']),'smoke':f['smoke_receipt'],'geometry':verify(f['geometry']),
                'scene':result,'poses':poses,'coverage':checks,'cold_calls':f['calls'],'warm_calls':warm['calls'],'checkpoint_resume':{'before':before,'after':ex.completed}}
            if base:save(Path(base)/'FIXTURE_EXECUTION.json',result)


@unittest.skipUnless(NATIVE_AVAILABLE,'real SUMO and netconvert installation required')
class ActualBuilderDependencyTests(unittest.TestCase):
    def test_actual_road_builder_receipts_scope_camera_demand_markings_geometry_and_serializer(self):
        from maps.execution.identity import RECIPES
        with tempfile.TemporaryDirectory(dir=ROOT) as td:
            base=os.environ.get('REFLUX_PREFLIGHT_RUN')
            root=Path(base)/'cache-final' if base else Path(td);root.mkdir(parents=True,exist_ok=True);workspace=root/'workspace'
            for name in {n for spec in RECIPES.values() for n in spec}:
                p=workspace/name;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/name,p)
            fixture=real_fixture(root);data,ref,plan=(fixture[k] for k in ('geo','ref','plan'));runs={}
            def run(label):
                ex=Execution(workspace,root/'cache',root/(label+'.json'));dest=root/label;dest.mkdir()
                with using(ex):build.build_model_roads(data,ref,dest,plan)
                runs[label]={name:verify(Path(row['path'])) for name,row in ex.completed.items()}
                return {k:r['key'] for k,r in runs[label].items()}
            baseline=run('baseline')
            camera=workspace/'apps/urban-simulator/frontend/scripts/qa-map-preview.mjs'
            camera.write_text(camera.read_text(encoding='utf8')+'\n// camera identity change\n',encoding='utf8')
            self.assertEqual(baseline,run('camera'))
            save(workspace/'scenarios/demand/fixture.json',{'vehicles':100})
            self.assertEqual(baseline,run('demand'))
            p=workspace/'maps/urban_scene/build.py';original=p.read_text(encoding='utf8')
            start=original.index('def build_model_road_details')
            changed=original[:start]+original[start:].replace('mark_suppressed=0','mark_suppressed=1',1)
            self.assertNotEqual(original,changed);p.write_text(changed,encoding='utf8')
            markings=run('markings')
            self.assertEqual({k for k in baseline if baseline[k]!=markings[k]},{'road_details'})
            data['network_sha256']='changed-native-geometry'
            geometry=run('geometry');self.assertTrue(all(geometry[k]!=markings[k] for k in markings))
            p=workspace/'maps/execution/scene.py';text=p.read_text(encoding='utf8')
            p.write_text(text.replace('def physical_state(obj):','def physical_state(obj):\n    """Changed serializer schema."""',1),encoding='utf8')
            serializer=run('serializer');self.assertTrue(all(serializer[k]!=geometry[k] for k in geometry))
            p=workspace/'maps/road_model/alignment.py';text=p.read_text(encoding='utf8');start=text.index('def norm(');end=text.index('\n',start)
            p.write_text(text[:end+1]+'    """Changed alignment helper implementation."""\n'+text[end+1:],encoding='utf8')
            helper=run('helper');self.assertTrue(all(helper[k]!=serializer[k] for k in serializer))
            # Every receipt below is emitted by the real road builder/store;
            # source edits affect its fingerprints, without reloading algorithms.
            result={'status':'PASS','method':'actual build_model_roads -> SceneExecution -> StageStore receipts; selected implementation source mutations',
                    'runs':runs,'keys':{name:{k:r['key'] for k,r in rows.items()} for name,rows in runs.items()}}
            if os.environ.get('REFLUX_PREFLIGHT_RUN'):save(Path(os.environ['REFLUX_PREFLIGHT_RUN'])/'CACHE_TEST.json',result)


@unittest.skipUnless(NATIVE_AVAILABLE,'real SUMO and netconvert installation required')
class FixtureIntegrityTests(unittest.TestCase):
    def test_native_export_recovers_publication_rejects_tamper_and_bounds_retry(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=ROOT) as td:
            base=os.environ.get('REFLUX_PREFLIGHT_RUN')
            root=Path(base)/'integrity' if base else Path(td);root.mkdir(parents=True,exist_ok=True)
            f=real_fixture(root);store=f['store'];calls=[]
            def export(folder):
                calls.append('export');geo=native.geometry_export(native.read_net(f['comp']/'network.net.xml'),
                    {'height_policy':{'datum':'synthetic fixture metres'}},{'map_key':'fixture'})
                model.save(folder/'native_geometry.json',geo);return {'lanes':len(geo['lanes'])}
            inputs=identity(ROOT,'native_geometry',{'network':sha(f['comp']/'network.net.xml'),'recovery_fixture':True})
            def interrupt(*args):raise KeyboardInterrupt('intentional after receipt')
            with self.assertRaises(KeyboardInterrupt):store.run('native_geometry',inputs,export,fault=interrupt)
            folder,receipt=store.run('native_geometry',inputs,export);self.assertEqual(calls,['export'])
            (folder/'native_geometry.json').write_text('tampered',encoding='utf8')
            with self.assertRaises(InvalidArtifact):store.run('native_geometry',inputs,export)
            # Inject only the infrastructure rename fault. Export and native
            # binaries remain real; deterministic builder work is never retried.
            exc=PermissionError('sharing violation');exc.winerror=32
            with patch.object(Path,'rename',side_effect=exc) as rename,patch('maps.execution.artifacts.time.sleep'):
                with self.assertRaises(PermissionError):store.run('native_geometry',{**inputs,'retry':True},export)
                self.assertEqual(rename.call_count,8 if os.name=='nt' else 1)
            self.assertEqual(calls,['export','export'])
            journals=[read(p) for p in (store.root/'attempts/native_geometry').rglob('*.json')]
            result={'status':'PASS','receipt':receipt,'export_calls':calls,'tampered_artifact_rejected':True,
                    'publication_recovered_without_rebuild':True,'sharing_violation_attempt_limit':8 if os.name=='nt' else 1,'journals':journals,
                    'inter_checkpoint_resume_evidence':'FIXTURE_EXECUTION.json:checkpoint_resume'}
            if os.environ.get('REFLUX_PREFLIGHT_RUN'):save(Path(os.environ['REFLUX_PREFLIGHT_RUN'])/'RESUME_TEST.json',result)


if __name__=='__main__':unittest.main()
