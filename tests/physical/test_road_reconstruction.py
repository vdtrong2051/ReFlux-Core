import unittest,json
from types import SimpleNamespace
import numpy as np
from shapely.geometry import Polygon,LineString,box
from maps.physical.road_reconstruction import curve,ring_surface,fillet,ring_groups,ground_geometry

def road(k,points,nodes,ring=False,width=6):
    return SimpleNamespace(road_id=k,geometry=LineString(points),profile_nodes_json=json.dumps(nodes),structure_role='GROUND',tags=json.dumps({'junction':'roundabout'} if ring else {}),width_m=width,lanes=2)
class Reconstruction(unittest.TestCase):
    def test_curve_preserves_endpoints_and_local_position(self):
        l=LineString([(0,0),(6,0),(10,4),(10,10)]);c=curve(l,.4,False,.7)
        self.assertEqual(c.coords[0],l.coords[0]);self.assertEqual(c.coords[-1],l.coords[-1]);self.assertLessEqual(c.hausdorff_distance(l),.72)
    def test_closed_ring_has_protected_hole(self):
        l=LineString([(20,0),(14,14),(0,20),(-14,14),(-20,0),(-14,-14),(0,-20),(14,-14),(20,0)]);c=curve(l,.5,True,.75);self.assertTrue(c.is_ring)
        surface,island=ring_surface(c,9.75);self.assertTrue(surface.is_valid);self.assertGreater(island.area,400);self.assertLess(surface.intersection(island).area,1e-8);self.assertTrue(surface.buffer(.01).covers(c))
    def test_ring_binding_requires_topology(self):
        a=road('a',[(20,0),(0,20),(-20,0)],['a','b','c'],True);d=road('b',[(-20,0),(0,-20),(20,0)],['c','d','a'],True);by={'a':a,'b':d};self.assertEqual(len(list(ring_groups(by,by))),1)
        d.profile_nodes_json=json.dumps(['x','d','y']);self.assertEqual(len(list(ring_groups(by,by))),0)
    def test_connected_boundary_fillet_does_not_fill_whole_intersection(self):
        g=box(-20,-3,20,3).union(box(-3,0,3,20));c=fillet(g,2);self.assertTrue(c.is_valid);self.assertGreater(c.area,g.area-4);self.assertLess(c.area,g.area+10);self.assertTrue(c.covers(LineString([(-18,0),(18,0)])))
    def test_grade_separation_does_not_join_unconnected(self):
        a=road('a',[(-20,0),(0,0)],['a','n']);d=road('b',[(0,0),(0,20)],['n','b']);d.structure_role='HUE_UPPER';by={'a':a,'b':d};rows=[dict(road_id=k,role=x.structure_role,geometry=x.geometry.buffer(3,cap_style='flat')) for k,x in by.items()];g,j,rs,qa=ground_geometry(rows,by,box(-30,-30,30,30),[]);self.assertEqual(len(j),0);self.assertLess(g.bounds[3],4)
    def test_junction_fillet_keeps_axes(self):
        a=road('a',[(-20,0),(0,0)],['a','n']);d=road('b',[(0,0),(0,20)],['n','b']);by={'a':a,'b':d};rows=[dict(road_id=k,role=x.structure_role,geometry=x.geometry.buffer(3,cap_style='flat')) for k,x in by.items()];g,j,rs,qa=ground_geometry(rows,by,box(-30,-30,30,30),[]);self.assertEqual(len(j),1);self.assertTrue(g.is_valid);self.assertLess(qa['source_axis_outside_m'],.05)
if __name__=='__main__':unittest.main()
