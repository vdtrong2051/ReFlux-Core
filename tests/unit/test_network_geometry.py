import json, math, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps/urban-simulator/backend"))
from geometry_pipeline.network import read_network, points
from geometry_pipeline.mesh import (
    build_geometry,
    strip,
    polygon_triangles,
    surface,
    lane_distance,
    cross2,
)
from shared.foundation.validation import ValidationError
from shared.geospatial.coordinates import GeoReference

FIX = ROOT / "shared/fixtures"


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.n = read_network(FIX / "c3b_cross.net.xml", "cross", "v1")
        self.m = self.n.map

    def test_counts(self):
        self.assertEqual(
            (len(self.m.roads), len(self.m.lanes), len(self.m.connections)), (24, 24, 28)
        )

    def test_internal(self):
        self.assertEqual(sum(r.internal for r in self.m.roads), 16)

    def test_via_chain(self):
        self.assertIn(":J_2_0", self.m.lane_successors("N_J_0"))
        self.assertEqual(self.m.lane_successors(":J_2_0"), (":J_12_0",))
        self.assertEqual(self.m.lane_successors(":J_12_0"), ("J_E_0",))

    def test_shape_defaults(self):
        self.assertEqual(points("1,2 3,4,5", 7), [(1.0, 2.0, 7), (3.0, 4.0, 5.0)])

    def test_width_default(self):
        self.assertEqual(self.m.lane_index["W_J_0"].width_m, 3.2)
        self.assertEqual(len(self.n.warnings), 24)

    def test_comment_hash(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "test.xml"
            p.write_bytes((FIX / "c3b_cross.net.xml").read_bytes() + b"<!-- generation time -->")
            n = read_network(p, "cross", "v1")
            self.assertNotEqual(n.raw_sha256, self.n.raw_sha256)
            self.assertEqual(n.geometry_hash(), self.n.geometry_hash())

    def test_unknown_lane(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.xml"
            p.write_text(
                (FIX / "c3b_cross.net.xml").read_text().replace('via=":J_3_0"', 'via=":missing"', 1)
            )
            with self.assertRaises(ValidationError):
                read_network(p, "cross", "v1")

    def test_bad_dimension(self):
        with self.assertRaises(ValidationError):
            points("1,2,3,4")

    def test_nonfinite(self):
        with self.assertRaises(ValidationError):
            points("NaN,2")

    def test_geo_offset(self):
        e = read_network(FIX / "c3b_elevation.net.xml", "e", "v1")
        self.assertEqual(e.map.georeference.net_offset, (100.0, 200.0))
        self.assertEqual(e.map.georeference.sumo_to_godot((0, 40, 6)), (0, 6, -40))

    def test_elevation_connectivity(self):
        e = read_network(FIX / "c3b_elevation.net.xml", "e", "v1")
        self.assertEqual(e.map.lane_successors("ground_0"), ())
        self.assertEqual(e.map.lane_successors("bridge_0"), ("ramp_0",))
        self.assertEqual(e.map.lane_index["ramp_0"].geometry.points[1], (0.0, 60.0, 3.0))


class MeshTests(unittest.TestCase):
    def test_cross_counts(self):
        n = read_network(FIX / "c3b_cross.net.xml", "cross", "v1")
        g = build_geometry(n)
        self.assertEqual(len(g["surfaces"]), 9)
        self.assertEqual(sum(len(s["vertices"]) // 3 for s in g["surfaces"]), 38)
        self.assertEqual(set(g["skipped_degenerate_junctions"]), {"E", "N", "S", "W"})

    def test_no_internal_asphalt(self):
        g = build_geometry(read_network(FIX / "c3b_cross.net.xml", "cross", "v1"))
        self.assertFalse(any(s["id"].startswith(":") for s in g["surfaces"]))

    def test_width(self):
        t = strip([(0, 0, 0), (10, 0, 0)], 4)
        self.assertEqual(len(t), 2)
        self.assertEqual({p[1] for tri in t for p in tri}, {-2.0, 2.0})

    def test_curve(self):
        t = strip([(0, 0, 0), (10, 0, 1), (20, 10, 2)], 3.2)
        self.assertEqual(len(t), 4)
        self.assertEqual({p[2] for tri in t for p in tri}, {0, 1, 2})

    def test_reversal(self):
        with self.assertRaises(ValidationError):
            strip([(0, 0, 0), (10, 0, 0), (0, 0, 0)], 3)

    def test_concave_polygon(self):
        p = [(0, 0, 0), (4, 0, 0), (4, 4, 0), (2, 2, 0), (0, 4, 0)]
        t = polygon_triangles(p)
        self.assertEqual(len(t), 3)
        self.assertAlmostEqual(sum(abs(cross2(*a)) / 2 for a in t), 12)

    def test_reverse_polygon(self):
        p = [(0, 0, 0), (4, 0, 0), (4, 4, 0), (0, 4, 0)]
        self.assertEqual(len(polygon_triangles(p[::-1])), 2)

    def test_degenerate_polygon(self):
        self.assertEqual(polygon_triangles([(0, 0, 0), (1, 0, 0), (0, 0, 0)]), [])

    def test_winding_normal(self):
        s = surface(
            "lane",
            "l",
            strip([(0, 0, 0), (10, 0, 2)], 4),
            GeoReference("LOCAL_METRIC", (0, 0), (0, 0, 0)),
        )
        for n in s["normals"]:
            self.assertGreater(n[1], 0)
            self.assertAlmostEqual(math.dist(n, (0, 0, 0)), 1)
        for a, b, c in zip(s["vertices"][::3], s["vertices"][1::3], s["vertices"][2::3]):
            self.assertLess((b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]), 0)

    def test_grade(self):
        g = build_geometry(read_network(FIX / "c3b_elevation.net.xml", "e", "v1"))
        v = {s["id"]: {p[1] for p in s["vertices"]} for s in g["surfaces"]}
        self.assertEqual(v["bridge_0"], {6.0})
        self.assertEqual(v["ground_0"], {0.0})
        self.assertEqual(v["ramp_0"], {0.0, 3.0, 6.0})

    def test_distance_3d(self):
        self.assertAlmostEqual(lane_distance((0, 0, 6), [(-5, 0, 0), (5, 0, 0)]), 6.0)

    def test_distance_clamped(self):
        self.assertAlmostEqual(lane_distance((12, 0, 0), [(0, 0, 0), (10, 0, 0)]), 2.0)


class BoundsRegressionTests(unittest.TestCase):
    def setUp(self):
        from scripts.verify_c3b_live import validate_bounds

        self.validate = validate_bounds
        self.geom = build_geometry(read_network(FIX / "c3b_elevation.net.xml", "e", "v1"))

    def test_padded_elevation_aabb(self):
        r = self.validate(
            self.geom, {"bounds_size": [80.0, 6.00001001358032, 120.0]}, elevation=True
        )
        self.assertEqual(r["geometry_span_m"], [80.0, 6.0, 120.0])

    def test_flat_aabb_padding(self):
        g = build_geometry(read_network(FIX / "c3b_cross.net.xml", "cross", "v1"))
        self.validate(g, {"bounds_size": [260.0, 0.00000999999974737875, 260.0]})

    def test_wrong_elevation_rejected(self):
        with self.assertRaises(AssertionError):
            self.validate(self.geom, {"bounds_size": [80.0, 5.999, 120.0]}, elevation=True)

    def test_wrong_source_rejected(self):
        g = build_geometry(read_network(FIX / "c3b_cross.net.xml", "cross", "v1"))
        with self.assertRaises(AssertionError):
            self.validate(g, {"bounds_size": [260.0, 0.0, 260.0]}, elevation=True)

    def test_wrong_horizontal_extent_rejected(self):
        with self.assertRaises(AssertionError):
            self.validate(self.geom, {"bounds_size": [79.999, 6.0, 120.0]}, elevation=True)

    def test_invalid_aabb_rejected(self):
        for actual in ([80.0, float("nan"), 120.0], [80.0, -6.0, 120.0], [80.0, 6.0]):
            with self.subTest(actual=actual), self.assertRaises(ValueError):
                self.validate(self.geom, {"bounds_size": actual}, elevation=True)
