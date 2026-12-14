import json,tempfile,unittest,shutil
from pathlib import Path
from unittest.mock import patch
from maps.execution.artifacts import StageStore,InvalidArtifact,verify,read,digest
from maps.execution.identity import identity,DEPENDENCIES,RECIPES
from maps.execution.runtime import Execution,using
from maps.execution.contract import contract,evaluate

ROOT=Path(__file__).resolve().parents[2]

def tiny_scene():
    from maps.urban_scene.build import Reference
    def lane(lid,edge,a,b,internal=False):return {'id':lid,'edge':edge,'index':0,'internal':internal,'shape_xyz_m':[[a,0.,0.],[b,0.,0.]],'width_m':3.2,'length_m':b-a,'source_way_ids':[] if internal else ['10']}
    data={'network_sha256':'fixture-native','native_location':{'projParameter':'EPSG:32649','netOffset':'-500000,-1770000','convBoundary':'-5,-5,30,5'},'lanes':[lane('a_0','a',0,10),lane(':j_0_0',':j_0',10,14,True),lane('b_0','b',14,24)],'connections':[{'from':'a','fromLane':'0','to':'b','toLane':'0','via':':j_0_0'},{'from':':j_0','fromLane':'0','to':'b','toLane':'0'}],'junctions':[{'id':'j','xyz_m':[12,0,0],'inc_lanes':['a_0'],'int_lanes':[':j_0_0'],'shape_xyz_m':[],'type':'priority'}]}
    return data,Reference(data['native_location']),{'rings':[]}

class ArtifactResumeTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.store=StageStore(self.root/'cache')
    def tearDown(self):self.temp.cleanup()
    def test_published_artifact_reuses_only_identical_identity(self):
        calls=[]
        def build(p):calls.append(1);(p/'out').write_text('result');return {'objects':1}
        a,r=self.store.run('test',{'input':'a'},build);b,q=self.store.run('test',{'input':'a'},build)
        self.assertEqual(a,b);self.assertEqual(r,q);self.assertEqual(len(calls),1)
        self.store.run('test',{'input':'b'},build);self.assertEqual(len(calls),2)
    def test_modified_published_output_is_rejected_without_rebuild(self):
        def build(p):(p/'out').write_text('result');return {}
        folder,_=self.store.run('test',{'input':'a'},build);(folder/'out').write_text('tampered')
        with self.assertRaises(InvalidArtifact):self.store.run('test',{'input':'a'},lambda p:self.fail('must not overwrite immutable artifact'))
    def test_interruption_after_receipt_recovers_without_repeating_builder(self):
        calls=[]
        def build(p):calls.append(1);(p/'out').write_text('complete');return {}
        def interrupt(*_):raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):self.store.run('test',{'input':'a'},build,fault=interrupt)
        attempts=list((self.root/'cache/attempts').rglob('*.json'));self.assertEqual(read(attempts[0])['status'],'INTERRUPTED')
        folder,row=self.store.run('test',{'input':'a'},build);self.assertEqual(len(calls),1);self.assertEqual(verify(folder),row)
    def test_partial_output_without_receipt_is_never_reused(self):
        def fail(p):(p/'partial').write_text('partial');raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):self.store.run('test',{},fail)
        def build(p):(p/'complete').write_text('complete');return {}
        folder,_=self.store.run('test',{},build);self.assertFalse((folder/'partial').exists())
    def test_deterministic_failure_is_recorded_once(self):
        calls=[]
        def fail(p):calls.append(1);raise ValueError('deterministic')
        with self.assertRaisesRegex(ValueError,'deterministic'):self.store.run('test',{},fail)
        self.assertEqual(len(calls),1);self.assertEqual(read(next((self.root/'cache/attempts').rglob('*.json')))['status'],'FAIL')
    def test_invalid_receipt_cannot_be_reused(self):
        def build(p):(p/'out').write_text('data');return {}
        p,_=self.store.run('test',{},build);row=read(p/'receipt.json');row['schema']=99;(p/'receipt.json').write_text(json.dumps(row))
        with self.assertRaises(InvalidArtifact):self.store.run('test',{},build)
    def test_bound_receipt_is_identical_across_revision_directories(self):
        def build(p):(p/'out').write_text('data');return {}
        p,_=self.store.run('test',{},build)
        for name in ('revision-a','revision-b'):
            target=self.root/name;self.store.bind(p,target);self.assertEqual((target/'receipt.json').read_bytes(),(p/'receipt.json').read_bytes())
    @unittest.skipUnless(__import__('os').name=='nt','Windows publication behavior')
    def test_sharing_violation_retry_is_finite_and_does_not_repeat_builder(self):
        calls=[];rename=Path.rename;failures=[2]
        def locked(source,target):
            if failures[0]:
                failures[0]-=1;exc=PermissionError('sharing violation');exc.winerror=32;raise exc
            return rename(source,target)
        def build(p):calls.append(1);(p/'out').write_text('result');return {}
        with patch.object(Path,'rename',locked),patch('maps.execution.artifacts.time.sleep') as sleep:
            self.store.run('test',{},build);self.assertEqual(sleep.call_count,2);self.assertEqual(len(calls),1)
        exc=PermissionError('sharing violation');exc.winerror=32
        with patch.object(Path,'rename',side_effect=exc) as rename_mock,patch('maps.execution.artifacts.time.sleep'):
            with self.assertRaises(PermissionError):self.store.run('test',{'input':'blocked'},build)
            self.assertEqual(rename_mock.call_count,8);self.assertEqual(len(calls),2)

class StageInvalidationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        for name in {n for spec in RECIPES.values() for n in spec}:
            p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/name,p)
    def tearDown(self):self.temp.cleanup()
    def keys(self,demand='one',geometry='one'):
        result={}
        for stage,deps in DEPENDENCIES.items():
            artifacts={s:result[s] for s in deps}
            if stage=='native_geometry':artifacts['native_geometry_payload']=geometry
            if stage=='scenario_remap':artifacts['demand']=demand
            result[stage]=digest(identity(self.root,stage,artifacts,{'tool':'fixture-v1'}))
        return result
    def test_camera_change_leaves_native_and_road_surface_unchanged(self):
        before=self.keys();p=self.root/'apps/urban-simulator/frontend/scripts/qa-map-preview.mjs';p.write_text(p.read_text(encoding='utf8')+'\n// new camera QA\n',encoding='utf8');after=self.keys()
        for stage in ('native_import','native_compilation','native_geometry','road_surface'):self.assertEqual(before[stage],after[stage])
        self.assertNotEqual(before['camera_qa'],after['camera_qa'])
    def test_demand_changes_only_scenario_and_simulation(self):
        before,after=self.keys(),self.keys(demand='two')
        self.assertEqual({s for s in before if before[s]!=after[s]},{'scenario_remap','simulation'})
    def test_markings_change_does_not_invalidate_carriageways(self):
        before=self.keys();p=self.root/'maps/urban_scene/build.py';s=p.read_text(encoding='utf8');i=s.index('def build_model_road_details');s=s[:i]+s[i:].replace('mark_suppressed=0','mark_suppressed=1',1);p.write_text(s,encoding='utf8');after=self.keys()
        for stage in ('carriageways','junction_domains','semantic_domains','road_surface'):self.assertEqual(before[stage],after[stage])
        self.assertNotEqual(before['road_details'],after['road_details'])
    def test_native_geometry_change_invalidates_its_downstream_only(self):
        before,after=self.keys(),self.keys(geometry='two')
        for stage in ('source_model','osm_materialization','native_import','native_compilation','structure_recovery'):self.assertEqual(before[stage],after[stage])
        for stage in ('native_geometry','carriageways','road_surface','road_details','terrain','environment','scene_manifest','scenario_remap','simulation'):self.assertNotEqual(before[stage],after[stage])

