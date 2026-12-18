import unittest, math
import numpy as np
from shapely.geometry import Polygon, LineString
from maps.road_model.alignment import fit_open, fit_ring, sample_curve, fit_fillet, fit_open_checked
from maps.road_model.surfaces import ring_surface, section_boundaries, transition_width, junction_surface, triangulate
from maps.road_model.topology import extract_cycles, physical_sections, reconstruct_chains
from maps.road_model.ports import Port
from maps.road_model.validation import check_partition

class RoadModelTests(unittest.TestCase):
    def test_open_roundabout_arc_does_not_close_or_hide_complete_ring(self):
        ways=[dict(id=str(i),nodes=nodes,directions=['forward'],tags={'junction':'roundabout'})
              for i,nodes in enumerate([['a','b'],['b','c'],['x','y','z','x']])]
        self.assertEqual([cycle.ways for cycle in extract_cycles(ways,allow_open=True)],[('2',)])
        with self.assertRaises(ValueError):
            extract_cycles(ways+[dict(ways[0],id='3',nodes=['a','d'])],allow_open=True)

    def test_circle_has_real_island(self):
        a=np.linspace(0,2*np.pi,13)
        pts=np.c_[2.2*np.cos(a),2.2*np.sin(a)]
        curve=fit_ring(pts,3.2)
        ring=ring_surface(curve,3.2)
        self.assertTrue(ring.is_valid)
        self.assertEqual(len(ring.interiors),1)
        self.assertGreater(Polygon(ring.interiors[0]).area,.9)
    def test_impossible_offset_fails(self):
        a=np.linspace(0,2*np.pi,13)
        with self.assertRaises(ValueError):
            fit_ring(np.c_[np.cos(a),np.sin(a)],3.2)
    def test_open_line_exact_endpoints(self):
        q=np.array([[0,0],[5,0],[10,0]])
        curve=fit_open(q)
        pts=sample_curve(curve)[1]
        np.testing.assert_allclose(pts[[0,-1]],q[[0,-1]])
        self.assertEqual(len(pts),2)
    def test_g1_curve(self):
        c=fit_open([[0,0],[10,0],[20,10],[30,10]])
        for t in c.knots[1:-1]:
            a,b=c.derivative(t-1e-7),c.derivative(t+1e-7)
            a/=np.linalg.norm(a);b/=np.linalg.norm(b)
            self.assertLess(np.linalg.norm(a-b),1e-4)
    def test_fillet_source_bound_and_g1(self):
        q=np.array([[0,0],[80,0],[80,10],[140,20]])
        c,t,xy=fit_open_checked(q)
        self.assertLessEqual(c.error_m,1.5)
        np.testing.assert_allclose(xy[[0,-1]],q[[0,-1]],atol=1e-7)
        for t in c.knots[1:-1]:
            a,b=c.derivative(t-1e-7),c.derivative(t+1e-7)
            a/=np.linalg.norm(a);b/=np.linalg.norm(b)
            self.assertLess(np.linalg.norm(a-b),1e-4)
    def test_closed_service_loop_seam(self):
        q=np.array([[0,0],[10,0],[10,15],[0,15],[0,0]])
        c,t,pts=fit_open_checked(q)
        self.assertTrue(c.periodic)
        np.testing.assert_allclose(pts[0],pts[-1])
        a,b=c.derivative(c.knots[0]),c.derivative(c.knots[-1])
        np.testing.assert_allclose(a/np.linalg.norm(a),b/np.linalg.norm(b),atol=1e-8)
        self.assertLessEqual(c.error_m,1.5)
    def test_transition(self):
        w=transition_width(np.array([0,.5,1]),3.2,6.4)
        np.testing.assert_allclose(w,[3.2,4.8,6.4])
    def test_shared_boundaries(self):
        c=fit_open([[0,0],[30,0]])
        t,pts=sample_curve(c)
        b=section_boundaries(c,t,[-3.2,0,3.2])
        self.assertEqual(b.shape,(3,2,2))
        self.assertEqual(Polygon(np.r_[b[0],b[2,::-1]]).area,192)
    def test_cycle_uses_node_ids_not_distance(self):
        ways=[dict(id='1',nodes=['a','b'],directions=['forward'],tags={'junction':'roundabout'}),
              dict(id='2',nodes=['b','c','a'],directions=['forward'],tags={'junction':'roundabout'})]
        self.assertEqual(extract_cycles(ways)[0].nodes,('a','b','c','a'))
    def test_cycle_conflict_detected(self):
        with self.assertRaises(ValueError):
            extract_cycles([dict(id='1',nodes=['a','b'],directions=['forward'],tags={'junction':'roundabout'})])
    def test_ports_junction_no_gap(self):
        ports=[Port('east',(10,0,0),(1,0),6),Port('north',(0,10,0),(0,1),6),
               Port('west',(-10,0,0),(-1,0),6),Port('south',(0,-10,0),(0,-1),6)]
        j=junction_surface(ports)
        self.assertTrue(j.is_valid)
        for port in ports:self.assertTrue(j.covers(LineString(port.boundary[:,:2])))
        tris=triangulate(j)
        self.assertAlmostEqual(sum(t.area for t in tris),j.area,places=8)
    def test_partition_overlap_detected(self):
        a=Polygon([(0,0),(2,0),(2,2),(0,2)])
        b=Polygon([(1,1),(3,1),(3,3),(1,3)])
        self.assertRaises(ValueError,check_partition, [('a',0,a),('b',0,b)])
        check_partition([('a',0,a),('b',1,b)])

if __name__=='__main__':unittest.main()
