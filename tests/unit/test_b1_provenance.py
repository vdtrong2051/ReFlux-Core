"""B1 accepted artifact provenance across exact scenario path relocation."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from maps.native_compiler import pipeline as p

def digest(b):
    return hashlib.sha256(b).hexdigest()

def save(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,sort_keys=True),encoding="utf8")

class B1ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.w=self.root/"repo"
        self.setup=self.root/"setup"
        self.src=self.w/"maps/canonical"
        self.src.mkdir(parents=True)
        real=Path(p.__file__).resolve().parents[1]/"canonical/migration.py"
        data=real.read_bytes()
        self.original=data.replace(b"scenarios/demand",b"scenarios/_c1_demand").replace(b"scenarios/events",b"scenarios/_c2_events")
        self.relocated=self.original.replace(b"scenarios/_c1_demand",b"scenarios/demand").replace(b"scenarios/_c2_events",b"scenarios/events")
        self.assertEqual(digest(self.original),p.B1_MIGRATION_SOURCE)
        self.assertEqual(digest(self.relocated),p.B1_MIGRATION_RELOCATED)
        (self.src/"migration.py").write_bytes(self.relocated)
        (self.src/"model.py").write_bytes(b"model baseline")
        self.folder=self.setup/"Data/Compiled"/p.B1_REV
        self.folder.mkdir(parents=True)
        expected={"raw_receipt.json"}|{k+"/"+f for k in ("m01","m02","m03","m04") for f in ("raw.json","canonical.json","migration.json")}
        files={}
        for n in expected:
            save(self.folder/n,{"file":n})
            files[n]=p.sha(self.folder/n)
        config=self.w/"config/maps"
        save(config/"canonical_regions.json",{"regions":{}})
        save(config/"canonical.schema.json",{"schema":1})
        m={"revision":p.B1_REV,"files":files,"inputs":{
            "code_sha256":{"migration.py":p.B1_MIGRATION_SOURCE,"model.py":digest(b"model baseline")},
            "region_config_sha256":p.sha(config/"canonical_regions.json"),
            "schema_sha256":p.sha(config/"canonical.schema.json")},"source":{"sha256":"a"*64}}
        save(self.folder/"manifest.json",m)
        mh=p.sha(self.folder/"manifest.json")
        idx=self.setup/"Data/Manifests"/(p.B1_REV+".json")
        idx.parent.mkdir(parents=True)
        idx.write_bytes((self.folder/"manifest.json").read_bytes())
        self.evidence=self.setup/"Evidence/S1/B1/20261213T070015698600Z/LATEST.json"
        save(self.evidence,{"phase":"S1-B1","status":"PASS","mode":"Verify","summary":{"PASS":17},
            "checks":{"verify_reproducibility":{"detail":{"sha256":mh}}}})
        patcher=patch.object(p,"B1_SHA",mh)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_exact_relocation_full_gate(self):
        _,_,d=p.b1_inputs(self.setup,self.w)
        self.assertEqual(d["files_verified"],13)
        self.assertEqual(d["canonical_code_verification"]["migration.py"],"verified_scenario_path_relocation")

    def test_original_still_accepted(self):
        (self.src/"migration.py").write_bytes(self.original)
        self.assertEqual(p.b1_inputs(self.setup,self.w)[2]["canonical_code_verification"]["migration.py"],"original")

    def test_unapproved_source_edits_rejected(self):
        for n,data in (("migration.py",self.relocated+b"\\n# changed"),("model.py",b"changed")):
            f=self.src/n
            before=f.read_bytes()
            f.write_bytes(data)
            try:
                with self.assertRaisesRegex(ValueError,"B1 source code digest mismatch: "+n):
                    p.b1_inputs(self.setup,self.w)
            finally:
                f.write_bytes(before)

    def test_artifact_and_config_still_strict(self):
        for f,msg in ((self.folder/"m02/canonical.json","B1 artifact hash mismatch"),
                      (self.w/"config/maps/canonical_regions.json","B1 config changed")):
            before=f.read_bytes()
            f.write_bytes(before+b" ")
            try:
                with self.assertRaisesRegex(ValueError,msg):
                    p.b1_inputs(self.setup,self.w)
            finally:
                f.write_bytes(before)

    def test_index_and_acceptance_still_strict(self):
        idx=self.setup/"Data/Manifests"/(p.B1_REV+".json")
        before=idx.read_bytes()
        idx.write_bytes(before+b" ")
        with self.assertRaisesRegex(ValueError,"B1 index mismatch"):
            p.b1_inputs(self.setup,self.w)
        idx.write_bytes(before)
        self.evidence.write_text("{}",encoding="utf8")
        with self.assertRaises((ValueError,KeyError)):
            p.b1_inputs(self.setup,self.w)

if __name__=="__main__":
    unittest.main()
