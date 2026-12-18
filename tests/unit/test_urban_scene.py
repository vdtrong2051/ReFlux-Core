import math,tempfile,unittest,struct
from pathlib import Path
import numpy as np
from maps.urban_scene import mesh as m,build,replay,pipeline
from maps.canonical import model

def ref():
    return build.Reference({"projParameter":"+proj=utm +zone=49 +datum=WGS84 +units=m +no_defs",
                            "netOffset":"-194816.728299,-1771238.100381",
                            "convBoundary":"0,0,200,200","origBoundary":"108,16,108.1,16.1"})

class VehicleAssetTests(unittest.TestCase):
    def test_passenger_models_resolve_registered_textures_and_license(self):
        import json
        workspace = Path(__file__).resolve().parents[2]
        assets = pipeline.assets(workspace)
        root = workspace / "apps/urban-simulator/frontend/public/assets"
        for name in ("sedan.glb", "suv.glb"):
            path = Path("car-kit/Models/GLB format") / name
            entry = assets[path.as_posix()]
            self.assertEqual(entry["receipt"], "car-kit/License.txt")
            data = (root / path).read_bytes()
            self.assertEqual(data[:4], b"glTF")
            length, kind = struct.unpack_from("<I4s", data, 12)
            self.assertEqual(kind, b"JSON")
            document = json.loads(data[20:20 + length])
            for image in document["images"]:
                self.assertIn((path.parent / image["uri"]).as_posix(), assets)

