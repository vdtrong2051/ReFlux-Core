import unittest,json
from types import SimpleNamespace
import numpy as np
import shapely as sh
from shapely.geometry import LineString, Point, Polygon, box
import geopandas as gp
from maps.physical import r4,r4_urban as u,r3

class TestR4(unittest.TestCase):
    def test_corridor_multiple_ways(self):
        def row(i,coords):return SimpleNamespace(road_id=str(i),name='Đường A',highway='primary',structure_role='GROUND',tags='{}',geometry=LineString(coords),width_m=8)
        w=r4.CorridorAlignment([row(1,[(0,0),(20,1),(40,1.2)]),row(2,[(40,1.2),(60,1),(90,0)])]);self.assertEqual(len(w.records),1);self.assertEqual(len(json.loads(w.records[0]['road_ids'])),2);q=w.transform([[40,1.2],[40,1.2],[40,80]]);np.testing.assert_allclose(q[0],q[1]);self.assertLess(abs(q[0,1]),1.2);np.testing.assert_allclose(q[2],[40,80])
    def test_roundabout_excluded(self):
        row=SimpleNamespace(road_id='a',name='A',highway='primary',structure_role='GROUND',tags='{"junction":"roundabout"}',geometry=LineString([(0,0),(40,2),(80,0)]),width_m=8);self.assertEqual(len(r4.CorridorAlignment([row]).records),0)
    def test_roof_exact_footprint(self):
        g=box(0,0,5,20);r,w,eave,style=u.house_geometry(g,-.25,6.35,'tube_gable');self.assertEqual(style,'gable');self.assertLess(eave,6.35);self.assertAlmostEqual(r[:,:,2].max(),6.35);self.assertTrue((r3.area3(r)>0).all());self.assertAlmostEqual(sh.union_all(sh.polygons(r[:,:,:2])).symmetric_difference(g).area,0,places=7);self.assertAlmostEqual(w[:,:,2].max(),6.35)
    def test_roof_hole_preserved(self):
        g=Polygon([(0,0),(10,0),(10,10),(0,10)],holes=[[(3,3),(7,3),(7,7),(3,7)]]);r,w,_,style=u.house_geometry(g,0,6,'tube_gable');self.assertEqual(style,'flat');self.assertAlmostEqual(sh.union_all(sh.polygons(r[:,:,:2])).area,g.area)
    def test_party_wall_excluded(self):
        a=box(0,0,5,20);b=box(5,0,10,20);g=gp.GeoDataFrame(geometry=[a,b],crs=32649);urban=u.Urban(g,[LineString([(5,-5),(5,25)])],box(-2,-5,0,25));edge=urban.facade_edge(a);self.assertIsNotNone(edge);self.assertFalse(np.allclose(edge[2:4],[[5,0],[5,20]]))
    def test_tree_clearance(self):
        occupied=u.ObstacleIndex([box(0,0,5,5)]);boundary=box(-20,-20,20,20);self.assertFalse(u.terrain_safe_tree(5.5,3,1.5,occupied,boundary,[]));self.assertTrue(u.terrain_safe_tree(10,3,1.5,occupied,boundary,[]));self.assertFalse(u.terrain_safe_tree(10,3,1.5,occupied,boundary,[(11,3,1.5)]))
    def test_seed_reproducible(self):self.assertEqual(u.seed('x'),u.seed('x'));self.assertNotEqual(u.seed('x'),u.seed('y'))
    def test_landmark_mesh(self):
        class Tiles:
            def __init__(self):self.groups=[]
            def add(self,t,*args):self.groups.append(t)
        t=Tiles();self.assertTrue(u.landmark_model(t,Point(0,0).buffer(12),u.ObstacleIndex([box(20,20,25,25)])));self.assertTrue(all((r3.area3(x)>1e-10).all() for x in t.groups));self.assertFalse(u.landmark_model(t,Point(0,0).buffer(12),u.ObstacleIndex([box(-1,-1,1,1)])))
if __name__=='__main__':unittest.main()
