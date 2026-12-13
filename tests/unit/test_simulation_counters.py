import sys, unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps/urban-simulator/backend"))
from core.traffic.simulation_counters import SimulationCounters

TC = SimpleNamespace(
    VAR_TIME=1, VAR_DEPARTED_VEHICLES_IDS=2, VAR_ARRIVED_VEHICLES_IDS=3, VAR_MIN_EXPECTED_VEHICLES=4
)


class Sim:
    def __init__(self):
        self.row = {1: 0.0, 2: ["b", "a"], 3: ["c"], 4: 7}
        self.calls = 0

    def subscribe(self, x):
        self.fields = x

    def getSubscriptionResults(self):
        return self.row

    def getTime(self):
        self.calls += 1
        return 0.2

    def getDepartedIDList(self):
        self.calls += 1
        return ["z", "a"]

    def getArrivedIDList(self):
        self.calls += 1
        return ["y"]

    def getMinExpectedNumber(self):
        self.calls += 1
        return 5


class Counters(unittest.TestCase):
    def setUp(self):
        self.sim = Sim()
        self.c = SimulationCounters(self.sim, TC)

    def test_fields(self):
        self.assertEqual(self.sim.fields, (1, 2, 3, 4))

    def test_initial(self):
        self.assertEqual(self.c.collect(True), (0.0, (), (), 7))
        self.assertEqual(self.sim.calls, 0)

    def test_full(self):
        self.assertEqual(self.c.collect(), (0.0, ("a", "b"), ("c",), 7))
        self.assertEqual(self.sim.calls, 0)

    def test_new_step(self):
        self.c.collect()
        self.sim.row = {1: 0.1, 2: [], 3: ["x"], 4: 6}
        self.assertEqual(self.c.collect(), (0.1, (), ("x",), 6))

    def test_missing_fresh_fallback(self):
        self.c.collect()
        self.sim.row = {1: 0.2}
        self.assertEqual(self.c.collect(), (0.2, ("a", "z"), ("y",), 5))
        self.assertEqual(self.sim.calls, 4)
        self.assertEqual(self.c.fallbacks, 1)

    def test_no_result(self):
        self.sim.row = None
        self.assertEqual(self.c.collect(True), (0.2, (), (), 5))
        self.assertEqual(self.sim.calls, 2)
