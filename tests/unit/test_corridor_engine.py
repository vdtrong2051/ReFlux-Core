import unittest, math
from maps.geometry.corridor import FlatCorridors, lane_audit, END_PAD_M
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union
def lane(id,pts,way="1",width=3.2):
 return {"id":id,"edge":id.rsplit("_",1)[0],"index":0,"internal":id.startswith(":"),"source_way_ids":[way],"width_m":width,"shape_xyz_m":pts}
REPORTED_LANES = [('-118676345#11_0', [[2265.225505, 5971.601615, 0.0], [2265.789063, 5968.961898, 0.0]], [2265.789063, 5968.961898, 0.0]), ('-1369563719_0', [[8693.302725, 3584.768915, 0.0], [8691.527241, 3604.055711, 0.0]], [8693.302725, 3584.768915, 0.0]), ('-344692547#3_0', [[6395.499494, 6110.64732, 0.0], [6385.611238, 6107.733308, 0.0]], [6385.611238, 6107.733308, 0.0]), ('-405966001#0_0', [[8011.91416, 3481.133096, 0.0], [8007.209006, 3480.315105, 0.0], [7998.379222, 3478.352373, 0.0], [7982.637515, 3474.716528, 0.0], [7977.140851, 3473.710215, 0.0]], [8011.91416, 3481.133096, 0.0]), ('-641092769#1_0', [[6433.465063, 5733.868454, 0.0], [6453.075279, 5736.249484, 0.0]], [6433.465063, 5733.868454, 0.0])]