class SceneCheckpointTests(unittest.TestCase):
    def test_graded_junction_snapshots_preserve_ports_triangles_and_semantic_hole(self):
        from maps.execution.scene import physical_state,restore_physical
        from maps.road_model.junction_patch import JunctionPatch
        from types import SimpleNamespace
        import numpy as np
        fixture=read(ROOT/'tests/fixtures/graded_junction_ports.json')
        patches=[JunctionPatch(np.array(row['ports']),[(np.array(l['shape_xyz_m']),l['width_m']) for l in row['lanes']]) for row in fixture['cases']]
        t=np.linspace(0.,2*np.pi,129);ring=np.c_[10*np.cos(t),10*np.sin(t),.5*np.cos(t)];patches.append(JunctionPatch(ring[::32],[(ring,3.2)]))
        original=SimpleNamespace(stats={},domains=[],graded=[],normal_domains={},errors=[],rings=[],junctions=[],patches=patches)
        target=SimpleNamespace(lanes={});restore_physical(target,json.loads(json.dumps(physical_state(original))))
        for a,b in zip(original.patches,target.patches):
            self.assertEqual(a.domain.wkb,b.domain.wkb);np.testing.assert_array_equal(list(a.triangles()),list(b.triangles()));np.testing.assert_array_equal(a.height(a.ports[:,:2]),b.height(a.ports[:,:2]))
    def test_details_failure_does_not_rebuild_carriageways_on_resume(self):
        from maps.urban_scene import build
        from maps.road_model.network_surface import NetworkSurface
        data,ref,plan=tiny_scene();calls=[];original=NetworkSurface._carriageways
        def counted(obj):calls.append(1);return original(obj)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);execution=Execution(ROOT,root/'cache',root/'checkpoint.json');first=root/'first';first.mkdir();second=root/'second';second.mkdir()
            with patch.object(NetworkSurface,'_carriageways',counted),using(execution):
                with patch.object(build,'build_model_road_details',side_effect=RuntimeError('details failed')):
                    with self.assertRaisesRegex(RuntimeError,'details failed'):build.build_model_roads(data,ref,first,plan)
                report=build.build_model_roads(data,ref,second,plan)
            self.assertEqual(len(calls),1);self.assertTrue((second/'road_triangles.npy').is_file());self.assertEqual(report['lane_surfaces'],3)
    def test_checkpointed_roads_match_direct_geometry_and_tiles(self):
        from maps.urban_scene import build
        import numpy as np
        data,ref,plan=tiny_scene()
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);a=root/'direct';b=root/'cached';a.mkdir();b.mkdir();build.build_model_roads(data,ref,a,plan)
            with using(Execution(ROOT,root/'cache',root/'checkpoint.json')):build.build_model_roads(data,ref,b,plan)
            for name in ('road_triangles.npy','tunnel_roof_triangles.npy'):np.testing.assert_array_equal(np.load(a/name),np.load(b/name))
            self.assertEqual({p.name:p.read_bytes() for p in (a/'tiles').glob('*')},{p.name:p.read_bytes() for p in (b/'tiles').glob('*')})
            self.assertEqual(read(a/'road_qa.json'),read(b/'road_qa.json'))

class AcceptanceContractTests(unittest.TestCase):
    def test_exactly_ten_core_groups_and_deferred_backlog_cannot_pass(self):
        c=contract();self.assertEqual(set(c['groups']),{f'T{i:02}' for i in range(1,11)});self.assertTrue(all(not r['counts_as_pass'] for r in c['integration_backlog']))
        with self.assertRaises(ValueError):evaluate({'T01':{'status':'PASS'}})
        self.assertFalse(evaluate({k:{'status':'NOT_RUN'} for k in c['groups']})['core_accepted'])
