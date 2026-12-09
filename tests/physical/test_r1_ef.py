import json, tempfile, unittest, urllib.request, urllib.error, threading, importlib.util
from pathlib import Path
import numpy as np
from shapely.geometry import Polygon, MultiPolygon, box
from maps.physical.r1_ef import triangles, building_mesh, height_for, Tiles, digest, grid_tris
from pyproj import Transformer

class PhysicalReviewTests(unittest.TestCase):
    def test_roof_hole(self):
        p=Polygon([(0,0),(12,0),(12,12),(0,12)],holes=[[(3,3),(3,9),(9,9),(9,3)]])
        t=triangles(p);self.assertAlmostEqual(sum(Polygon(v).area for v in t),108)
        self.assertTrue(all(p.covers(Polygon(v)) for v in t))
    def test_multipolygon_unchanged(self):
        p=MultiPolygon([box(0,0,3,4),box(6,0,8,2)]);r,w=building_mesh(p,-.1,6.6)
        self.assertAlmostEqual(sum(Polygon(v[:,:2]).area for v in r),16.)
        self.assertEqual(len(w),16);self.assertTrue(np.allclose(r[:,:,2],6.5))
    def test_source_height(self):
        self.assertEqual(height_for(11,50),(11,'SOURCE_HEIGHT'));self.assertEqual(height_for(float('nan'),50),(6.6,'ARCHETYPE_AREA_ESTIMATE'))
    def test_no_degenerate(self):
        with tempfile.TemporaryDirectory() as tmp:
            t=Tiles(tmp,[198600,1778287]);self.assertRaises(ValueError,t.add,np.zeros((1,3,3)),'roads','#222222')
    def test_exact_utm_ecef(self):
        with tempfile.TemporaryDirectory() as tmp:
            t=Tiles(tmp,[198600,1778287]);p=np.array([[[198610.,1778290.,0.],[198630.,1778290.,0.],[198610.,1778300.,6.5]]]);t.add(p,'roads','#555555');row=t.export()[0]
            b=np.fromfile(Path(tmp)/row['path'],dtype='<f4').reshape(-1,3)+row['origin'];lon,lat,z=Transformer.from_crs(4978,4979,always_xy=True).transform(*b.T);x,y=Transformer.from_crs(4326,32649,always_xy=True).transform(lon,lat);self.assertTrue(np.allclose(np.c_[x,y,z],p.reshape(-1,3),atol=.0001,rtol=0));self.assertEqual(row['sha256'],digest(Path(tmp)/row['path']))
    def test_group_partition(self):
        with tempfile.TemporaryDirectory() as tmp:
            t=Tiles(tmp,[198600,1778287]);p=np.array([[[198610.,1778290.,0.],[198630.,1778290.,0.],[198610.,1778300.,6.5]]]);t.add(p,'buildings','#eeeeee');t.add(p+np.array([0,0,2]),'buildings','#aaaaaa');r=t.export()[0];self.assertEqual(r['vertices'],6);self.assertEqual([(g['start'],g['count']) for g in r['groups']],[(0,3),(3,3)]);self.assertEqual(r['bytes'],72)
    def test_grid_winding(self):
        a=np.array([[[0,1,0],[1,1,0]],[[0,0,0],[1,0,0]]]);t=grid_tris(a);self.assertTrue(np.all(np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0])[:,2]>0))
    def test_static_host_readonly(self):
        root=Path(__file__).resolve().parents[2];path=root/'apps/urban-simulator/backend/web_simulator/r1_static.py';spec=importlib.util.spec_from_file_location('r1_static',path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp);front=d/'front';front.mkdir();(front/'index.html').write_text('review');scene=d/'scene';scene.mkdir();(scene/'manifest.json').write_text(json.dumps({'tiles':[]}));(scene/'private.json').write_text('private');s=m.serve(front,scene);t=threading.Thread(target=s.serve_forever,daemon=True);t.start();base=f'http://127.0.0.1:{s.server_port}'
            try:
                self.assertFalse(json.load(urllib.request.urlopen(base+'/r1-ready'))['traffic']);self.assertEqual(urllib.request.urlopen(base+'/?r1=1').read(),b'review');self.assertEqual(urllib.request.urlopen(base+'/r1-data/manifest.json').status,200)
                for p in ['/r1-data/private.json','/api/v1/simulation/control','/%2e%2e/scene/private.json']:
                    with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(base+p)
                    self.assertEqual(e.exception.code,404)
            finally:s.shutdown();s.server_close();t.join()
if __name__=='__main__':unittest.main()
