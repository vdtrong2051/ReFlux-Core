import unittest
import numpy as np
from shapely.geometry import Polygon,LineString,Point
from maps.road_model.continuous_surface import reconstruct_junctions, through_ribbon
from maps.road_model.network_surface import carriageway, flat, movement_envelope, planar_junction, points, sweep_grade, partition_tiles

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

    def test_short_displaced_link_does_not_interrupt_through_road(self):
        west=lane('west_0',[[-20,0,0],[-5,0,0]],edge='west')
        short=lane('short_0',[[0,1,0],[0.15,.9,0]],edge='short')
        east=lane('east_0',[[5,0,0],[20,0,0]],edge='east')
        first=lane(':a_0',[[-5,0,0],[0,1,0]],internal=True)
        second=lane(':b_0',[[.15,.9,0],[5,0,0]],internal=True)
        normal={l['edge']:[l] for l in (west,short,east)}
        clusters={
            'a':{'ports':{('west_0',True):[-5,0,0],('short_0',False):[0,1,0]},
                 'lanes':{first['id']:first},'edges':{'west','short'}},
            'b':{'ports':{('short_0',True):[.15,.9,0],('east_0',False):[5,0,0]},
                 'lanes':{second['id']:second},'edges':{'short','east'}},
        }
        geo={'connections':[{'from':a,'fromLane':'0','to':b,'toLane':'0'}
                            for a,b in (('west','short'),('short','east'))]}
        domains={edge:carriageway(ls) for edge,ls in normal.items()}
        [(nodes,z,replaced,surface,movements)]=reconstruct_junctions(
            geo,clusters,normal,domains,points,flat,movement_envelope)
        self.assertEqual(set(nodes),{'a','b'})
        self.assertEqual(z,0)
        self.assertEqual(replaced,{'short'})
        self.assertEqual(movements,{first['id'],second['id']})
        self.assertTrue(surface.covers(LineString([(-4.9,-1.59),(4.9,-1.59)])))
        self.assertTrue(all(movement_envelope(l).difference(surface).is_empty for l in (short,first,second)))

    def test_width_transition_matches_both_mouths_and_eases_in_between(self):
        east=np.array([1.,0.])
        ribbon=through_ribbon((np.array([0.,0.]),east,3.2),(np.array([20.,0.]),east,1.6))
        widths=[ribbon.intersection(LineString([(x,-5),(x,5)])).length for x in (-.004,1,10,19,20.004)]
        self.assertEqual(widths,sorted(widths,reverse=True))
        self.assertAlmostEqual(widths[0],6.4)
        self.assertAlmostEqual(widths[2],4.8)
        self.assertAlmostEqual(widths[-1],3.2)
        self.assertLess(widths[0]-widths[1],.1)

    def test_wide_approach_tapers_into_single_curving_continuation(self):
        turn=np.array([1.,1.])
        turn/=np.linalg.norm(turn)
        start=(np.zeros(2),np.array([0.,1.]),6.4)
        end=(np.array([5.,14.]),turn,1.6)
        self.assertIsNone(through_ribbon(start,end))
        ribbon=through_ribbon(start,end,single_continuation=True)
        self.assertIsNotNone(ribbon)
        self.assertTrue(ribbon.covers(LineString([(0,0),(2,7),(5,14)])))
        widths=[ribbon.intersection(LineString([(-9,y),(9,y)])).length for y in (1,4,8,12)]
        self.assertEqual(widths,sorted(widths,reverse=True))
        self.assertLess(widths[-1],widths[0]/2)

if __name__=="__main__":unittest.main()
