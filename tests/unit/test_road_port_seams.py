import unittest

from shapely.geometry import LineString, Point, box

from maps.road_model.port_surface import close_port_seams, port_join, preserves_land_connections, shoulder_taper


class RoadPortSeamTests(unittest.TestCase):
    def test_native_movement_bridges_gap_within_the_lane_width(self):
        a=[(-5,0,0),(-.3,0,0)]
        b=[(.3,0,0),(5,0,0)]
        seam=port_join(a,b,3.2)
        self.assertTrue(seam.covers(Point(0,0)))
        self.assertFalse(seam.covers(Point(0,2)))
        self.assertIsNone(port_join(a,[(4,0,0),(5,0,0)],3.2))

    def test_only_connected_same_level_ports_are_repaired(self):
        a=[(-5,0,0),(-.3,0,0)]
        b=[(.3,0,0),(5,0,0)]
        lanes=[dict(id=e+'_0',edge=e,index=0,shape_xyz_m=shape,width_m=3.2)
               for e,shape in [('entry',a),('ring',b)]]
        domains=[(lane['edge'],0,LineString(lane['shape_xyz_m']).buffer(1.6,cap_style='flat'))
                 for lane in lanes]
        geo={'lanes':lanes,'connections':[]}
        self.assertEqual(list(close_port_seams(geo,domains,{'ring'},.001)),[])
        geo['connections']=[{'from':'entry','fromLane':0,'to':'ring','toLane':0}]
        self.assertEqual(len(list(close_port_seams(geo,domains,{'ring'},.001))),1)
        lanes[1]['shape_xyz_m']=[(.3,0,5),(5,0,5)]
        self.assertEqual(list(close_port_seams(geo,domains,{'ring'},.001)),[])

    def test_terminating_lane_shoulders_narrow_towards_the_ring(self):
        patch=shoulder_taper([(-12,0,0),(0,0,0)],[(0,0,0),(15,0,0)],3.2,3.2,1)
        self.assertTrue(patch.covers(Point(0,4.5)))
        self.assertTrue(patch.covers(Point(3,2.5)))
        self.assertFalse(patch.covers(Point(6,2.5)))
        self.assertFalse(patch.intersects(Point(2,-2)))

    def test_fillet_preserves_a_splitter_median_neck(self):
        median=box(0,0,4,12)
        self.assertFalse(preserves_land_connections(median,box(0,4,4,6),.01))
        self.assertTrue(preserves_land_connections(median,box(2,4,4,6),.01))