class MeshTests(unittest.TestCase):
    def test_straight_and_sharp_join(self):
        p=[(0,0,0),(10,0,1),(0.1,.1,2),(5,8,3)]
        t=m.strip(p,3.2)
        for a,b in zip(p,p[1:]):
            mid=build.mix(a,b,.5)
            self.assertTrue(any(m.within_xy(mid,q) and abs(m.z_at(mid,q)-mid[2])<1e-6 for q in t))
        self.assertTrue(all(-2<=v[0]<=12 and -2<=v[1]<=10 for q in t for v in q))
    def test_vertical_only_rejected(self):
        with self.assertRaises(ValueError):m.clean([(0,0,0),(0,0,1)])
    def test_duplicate_points(self):
        self.assertEqual(len(m.clean([(0,0,0),(0,0,0),(1,0,0)])),2)
    def test_polygon_with_hole(self):
        outer=[(0,0,0),(10,0,0),(10,10,0),(0,10,0)]
        hole=[(3,3,0),(7,3,0),(7,7,0),(3,7,0)]
        t=m.polygon_tris([outer,hole],0)
        self.assertAlmostEqual(sum(m.area(*a)/2 for a in t),84)
        self.assertFalse(any(m.within_xy((5,5,0),a) for a in t))
    def test_concave_polygon(self):
        p=[(0,0,0),(5,0,0),(5,2,0),(2,2,0),(2,5,0),(0,5,0)]
        self.assertAlmostEqual(sum(m.area(*t)/2 for t in m.polygon_tris([p])),16)
    def test_road_overlap(self):
        idx=m.RoadIndex();idx.add(((0,0,0),(10,0,0),(0,10,0)))
        self.assertTrue(idx.hits(((1,1,0),(2,1,0),(1,2,0))))
        self.assertFalse(idx.hits(((9,9,0),(10,9,0),(9,10,0))))
        self.assertFalse(idx.ground_clear(1,1,.3))
    def test_grade_no_snap(self):
        idx=m.RoadIndex()
        for h in (0,6.5,13):
            for t in m.strip([(0,0,h),(10,0,h)],4):idx.add(t)
        self.assertEqual(sorted(set(idx.heights(5,0))),[0,6.5,13])
        self.assertIsNone(replay.near_height(idx,(5,0,3)))
        self.assertAlmostEqual(replay.near_height(idx,(5,0,13))[0],0)
    def test_pose_bounded_edge_tolerance(self):
        idx=m.RoadIndex()
        for t in m.strip([(0,0,0),(10,0,0)],2):idx.add(t)
        self.assertIsNotNone(replay.near_height(idx,(5,1.1,0)))
        self.assertIsNone(replay.near_height(idx,(5,1.8,0)))
    def test_terrain_piecewise_and_drape(self):
        t=build.Terrain(0,0,10,np.array([[0.,1.],[2.,8.]]))
        self.assertAlmostEqual(t.height(8,2),2.2)
        self.assertAlmostEqual(t.height(2,8),2.8)
        p=((1,1,0),(9,1,0),(1,9,0));rows=list(build.drape(p,t))
        self.assertAlmostEqual(sum(m.area(*a)/2 for a in rows),32)
        for tri in rows:
            for x,y,z in tri:self.assertAlmostEqual(z,t.height(x,y)+.025)
    def test_source_ring_assembly(self):
        ways={"a":{"nodes":["1","2","3"]},"b":{"nodes":["1","4","3"]}}
        self.assertEqual(build.assemble_rings(["a","b"],ways),[["1","2","3","4","1"]])
        self.assertIsNone(build.assemble_rings(["a"],ways))
    def test_building_height_provenance(self):
        self.assertEqual(build.height({"height":"12 m"}),(12.,"SOURCE_TAG"))
        self.assertEqual(build.height({"building:levels":"2"}),(6.2,"MODELED_FROM_LEVELS"))
        self.assertEqual(build.height({"building":"house"})[1],"MODELED_DEFAULT")
    def test_coordinate_roundtrip(self):
        r=ref();self.assertLess(r.check()["max_roundtrip_error_m"],.01)
        a=r.point((50,100,0));b=r.point((50,100,13))
        self.assertAlmostEqual(math.dist(a,b),13,places=5)
    def test_binary_tile_integrity(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);w=m.Tiles(ref(),p/"tiles")
            w.extend("roads",m.strip([(0,0,0),(10,0,0)],3.2));rows=w.write()
            self.assertEqual(sum(r["triangles"] for r in rows),2)
            for row in rows:pipeline.check_tile(p/row["path"],row)
            f=p/rows[0]["path"];f.write_bytes(f.read_bytes()[:-1])
            with self.assertRaises(ValueError):pipeline.check_tile(f,rows[0])
    def test_full_road_fixture(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);lanes=[]
            for i,z in enumerate((0,6.5,13)):
                lanes.append({"id":str(i),"edge":str(i),"index":0,"shape_xyz_m":[(0,i*10,z),(50,i*10,z),(80,i*10+10,z)],"width_m":3.2,"internal":False})
            lanes.append({"id":":1_0","edge":":1","index":0,"shape_xyz_m":[(80,10,0),(81,10,0)],"width_m":3.2,"internal":True})
            data={"lanes":lanes,"junctions":[{"id":"j","xyz_m":[80,10,0],"shape_xyz_m":[[78,8,0],[84,8,0],[84,12,0],[78,12,0]]}],"connections":[{"from":"0","fromLane":"0","tl":"T","linkIndex":"0"}]}
            report=build.build_roads(data,ref(),p)
            self.assertEqual(report["lane_surfaces"],4);self.assertEqual(report["internal_lane_surfaces"],1)
            self.assertGreater(report["triangles"]["structures"],0)
            self.assertEqual(len(model.load(p/"signal_heads.json")),1)
            idx=build.load_index(p/"road_triangles.npy")
            self.assertIn(6.5,idx.heights(10,10))
    def test_height_not_changed_by_tile(self):
        r=ref();p=(100,100,6.5);q=r.geographic(p)
        self.assertAlmostEqual(q[2],6.5)
        self.assertLess(math.dist(r.xy(*q[:2]),p[:2]),.01)
    def test_terrain_road_adaptation_fixture(self):
        import rasterio
        from rasterio.transform import from_bounds
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);r=ref();ll=r.ll(np.array([-200.,400.]),np.array([-200.,400.]))
            left,right=sorted(ll[0]);bottom,top=sorted(ll[1])
            dem=p/"dem.tif"
            with rasterio.open(dem,"w",driver="GTiff",width=40,height=40,count=1,dtype="float32",crs="EPSG:4326",transform=from_bounds(left-.001,bottom-.001,right+.001,top+.001,40,40)) as ds:ds.write(np.full((40,40),23,dtype="f4"),1)
            arr=np.asarray(m.strip([(20,20,-3),(120,120,-3)],3.2),dtype="<f4");np.save(p/"r.npy",arr)
            out=p/"out";out.mkdir();d=build.build_terrain(r,[dem],p/"r.npy",out)
            t=build.Terrain.load(out/"terrain.npz")
            self.assertGreater(d["road_constrained_samples"],0)
            self.assertLessEqual(t.height(60,60),-3.19)

    def test_environment_excludes_road_conflicting_building(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);r=ref()
            road=np.asarray(m.strip([(0,20,0),(100,20,0)],4),dtype="<f4");np.save(p/"r.npy",road)
            build.Terrain(-32,-32,32,np.zeros((10,10))).save(p/"terrain.npz")
            nodes={};ways=[]
            for wid,poly in (("1",[(10,19),(20,19),(20,25),(10,25)]),("2",[(35,40),(45,40),(45,50),(35,50)])):
                ids=[]
                for i,(x,y) in enumerate(poly):
                    nid=wid+str(i);lon,lat=r.ll(x,y);nodes[nid]={"lon":float(lon),"lat":float(lat),"tags":{}};ids.append(nid)
                ways.append({"id":wid,"tags":{"building":"house"},"nodes":ids+[ids[0]]})
            out=p/"scene";out.mkdir()
            report=build.build_environment({"nodes":nodes,"scene_ways":ways,"scene_relations":[]},r,p/"r.npy",p/"terrain.npz",out)
            self.assertEqual(report["buildings"],1)
            self.assertEqual(report["buildings_conflict_omitted"],1)
    def test_preview_server_only_allowed_roots(self):
        from maps.urban_scene import server
        import urllib.request,urllib.error,threading
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);front=root/"apps/urban-simulator/frontend"
            for p in (front/"public/map-preview",front/"public/assets",front/"node_modules/cesium/Build/Cesium",root/"scene"):
                p.mkdir(parents=True,exist_ok=True)
            (front/"node_modules/cesium/Build/Cesium/Cesium.js").write_text("fixture")
            (front/"public/map-preview/index.html").write_text("preview")
            (root/"secret.txt").write_text("secret")
            srv=server.make_server(root,root/"scene");thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
            base=f"http://127.0.0.1:{srv.server_port}"
            try:
                with urllib.request.urlopen(base+"/",timeout=5) as r:self.assertEqual(r.read(),b"preview")
                with self.assertRaises(urllib.error.HTTPError):urllib.request.urlopen(base+"/scene/%2e%2e/secret.txt",timeout=5)
            finally:srv.shutdown();srv.server_close();thread.join(timeout=5)