class CorridorTests(unittest.TestCase):
 def test_duplicate_overlapping_lanes(self):
  a=lane("a_0",[(0,0,0),(12,0,0)])
  c=FlatCorridors([a,a],cell=8)
  tris=list(c.triangles())
  area=sum(Polygon([q[:2] for q in t]).area for t in tris)
  self.assertAlmostEqual(area,(12+2*END_PAD_M)*3.2,places=3)
  self.assertAlmostEqual(unary_union([Polygon([q[:2] for q in t]) for t in tris]).area,area,places=6)
 def test_different_levels(self):
  c=FlatCorridors([lane("a_0",[(0,0,0),(10,0,0)]),lane("b_0",[(5,-5,6.5),(5,5,6.5)])])
  self.assertEqual({t[0][2] for t in c.triangles()},{0,6.5})
 def test_closed_annulus_preserves_hole(self):
  ps=[(10*math.cos(i*math.pi/16),10*math.sin(i*math.pi/16),0) for i in range(33)]
  c=FlatCorridors([lane("a_0",ps)])
  poly=unary_union([Polygon([q[:2] for q in t]) for t in c.triangles()])
  self.assertFalse(poly.covers(Point(0,0)))
  self.assertTrue(all(poly.buffer(.001).covers(Point(q[:2])) for q in ps))
 def test_grade_is_not_flattened(self):
  self.assertFalse(FlatCorridors([lane("a_0",[(0,0,0),(10,0,1)])]).ids)
 def test_bidirectional_lane_count(self):
  a={"ways":[{"id":"1","directions":["forward","backward"],"lanes":{"total":2,"forward":None,"backward":None},"tags":{"name":"bridge"},"structure":{"bridge":"yes"}}]}
  g={"lanes":[lane("1_0",[(0,0,0),(10,0,0)]),lane("-1_0",[(10,3.2,0),(0,3.2,0)])]}
  r=lane_audit(a,g,["1"])
  self.assertEqual(r[0]["status"],"MATCH")
  self.assertEqual(r[0]["native_counts"],{"forward":[1],"backward":[1]})
 def test_missing_lane_detected(self):
  a={"ways":[{"id":"1","directions":["forward"],"lanes":{"total":2,"forward":2,"backward":None},"tags":{},"structure":{}}]}
  self.assertEqual(lane_audit(a,{"lanes":[lane("1_0",[(0,0,0),(10,0,0)])]},["1"])[0]["status"],"MISMATCH")
 def test_source_to_tile_no_raw_spike(self):
  from pathlib import Path
  import tempfile
  import numpy as np
  from test_map_reconstruction import intersection
  from maps.geometry.corridor import CorridorReconstruction
  from maps.urban_scene import build
  from maps.geometry.finishing import Index
  geo,node=intersection()
  ref=build.Reference({"projParameter":"EPSG:32649","netOffset":"-194816,-1771238","convBoundary":"-30,-30,120,120"})
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);r=build.build_roads(geo,ref,p,reconstruction=CorridorReconstruction(geo))
   self.assertEqual(r["lane_surfaces"],len(geo["lanes"]))
   idx=Index(np.load(p/"road_triangles.npy"))
   self.assertTrue(idx.heights(0,0))
   self.assertFalse(idx.heights(80,80))
   self.assertEqual(r["reconstruction"]["union_flat_lanes"],len(geo["lanes"]))

 def test_reported_lane_endpoints_cover_exact_native_xyz(self):
  from maps.urban_scene import mesh,surface
  cases = REPORTED_LANES
  for ident,pts,q in cases:
   with self.subTest(lane=ident):
    l=lane(ident,pts)
    idx=mesh.RoadIndex(12)
    for t in FlatCorridors([l]).triangles():idx.add(t)
    for sample in surface.lane_samples(l):
     self.assertTrue(any(abs(z-sample[2])<=.15 for z in idx.heights(*sample[:2])),(ident,sample))
 def test_submillimetric_and_tile_boundary_ends(self):
  from maps.urban_scene import mesh,surface
  cases=[[(255.9998,255.9999,0),(256.0001,256.0004,0)],
         [(256,256,0),(262.34567,251.23456,0)],
         [(-256.0004,-.0002,0),(-255.9998,.0003,0)],
         [(254.1,256,0),(256,256,0),(257.3,257.5,0)]]
  for i,pts in enumerate(cases):
   l=lane(f"a{i}_0",pts)
   idx=mesh.RoadIndex(12)
   c=FlatCorridors([l])
   for t in c.triangles():idx.add(t)
   self.assertIn(l["id"],c.ids)
   for q in surface.lane_samples(l):
    self.assertTrue(idx.heights(*q[:2]),(pts,q))
 def test_no_unbounded_endpoint_expansion(self):
  from maps.geometry.corridor import END_PAD_M,polygon_for
  pts=[(0.,0.,0.),(12.,0.,0.)]
  p=polygon_for(pts,3.2)
  self.assertLessEqual(END_PAD_M,.01)
  self.assertAlmostEqual(p.bounds[1],-1.6)
  self.assertAlmostEqual(p.bounds[3],1.6)
  self.assertAlmostEqual(p.bounds[0],-END_PAD_M)
  self.assertAlmostEqual(p.bounds[2],12+END_PAD_M)


 def test_reported_lanes_build_real_road_tiles(self):
  from pathlib import Path
  import tempfile, numpy as np
  from maps.geometry.corridor import CorridorReconstruction
  from maps.urban_scene import build,surface
  from maps.geometry.finishing import Index
  from maps.canonical import model
  ls=[lane(ident,pts) for ident,pts,q in REPORTED_LANES]
  geo={"lanes":ls,"junctions":[],"connections":[],
       "structure_registry":{"rings":[],"edge_roles":{},"merge_junctions":[],"tunnels":{},"bridges":{}}}
  ref=build.Reference({"projParameter":"EPSG:32649","netOffset":"-194816,-1771238","convBoundary":"0,0,10000,10000"})
  with tempfile.TemporaryDirectory() as temp:
   p=Path(temp)
   r=build.build_roads(geo,ref,p,reconstruction=CorridorReconstruction(geo))
   self.assertEqual(r["lane_surfaces"],len(ls))
   review=model.load(p/"surface_review.json")
   self.assertEqual(review["coverage_gap_count"],0)
   self.assertEqual(review["source_segment_repairs"],[])
   idx=Index(np.load(p/"road_triangles.npy"))
   for l in ls:
    for q in surface.lane_samples(l):
     self.assertTrue(any(abs(z-q[2])<=.15 for z in idx.heights(*q[:2])),(l["id"],q))
   self.assertTrue(any(t["layer"]=="roads" for t in model.load(p/"tiles.json")))

if __name__=="__main__":unittest.main()
