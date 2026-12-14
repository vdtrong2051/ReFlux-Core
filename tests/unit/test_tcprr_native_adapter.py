import json, tempfile, unittest, xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch
import numpy as np
from shapely.geometry import Point,LineString
from maps.road_model.native_adapter import safe_connection, project_lane_corrections, HAN_APPROACH, write_ring_connections, _port_tangent, verify_shared_port_movements, verify_lane_pair_inventory,regularize_offset_path
from maps.native_compiler.native import read_net
class NativeAdapterTests(unittest.TestCase):
    def setUp(self):
        a=np.linspace(0,2*np.pi,161);self.axis=np.c_[10*np.cos(a),10*np.sin(a)]
        self.island=Point(0,0).buffer(8);self.a=np.array([10.,0.,0.]);self.t=np.array([0.,1.])
    def solve(self,b,fresh=None,continuation=True):
        return safe_connection(self.a,np.asarray(b),self.t,self.t,self.axis,self.island,3.2,continuation,fresh)
    def test_ring_continuation_tracks_arc(self):
        y=np.array([0.,10.,0.])
        q,kind=safe_connection(self.a,y,self.t,np.array([-1,0]),self.axis,self.island,3.2,True)
        self.assertEqual(kind,"ring_arc")
        self.assertFalse(LineString(q[:,:2]).intersects(Point(0,0).buffer(9.5)))
        np.testing.assert_allclose(q[[0,-1]],[self.a,y])
    def test_coincident_native_port_preserves_singleton_movement(self):
        q,kind=self.solve(self.a,self.a[None,:])
        self.assertEqual(kind,"native_shared_port");self.assertEqual(len(q),1)
        np.testing.assert_array_equal(q[0],self.a)
    def test_duplicate_native_vertices_shared_port(self):
        q,kind=self.solve(self.a,np.tile(self.a,(5,1)))
        self.assertEqual(kind,"native_shared_port");self.assertEqual(len(q),1)
    def test_no_native_evidence_never_invent_loop(self):
        with self.assertRaisesRegex(ValueError,"no proven native movement"):self.solve(self.a)
    def test_shared_port_inside_island_rejected(self):
        a=np.array([0.,0.,0.])
        with self.assertRaisesRegex(ValueError,"shared port intersects"):
            safe_connection(a,a,self.t,self.t,self.axis,self.island,3.2,True,a[None,:])
    def test_same_xy_different_grade_rejected(self):
        with self.assertRaisesRegex(ValueError,"incompatible elevations"):self.solve([10.,0.,1.])
    def test_singleton_wrong_endpoint_does_not_raise_geos(self):
        with self.assertRaisesRegex(ValueError,"no island-safe"):
            self.solve([-10.,0.,0.],self.a[None,:],False)
    def test_short_connector_not_collapsed(self):
        q,kind=self.solve([10.,.0001,0.],continuation=False)
        self.assertGreater(len(q),1);self.assertGreater(LineString(q[:,:2]).length,0)
        np.testing.assert_allclose(q[[0,-1]],[self.a,[10.,.0001,0.]])
    def test_nonfinite_fresh_rejected(self):
        with self.assertRaisesRegex(ValueError,"nonfinite"):
            self.solve(self.a,np.array([[10.,0.,float('nan')]]))
    def test_duplicate_port_tangent(self):
        p=np.array([[10.,-1.,0.],[10.,0.,0.],[10.,0.,0.]])
        np.testing.assert_array_equal(_port_tangent(p,True),self.t)
        with self.assertRaisesRegex(ValueError,"zero-length lane"):_port_tangent(p[1:],True)
    def fixture(self,folder,has_original=True):
        root=ET.fromstring('<net><location/></net>')
        ea=ET.fromstring('<edge id="a"><lane id="a_0" index="0" shape="10,-1,0 10,0,0"/></edge>')
        eb=ET.fromstring('<edge id="b"><lane id="b_0" index="0" shape="10,0,0 10,1,0"/></edge>')
        c=ET.fromstring('<connection from="a" to="b" fromLane="0" toLane="0" shape="10,0,0"/>')
        tree=ET.Element('connections');tree.append(c);ET.ElementTree(tree).write(folder/'corrected.con.xml')
        net={'root':root,'byway':{'w':['a','b']},'normal':{'a':ea,'b':eb},'ids':{'a':['w'],'b':['w']},
             'byindex':{('a','0'):ea[0],('b','0'):eb[0]},'connections':[c] if has_original else [],'lanes':{},'lane_edge':{},'internal_connections':{}}
        return net,{'rings':[{'status':'PASS','id':'r','ways':['w']}]}
    def test_xml_keeps_movement_without_fabricated_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);net,plan=self.fixture(folder)
            with patch('maps.road_model.native_adapter._native_points',return_value=self.axis),patch('maps.road_model.native_adapter.solve_ring_domain',return_value=(None,self.island,{})):
                report=write_ring_connections(net,plan,folder)
            c=ET.parse(folder/'corrected.con.xml').getroot()[0]
            self.assertEqual((c.get('from'),c.get('to'),c.get('fromLane'),c.get('toLane')),('a','b','0','0'))
            self.assertIsNone(c.get('shape'));self.assertEqual(report['connections'],1)
            self.assertEqual(json.loads((folder/'ring_connection_solver.json').read_text())['connections'][0]['kind'],'native_shared_port')
    def test_xml_failure_is_diagnostic_and_does_not_mutate(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);net,plan=self.fixture(folder,False);before=(folder/'corrected.con.xml').read_bytes()
            with patch('maps.road_model.native_adapter._native_points',return_value=self.axis),patch('maps.road_model.native_adapter.solve_ring_domain',return_value=(None,self.island,{})):
                with self.assertRaisesRegex(ValueError,'roundabout connection solver failed'):write_ring_connections(net,plan,folder)
            self.assertEqual((folder/'corrected.con.xml').read_bytes(),before)
            row=json.loads((folder/'ring_connection_solver.json').read_text())['errors'][0]
            self.assertEqual((row['ring'],row['from'],row['to']),('r','a','b'));self.assertFalse(row['native_movement_present'])
    def test_final_compiler_keeps_exact_shared_lane_pair(self):
        row={"from":"a","fromLane":"0","to":"b","toLane":"1","kind":"native_shared_port"}
        c=ET.fromstring('<connection from="a" fromLane="0" to="b" toLane="1"/>')
        self.assertEqual(verify_shared_port_movements({"connections":[c]},{"connections":[row]}),{"expected":1,"preserved":1,"missing":[]})
    def test_final_compiler_lane_loss_is_visible(self):
        row={"from":"a","fromLane":"0","to":"b","toLane":"1","kind":"native_shared_port"}
        c=ET.fromstring('<connection from="a" fromLane="0" to="b" toLane="0"/>')
        self.assertEqual(verify_shared_port_movements({"connections":[c]},{"connections":[row]}),{"expected":1,"preserved":0,"missing":[["a","0","b","1"]]})
    def test_user_correction_is_only_known_approaches(self):
        d={"map_key":"m01","ways":[{"id":w,"directions":["forward"],"tags":{"lanes":"1"},"lanes":{"forward":1,"total":1}} for w in HAN_APPROACH],"edges":[]}
        out,rows=project_lane_corrections(d)
        self.assertEqual(len(rows),4)
        self.assertTrue(all(w["lanes"]["total"]==2 for w in out["ways"]))
        self.assertTrue(all(w["lanes"]["total"]==1 for w in d["ways"]))

    def test_reverse_ring_movement_is_rejected(self):
        b=np.array([10*np.cos(-.1),10*np.sin(-.1),0.])
        with self.assertRaisesRegex(ValueError,"no island-safe"):
            self.solve(b,np.array([self.a,b]))

    def test_forward_connector_crosses_periodic_seam(self):
        a=np.array([10*np.cos(-.1),10*np.sin(-.1),2.])
        b=np.array([10*np.cos(.1),10*np.sin(.1),3.])
        q,kind=safe_connection(a,b,np.array([.1,1.]),np.array([-.1,1.]),self.axis,self.island,3.2,True)
        self.assertEqual(kind,"ring_arc")
        self.assertTrue(np.all(np.diff(q[:,2])>=0))
        self.assertLess(LineString(q[:,:2]).length,3)

    def test_cached_island_and_overlapping_trim_clusters_preserve_all_pairs(self):
        fixture=json.loads((Path(__file__).parents[1]/"fixtures/road_port_clusters.json").read_text(encoding="utf8"))
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            for key,name in (("network_xml","import.net.xml"),("edges_xml","corrected.edg.xml"),("nodes_xml","roads.nod.xml"),("connections_xml","corrected.con.xml")):
                (folder/name).write_text(fixture[key],encoding="utf8")
            before=ET.parse(folder/"corrected.con.xml")
            net=read_net(folder/"import.net.xml")
            report=write_ring_connections(net,fixture["plan"],folder)
            detail=json.loads((folder/"ring_connection_solver.json").read_text())
            self.assertGreater(report["connections"],50)
            self.assertFalse(detail["errors"])
            pairs=verify_lane_pair_inventory({"connections":before.getroot().findall("connection")},folder/"corrected.con.xml")
            self.assertFalse(pairs["missing"]);self.assertFalse(pairs["extra"])
            self.assertTrue(all(r["island_area_m2"]>1 for r in detail["rings"].values()))
            collapsed=[r for r in detail["cluster_ports"] if r.get("source_span_m",0)>0 and np.linalg.norm(np.subtract(*r["before_endpoints"])[:2])<.21]
            self.assertTrue(collapsed)
            for row in collapsed:
                self.assertGreater(np.linalg.norm(np.subtract(*row["after_endpoints"])[:2]),.21)

    def test_lane_pair_multiplicity_loss_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"connections.xml"
            p.write_text('<connections><connection from="a" to="b" fromLane="0" toLane="0"/><connection from="a" to="b" fromLane="0" toLane="0"/></connections>')
            final={"connections":[ET.fromstring('<connection from="a" to="b" fromLane="0" toLane="0"/>')]}
            result=verify_lane_pair_inventory(final,p)
            self.assertEqual(result["missing"],[{"pair":["a","0","b","0"],"count":1}])

    def test_cached_offset_cusps_keep_ports_and_source_progression(self):
        fixture=json.loads((Path(__file__).parents[1]/"fixtures/road_port_clusters.json").read_text(encoding="utf8"))
        for row in fixture["offset_cusps"]:
            with self.subTest(lane=row["lane"]):
                p=np.asarray(row["shape_xyz"]);axis=LineString(np.array(row["source_axis_xyz"])[:,:2])
                self.assertFalse(LineString(p[:,:2]).is_simple)
                q,error=regularize_offset_path(p,row["width_m"],row["source_axis_xyz"])
                self.assertTrue(LineString(q[:,:2]).is_simple)
                np.testing.assert_allclose(q[[0,-1]],p[[0,-1]],atol=1e-6)
                self.assertLessEqual(error,row["width_m"])
                self.assertTrue(np.all(np.diff([axis.project(Point(v[:2])) for v in q])>=-1e-6))

    def test_offset_repair_rejects_reversing_source(self):
        p=[[0.,0.,0.],[2.,0.,0.],[1.,0.,0.],[3.,0.,0.]]
        with self.assertRaisesRegex(ValueError,"reversing source"):
            regularize_offset_path(p,3.2,p)

    def test_offset_repair_requires_source_evidence(self):
        p=[[0.,0.,0.],[2.,0.,0.],[1.,0.,0.],[3.,0.,0.]]
        with self.assertRaisesRegex(ValueError,"requires directed source"):
            regularize_offset_path(p,3.2)
if __name__=="__main__":unittest.main()
