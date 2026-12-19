import math
import tempfile
import unittest
from pathlib import Path
from maps.geometry import junctions as j
from maps.urban_scene import mesh as m, surface as s
from maps.registry import catalog, resolve_path, classify_scenario

def lane(i, pts, internal=False, width=3.2):
    return {"id": i, "edge": i, "index": 0, "internal": internal, "shape_xyz_m": pts, "width_m": width}

def intersection(z=0):
    l = [lane("west", [(-20,0,z),(-4,0,z)]),lane("east",[(4,0,z),(20,0,z)]),
         lane("south",[(0,-20,z),(0,-4,z)]),lane("north",[(0,4,z),(0,20,z)]),
         lane(":straight",[(-4,0,z),(4,0,z)],True),
         lane(":turn",[(0,-4,z),(0,-2,z),(2,0,z),(4,0,z)],True),
         lane(":up",[(0,-4,z),(0,4,z)],True)]
    con=[{"from":"west","fromLane":0,"to":"east","toLane":0,"via":":straight"},
         {"from":"south","fromLane":0,"to":"east","toLane":0,"via":":turn"},
         {"from":"south","fromLane":0,"to":"north","toLane":0,"via":":up"}]
    node={"id":"j","type":"priority","xyz_m":[0,0,z],"inc_lanes":["west","south"],"int_lanes":[":straight",":turn",":up"],
          "shape_xyz_m":[(-4,-4,z),(4,-4,z),(100,100,z),(4,4,z),(-4,4,z)]}
    return {"lanes":l,"connections":con,"junctions":[node],"structure_registry":{"rings":[],"edge_roles":{},"merge_junctions":[],"tunnels":{},"bridges":{}}},node

