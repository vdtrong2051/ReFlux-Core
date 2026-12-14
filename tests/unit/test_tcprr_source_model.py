import unittest,tempfile,xml.etree.ElementTree as ET,json
from pathlib import Path
import numpy as np
from shapely.geometry import LineString, Polygon
from maps.road_model.source_model import sparse_ring, split_sampled, build_plan, materialize_osm
from maps.road_model.surfaces import ring_surface
from maps.road_model.alignment import sample_curve
from maps.native_compiler import structure_profile as profile
class SourceModelTests(unittest.TestCase):
    def test_sparse_ring_uses_observed_anchors(self):
        q=np.array([[13.8773,1.5036],[5.4017,15.5816],[-13.1682,2.6841],[-6.1109,-19.7694],[13.8773,1.5036]])
        curve=sparse_ring(q,3.2)
        np.testing.assert_allclose(curve.evaluate(curve.knots),q,atol=1e-7)
        self.assertTrue(ring_surface(curve,3.2).is_valid)
    def test_split_preserves_shared_port(self):
        p=np.array([[0.,0.],[2.,1.],[4.,0.],[8.,0.]])
        parts=split_sampled(p,[[0,0],[4,0],[8,0]])
        self.assertEqual(parts[0][-1],parts[1][0])
        self.assertEqual(parts[0][0],[0.,0.])
        self.assertEqual(parts[-1][-1],[8.,0.])
    def test_closed_split(self):
        p=np.array([[0.,0.],[10.,0.],[10.,10.],[0.,10.],[0.,0.]])
        parts=split_sampled(p,[[10,0],[10,10],[0,10],[0,0],[10,0]],closed=True)
        self.assertEqual(parts[0][0],parts[-1][-1])
        self.assertAlmostEqual(sum(LineString(q).length for q in parts),40)

    def test_materialized_geometry_station_retains_source_and_grade(self):
        prep={"nodes":{"1":{"source":"1","ways":["10"],"layers":[1],"z_model_m":2.},"2":{"source":"2","ways":["10"],"layers":[1],"z_model_m":4.}},"way_nodes":{"10":["1","2"]}}
        plan={"errors":[],"missing_segments":[],"positions":{},"segments":[{"way":"10","a":"1","b":"2","points":[[500000.,1770000.],[500000.,1770000.],[500005.,1770000.],[500010.,1770000.],[500010.,1770000.]]}]}
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"source.osm"
            p.write_text('<osm><node id="1" lon="111" lat="16"/><node id="2" lon="111.01" lat="16"/><way id="10"><nd ref="1"/><nd ref="2"/></way></osm>')
            result=materialize_osm(p,plan,prep)
            self.assertEqual(result["geometry_nodes_added"],1)
            station=prep["nodes"]["3"]
            self.assertEqual(station["source_section"],["1","2"])
            self.assertEqual(station["source_way"],"10")
            self.assertEqual(station["station_fraction"],.5)
            self.assertEqual(station["z_model_m"],3.)
            self.assertEqual(prep["way_nodes"]["10"],["1","3","2"])
            self.assertEqual([x.get("ref") for x in ET.parse(p).getroot().find("way").findall("nd")],["1","3","2"])

    def test_directed_grade_offsets_use_negative_weight_envelope(self):
        graph={"a":{"b":-.25},"b":{"a":.75}}
        self.assertEqual(profile.envelope(graph,{"a":1.}),{"a":1.,"b":.75})

    def test_infeasible_grade_cycle_is_rejected(self):
        graph={"a":{"b":-1.},"b":{"a":0.}}
        with self.assertRaisesRegex(ValueError,"grade cycle"):profile.envelope(graph,{"a":0.})

    def test_joint_grade_projection_repairs_infeasible_independent_clamps(self):
        graph={"a":{"b":.5},"b":{"a":.5}}
        independently_clamped={"a":0.,"b":1.5}
        result=profile.envelope(graph,independently_clamped)
        self.assertAlmostEqual(result["b"],.5)
        self.assertLessEqual(abs(result["b"]-result["a"]),.5)

    def test_cached_graded_connector_adds_source_port_constraint(self):
        row=json.loads((Path(__file__).parents[1]/"fixtures/road_port_clusters.json").read_text(encoding="utf8"))["graded_connector"]
        solver=profile.Profile(row["canonical"],row["ledger"],row["location"])
        solver.changed=lambda way,indices:True
        solver.delta=lambda way,indices,point:row["predicted_endpoint_z"][way]-point[2]
        edges={eid:ET.Element("edge",attrs) for eid,attrs in row["edges"].items()}
        constraints,maximum=solver.port_grade_constraints(row["geometry"],edges)
        self.assertEqual(len(constraints),1)
        self.assertGreater(maximum,.20)
        self.assertEqual(constraints[0]["movement"],["-1054311455#5","0","404848801#0","0"])
        self.assertAlmostEqual(constraints[0]["length_m"],9.178263801370624)
if __name__=='__main__':unittest.main()
