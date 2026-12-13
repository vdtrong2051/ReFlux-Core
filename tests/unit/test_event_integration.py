import sys, unittest, json
from pathlib import Path
from dataclasses import replace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
]
from scripts import compile_events as e
from scripts.generate_demand import extend_profiles
from geometry_pipeline.map_packages import extend_catalog, verify_selected_package
from simulator_ui.controller import WorkspaceController
from cc_backend.telemetry import ReadModel


class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = extend_catalog({})
        cls.catalog = e.extend_events(extend_profiles(cls.base.copy()))

    def test_event_profiles_reuse_base_map(self):
        for case, k in e.CASES.items():
            if case == "demo":
                continue
            for arm in ("b0", "event"):
                s, n = self.catalog[k + "-" + e.profile_name(case, arm)]
                self.assertIs(n, self.base[k][1])
                self.assertEqual(replace(s, demand_profile=None), self.base[k][0])
                verify_selected_package(s, n)
                e.resolve(s)

    def test_catalog_label_and_map_identity(self):
        key = "m01-c2-urban-event"
        s, n = self.catalog[key]
        w = WorkspaceController(self.catalog, lambda *_: None, key)
        self.assertEqual(w.geometry["map_hash"], n.map.content_hash())
        self.assertIn("Sự kiện", next(r["label"] for r in w.catalog_message() if r["key"] == key))
        self.assertIsNone(w.frame)

    def test_event_contract_rejects_wrong_lane(self):
        f = {
            "vehicles": [],
            "signals": [],
            "tick": 1,
            "run_id": "r",
            "c2_event": {
                "case": "urban",
                "arm": "event",
                "phase": "ACTIVE",
                "start_s": 3,
                "end_s": 10,
                "active_s": 3,
                "restored_s": None,
                "lanes": ["L"],
            },
        }
        self.assertEqual(ReadModel._metrics(f, {"L"}, [])["vehicle_count"], 0)
        f["c2_event"]["lanes"] = ["fake"]
        with self.assertRaises(ValueError):
            ReadModel._metrics(f, {"L"}, [])


if __name__ == "__main__":
    unittest.main()
