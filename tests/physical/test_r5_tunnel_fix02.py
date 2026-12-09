"""Regression for the actual R5 -> R3 -> R2 union failure, synthetic axes."""
import tempfile, unittest
import numpy as np
import shapely as sh
from shapely.geometry import LineString, Point, Polygon
from maps.physical import r3
from maps.physical.r5_geometry import GeometryAudit

class TunnelFix02Tests(unittest.TestCase):
    @staticmethod
    def axis(x,y):
        return LineString([(x,y),(x+40,y),(x+41,y+.2),(x+40,y+.4),(x+50,y+.4),(x+120,y+.4),(x+220,y+.4)])
    def test_generated_folded_cut_at_m01_scale(self):
        axis=self.axis(202300,1776350)
        self.assertTrue(axis.is_valid and axis.is_simple)
        with tempfile.TemporaryDirectory() as d:
            ga=GeometryAudit(d);m=r3.tunnel_model(axis,20.,5.2,(85.,80.),cut_union=ga.union)
            self.assertTrue(m['terrain_cut'].is_valid)
            self.assertGreater(m['terrain_cut'].area,0)
            self.assertGreater(len(m['cut_audit']['folded_sections']),0)
            for name in ('road','walls','roof','portals'):
                self.assertTrue(np.isfinite(m[name]).all())
                self.assertTrue((r3.area3(m[name])>1e-8).all())
            self.assertEqual(m['profile'][0,0],0)
            self.assertAlmostEqual(m['profile'][-1,0],axis.length)
    def test_generated_folded_cut_at_m04_scale(self):
        axis=self.axis(196630,1766960)
        m=r3.tunnel_model(axis,20.,5.2,(85.,80.))
        self.assertTrue(m['terrain_cut'].is_valid)
        self.assertGreater(len(m['cut_audit']['folded_sections']),0)
    def test_cut_matches_open_pavement_triangles(self):
        axis=self.axis(202300,1776350)
        m=r3.tunnel_model(axis,20.,5.2,(85.,80.))
        # Every triangle with a shallow endpoint belongs to an open approach.
        tri=[Polygon(t[:,:2]) for t in m['road'] if np.max(t[:,2])>-5.2+1e-8]
        union=sh.union_all([t for t in tri if t.area>1e-10])
        self.assertLess(union.difference(m['terrain_cut'].buffer(1e-6)).area,1e-5)
        self.assertFalse(m['terrain_cut'].covers(axis.interpolate(100)))
    def test_near_duplicate_portal_station(self):
        m=r3.tunnel_model(LineString([(0,0),(220,0)]),8.,5.2,(220/111*40+1e-9,90.))
        self.assertTrue(np.isfinite(m['road']).all());self.assertGreater(np.diff(m['profile'][:,0]).min(),1e-6)
    def test_union_callback_receives_only_valid_polygons(self):
        def validate(gs):
            self.assertTrue(all(g.is_valid and g.area>0 for g in gs));return sh.union_all(gs)
        self.assertTrue(r3.tunnel_model(self.axis(202300,1776350),20.,5.2,(85.,80.),cut_union=validate)['terrain_cut'].is_valid)
