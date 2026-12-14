import math,struct,tempfile,unittest
from pathlib import Path
import numpy as np
from maps.geometry import finishing as f
from maps.urban_scene import mesh as m,build,surface as s,pipeline as scene
from maps.canonical import model
def box(x,y,u,v,z=0):
    a,b,c,d=(x,y,z),(u,y,z),(u,v,z),(x,v,z)
    return [(a,b,c),(a,c,d)]
def index(rows):return f.Index(np.asarray(rows,dtype="f8").reshape(-1,3,3))
class FinishingTests(unittest.TestCase):
    def test_barycentric_two_levels(self):
        ts=[((0,0,0),(2,0,2),(0,2,0)),((0,0,6),(2,0,8),(0,2,6))]
        self.assertEqual(sorted(index(ts).heights(.5,.5)),[.5,6.5])
    def test_exact_cover_no_duplicate(self):
        t=box(0,0,1,1)[0];p=f.Repair(index([t]));self.assertEqual(p.add(t,"test"),[])
    def test_clip_only_uncovered(self):
        old=box(0,0,1,1);p=f.Repair(index(old))
        for t in box(.5,0,1.5,1):p.add(t,"test")
        self.assertAlmostEqual(sum(s.polygon_area(t) for t,d in p.rows),.5,places=6)
        self.assertTrue(p.covered((1.25,.5,0)))
        for t,d in p.rows:
            for o in old:
                _,ov=s.partition(list(t),o);self.assertLessEqual(s.polygon_area(ov),1e-7)
    def test_roundabout_level_protected(self):
        q=f.Protect()
        for t in box(0,0,1,1,6.5):q.add(t,6.15,6.85,"roundabout")
        p=f.Repair(index([]),q)
        self.assertFalse(p.add(box(0,0,1,1,6.5)[0],"test"))
        self.assertTrue(p.add(box(0,0,1,1,0)[0],"test"))
    def test_grade_guard(self):
        p=f.Repair(index(box(0,0,1,1)))
        self.assertFalse(p.add(box(0,0,1,1,2)[0],"test",True))
        self.assertTrue(p.add(box(0,0,1,1,6.5)[0],"test",True))
    def test_building_guard(self):
        q=f.Protect()
        for t in box(0,0,1,1):q.add(t,reason="building")
        p=f.Repair(index([]),q)
        self.assertFalse(p.add(box(.5,.5,1.5,1.5)[0],"test"))
        self.assertEqual(p.stats["skipped_building"],1)
    def test_terrain_guard(self):
        p=f.Repair(index([]),terrain=build.Terrain(-2,-2,4,np.ones((3,3))))
        self.assertFalse(p.add(box(0,0,1,1)[0],"test"))
        self.assertTrue(p.add(box(0,0,1,1,2)[0],"test"))
    def test_underground_not_extended(self):
        self.assertFalse(f.Repair(index([])).add(box(0,0,1,1,-5.5)[0],"test"))
    def test_round_corner(self):
        ts=f.rounded((-5,0,0),(0,0,0),(0,5,0),4)
        self.assertTrue(all(x>=-1e-9 and y<=1e-9 for t in ts for x,y,z in t))
        self.assertAlmostEqual(sum(s.polygon_area(t) for t in ts),math.pi,delta=.05)
    def test_straight_and_reversal(self):
        self.assertFalse(f.rounded((-5,0,0),(0,0,0),(5,0,0),3))
        self.assertFalse(f.rounded((-5,0,0),(0,0,0),(-5,0,0),3))
    def test_known_submillimeter_connector(self):
        p=f.Repair(index([]));f.gap(p,(4310.201788,7006.743146,0),(4310.20181,7006.743148,0),3.2,"test")
        self.assertFalse(p.rows)
    def test_hole_and_exterior_slit(self):
        mask=np.ones((9,9),dtype=bool);mask[4,4]=False
        self.assertEqual(f.holes(mask),[[(4,4)]])
        mask[:5,4]=False;self.assertFalse(f.holes(mask))
    def test_diagonal_opening(self):
        mask=np.ones((7,7),dtype=bool)
        for k in range(4):mask[k,k]=False
        self.assertFalse(f.holes(mask))
    def test_large_island(self):
        mask=np.ones((10,10),dtype=bool);mask[2:8,2:8]=False
        self.assertFalse(f.holes(mask))
    def test_corridor_and_grade(self):
        seg=[((0,0,0),(5,0,0),3.2)]
        self.assertTrue(f.corridor(2,.5,0,seg))
        self.assertFalse(f.corridor(2,2,0,seg))
        self.assertFalse(f.corridor(2,.5,6.5,seg))
    def test_real_gap(self):
        old=m.strip([(-3,0,0),(-.25,0,0)],3.2)+m.strip([(.25,0,0),(3,0,0)],3.2)
        p=f.Repair(index(old));f.gap(p,(-3,0,0),(3,0,0),3.2,"seam:test")
        self.assertTrue(p.covered((0,0,0)));self.assertGreater(len(p.rows),0)
    def test_actual_raster_hole_with_movement(self):
        old=box(-3,-3,3,-.25)+box(-3,.25,3,3)+box(-3,-.25,-.25,.25)+box(.25,-.25,3,.25)
        j={"id":"j","xyz_m":[0,0,0],"inc_lanes":["x"],"int_lanes":[]}
        p=f.Repair(index(old));f.junction_holes(p,j,{"x":{"shape_xyz_m":[[-3,0,0],[3,0,0]],"width_m":3.2}})
        self.assertTrue(p.covered((0,0,0)))
        q=f.Repair(index(old));f.junction_holes(q,j,{"x":{"shape_xyz_m":[[-3,2,0],[3,2,0]],"width_m":1.0}})
        self.assertFalse(q.covered((0,0,0)))
    def test_weld_bitwise(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=Path(d)/"a.bin",Path(d)/"b.bin"
            xyz=np.asarray([[0,0,0],[1,0,0],[1,1,0],[0,0,0],[1,1,0],[0,1,0]],dtype="<f4")
            a.write_bytes(struct.pack("<II",6,6)+xyz.tobytes()+np.arange(6,dtype="<u4").tobytes())
            row,r=f.compact_tile(a,b,{"triangles":2})
            self.assertEqual(r["vertices_after"],4);raw=b.read_bytes();n,i=struct.unpack("<II",raw[:8])
            pts=np.frombuffer(raw,dtype="<u4",count=n*3,offset=8).reshape(n,3)
            ix=np.frombuffer(raw,dtype="<u4",offset=8+n*12)
            self.assertTrue(np.array_equal(pts[ix],xyz.view("<u4")));self.assertEqual(i,6)
            self.assertEqual(row["sha256"],model.sha(b))
    def test_full_finishing_fixture(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);old=root/"roads";terrain=root/"terrain";env=root/"environment";rep=root/"replay";out=root/"out"
            for p in (old,terrain,env,rep,out):p.mkdir()
            xyz=m.strip([(-3,0,0),(-.25,0,0)],3.2)+m.strip([(.25,0,0),(3,0,0)],3.2)+m.strip([(0,-3,6.5),(0,3,6.5)],3.2)
            arr=np.asarray(xyz,dtype="<f8");np.save(old/"road_triangles.npy",arr)
            ref=build.Reference({"projParameter":"+proj=utm +zone=49 +ellps=WGS84 +datum=WGS84 +units=m +no_defs","netOffset":"-194816.728299,-1771238.100381","convBoundary":"-10,-10,10,10"})
            wr=m.Tiles(ref,old/"tiles");wr.extend("roads",xyz);model.save(old/"tiles.json",wr.write())
            build.Terrain(-10,-10,10,np.full((3,3),-1.)).save(terrain/"terrain.npz")
            model.save(env/"vegetation.json",[])
            model.save(rep/"replay.json",{"frames":[{"vehicles":[{"id":"a","xyz":[0,0,0]},{"id":"b","xyz":[0,0,6.5]}]}]})
            lanes=[{"id":"a_0","edge":"a","index":0,"internal":False,"width_m":3.2,"shape_xyz_m":[[-3,0,0],[3,0,0]]},
                   {"id":"b_0","edge":"b","index":0,"internal":False,"width_m":3.2,"shape_xyz_m":[[0,-3,6.5],[0,3,6.5]]}]
            geo={"lanes":lanes,"connections":[],"junctions":[],"structure_registry":{"rings":[],"edge_roles":{"b":"bridge"},"merge_junctions":[]}}
            report=f.finish(geo,{"nodes":{},"scene_ways":[],"scene_relations":[]},ref,old,terrain,env,rep,{"samples":[{"xy":[0,0],"z":[0,6.5]}]},out)
            self.assertGreater(report["added_triangles"],0)
            new=np.load(out/"road_triangles.npy");self.assertTrue(np.array_equal(new[:len(arr)],arr))
            self.assertEqual(report["checks"]["pose_samples"],2)
            for row in model.load(out/"tiles.json"):scene.check_tile(out/row["path"],row)
if __name__=="__main__":unittest.main()
