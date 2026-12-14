import tempfile,unittest,sys
from pathlib import Path
from unittest.mock import patch
from maps.execution import driver
from maps.execution.artifacts import save,read,sha,InvalidArtifact
from maps.execution.runtime import active

ROOT=Path(__file__).resolve().parents[2]


class ExecutionRunnerTests(unittest.TestCase):
    def setUp(self):
        environment=patch.dict('os.environ',{});environment.start();self.addCleanup(environment.stop)
    def test_solver_state_round_trip_preserves_tuple_keys_and_default_factories(self):
        from maps.execution.snapshot import save_object,restore_object
        from types import SimpleNamespace
        from collections import defaultdict
        with tempfile.TemporaryDirectory() as td:
            original=SimpleNamespace(points=defaultdict(set,{('way',0):{.25,.5}}),paths={('way',0):[(0.,'node'),(.5,('way',0,.5))]},new={('way',0,.5):2.5,'node':0.})
            p=Path(td)/'state.json';save_object(p,original);restored=restore_object(p,SimpleNamespace())
            self.assertEqual(vars(original),vars(restored));self.assertEqual(restored.points.default_factory,set);self.assertEqual(restored.points[('new',0)],set())
    def test_migration_attestation_is_separate_idempotent_and_checksum_bound(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/'scenarios/demand').mkdir(parents=True);p=root/'scenarios/demand/payload';p.write_bytes(b'protected')
            save(root/'config/provenance/data_manifest.json',{'tracked_files':[{'path':p.relative_to(root).as_posix(),'sha256':sha(p)}]})
            marker=root/'migration.json';self.assertEqual(driver.migration(root,marker)['status'],'RECORDED_EXISTING_MIGRATION');before=marker.read_bytes()
            self.assertEqual(driver.migration(root,marker)['status'],'ALREADY_APPLIED');self.assertEqual(marker.read_bytes(),before)
            p.write_bytes(b'changed')
            with self.assertRaises(InvalidArtifact):driver.migration(root,marker)

    def test_stage_boundary_and_resume_use_current_repository_without_transaction(self):
        from maps.native_compiler import pipeline
        from maps.road_model import source_model,native_adapter
        with tempfile.TemporaryDirectory() as td:
            setup=Path(td);run=setup/'run';cf=setup/'b1/m02/canonical.json';save(cf,{'map_key':'m02'})
            save(setup/'Environment/config/reflux.local.json',{'sumo_home':td,'python':sys.executable,'foundation_lock_sha256':sha(ROOT/'locks/s1/requirements.lock.txt')})
            calls=[]
            def native(*args,**kwargs):
                def import_build(folder):calls.append('import');(folder/'import.xml').write_text('<net/>');return {'objects':1}
                active.get().stage(setup/'compiled','import',{'source':'fixture'},True,import_build)
                self.fail('requested stage did not stop')
            plan={'chains':1,'chains_pass':1,'directed_edges':1,'errors':[],'missing_segments':[],'rings':[]}
            with patch.object(pipeline,'b1_inputs',return_value=(setup/'b1',{},{})),patch.object(pipeline,'pipeline',side_effect=native),patch.object(native_adapter,'project_lane_corrections',side_effect=lambda d:(d,[])),patch.object(source_model,'build_plan',return_value=plan) as fit:
                driver.execute(ROOT,setup,'m02','native_import',run)
                self.assertEqual(read(run/'checkpoint.json')['status'],'PASS')
                driver.resume(run/'checkpoint.json');self.assertEqual(fit.call_count,1);self.assertEqual(calls,['import'])
                row=read(run/'checkpoint.json');entry=row['completed']['native_import'];(Path(entry['path'])/'import.xml').write_text('tampered')
                with self.assertRaises(InvalidArtifact):driver.resume(run/'checkpoint.json')

    def test_cli_verify_and_fixed_contract_are_runnable(self):
        from scripts.s1.run_b4 import main
        from maps.execution.artifacts import StageStore
        from contextlib import redirect_stdout
        import io
        with tempfile.TemporaryDirectory() as td:
            def build(p):(p/'out').write_text('fixture');return {'objects':1}
            folder,_=StageStore(Path(td)).run('fixture',{'input':'v1'},build)
            with redirect_stdout(io.StringIO()) as output:self.assertEqual(main(['verify','--artifact',str(folder)]),0)
            self.assertIn('PASS',output.getvalue())
            with redirect_stdout(io.StringIO()) as output:self.assertEqual(main(['contract']),0)
            self.assertIn('T10',output.getvalue())
