import sys,unittest,struct,tempfile,math,json
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from maps.compiler.web_geometry import Projection,tile_bytes,read_tile
from maps.compiler.web_audit import grade,points
from maps.compiler.web_details import curve,strip
from maps.compiler.web_native_repair import project
class TestWeb(unittest.TestCase):
    def setUp(self):self.p=Projection(dict(netOffset='-200000,-1700000',projParameter='EPSG:32649'))
    def test_projection_offset(self):
        lon,lat=108.2,16.06;x,y=self.p.from_geo.transform(lon,lat);p=(x-200000,y-1700000,13)
        np.testing.assert_allclose(self.p.geo(p),[lon,lat,13],rtol=0,atol=1e-8)
        from pyproj import Transformer
        np.testing.assert_allclose(self.p.ecef(p),Transformer.from_crs(4326,4978,always_xy=True).transform(lon,lat,13),atol=.001)
    def test_weld(self):
        p=np.array([[[0,0,0],[2,0,0],[2,2,0]],[[0,0,0],[2,2,0],[0,2,0]]]);b,o,r,n=tile_bytes(p,self.p);self.assertEqual(read_tile(b),(4,2));self.assertEqual(n,2);self.assertGreater(r,0)
    def test_grade(self):self.assertAlmostEqual(grade(points('0,0 10,0,1')),0.1)
    def test_shape_mixed(self):self.assertEqual(points('0,0 1,2,3'),[(0.,0.,0),(1.,2.,3.)])
    def test_strip(self):
        p,s=curve([[0,0,1],[10,0,1]]);t=strip(p,s,1,4,1.6,.12);self.assertEqual(t.shape,(2,3,3));self.assertTrue(np.isfinite(t).all())
    def test_project_merged(self):
        p=np.array([[1,0,0],[8,0,0]]);s=(np.array([[0,0,0],[5,0,.5]]),np.array([[5,0,.5],[10,0,1.]]));np.testing.assert_allclose(project(p,s)[:,0],[.1,.8])
    def test_degenerate(self):self.assertIsNone(curve([[0,0,0],[0,0,0]]))
if __name__=='__main__':unittest.main()
