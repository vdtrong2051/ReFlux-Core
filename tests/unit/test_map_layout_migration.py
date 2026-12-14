import json,tempfile,unittest
from pathlib import Path
from scripts.s1.migrate_map_layout import plan,verify_relocation,sha
class TestMigration(unittest.TestCase):
 def test_moves_preserve_byte_inventory(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);rows=[]
   for i in range(188):
    n=("scenarios/_c1_demand/m01/" if i<3 else "fixture/")+str(i)+".json"
    q=p/n;q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(str(i).encode());rows.append({"path":n,"sha256":sha(q.read_bytes())})
   mp=p/"config/provenance/data_manifest.json";mp.parent.mkdir(parents=True);mp.write_text(json.dumps({"tracked_files":rows}))
   q=p/"consumer.py";q.write_text('root = "_c1_demand"')
   changes,report=plan(p,names=["consumer.py"])
   self.assertEqual(len(report["moves"]),3)
   for n,b in changes.items():
    q=p/n
    if b is None:q.unlink()
    else:q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(b)
   self.assertEqual(verify_relocation(p,rows,report["moves"])["files_verified"],188)
   self.assertIn('"demand"',(p/"consumer.py").read_text())
 def test_existing_target_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);rows=[]
   for i in range(188):
    n=f"scenarios/_c1_demand/m01/{i}.json";q=p/n;q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(b"x");rows.append({"path":n,"sha256":sha(b"x")})
   mp=p/"config/provenance/data_manifest.json";mp.parent.mkdir(parents=True);mp.write_text(json.dumps({"tracked_files":rows}))
   q=p/"scenarios/demand/m01/0.json";q.parent.mkdir(parents=True);q.write_bytes(b"bad")
   with self.assertRaisesRegex(ValueError,"collision"):plan(p,names=[])
if __name__=="__main__":unittest.main()
