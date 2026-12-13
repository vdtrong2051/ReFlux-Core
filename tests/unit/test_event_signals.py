import sys, unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend")]
from core.traffic.signal_subscriptions import SignalSubscriptions


class Fake:
    def __init__(self, ids=("b", "a")):
        self.ids = list(ids)
        self.rows = {}
        self.subs = []
        self.gets = 0

    def getIDList(self):
        return self.ids

    def subscribe(self, id, fields):
        self.subs.append((id, fields))

    def getAllSubscriptionResults(self):
        return self.rows

    def getProgram(self, id):
        self.gets += 1
        return "0"

    def getPhase(self, id):
        self.gets += 1
        return 2

    def getRedYellowGreenState(self, id):
        self.gets += 1
        return "rG"


T = SimpleNamespace(TL_CURRENT_PROGRAM=1, TL_CURRENT_PHASE=2, TL_RED_YELLOW_GREEN_STATE=3)


class TLS(unittest.TestCase):
    def test_exact_subscribed_values(self):
        f = Fake()
        s = SignalSubscriptions(f, T)
        f.rows = {"a": {1: "0", 2: 1, 3: "Gr"}, "b": {1: "1", 2: 2, 3: "rG"}}
        x = s.collect()
        self.assertEqual(
            [(i.signal_id, i.program_id, i.phase_index, i.state) for i in x],
            [("a", "0", 1, "Gr"), ("b", "1", 2, "rG")],
        )
        self.assertEqual(f.gets, 0)
        self.assertEqual(len(f.subs), 2)
        f.rows["a"][2] = 3
        self.assertEqual(s.collect()[0].phase_index, 3)

    def test_missing_fallback_is_native(self):
        f = Fake(("a",))
        s = SignalSubscriptions(f, T)
        self.assertEqual(s.collect()[0].state, "rG")
        self.assertEqual(f.gets, 3)

    def test_no_signals(self):
        f = Fake(())
        s = SignalSubscriptions(f, T)
        self.assertEqual(s.collect(), ())
        self.assertEqual(f.subs, [])


if __name__ == "__main__":
    unittest.main()
