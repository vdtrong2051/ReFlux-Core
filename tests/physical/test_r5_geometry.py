import tempfile,unittest
from pathlib import Path
import geopandas as gp
import shapely as sh
from shapely.geometry import Polygon,MultiPolygon,LineString,box
from maps.physical.r5_geometry import GeometryAudit
from maps.physical import r1_bcd as b
class R5GeometryTests(unittest.TestCase):
    def test_invalid_multipolygon_repaired_and_valid_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            a=GeometryAudit(d);valid=box(0,0,1,1);bad=MultiPolygon([box(2,2,6,6),box(4,4,8,8)]);bow=Polygon([(10,10),(12,12),(10,12),(12,10),(10,10)])
            f=b.frame([dict(source_id='good',geometry=valid),dict(source_id='overlap',geometry=bad),dict(source_id='bow',geometry=bow),dict(source_id='collapsed',geometry=Polygon([(0,0),(1,1),(2,2),(0,0)]))]);r=a.sanitize(f,'building_candidates','polygon');self.assertEqual(list(r.source_id),['good','overlap','bow']);self.assertTrue(r.is_valid.all());self.assertEqual(r.geometry.iloc[0].wkb,valid.wkb);self.assertEqual(a.layers['building_candidates']['repaired'],2);self.assertEqual(a.layers['building_candidates']['quarantined'],1);self.assertFalse(f.geometry.iloc[1].is_valid);self.assertAlmostEqual(r.geometry.iloc[1].area,28.0);a.save();self.assertTrue((Path(d)/'R5_GEOMETRY_AUDIT.json').is_file())
    def test_geometry_collection_polygon_kept(self):
        with tempfile.TemporaryDirectory() as d:
            a=GeometryAudit(d);g=sh.GeometryCollection([box(0,0,1,1),LineString([(3,3),(4,4)])]);r=a.sanitize(b.frame([dict(id='water',geometry=g)]),'water','polygon');self.assertEqual(r.geometry.iloc[0].area,1)
    def test_invalid_overlay_retry(self):
        with tempfile.TemporaryDirectory() as d:
            a=GeometryAudit(d);bad=Polygon([(202340,1776350),(202346,1776362),(202340,1776362),(202346,1776350),(202340,1776350)]);mask=box(202341,1776351,202345,1776361)
            with self.assertRaises(sh.errors.GEOSException):sh.intersection(bad,mask)
            r=a.intersection(bad,mask);self.assertTrue(r.is_valid);self.assertGreater(r.area,0);self.assertEqual(a.events[-1]['action'],'PRECISION_RETRY')
    def test_gpkg_load_repairs_before_filter(self):
        with tempfile.TemporaryDirectory() as d:
            a=GeometryAudit(d);p=Path(d)/'a.gpkg';g=MultiPolygon([box(202340,1776350,202344,1776354),box(202342,1776352,202346,1776356)]);f=b.frame([dict(id='land-1',geometry=g),dict(id='land-2',geometry=MultiPolygon([box(202350,1776360,202351,1776361)]))]);f.to_crs(4326).to_file(p,layer='landuse',driver='GPKG');r=a.load_layer(p,'landuse',box(202339,1776349,202349,1776359),'polygon');self.assertEqual(list(r.id),['land-1']);self.assertTrue(r.is_valid.all());self.assertEqual(a.layers['landuse']['repaired'],1)
    def test_road_coordinates_not_modified(self):
        with tempfile.TemporaryDirectory() as d:
            a=GeometryAudit(d);g=LineString([(0,0),(1,1),(0,1),(1,0)]);r=a.sanitize(b.frame([dict(id='way/1',geometry=g)]),'roads','road');self.assertEqual(r.geometry.iloc[0].wkb,g.wkb)
    def test_empty_layer(self):
        with tempfile.TemporaryDirectory() as d:
            a=GeometryAudit(d);self.assertTrue(a.sanitize(b.frame([]),'rail','rail').empty);self.assertTrue(a.union([]).is_empty)
if __name__=='__main__':unittest.main()
