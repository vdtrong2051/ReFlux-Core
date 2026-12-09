import unittest, json, tempfile
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from shapely.geometry import LineString,Point,box
from maps.physical import r3, r3_tunnel_review as tr

class TestR3(unittest.TestCase):
    def test_straighten_and_anchor(self):
        row=SimpleNamespace(road_id='a',structure_role='GROUND',highway='primary',tags='{}',geometry=LineString([(0,0),(20,.8),(40,0)]),width_m=7.,profile_nodes_json='[1,2,3]')
        w=r3.Straightening([row]);v=np.array([[0.,0],[20.,.8],[40,0],[20,20]])
        q=w.transform(v);self.assertEqual(len(w.selected),1);np.testing.assert_allclose(q,[[0,0],[20,0],[40,0],[20,20]])
    def test_roundabout_not_straightened(self):
        row=SimpleNamespace(road_id='a',structure_role='GROUND',highway='primary',tags='{"junction":"roundabout"}',geometry=LineString([(0,0),(20,.8),(40,0)]),width_m=7.,profile_nodes_json='[1,2,3]')
        self.assertEqual(len(r3.Straightening([row]).selected),0)
    def test_grade_separation_weld(self):
        a=np.array([[[0.,0,6],[2,0,6],[0,2,6]]]);c=a.copy();c[:,:,2]+=6
        g={'HUE_RING':a.copy(),'HUE_UPPER':c.copy()};r3.seam_snap(g);self.assertEqual(g['HUE_UPPER'][:,:,2].min(),12.)
    def test_t_junction(self):
        a=np.array([[[0.,0,6],[2,0,6],[0,2,6]]]);c=np.array([[[1.,0,6],[2,0,6],[1,-1,6]]]);g={'HUE_RING':a,'HUE_APPROACH_CANDIDATE':c};q=r3.seam_snap(g);self.assertGreater(q['split_triangles'],0);self.assertAlmostEqual(r3.area3(g['HUE_RING']).sum(),2.)
    def test_split_long(self):
        a=np.array([[[0.,0,0],[40,0,0],[0,30,0]]]);q=r3.subdivide_long(a,15);self.assertAlmostEqual(r3.area3(q).sum(),600);self.assertLessEqual(np.linalg.norm(q-np.roll(q,-1,axis=1),axis=2).max(),15.000001)
    def test_marking_stays_on_its_grade(self):
        a=np.array([[[0.,0,6],[5,0,6],[0,5,6]]]);c=a.copy();c[:,:,2]=0;mk=np.array([[[1.,1,6.01],[2,1,6.02],[1,2,6.03]]]);g={'ground_road':c,'HUE_RING':a,'lane_marking':mk};r3.align_markings(g);np.testing.assert_allclose(g['lane_marking'][:,:,2],6.035)
    def test_tunnel_cut(self):
        m=r3.tunnel_model(LineString([(0,0),(220,0)]),8,5.2,(80,90));self.assertAlmostEqual(m['profile'][0,1],0);self.assertAlmostEqual(m['profile'][-1,1],0);self.assertAlmostEqual(m['profile'][:,1].min(),-5.2);self.assertFalse(m['terrain_cut'].covers(Point(100,0)));self.assertTrue(m['terrain_cut'].covers(Point(50,0)));self.assertGreater(len(m['roof']),0)
    def test_invalid_tunnel(self):
        with self.assertRaises(ValueError):r3.tunnel_model(LineString([(0,0),(30,0)]))
    def test_approach_binding(self):
        a,L,ids=tr.choose_approach([0,0],[-1,0],[('a',LineString([(0,0),(-120,0)]),{'highway':'primary'}),('b',LineString([(0,0),(0,120)]),{'highway':'primary'})],set(),90);self.assertEqual(ids,['a']);self.assertAlmostEqual(L,90);np.testing.assert_allclose(a[-1],[-90,0])
    def test_support_prism(self):
        t=r3.prism(box(0,0,1,1),-.3,4.);self.assertTrue((r3.area3(t)>0).all());self.assertAlmostEqual(t[:,:,2].min(),-.3);self.assertAlmostEqual(t[:,:,2].max(),4.)
if __name__=='__main__':unittest.main()
