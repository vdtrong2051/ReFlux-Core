import unittest,math,tempfile,xml.etree.ElementTree as ET
from pathlib import Path
from maps.native_compiler import structure_profile as p,structure_candidate as sc,native as n
from maps.urban_scene import structure_scene as st,mesh as m,surface as s

def fixture():
    root=ET.fromstring("""<net><location netOffset="0,0" projParameter="!" convBoundary="0,0,20,20"/>
      <edge id="1" from="a" to="b"><lane id="1_0" index="0" speed="10" length="10" width="3.2" shape="0,0,0 10,0,0"/></edge>
      <edge id="2" from="b" to="c"><lane id="2_0" index="0" speed="10" length="10" width="3.2" shape="10,0,0 20,0,0"/></edge>
      <edge id=":b_0" function="internal"><lane id=":b_0_0" index="0" speed="10" length="1" width="3.2" shape="10,0,0 10.01,0,0"/></edge>
      <junction id="a" x="0" y="0" type="priority"/><junction id="b" x="10" y="0" type="traffic_light"/><junction id="c" x="20" y="0" type="priority"/>
      <tlLogic id="b" type="static" programID="0" offset="0"><phase duration="30" state="G"/><phase duration="4" state="y"/></tlLogic>
      <connection from="1" to="2" fromLane="0" toLane="0" via=":b_0_0" tl="b" linkIndex="0" dir="s" state="o"/>
      <connection from=":b_0" to="2" fromLane="0" toLane="0" dir="s" state="M"/>
    </net>""")
    with tempfile.TemporaryDirectory() as d:
        f=Path(d)/"net.xml";ET.ElementTree(root).write(f);return n.read_net(f)

class StructureTests(unittest.TestCase):
    def test_same_native_inventory(self):
        self.assertTrue(sc.semantic_regression(fixture(),fixture())["unchanged"])
    def test_movement_removed_is_rejected(self):
        a,b=fixture(),fixture();b["connections"].clear()
        self.assertEqual(sc.semantic_regression(a,b)["movement_diff"]["missing_count"],1)
    def test_access_change_is_rejected(self):
        a,b=fixture(),fixture();b["lanes"]["1_0"].set("disallow","bus")
        r=sc.semantic_regression(a,b)
        self.assertFalse(r["unchanged"]);self.assertEqual(r["edge_diff"]["changed_count"],1)
        self.assertEqual(r["movement_diff"]["changed_count"],1)
    def test_internal_access_change_is_rejected(self):
        a,b=fixture(),fixture();b["lanes"][":b_0_0"].set("disallow","passenger")
        self.assertEqual(sc.semantic_regression(a,b)["movement_diff"]["changed_count"],1)
    def test_tls_mutation_is_rejected(self):
        a,b=fixture(),fixture();b["root"].find("tlLogic/phase").set("duration","31")
        self.assertEqual(sc.semantic_regression(a,b)["tls_diff"]["changed_count"],1)
    def test_new_vertical_seam_is_rejected(self):
        a,b=fixture(),fixture();b["lanes"][":b_0_0"].set("shape","10,0,6 10.01,0,6")
        self.assertGreater(sc.continuity_regression(a,b)["new_seam_count"],0)
    def test_vertical_change_not_planar_change(self):
        a,b=fixture(),fixture();b["lanes"]["1_0"].set("shape","0,0,0 5,0,3 10,0,0")
        self.assertEqual(sc.xy_shape_regression(a,b,{"1"})["violation_count"],0)
    def test_planar_shift_detected(self):
        a,b=fixture(),fixture();b["lanes"]["1_0"].set("shape","0,2,0 10,2,0")
        self.assertEqual(sc.xy_shape_regression(a,b,{"1"})["violation_count"],1)
    def test_graph_grade_envelope(self):
        g={"a":{"b":1.2},"b":{"a":1.2,"c":1.2},"c":{"b":1.2}}
        self.assertAlmostEqual(p.envelope(g,{"a":-5.5})["c"],-3.1)
    def ring(self):
        return st.Islands({"rings":[{"id":"RB-fixture","ways":["1"],"nodes":["a"],"z_range":[6.5,6.5],
            "polygon":[(0,0,6.5),(20,0,6.5),(20,20,6.5),(0,20,6.5)]}]})
    def test_island_not_filled(self):
        island=self.ring();idx=m.RoadIndex();island.capture_core(idx)
        self.assertGreater(len(island.samples[0]["samples"]),0)
        for t in island.clip(((0,0,6.5),(20,0,6.5),(0,20,6.5)),{"id":"a"}):idx.add(t)
        self.assertFalse(island.verify(idx)["violations"])
    def test_island_keeps_lower_road(self):
        island=self.ring()
        tri=((1,1,0),(19,1,0),(1,19,0))
        self.assertAlmostEqual(sum(s.polygon_area(t) for t in island.clip(tri,{"id":"lower"})),s.polygon_area(tri))
    def test_island_verifier_detects_illegal_fill(self):
        island=self.ring();idx=m.RoadIndex();island.capture_core(idx)
        idx.add(((0,0,6.5),(20,0,6.5),(0,20,6.5)))
        self.assertTrue(island.verify(idx)["violations"])
    def test_tunnel_roof_only_covers_deep_floor(self):
        tri=((0,0,-6),(12,0,0),(0,4,-6))
        roof=st.roof_triangles(tri);self.assertTrue(roof)
        idx=m.RoadIndex()
        for t in roof:idx.add(t)
        self.assertTrue(st.roof_covers(idx,(1,1,-5.5)))
        self.assertFalse(st.roof_covers(idx,(10,.1,-1)))
        self.assertGreaterEqual(st.ROOF_BOTTOM-st.FLOOR_LIMIT,3.6-1e-8)
    def test_tunnel_at_grade_has_no_roof(self):
        self.assertEqual(st.roof_triangles(((0,0,0),(5,0,0),(0,5,0))),[])