class ReconstructionTests(unittest.TestCase):
    def test_spike_removed_by_mouth_envelope(self):
        geo,node=intersection()
        r=j.Reconstruction(geo)
        tris,reason=r.junction(node)
        self.assertEqual(reason,"mouth_envelope")
        self.assertTrue(tris)
        self.assertLess(max(math.hypot(x,y) for t in tris for x,y,z in t),10)
        self.assertTrue(any(m.within_xy((0,0,0),t) for t in tris))
        self.assertTrue(all(m.area(*t)>0 for t in tris))
    def test_mixed_height_not_flattened(self):
        geo,node=intersection()
        geo["lanes"][0]["shape_xyz_m"][-1]=(-4,0,3)
        self.assertEqual(j.Reconstruction(geo).junction(node),(None,"grade_transition"))
    def test_structural_merge_retains_swept_envelope(self):
        geo,node=intersection()
        geo["structure_registry"]["merge_junctions"]=["j"]
        self.assertEqual(j.Reconstruction(geo).junction(node),([],"structural_merge"))
    def test_roundabout_fill_clipped(self):
        geo,node=intersection()
        geo["structure_registry"]["rings"]=[{"id":"ring","nodes":["j"],"ways":["1"],"polygon":[(-1,-1,0),(1,-1,0),(1,1,0),(-1,1,0)],"z_range":[0,0]}]
        r=j.Reconstruction(geo)
        tris,reason=r.junction(node)
        from maps.urban_scene.structure_scene import Islands
        i=Islands(geo["structure_registry"])
        out=[q for t in tris for q in i.clip(t,node)]
        self.assertFalse(any(m.within_xy((0,0,0),t) for t in out))
    def test_round_join_preserves_center(self):
        p=[(-4,0,0),(0,0,0),(0,4,0)]
        ts=j.rounded_strip(p,3.2)
        self.assertTrue(all(any(m.within_xy(q,t) for t in ts) for q in [(-2,0,0),(0,0,0),(0,2,0)]))
        self.assertLessEqual(max(math.hypot(x,y) for t in ts for x,y,z in t if x>=0 and y<=0),1.600001)
        self.assertGreater(len(ts),4)
    def test_slope_keeps_native_z(self):
        p=[(-4,0,-3),(0,0,0),(0,4,3)]
        self.assertEqual(j.rounded_strip(p,3.2),s.lane_strip(p,3.2))
    def test_separate_grade_is_not_bridged(self):
        geo,node=intersection()
        r=j.Reconstruction(geo)
        base=m.RoadIndex()
        base.add(((-4,-4,2),(4,-4,2),(0,4,2)))
        tri=((-2,-2,0),(2,-2,0),(0,2,0))
        self.assertFalse(r.safe_parts(tri,base))
        base=m.RoadIndex()
        base.add(((-4,-4,6.5),(4,-4,6.5),(0,4,6.5)))
        self.assertTrue(r.safe_parts(tri,base))
    def test_two_arm_not_arbitrary_plaza(self):
        geo,node=intersection()
        geo["connections"]=geo["connections"][:1]
        node["inc_lanes"]=["west"];node["int_lanes"]=[":straight"]
        self.assertEqual(j.Reconstruction(geo).junction(node),([],"swept_only"))
    def test_path_escape(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):resolve_path(Path(d),"../outside")
    def test_scenario_categories(self):
        self.assertEqual(classify_scenario("scenarios/demand/m02/probe.rou.xml"),("demand","m02"))
        self.assertEqual(classify_scenario("scenarios/events/construction/plan.json"),("events","construction"))
        self.assertEqual(classify_scenario("scenarios/dn-hoaxuan-construction/r2/network.net.xml"),("packages","m02"))
    def test_catalog_pins_native_and_scene_for_all_maps(self):
        data=catalog()
        self.assertEqual(set(data["maps"]),{"m01","m02","m03","m04"})
        self.assertEqual(data["maps"]["m02"]["package"],"scenarios/dn-hoaxuan-construction")
        for key in ("m01", "m02", "m03", "m04"):
            for kind in ("native", "scene"):
                pin = data["maps"][key][kind]
                self.assertTrue(pin["revision"].startswith(f"{kind}-{key}-"))
                self.assertRegex(pin["manifest_sha256"], r"^[0-9a-f]{64}$")
                self.assertRegex(pin["network_sha256" if kind == "native" else "scene_sha256"],
                                 r"^[0-9a-f]{64}$")

    def test_source_to_tile_replaces_raw_spike(self):
        from maps.urban_scene import build
        from maps.canonical import model
        from maps.geometry.finishing import Index
        import numpy as np
        geo,node=intersection()
        # Real projection with a local origin suitable for the metric fixture.
        ref=build.Reference({"projParameter":"EPSG:32649","netOffset":"-194816,-1771238",
                             "convBoundary":"-30,-30,120,120"})
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            report=build.build_roads(geo,ref,p,reconstruction=j.Reconstruction(geo))
            self.assertEqual(report["reconstruction"]["reconstructed_junctions"],1)
            self.assertEqual(report["lane_surfaces"],len(geo["lanes"]))
            idx=Index(np.load(p/"road_triangles.npy"))
            self.assertTrue(idx.heights(0,0))
            self.assertFalse(idx.heights(80,80))
            self.assertTrue(model.load(p/"tiles.json"))
    def test_generic_probes_respect_history(self):
        from maps.native_compiler import pipeline as n,compiler as c
        graph={"a":{"b"},"b":{"c"},"c":set()}
        policy={"rules":[]}
        result=n.class_probes({}, {k:graph for k in c.CLASSES},policy)
        self.assertEqual(set(x["class"] for x in result),set(c.CLASSES))
        self.assertTrue(all(x["edges"]==["a","b","c"] for x in result))
    def test_native_package_rejects_unadmitted_maps_before_file_access(self):
        from maps.registry import native_package
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as d:
            for key in ("m01", "m02", "m03", "m04"):
                entry = dict(catalog()["maps"][key])
                entry["native"] = None

                with patch("maps.registry.read") as mock_read:
                    with self.assertRaisesRegex(
                        ValueError, "not admitted for " + key
                    ):
                        native_package(Path(d), entry)

                    mock_read.assert_not_called()

if __name__=="__main__":unittest.main()
