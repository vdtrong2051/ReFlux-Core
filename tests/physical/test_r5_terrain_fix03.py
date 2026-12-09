"""NumPy scalar contract and compiler regression for the four failed-cell patterns."""
import tempfile, unittest, warnings, json
from pathlib import Path
import numpy as np
from scipy.interpolate import RegularGridInterpolator
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import LineString, box
from maps.physical import r5, r1_bcd as b

class TerrainFix03(unittest.TestCase):
    def setUp(self):
        self.t=r5.Terrain.__new__(r5.Terrain)
        self.t.f=RegularGridInterpolator(([0.,10.],[0.,10.]),np.array([[0.,10.],[20.,30.]]))
    def test_scalar_and_batch_contract(self):
        for p in ([2.,3.],(2.,3.),np.array([2.,3.])):
            v=self.t(p);self.assertIs(type(v),float);self.assertAlmostEqual(v,8.)
        for shape in ((1,2),(2,2),(2,3,2),(0,2),(2,0,2)):
            a=np.zeros(shape);self.assertEqual(self.t(a).shape,shape[:-1]);self.assertTrue(np.all(self.t(a)==0))
        self.assertAlmostEqual(self.t([[2.,3.],[4.,5.]])[1],14.)
    def test_reject_bad_input(self):
        for p in (1.,[],[1.],[1.,2.,3.],[np.nan,1.],[1.,np.inf]):
            with self.subTest(p=p),self.assertRaises(ValueError):self.t(p)
    def test_full_cell_pipeline_at_four_failed_cell_coordinates(self):
        # Synthetic roads at exact failed grid cells; not actual R0 features.
        for mid,key in r5.FAILED_CELLS.items():
            with self.subTest(map=mid),tempfile.TemporaryDirectory() as d,warnings.catch_warnings():
                warnings.filterwarnings('error',message='Conversion of an array with ndim > 0 to a scalar.*',category=DeprecationWarning)
                root=Path(d);i,j=map(int,key.split('_'));x=i*r5.CELL+512;y=j*r5.CELL+512
                dsm=root/'terrain.tif'
                with rasterio.open(dsm,'w',driver='GTiff',width=128,height=128,count=1,dtype='float32',crs='EPSG:32649',transform=from_origin(x-640,y+640,10,10)) as f:
                    f.write(np.full((128,128),10.,np.float32),1)
                rows=[dict(id='way/1',tags=json.dumps(dict(highway='primary',lanes='2',width='8')),geometry=LineString([(x-80,y-20),(x+80,y-20)])),dict(id='way/2',tags=json.dumps(dict(highway='secondary',lanes='2',width='8',bridge='yes',layer='1')),geometry=LineString([(x-80,y+25),(x+80,y+25)]))]
                raw=b.frame(rows);g=b.frame([]);build=b.frame([dict(source_id='b1',source_layer='fixture',height_m=6.,geometry=box(x-20,y-55,x-10,y-45))]);ll=b.TO_GEO.transform(x-110,y-90);ur=b.TO_GEO.transform(x+110,y+90);center=b.TO_GEO.transform(x,y)
                conf=dict(label=mid,bbox=[*ll,*ur],focus=list(center),events=['fixture']);out=root/'out'
                rep=r5.compile_map(mid,conf,raw,build,g,g,g,{'1':['1','2'],'2':['3','4']},dsm,out,probe_cells=[key]);self.assertEqual(rep['status'],'PROBE_ONLY');self.assertEqual(rep['probe_cells'],[key]);self.assertEqual(rep['scenario_anchors'],1);self.assertEqual(rep['integrity']['status'],'PASS_TILE_INTEGRITY');self.assertFalse((out/'R5_MAP_ACCEPTANCE.json').exists());self.assertTrue((out/'R5_PROBE_ACCEPTANCE.json').exists())
                for k in ('camera','bridge_clearance','pier_base'):self.assertGreater(rep['scalar_samples'].get(k,0),0,k)
                print('STRICT_FIX03',mid,key,rep['scalar_samples'],rep['integrity']['fine_triangles'],flush=True)
