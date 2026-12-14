"""Regression for candidate vs inherited B2 artifact counts."""
import copy,tempfile,unittest
from pathlib import Path
from maps.native_compiler import inventory as r
NATIVE="native-m01-structure-9ed15d01ae5a47749c96"
NET="8c269b36d747cfebaf7a24c8fce0ed7976c89d3d29af12f49339f3e71ce836db"
GEO="693c820f54792269799bb996ee2d6288663f30602bed549378846318d790faf6"
def verify(folder,manifest):
    return r.verify_native_inventory(folder,manifest,{"revision":NATIVE,"network_sha256":NET,"geometry_sha256":GEO})

STAGE_FILES={
"source":("profile.nod.xml","profile.edg.xml","profile.con.xml","predicted_clearance.json","patch_report.json"),
"compile":("profile.nod.xml","profile.edg.xml","profile.con.xml","geometry_only_changes.json",
           "geometry_only_exact_xml.json","geometry_only_semantics.json","geometry_only_xy.json",
           "geometry_only_continuity.json","geometry_only_clearance.json","network.net.xml",
           "grade_clearance.json","tunnel_depths.json","attempts.json"),
"geometry":("native_geometry.json","source_mapping.json","route_policy.json"),
"smoke":("probe.rou.xml","route_inventory.json","probe.sumocfg","fcd.xml","tripinfo.xml","summary.xml","sumo.log","tunnel_fcd.json")}
class NativeInventoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        files={}
        for stage,names in STAGE_FILES.items():
            folder=self.root/stage;folder.mkdir()
            for name in names:(folder/name).write_bytes((stage+"/"+name).encode())
            rows={name:r.sha(folder/name) for name in names}
            r.save(folder/"receipt.json",{"schema":1,"stage":stage,"inputs":{},"files":rows,"detail":{}})
            files.update({stage+"/"+name:r.sha(folder/name) for name in (*names,"receipt.json")})
        self.m={"revision":NATIVE,"network_sha256":NET,"geometry_sha256":GEO,"files":files}
    def test_real_producer_inventory_shape(self):
        self.assertEqual(len(self.m["files"]),33)
        self.assertFalse(len(self.m["files"])==32)
        self.assertEqual(verify(self.root,self.m),33)
    def test_artifact_mutation_rejected(self):
        (self.root/"compile/network.net.xml").write_bytes(b"modified")
        with self.assertRaisesRegex(RuntimeError,"native stage artifact changed"):verify(self.root,self.m)
    def test_receipt_mutation_rejected(self):
        (self.root/"source/receipt.json").write_bytes(b"{}")
        with self.assertRaisesRegex(RuntimeError,"receipt changed"):verify(self.root,self.m)
    def test_extra_stage_file_rejected(self):
        (self.root/"source/unexpected.json").write_bytes(b"{}")
        with self.assertRaisesRegex(RuntimeError,"stage inventory changed"):verify(self.root,self.m)
    def test_missing_stage_file_rejected(self):
        (self.root/"smoke/sumo.log").unlink()
        with self.assertRaisesRegex(RuntimeError,"stage inventory changed"):verify(self.root,self.m)
    def test_manifest_omission_rejected(self):
        m=copy.deepcopy(self.m);del m["files"]["smoke/sumo.log"]
        with self.assertRaisesRegex(RuntimeError,"manifest/receipt inventory mismatch"):verify(self.root,m)
    def test_manifest_wrong_identity_rejected(self):
        m=copy.deepcopy(self.m);m["network_sha256"]="wrong"
        with self.assertRaisesRegex(RuntimeError,"native identity network_sha256"):verify(self.root,m)
    def test_manifest_wrong_hash_rejected(self):
        m=copy.deepcopy(self.m);m["files"]["source/profile.nod.xml"]="wrong"
        with self.assertRaisesRegex(RuntimeError,"manifest/receipt inventory mismatch"):verify(self.root,m)
if __name__=="__main__":unittest.main()
