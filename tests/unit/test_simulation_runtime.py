import unittest, sys, tempfile, json, threading
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps/urban-simulator/backend"))
from core.traffic.model import EngineState, Snapshot, VehicleState
from core.traffic.runtime import SimulationRuntime, RuntimeStatus
from core.traffic.scenario import Scenario
from core.traffic.sumo_adapter import SubscriptionManager


class FakeEngine:
    def __init__(self, s):
        self.t = 0
        self.s = s
        self.closed = False
        self.wrong = False
        self.broken = False

    def open(self):
        return EngineState(0, (), ())

    def step(self):
        if self.broken:
            raise ValueError("injected failure")
        self.t += self.s.step_ms
        return EngineState(self.t + int(self.wrong), (), ())

    def close(self):
        self.closed = True


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.s = SimpleNamespace(map_id="map", map_revision="v1", step_ms=100)
        self.engines = []

        def factory(s):
            e = FakeEngine(s)
            self.engines.append(e)
            return e

        self.r = SimulationRuntime(self.s, factory)

    def tearDown(self):
        self.r.stop()

    def test_start(self):
        self.assertEqual(self.r.start().session.tick, 0)

    def test_step(self):
        self.r.start()
        self.assertEqual(self.r.step().engine.simulation_ms, 100)

    def test_pause(self):
        self.r.start()
        self.r.pause()
        with self.assertRaises(RuntimeError):
            self.r.step()
        self.assertEqual(self.r.snapshot.session.tick, 0)

    def test_resume(self):
        self.r.start()
        self.r.pause()
        self.r.resume()
        self.assertEqual(self.r.step().session.tick, 1)

    def test_reset(self):
        first = self.r.start()
        self.r.step()
        second = self.r.reset()
        self.assertNotEqual(first.session.run_id, second.session.run_id)
        self.assertTrue(self.engines[0].closed)
        self.assertEqual(second.session.tick, 0)

    def test_stop(self):
        self.r.start()
        self.r.stop()
        self.assertTrue(self.engines[0].closed)
        self.assertEqual(self.r.status, RuntimeStatus.STOPPED)

    def test_step_before_start(self):
        with self.assertRaises(RuntimeError):
            self.r.step()

    def test_double_start(self):
        self.r.start()
        with self.assertRaises(RuntimeError):
            self.r.start()

    def test_bad_clock(self):
        self.r.start()
        self.engines[0].wrong = True
        with self.assertRaises(RuntimeError):
            self.r.step()
        self.assertTrue(self.engines[0].closed)
        self.assertEqual(self.r.status, RuntimeStatus.FAILED)

    def test_engine_failure(self):
        self.r.start()
        self.engines[0].broken = True
        with self.assertRaises(ValueError):
            self.r.step()
        self.assertTrue(self.engines[0].closed)

    def test_thread_owner(self):
        self.r.start()
        errors = []

        def worker():
            try:
                self.r.step()
            except RuntimeError as e:
                errors.append(str(e))

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        self.assertEqual(len(errors), 1)
        self.assertEqual(self.r.snapshot.session.tick, 0)

    def test_snapshot_dict(self):
        d = self.r.start().to_dict()
        self.assertEqual(d["schema_version"], 1)
        self.assertEqual(d["simulation_ms"], 0)
        self.assertEqual(d["map_id"], "map")


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "test.sumocfg").write_text("<configuration/>")
        self.data = {
            "schema_version": 1,
            "map_id": "m",
            "map_revision": "v1",
            "config_file": "test.sumocfg",
            "step_ms": 100,
            "seed": 42,
        }

    def tearDown(self):
        self.temp.cleanup()

    def load(self):
        p = self.root / "scenario.json"
        p.write_text(json.dumps(self.data))
        return Scenario.load(p)

    def test_valid(self):
        self.assertEqual(self.load().step_ms, 100)

    def test_missing_file(self):
        self.data["config_file"] = "missing.sumocfg"
        with self.assertRaises(ValueError):
            self.load()

    def test_traversal(self):
        self.data["config_file"] = "../test.sumocfg"
        with self.assertRaises(ValueError):
            self.load()

    def test_invalid_step(self):
        self.data["step_ms"] = 0
        with self.assertRaises(ValueError):
            self.load()

    def test_invalid_seed(self):
        self.data["seed"] = True
        with self.assertRaises(ValueError):
            self.load()


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        self.tc = SimpleNamespace(
            **{
                k: i
                for i, k in enumerate(
                    (
                        "VAR_POSITION3D",
                        "VAR_SPEED",
                        "VAR_ANGLE",
                        "VAR_LANE_ID",
                        "VAR_TYPE",
                        "VAR_LENGTH",
                    )
                )
            }
        )
        self.active = ["a"]
        self.rows = {"a": {0: (1, 2, 3), 1: 4, 2: 90, 3: "lane", 4: "car", 5: 4.5}}
        self.calls = []
        vehicle = SimpleNamespace(
            getIDList=lambda: self.active,
            subscribe=lambda vid, fields: self.calls.append(vid),
            getAllSubscriptionResults=lambda: self.rows,
        )
        self.m = SubscriptionManager(vehicle, self.tc)

    def test_3d_snapshot(self):
        v, missing = self.m.collect()
        self.assertEqual(v[0].position_sumo, (1, 2, 3))
        self.assertFalse(missing)

    def test_no_duplicate_subscribe(self):
        self.m.collect()
        self.m.collect()
        self.assertEqual(self.calls, ["a"])

    def test_arrival_removed(self):
        self.m.collect()
        self.active = []
        self.assertEqual(self.m.collect(), ((), ()))
        self.assertEqual(self.m.subscribed, set())

    def test_new_vehicle(self):
        self.m.collect()
        self.active.append("b")
        self.rows["b"] = self.rows["a"]
        self.assertEqual(len(self.m.collect()[0]), 2)
        self.assertEqual(self.calls, ["a", "b"])

    def test_missing_data(self):
        self.rows = {}
        self.assertEqual(self.m.collect(), ((), ("a",)))

    def test_invalid_sentinel(self):
        self.rows["a"][0] = (-(2**30), 0, 0)
        self.assertEqual(self.m.collect(), ((), ("a",)))
