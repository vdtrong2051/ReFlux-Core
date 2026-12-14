import tempfile
import unittest
from pathlib import Path
from scripts.s1.audit_dependencies import audit

class DependencyAuditTests(unittest.TestCase):
    def run_fixture(self, files, external=None):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'repo';root.mkdir()
            for name,contents in files.items():
                p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(contents,encoding='utf8')
            ext=None
            if external:
                ext=Path(d)/'S1'
                for name,contents in external.items():
                    p=ext/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(contents,encoding='utf8')
            return audit(root,list(files),ext)
    def test_relative_import_and_symbols(self):
        r=self.run_fixture({'maps/__init__.py':'','maps/compiler/__init__.py':'','maps/compiler/impl.py':'def used(): pass\ndef unused(): pass\n','maps/compiler/client.py':'from .impl import used as f\nf()\n','scripts/call.py':'from maps.compiler import impl\nimpl.used()\n'})
        edges=r['graph']['edges'];self.assertTrue(any(e['source']=='maps/compiler/client.py' and e['target']=='maps/compiler/impl.py' for e in edges))
        self.assertTrue(any(e['source']=='scripts/call.py' and e['target']=='maps/compiler/impl.py' for e in r['legacy']['maps/compiler/']['outside_consumers']))
        self.assertIn('unused',[e['symbol'] for e in r['dead']['no_static_symbol_reference']]);self.assertNotIn('used',[e['symbol'] for e in r['dead']['no_static_symbol_reference']])
    def test_provenance_is_not_executable(self):
        r=self.run_fixture({'maps/physical/r.py':'def f(): pass\n','config/provenance/source_migration.json':'{"path":"maps/physical/r.py"}'})
        p=r['legacy']['maps/physical/'];self.assertEqual(p['outside_consumers'],[]);self.assertEqual(p['text_candidates'],[]);self.assertTrue(p['provenance_mentions'])
    def test_cli_and_external(self):
        r=self.run_fixture({'maps/compiler/build.py':'pass\n','.github/workflows/ci.yml':'run: python maps/compiler/build.py\n'}, {'run.ps1':'python E:/repo/maps/compiler/build.py\n','.state/old.py':'import maps.compiler.build'})
        rows=r['legacy']['maps/compiler/']['outside_consumers'];self.assertTrue(any(x['source'].startswith('external:run.ps1') for x in rows));self.assertTrue(any(x['category']=='ci' for x in rows));self.assertFalse(any('.state' in x['source'] for x in rows))
    def test_dynamic_import_and_js(self):
        r=self.run_fixture({'maps/physical/r.py':'pass\n','scripts/call.py':'import importlib as il\nil.import_module("maps.physical.r")\nil.import_module(name)\n','app/a.ts':'import { x } from "./b"\n','app/b.ts':'export const x = 1;\n'})
        self.assertEqual(len(r['graph']['dynamic_calls']),2);self.assertTrue(any(e['kind']=='dynamic_literal_import' for e in r['graph']['edges']));self.assertTrue(any(e['kind']=='js_relative_import' and e['target']=='app/b.ts' for e in r['graph']['edges']))
    def test_ambiguous_backend_alias_retained(self):
        r=self.run_fixture({'apps/urban-simulator/backend/shared_name.py':'def f(): pass','apps/command-center/backend/shared_name.py':'def f(): pass','scripts/call.py':'from shared_name import f'})
        self.assertEqual(len(r['graph']['python_modules']['shared_name']),2)
        self.assertEqual(len([e for e in r['graph']['edges'] if e['kind']=='python_symbol_import']),2)
    def test_parse_error_is_reported_not_deleted(self):
        r=self.run_fixture({'maps/compiler/a.py':'def broken('})
        self.assertEqual(r['graph']['parse_errors'][0]['path'],'maps/compiler/a.py');self.assertTrue(r['dead']['not_deletion_authorization'])
if __name__=='__main__':unittest.main()
