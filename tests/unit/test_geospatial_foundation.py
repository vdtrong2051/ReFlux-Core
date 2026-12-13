import copy, io, json, math, tempfile, unittest
from pathlib import Path
from shared.foundation.validation import ValidationError, decode
from shared.foundation.configuration import EngineConfig
from shared.foundation.session import SessionContext, validate_envelope
from shared.foundation.logging_utils import make_logger
from shared.geospatial.coordinates import GeoReference, sumo_heading_to_godot_yaw
from shared.geospatial.map_model import MapDefinition
from shared.geospatial.spatial import LaneSpatialIndex
from shared.geospatial.geometry import Polyline

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "shared/fixtures/c2_crossing.json"


class Coordinates(unittest.TestCase):
    def test_roundtrip(self):
        g = GeoReference("LOCAL_METRIC", (-100, 200), (20, -40, 3))
        for p in ((0, 0, 0), (-10, 10, -4), (5000, 2000, 30)):
            self.assertEqual(g.godot_to_sumo(g.sumo_to_godot(p)), p)
            self.assertEqual(g.sumo_to_projected(g.projected_to_sumo(p)), p)

    def test_axes(self):
        g = GeoReference("LOCAL_METRIC", (500, 500), (10, 20, 30))
        self.assertEqual(g.sumo_to_godot((11, 22, 33)), (1, 3, -2))

    def test_heading(self):
        for deg, expected in [
            (0, (0, -1)),
            (90, (1, 0)),
            (180, (0, 1)),
            (270, (-1, 0)),
            (360, (0, -1)),
        ]:
            y = sumo_heading_to_godot_yaw(deg)
            self.assertAlmostEqual(-math.sin(y), expected[0])
            self.assertAlmostEqual(-math.cos(y), expected[1])

    def test_invalid(self):
        for v in (True, float("nan"), float("inf"), "3"):
            with self.assertRaises(ValidationError):
                GeoReference("X", (0, 0), (v, 0, 0))

    def test_projection_boundary(self):
        class FakeProjection:
            crs = "TEST_ONLY"

            def forward(self, lon, lat):
                return lon * 100, lat * 200

            def inverse(self, x, y):
                return x / 100, y / 200

        g = GeoReference("TEST_ONLY", (20, -40), (0, 0, 0))
        self.assertEqual(g.geographic_to_sumo(10, 20, 5, FakeProjection()), (1020, 3960, 5))
        self.assertEqual(g.sumo_to_geographic((1020, 3960, 5), FakeProjection()), (10, 20, 5))
        with self.assertRaises(ValidationError):
            GeoReference("LOCAL_METRIC", (0, 0), (0, 0, 0)).geographic_to_sumo(
                10, 20, 5, FakeProjection()
            )
        with self.assertRaises(ValidationError):
            g.geographic_to_sumo(181, 20, 5, FakeProjection())


class MapTests(unittest.TestCase):
    def setUp(self):
        self.data = decode(FIX.read_bytes())
        self.m = MapDefinition(self.data)

    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "map.json"
            self.m.save(p)
            n = MapDefinition.load(p)
            self.assertEqual(n.canonical_json(), self.m.canonical_json())
            self.assertEqual(n.content_hash(), self.m.content_hash())

    def test_order(self):
        self.data["lanes"].reverse()
        self.data["roads"].reverse()
        self.assertEqual(MapDefinition(self.data).content_hash(), self.m.content_hash())

    def test_immutable(self):
        self.data["lanes"][0]["geometry"][0][0] = 999
        self.assertEqual(self.m.lane_index["ground_0"].geometry.points[0], (-100, 0, 0))
        with self.assertRaises(TypeError):
            self.m.lane_index["new"] = None

    def test_crossing(self):
        self.assertEqual(self.m.lane_successors("ground_0"), ())
        self.assertEqual(self.m.lane_successors("bridge_0"), ())
        self.assertEqual(self.m.lane_index["ground_0"].geometry.sample(100), (0, 0, 0))
        self.assertEqual(self.m.lane_index["bridge_0"].geometry.sample(100), (0, 0, 6))

    def test_slope(self):
        p = self.m.lane_index["ramp_0"].geometry
        self.assertEqual(p.sample(20), (-100, -80, 1.5))
        self.assertEqual(p.sample(60), (-100, -40, 4.5))
        self.assertEqual(p.sample(80), (-100, -20, 6))
        with self.assertRaises(ValidationError):
            p.sample(81)

    def test_duplicate_id(self):
        self.data["lanes"].append(copy.deepcopy(self.data["lanes"][0]))
        with self.assertRaises(ValidationError):
            MapDefinition(self.data)

    def test_bad_reference(self):
        self.data["lanes"][0]["road_id"] = "missing"
        with self.assertRaises(ValidationError):
            MapDefinition(self.data)

    def test_bad_connection(self):
        self.data["connections"] = [
            {"from_lane": "ground_0", "to_lane": "missing", "via_lane": None}
        ]
        with self.assertRaises(ValidationError):
            MapDefinition(self.data)

    def test_explicit_connection(self):
        self.data["connections"] = [
            {"from_lane": "ground_0", "to_lane": "bridge_0", "via_lane": None}
        ]
        self.assertEqual(MapDefinition(self.data).lane_successors("ground_0"), ("bridge_0",))

    def test_invalid_geometry(self):
        for p in (((0, 0, 0), (0, 0, 6)), ((0, 0, 0),), ((0, 0, 0), (1, float("nan"), 2))):
            with self.assertRaises(ValidationError):
                Polyline(p)

    def test_invalid_scalar(self):
        for field, value in [("width_m", 0), ("speed_limit_mps", True), ("sumo_length_m", -1)]:
            d = copy.deepcopy(self.data)
            d["lanes"][0][field] = value
            with self.assertRaises(ValidationError):
                MapDefinition(d)

    def test_bad_schema(self):
        for v in (2, True, "1"):
            d = copy.deepcopy(self.data)
            d["schema_version"] = v
            with self.assertRaises(ValidationError):
                MapDefinition(d)
        self.data["extra"] = 1
        with self.assertRaises(ValidationError):
            MapDefinition(self.data)

    def test_duplicate_json(self):
        with self.assertRaises(ValidationError):
            decode('{"x":1,"x":2}')
        with self.assertRaises(ValidationError):
            decode('{"x":NaN}')

    def test_building(self):
        self.data["buildings"][0]["footprint"] = [[0, 0], [1, 1], [2, 2]]
        with self.assertRaises(ValidationError):
            MapDefinition(self.data)

    def test_device(self):
        self.data["devices"][0]["lane_id"] = "missing"
        with self.assertRaises(ValidationError):
            MapDefinition(self.data)