class RecoveryTests(unittest.TestCase):
    def test_identical_triangles_not_overdrawn(self):
        from maps.urban_scene.surface import Surface
        a=((0.,0.,0.),(10.,0.,0.),(0.,10.,0.))
        s=Surface();self.assertEqual(len(s.add(a)),1);self.assertEqual(s.add(a),[])
        self.assertAlmostEqual(s.stats["removed_overlap_area_m2"],50)
    def test_partial_overlap_union_area(self):
        from maps.urban_scene.surface import Surface, polygon_area
        s=Surface()
        for t in m.strip([(0,0,0),(10,0,0)],4)+m.strip([(5,0,0),(15,0,0)],4):s.add(t)
        self.assertAlmostEqual(sum(polygon_area(t) for t in s.index.triangles),60,places=5)
        self.assertTrue(all(s.index.heights(x,0) for x in range(16)))
    def test_grade_separation_not_union(self):
        from maps.urban_scene.surface import Surface
        s=Surface()
        for z in (0,6.5,13):
            for t in m.strip([(0,0,z),(10,0,z)],4):s.add(t)
        self.assertEqual(sorted(set(s.index.heights(5,0))),[0,6.5,13])
    def test_sloping_surfaces_preserve_native_z(self):
        from maps.urban_scene.surface import Surface
        s=Surface()
        for t in m.strip([(0,0,0),(10,0,1)],4)+m.strip([(5,0,.5),(15,0,1.5)],4):s.add(t)
        for x in range(16):
            self.assertTrue(any(abs(h-x/10)<1e-6 for h in s.index.heights(x,0)))
    def test_building_partial_clip(self):
        from maps.urban_scene.surface import clip_building,polygon_area,clipped_prism
        idx=m.RoadIndex()
        for t in m.strip([(0,0,0),(20,0,0)],2):idx.add(t)
        t=m.polygon_tris([[(2,.5,0),(12,.5,0),(12,5.5,0),(2,5.5,0)]],0)
        clipped,loss=clip_building(t,idx,-.1,6.)
        self.assertAlmostEqual(loss,.1,places=5)
        self.assertAlmostEqual(sum(polygon_area(q) for q in clipped),45.)
        self.assertTrue(list(clipped_prism(clipped,-.1,6.)))
    def test_building_under_high_deck_not_xy_conflict(self):
        from maps.urban_scene.surface import clip_building
        idx=m.RoadIndex()
        for t in m.strip([(0,0,13),(20,0,13)],4):idx.add(t)
        t=m.polygon_tris([[(2,-1,0),(12,-1,0),(12,1,0),(2,1,0)]],0)
        _,loss=clip_building(t,idx,0,3)
        self.assertEqual(loss,0.)

    def test_shared_cross_sections_on_gentle_bend(self):
        from maps.urban_scene.surface import lane_strip
        p=[(0.,0.,0.),(10.,0.,1.),(20.,5.,2.)]
        tris=lane_strip(p,3.2)
        self.assertEqual(len(tris),8)
        for a,b in zip(p,p[1:]):
            q=build.mix(a,b,.5)
            self.assertTrue(any(m.within_xy(q,t) and abs(m.z_at(q,t)-q[2])<.001 for t in tris))
        self.assertEqual(len({v for t in tris[:4] for v in t}&{v for t in tris[4:] for v in t}),3)

    def test_small_triangle_coverage_threshold_consistent(self):
        tri=((0.,0.,0.),(.0002,0.,0.),(0.,.0002,0.))
        self.assertTrue(m.within_xy((.00005,.00005,0.),tri))
        self.assertFalse(m.within_xy((.0003,.0003,0.),tri))

    def test_native_segment_repair_emits_covered_surface(self):
        from maps.urban_scene import surface
        assembly=surface.Surface()
        l={"id":":fixture","internal":True,"width_m":3.2,"shape_xyz_m":[(0.,0.,0.),(.01,0.,0.),(.012,.002,0.)]}
        q=surface.lane_samples(l)[0]
        self.assertFalse(assembly.index.heights(*q[:2]))
        self.assertTrue(surface.repair_source_segment(l,q,assembly))
        self.assertTrue(any(abs(h-q[2])<=.15 for h in assembly.index.heights(*q[:2])))

    def test_miter_short_segments_have_native_coverage(self):
        from maps.urban_scene import surface
        for p in ([(0,0,0),(.02,0,0),(.03,.006,0),(2,.9,0)],
                  [(0,0,0),(.01,.001,.001),(.012,.02,.003),(2,2,.2)]):
            tris=surface.lane_strip(p,3.2)
            for a,b in zip(p,p[1:]):
                q=build.mix(a,b,.5)
                self.assertTrue(any(m.within_xy(q,t) and abs(m.z_at(q,t)-q[2])<=.015 for t in tris))

    def test_repair_does_not_bridge_different_decks(self):
        from maps.urban_scene import surface
        s=surface.Surface()
        for tri in m.strip([(0,0,6.5),(10,0,6.5)],3.2):s.add(tri)
        l={"id":":lower","internal":True,"width_m":3.2,"shape_xyz_m":[(0,0,0),(10,0,0)]}
        q=surface.lane_samples(l)[0]
        surface.repair_source_segment(l,q,s)
        self.assertEqual(sorted(set(s.index.heights(*q[:2]))),[0.,6.5])

    def test_containment_fast_path_keeps_area(self):
        from maps.urban_scene import surface
        s=surface.Surface()
        a=((0.,0.,0.),(10.,0.,0.),(0.,10.,0.))
        b=((1.,1.,0.),(2.,1.,0.),(1.,2.,0.))
        s.add(a)
        self.assertEqual(s.add(b),[])
        self.assertEqual(s.stats["fast_containment"],1)
        self.assertAlmostEqual(sum(surface.polygon_area(t) for t in s.index.triangles),50.)


