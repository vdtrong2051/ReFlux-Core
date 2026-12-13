import json, sys, unittest, math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps/urban-simulator/backend"))
from geometry_pipeline.network import read_network
from core.traffic.model import Snapshot, EngineState, VehicleState
from shared.foundation.session import SessionContext
from render_stream.frames import FrameEncoder, LatestFrame


class Frames(unittest.TestCase):
    def setUp(self):
        self.net = read_network(ROOT / "shared/fixtures/c3b_cross.net.xml", "cross", "v1")
        self.enc = FrameEncoder(self.net)
        self.session = SessionContext.new("cross", "v1", 100)
        self.lane = self.net.map.lanes[0].lane_id

    def snap(self, tick=1, heading=0, run=None, vehicles=None):
        v = VehicleState("v1", (10, 20, 3), heading, 5, self.lane, "car", 4.5)
        s = (run or self.session).at_tick(tick)
        return Snapshot(s, EngineState(s.simulation_ms, (v,) if vehicles is None else vehicles, ()))

    def test_axes_north(self):
        row = json.loads(self.enc.encode(self.snap()))["vehicles"][0]
        self.assertEqual(row["front"], [10, 3, -20])
        self.assertEqual(row["centre"], [10, 3, -17.75])
        self.assertAlmostEqual(row["yaw"], 0)

    def test_east(self):
        row = json.loads(self.enc.encode(self.snap(heading=90)))["vehicles"][0]
        self.assertAlmostEqual(row["centre"][0], 7.75)
        self.assertAlmostEqual(row["centre"][2], -20)
        self.assertAlmostEqual(row["yaw"], -math.pi / 2)

    def test_south(self):
        row = json.loads(self.enc.encode(self.snap(heading=180)))["vehicles"][0]
        self.assertAlmostEqual(row["centre"][2], -22.25)

    def test_west(self):
        row = json.loads(self.enc.encode(self.snap(heading=270)))["vehicles"][0]
        self.assertAlmostEqual(row["centre"][0], 12.25)

    def test_hashes(self):
        r = json.loads(self.enc.encode(self.snap(), True))
        self.assertEqual(r["map_hash"], self.net.map.content_hash())
        self.assertEqual(r["geometry_hash"], self.net.geometry_hash())
        self.assertTrue(r["complete"])
        self.assertEqual(r["simulation_ms"], 100)

    def test_stale(self):
        self.enc.encode(self.snap())
        self.assertRaises(ValueError, self.enc.encode, self.snap())

    def test_gap(self):
        self.enc.encode(self.snap())
        self.assertEqual(json.loads(self.enc.encode(self.snap(3)))["tick"], 3)

    def test_run_reset(self):
        self.enc.encode(self.snap())
        other = self.session.reset()
        self.assertRaises(ValueError, self.enc.encode, self.snap(run=other))
        self.enc.encode(self.snap(0, run=other))

    def test_wrong_map(self):
        s = SessionContext.new("other", "v1")
        self.assertRaises(ValueError, self.enc.encode, self.snap(run=s))

    def test_duplicate(self):
        v = self.snap().engine.vehicles[0]
        self.assertRaises(ValueError, self.enc.encode, self.snap(vehicles=(v, v)))

    def test_unknown_lane(self):
        self.assertRaises(
            ValueError,
            self.enc.encode,
            self.snap(vehicles=(VehicleState("a", (0, 0, 0), 0, 0, "no", "car", 4),)),
        )

    def test_empty(self):
        self.assertEqual(json.loads(self.enc.encode(self.snap(vehicles=())))["vehicles"], [])

    def test_nonfinite(self):
        self.assertRaises(
            ValueError,
            self.enc.encode,
            self.snap(
                vehicles=(VehicleState("a", (0, 0, 0), 0, float("nan"), self.lane, "car", 4),)
            ),
        )


class Mail(unittest.TestCase):
    def test_latest_only(self):
        m = LatestFrame()
        m.publish("first")
        m.publish("second")
        self.assertEqual(m.read_after(0), (2, "second"))
        self.assertIsNone(m.read_after(2, 0.001))

    def test_close(self):
        m = LatestFrame()
        m.close()
        self.assertIsNone(m.read_after(0))
        self.assertRaises(RuntimeError, m.publish, "bad")

    def test_final_available_after_close(self):
        m = LatestFrame()
        m.publish("last")
        m.close()
        self.assertEqual(m.read_after(0), (1, "last"))