class Spatial(unittest.TestCase):
    def setUp(self):
        self.idx = LaneSpatialIndex(MapDefinition.load(FIX), 25)

    def test_overlap(self):
        self.assertEqual(self.idx.query((-1, -1, -1), (1, 1, 7)), ("bridge_0", "ground_0"))

    def test_elevation(self):
        self.assertEqual(self.idx.query((-1, -1, -1), (1, 1, 1)), ("ground_0",))
        self.assertEqual(self.idx.query((-1, -1, 5), (1, 1, 7)), ("bridge_0",))

    def test_negative_cells(self):
        self.assertEqual(self.idx.cell_for((-0.1, -25.1, 0)), (-1, -2))

    def test_boundary_and_width(self):
        self.assertEqual(self.idx.query((50, 1.7, 0), (51, 1.75, 0)), ("ground_0",))

    def test_no_hit(self):
        self.assertEqual(self.idx.query((300, 300, 0), (310, 310, 10)), ())

    def test_invalid_query(self):
        with self.assertRaises(ValidationError):
            self.idx.query((2, 0, 0), (1, 1, 1))
        with self.assertRaises(ValidationError):
            self.idx.query((-1e8, -1e8, 0), (1e8, 1e8, 1))

    def test_budget(self):
        with self.assertRaises(ValidationError):
            LaneSpatialIndex(MapDefinition.load(FIX), 1, 10)


class Foundation(unittest.TestCase):
    def test_session(self):
        s = SessionContext.new("map", "r1")
        t = s.at_tick(20)
        self.assertEqual(t.simulation_ms, 2000)
        self.assertEqual(t.run_id, s.run_id)
        self.assertNotEqual(t.reset().run_id, t.run_id)
        self.assertEqual(t.reset().tick, 0)
        with self.assertRaises(ValidationError):
            t.at_tick(19)

    def test_envelope(self):
        d = {
            "schema_version": 1,
            "message_id": "m1",
            "kind": "telemetry",
            "sender": "sim",
            "target": "cc",
            "run_id": "r1",
            "seq": 1,
            "simulation_ms": 100,
            "wall_utc": "2026-11-30T12:00:00Z",
            "payload": {"x": 1},
        }
        out = validate_envelope(d)
        d["payload"]["x"] = 2
        self.assertEqual(out["payload"]["x"], 1)
        d["seq"] = True
        with self.assertRaises(ValidationError):
            validate_envelope(d)

    def test_log(self):
        stream = io.StringIO()
        make_logger("test", stream).info("ready")
        self.assertEqual(json.loads(stream.getvalue())["message"], "ready")

    def test_config(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            godot = root / "godot_console.exe"
            godot.touch()
            (root / "godot.exe").touch()
            (root / "bin").mkdir()
            (root / "bin/sumo.exe").touch()
            (root / "tools/traci").mkdir(parents=True)
            (root / "tools/traci/__init__.py").touch()
            config = json.loads((ROOT / "config/engine.example.json").read_text())
            p = root / "config.json"
            p.write_text(json.dumps(config))
            cfg = EngineConfig.load(p, {"REFLUX_GODOT_CONSOLE": str(godot), "SUMO_HOME": str(root)})
            self.assertEqual(cfg.engine_paths()["godot"], godot)
            (root / "godot.exe").unlink()
            with self.assertRaises(ValidationError):
                cfg.engine_paths()
            config["host"] = "0.0.0.0"
            p.write_text(json.dumps(config))
            with self.assertRaises(ValidationError):
                EngineConfig.load(p, {"REFLUX_GODOT_CONSOLE": str(godot), "SUMO_HOME": str(root)})


if __name__ == "__main__":
    unittest.main()
