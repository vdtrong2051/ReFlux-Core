import copy, sys, unittest, xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts import compile_events as e
from scripts import generate_demand as d


class PlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nets = {k: d.Network(ROOT / "scenarios" / v / "r2") for k, v in d.MAPS.items()}

    def load(self, case):
        n = self.nets[e.CASES[case]]
        p = ROOT / "scenarios/_c2_events" / case
        return (
            n,
            d.read(p / "plan.json"),
            d.xml(p / "b0.rou.xml", "routes"),
            d.xml(p / "event.rou.xml", "routes"),
        )

    def test_all_bound_pairs(self):
        for case in e.CASES:
            with self.subTest(case=case):
                n, p, a, b = self.load(case)
                self.assertEqual(e.valid_input(n, case, p, a, b), p["inventory"])
                for arm in ("b0", "event"):
                    s = SimpleNamespace(
                        map_id=n.meta["map_id"],
                        map_revision="r2",
                        seed=d.SEED,
                        step_ms=100,
                        config_file=n.pkg / "simulation.sumocfg",
                        demand_profile=e.profile_name(case, arm),
                    )
                    path, plan, actual = e.resolve(s, ROOT)
                    self.assertEqual(actual, arm)
                    self.assertEqual(d.sha(path), plan["route_sha256"][arm])

    def test_detour_same_od_and_closed_edges(self):
        for case in ("construction", "diff"):
            n, p, a, b = self.load(case)
            self.assertGreater(p["inventory"]["diverted"], 0)
            for v in b.findall("vehicle"):
                if p["start_s"] <= float(v.get("depart")) < p["end_s"]:
                    self.assertFalse(set(p["full_closed_edges"]) & set(e.path(v)))

    def test_mutated_plan_rejected(self):
        n, p, a, b = self.load("urban")
        p["network_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            e.valid_input(n, "urban", p, a, b)

    def test_mutated_departure_rejected(self):
        n, p, a, b = self.load("urban")
        b.find("vehicle").set("depart", "0.1")
        with self.assertRaises(ValueError):
            e.valid_input(n, "urban", p, a, b)

    def test_illegal_profile_rejected(self):
        n, p, a, b = self.load("urban")
        s = SimpleNamespace(demand_profile="c2-../evil-event")
        with self.assertRaises(ValueError):
            e.resolve(s, ROOT)

    def test_highway_measurement_excludes_bottleneck(self):
        n, p, a, b = self.load("highway")
        self.assertGreaterEqual(n.distance(p["queue_corridor"]), 4000)
        self.assertFalse(
            set(e.native_lanes(n, p["queue_corridor"])) & {x["lane_id"] for x in p["actions"]}
        )
        self.assertEqual(p["teleport_wait_s"], -1)
        self.assertEqual(e.contiguous_queue(n, p["queue_corridor"], {}), 0)
        all_lanes = {
            l: float(n.lanes[l].get("length")) for l in e.native_lanes(n, p["queue_corridor"])
        }
        q = e.contiguous_queue(n, p["queue_corridor"], all_lanes)
        self.assertGreater(q, 4000)
        self.assertLessEqual(q, n.distance(p["queue_corridor"]) + 0.1)

    def test_parallel_queues_not_summed(self):
        n, p, a, b = self.load("highway")
        edge = p["queue_corridor"][-1]
        ls = e.native_lanes(n, [edge])
        self.assertGreaterEqual(len(ls), 2)
        self.assertEqual(e.contiguous_queue(n, [edge], {l: 100 for l in ls}), 100)

    def test_nonconnected_queues_not_summed(self):
        n, p, a, b = self.load("highway")
        c = p["queue_corridor"]
        ls = e.native_lanes(n, [c[0], c[-1]])
        self.assertEqual(e.contiguous_queue(n, c, {l: 100 for l in ls}), 100)


class FakeLane:
    def __init__(self):
        self.speed = {"L": 10.0, "C": 15.0}
        self.dis = {"L": [], "C": ["rail"]}
        self.occupancy = 0
        self.failed = False

    def getMaxSpeed(self, l):
        return self.speed[l]

    def getAllowed(self, l):
        return []

    def getDisallowed(self, l):
        return self.dis[l][:]

    def setMaxSpeed(self, l, x):
        self.speed[l] = float(x)

    def setAllowed(self, l, x):
        raise AssertionError("not used in fake")

    def setDisallowed(self, l, x):
        self.dis[l] = list(x)

    def getLastStepVehicleNumber(self, l):
        return self.occupancy


class FakeEngineTests(unittest.TestCase):
    def engine(self, arm="event"):
        lane = FakeLane()
        p = dict(
            case="test",
            start_s=5,
            end_s=30,
            actions=[
                dict(kind="speed_cap", lane_id="L", speed_mps=2.0),
                dict(kind="class_close", lane_id="C", classes=list(e.CLASSES)),
            ],
            diverted_vehicle_ids=[],
            full_closed_edges=[],
        )
        return lane, e.EventEngine(SimpleNamespace(lane=lane), p, arm)

    def test_wait_active_restore(self):
        l, x = self.engine()
        x.advance(4)
        self.assertEqual(x.phase, "WAITING")
        x.advance(5)
        self.assertEqual(x.phase, "ACTIVE")
        self.assertEqual(l.speed["L"], 2)
        self.assertTrue(set(e.CLASSES) <= set(l.dis["C"]))
        x.advance(30)
        self.assertEqual(x.phase, "RESTORED")
        self.assertEqual(l.speed["L"], 10)
        self.assertEqual(l.dis["C"], ["rail"])
        self.assertEqual(len(x.audit), 4)

    def test_occupied_drain(self):
        l, x = self.engine()
        l.occupancy = 1
        x.advance(5)
        self.assertEqual(x.phase, "DRAINING")
        self.assertEqual(l.speed["L"], 10)
        l.occupancy = 0
        x.advance(6)
        self.assertEqual(x.phase, "ACTIVE")
        x.advance(30)
        self.assertEqual(x.phase, "RESTORED")

    def test_occupied_timeout_no_mutation(self):
        l, x = self.engine()
        l.occupancy = 1
        x.advance(5)
        with self.assertRaises(ValueError):
            x.advance(23)
        self.assertEqual(l.speed["L"], 10)
        self.assertEqual(l.dis["C"], ["rail"])

    def test_b0_no_mutation(self):
        l, x = self.engine("b0")
        x.advance(5)
        x.advance(30)
        self.assertEqual(x.phase, "BASELINE")
        self.assertEqual(x.audit, [])
        self.assertEqual(l.speed["L"], 10)

    def test_clock_regression_rejected(self):
        l, x = self.engine()
        x.advance(5)
        with self.assertRaises(ValueError):
            x.advance(4)

    def test_failed_readback_restores_all(self):
        l, x = self.engine()
        original = l.setMaxSpeed
        l.setMaxSpeed = lambda k, v: original(k, 3 if v == 2 else v)
        with self.assertRaises(ValueError):
            x.advance(5)
        self.assertEqual(l.speed["L"], 10)
        self.assertEqual(l.dis["C"], ["rail"])


if __name__ == "__main__":
    unittest.main()