class GeometryOnlyTests(unittest.TestCase):
    def test_exact_xml_rejects_unknown_attribute(self):
        a,b=fixture(),fixture()
        b["lanes"]["1_0"].set("speed","11")
        with self.assertRaises(ValueError):
            sc.verify_geometry_only(a["root"],b["root"],{})
    def test_exact_xml_rejects_unauthorized_field_even_if_requested(self):
        a,b=fixture(),fixture()
        b["lanes"]["1_0"].set("speed","11")
        with self.assertRaises(ValueError):
            sc.verify_geometry_only(a["root"],b["root"],{("lane","1_0"):{"speed":"11"}})
    def test_exact_xml_rejects_priority_request_change(self):
        a,b=fixture(),fixture()
        for net in (a,b):
            ET.SubElement(net["root"].find("junction[@id='b']"),"request",index="0",response="0",foes="0",cont="0")
        b["root"].find("junction[@id='b']/request").set("response","1")
        with self.assertRaises(ValueError):
            sc.verify_geometry_only(a["root"],b["root"],{})
    def test_geometry_only_patch_preserves_simulation_fields(self):
        a=fixture()
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d);original=folder/"original.net.xml"
            ET.ElementTree(a["root"]).write(original,encoding="utf-8")
            (folder/"profile.nod.xml").write_text('<nodes><node id="b" x="10" y="0" z="1"/></nodes>',encoding="utf-8")
            (folder/"profile.edg.xml").write_text('<edges><edge id="1" shape="0,0,1 10,0,1"><lane index="0" shape="0,0,1 10,0,1"/></edge><edge id="2" shape="10,0,1 20,0,1"><lane index="0" shape="10,0,1 20,0,1"/></edge></edges>',encoding="utf-8")
            candidate,updates=sc.geometry_only_candidate(a,original,folder)
            b=n.read_net(candidate)
            self.assertTrue(sc.verify_geometry_only(a["root"],b["root"],updates)["all_other_xml_attributes_unchanged"])
            self.assertTrue(sc.semantic_regression(a,b)["unchanged"])
            self.assertEqual(p.xyz(b["lanes"][":b_0_0"].get("shape")),[(10.,0.,1.),(10.01,0.,1.)])
            self.assertEqual(a["lanes"][":b_0_0"].get("length"),b["lanes"][":b_0_0"].get("length"))
            self.assertEqual(sc.continuity_regression(a,b)["new_seam_count"],0)
    def test_exact_xml_rejects_unexpected_geometry_mutation(self):
        a,b=fixture(),fixture()
        b["lanes"]["2_0"].set("shape","10,0,0 20,0,2")
        with self.assertRaises(ValueError):
            sc.verify_geometry_only(a["root"],b["root"],{})
    def test_exact_xml_rejects_internal_lane_deletion(self):
        a,b=fixture(),fixture()
        b["root"].remove(b["root"].find("edge[@id=':b_0']"))
        with self.assertRaises(ValueError):
            sc.verify_geometry_only(a["root"],b["root"],{})
