import unittest, tempfile, json
from types import SimpleNamespace
from pathlib import Path
import numpy as np
import geopandas as gp
from shapely.geometry import LineString, Polygon, box, Point
from maps.physical.r2 import cross_section, partition_pair, pair_eligible, surface_slice, reconcile, occupancy, union, poly
from maps.physical.r1_bcd import export_glb

def road(rid,coords,name='Main',nodes=None):
    return SimpleNamespace(road_id=rid,geometry=LineString(coords),name=name,highway='primary',structure_role='GROUND',lanes=2,width_source='CLASS_OR_LANE_ESTIMATE',width_m=8,source_nodes_json=json.dumps(nodes or [rid+'1',rid+'2']),profile_nodes_json=json.dumps(nodes or [rid+'1',rid+'2']))

class R2(unittest.TestCase):
    def test_cross_section_asymmetric(self):
        l,r,*_=cross_section(LineString([(0,0),(10,0)]),box(0,-2,10,4),5,6)
        self.assertAlmostEqual(l,4);self.assertAlmostEqual(r,2)
    def test_cross_section_missing(self):
        self.assertIsNone(cross_section(LineString([(0,0),(10,0)]),box(0,2,10,4),5,6))
    def test_pair_joint_allocation(self):
        a,c=road('a',[(0,0),(30,0)]),road('b',[(0,5),(30,5)])
        ga,gb=box(0,-4,30,4),box(0,1,30,9);o=ga.intersection(gb)
        h=partition_pair(a,c,o,box(-5,-5,35,12));self.assertAlmostEqual(union(h).area,o.area,places=6);self.assertAlmostEqual(h[0].intersection(h[1]).area,0,places=6)
    def test_pair_grade_protection(self):
        a,c=road('a',[(0,0),(30,0)]),road('b',[(0,5),(30,5)]);c.structure_role='HUE_UPPER';self.assertFalse(pair_eligible(a,c,Point(10,2.5)))
    def test_pair_width_protection(self):
        a,c=road('a',[(0,0),(30,0)]),road('b',[(0,5),(30,5)]);c.width_source='OSM_WIDTH';self.assertFalse(pair_eligible(a,c,Point(10,2.5)))
    def test_pair_reconciles_without_losing_area(self):
        a,c=road('a',[(0,0),(30,0)]),road('b',[(0,5),(30,5)])
        ga,gb=box(0,-4,30,4),box(0,1,30,9);g=gp.GeoDataFrame([dict(road_id='a',role='GROUND',geometry=ga),dict(road_id='b',role='GROUND',geometry=gb)],crs=32649)
        rows,changes,_=reconcile(g,{'a':a,'b':c},box(-5,-5,35,12));self.assertEqual(len(changes),1);self.assertAlmostEqual(union(r['geometry'] for r in rows).area,ga.union(gb).area,places=5)
    def test_vertical_slice_clear(self):
        t=np.array([[[0,0,8],[4,0,8],[0,4,8]]]);self.assertTrue(surface_slice(t,-.1,6).is_empty)
    def test_vertical_slice_partial(self):
        t=np.array([[[0,0,0],[4,0,4],[0,4,4]]]);self.assertAlmostEqual(surface_slice(t,0,2).area,2.,places=6)
    def test_vertical_slice_contact(self):
        t=np.array([[[0,0,5],[4,0,5],[0,4,5]]]);self.assertAlmostEqual(surface_slice(t,-.1,5).area,8.,places=6)
    def test_prism_occupancy_actual_mesh(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);colors=[.5,.5,.5,1];o=np.array([0.,0.]);
            # GLB axes East, Up, -North; road triangle at z=0 and bridge at z=5.
            a=np.array([[0,0,0],[10,0,0],[0,0,-10]],dtype='f4');c=np.array([[20,5,0],[30,5,0],[20,5,-10]],dtype='f4');export_glb(p/'road.glb',[('ground_road',[a],colors),('HUE_UPPER',[c],colors)],o);export_glb(p/'concept.glb',[('concept_tower',[a+np.array([100,0,0])],colors)],o)
            build=gp.GeoDataFrame([dict(source_id='ground',source_layer='test',height_m=3,geometry=box(1,1,2,2)),dict(source_id='short',source_layer='test',height_m=3,geometry=box(21,1,22,2)),dict(source_id='tall',source_layer='test',height_m=7,geometry=box(23,1,24,2)),dict(source_id='clean',source_layer='test',height_m=3,geometry=box(40,40,41,41))],crs=32649)
            r,over,stats,_,_=occupancy(build,Polygon(),p/'road.glb',Polygon(),Polygon(),Polygon(),Polygon(),o,p/'concept.glb');v={x['source_id']:x['classification'] for x in r};self.assertEqual(v['ground'],'BUILDING_SOURCE_SUSPECT');self.assertEqual(v['short'],'VALID_GRADE_SEPARATION_MODEL');self.assertEqual(v['tall'],'VERTICAL_CONFLICT');self.assertEqual(v['clean'],'NO_DETECTED_CONFLICT');self.assertEqual(len(over),2)
    def test_preserve_hole(self):
        a=Polygon([(0,0),(10,0),(10,10),(0,10)],holes=[[(2,2),(8,2),(8,8),(2,8)]]);self.assertAlmostEqual(poly(a).area,64)
if __name__=='__main__':unittest.main()
