import unittest
import numpy as np
from shapely.geometry import Polygon,LineString,Point
from maps.road_model.network_surface import carriageway, movement_envelope, planar_junction, sweep_grade, partition_tiles

def lane(id,points,width=3.2,index=0,edge="a",internal=False):
    return dict(id=id,edge=edge,internal=internal,index=index,shape_xyz_m=points,width_m=width)

class NetworkSurfaceTests(unittest.TestCase):
    def test_shared_carriageway_fills_between_lanes(self):
        a=lane("a0",[[0,0,0],[20,0,0]],index=0)
        b=lane("a1",[[0,3.5,0],[20,3.5,0]],index=1)
        poly=carriageway([a,b])
        self.assertTrue(poly.covers(Point(10,1.75)))
        self.assertTrue(poly.covers(LineString([(0,0),(20,0)])))
        self.assertTrue(poly.covers(LineString([(0,3.5),(20,3.5)])))
    def test_movement_envelope_uses_whole_curve(self):
        a=lane("a",[[0,0,0],[3,0,0],[5,2,0]],internal=True)
        poly=movement_envelope(a)
        self.assertTrue(poly.covers(LineString([(0,0),(3,0),(5,2)])))
    def test_junction_domain_covers_ports_and_movements(self):
        j={"id":"J","shape_xyz_m":[[-4,-4,0],[4,-4,0],[4,4,0],[-4,4,0]],"xyz_m":[0,0,0]}
        x=lane("int",[[0,-5,0],[0,0,0],[5,0,0]],internal=True)
        poly=planar_junction(j,[x])
        self.assertTrue(poly.covers(Point(3,3)))
        self.assertTrue(poly.covers(LineString([(0,-5),(0,0),(5,0)])))
    def test_grade_shared_strip_covers_lane_centres(self):
        a=lane("a0",[[0,0,0],[10,0,1],[20,0,2]],index=0)
        b=lane("a1",[[0,3.2,0],[10,3.2,1],[20,3.2,2]],index=1)
        tris=list(sweep_grade([a,b]))
        verts={tuple(v) for t in tris for v in t}
        self.assertIn((10.,0.,1.),verts)
        self.assertIn((10.,3.2,1.),verts)
        self.assertIn((10.,1.6,1.),verts)
    def test_partition_different_levels(self):
        a=Polygon([(0,0),(10,0),(10,10),(0,10)])
        b=Polygon([(5,0),(15,0),(15,10),(5,10)])
        rows=[("r1",0.,a),("r2",0.,b),("b",6.5,a)]
        groups=list(partition_tiles(rows,cell=20))
        self.assertEqual(len(groups),2)
        areas={key[0]:poly.area for key,poly in groups}
        self.assertAlmostEqual(areas[0],150)
        self.assertAlmostEqual(areas[6.5],100)
if __name__=="__main__":unittest.main()