class MicroscopicConnectorTests(unittest.TestCase):
    # Coordinates recovered from failed run 20261213T100247687324Z.
    def lane(self,z=0.):
        return {"id":":6570776178_0_1","edge":":6570776178_0","index":1,
                "internal":True,"width_m":3.2,
                "shape_xyz_m":[[4310.201788,7006.743146,z],[4310.20181,7006.743148,z]]}
    def slit(self,assembly,q):
        # Synthetic coplanar neighbours, not claimed to be the actual M01 ones.
        # A 40 um square at the connector center is below polygon area EPS.
        x,y,z=q;h=2e-5;r=2.
        for x0,y0,x1,y1 in ((x-r,y-r,x-h,y+r),(x+h,y-r,x+r,y+r),
                            (x-h,y-r,x+h,y-h),(x-h,y+h,x+h,y+r)):
            # The very thin top/bottom rectangles are still valid triangles.
            a,b,c,d=(x0,y0,z),(x1,y0,z),(x1,y1,z),(x0,y1,z)
            for t in (m.oriented(a,b,c),m.oriented(a,c,d)):
                if t:assembly.add(t)
    def test_reported_connector_repairs_subresolution_slit(self):
        from maps.urban_scene import surface
        l=self.lane();q=surface.lane_samples(l)[0]
        assembly=surface.Surface();self.slit(assembly,q)
        self.assertFalse(assembly.index.heights(*q[:2]))
        emitted=surface.repair_source_segment(l,q,assembly)
        self.assertTrue(emitted)
        self.assertTrue(any(abs(h-q[2])<=.15 for h in assembly.index.heights(*q[:2])))
        # The recovery emits actual, renderable triangles, not an invisible mask.
        with tempfile.TemporaryDirectory() as d:
            writer=m.Tiles(ref(),Path(d)/"tiles")
            self.assertTrue(any(writer.add("roads",t) for t in emitted))
            rows=writer.write()
            self.assertGreater(sum(r["triangles"] for r in rows),0)
    def test_reported_connector_classified_and_rendered(self):
        l=self.lane()
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            report=build.build_roads({"lanes":[l],"junctions":[],"connections":[]},ref(),p)
            self.assertIn(l["id"],report["modeled_degenerate_internal_caps"])
            self.assertEqual(report["lane_surfaces"],1)
            idx=build.load_index(p/"road_triangles.npy")
            q=build.mix(*l["shape_xyz_m"],.5)
            self.assertTrue(any(abs(h-q[2])<=.15 for h in idx.heights(*q[:2])))
    def test_micro_connector_preserves_upper_deck(self):
        from maps.urban_scene import surface
        l=self.lane(6.5);q=surface.lane_samples(l)[0]
        a=surface.Surface()
        for t in m.strip([(q[0]-2,q[1],0),(q[0]+2,q[1],0)],3.2):a.add(t)
        surface.repair_source_segment(l,q,a)
        self.assertEqual(sorted(set(round(h,4) for h in a.index.heights(*q[:2]))),[0.,6.5])
    def test_normal_lane_not_collapsed(self):
        from maps.urban_scene import surface
        self.assertFalse(surface.is_point_connector({"internal":False},[(0,0,0),(.00002,0,0)]))
        self.assertFalse(surface.is_point_connector({"internal":True},[(0,0,0),(.01,0,0)]))
        self.assertFalse(surface.is_point_connector({"internal":True},[(0,0,0),(10,0,0),(0,0,0)]))
        self.assertTrue(surface.is_point_connector({"internal":True},[(0,0,0)]))
        self.assertTrue(surface.is_point_connector(self.lane(),m.clean(self.lane()["shape_xyz_m"])))
