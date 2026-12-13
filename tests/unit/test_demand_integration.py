"""Real product catalog, resolver and control isolation (no native processes)."""

import sys, unittest
from pathlib import Path
from dataclasses import replace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend")]
from scripts import generate_demand as d
from geometry_pipeline.map_packages import extend_catalog, verify_selected_package
from simulator_ui.controller import WorkspaceController
from core.traffic.scenario import Scenario
from shared.contracts.observer_v1 import MAX_BYTES, encode_wire


class C1Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = extend_catalog({})
        cls.catalog = d.extend_profiles(cls.base.copy())

    def test_catalog_keeps_base_revision(self):
        for k in d.MAPS:
            s, n = self.base[k]
            self.assertIsNone(s.demand_profile)
            self.assertEqual(s, Scenario.load(s.config_file.parent / "scenario.json"))
            for name in d.PROFILES:
                s2, n2 = self.catalog[k + "-" + name]
                self.assertIs(n, n2)
                self.assertEqual(s, replace(s2, demand_profile=None))
                self.assertTrue(d.resolve(s2).is_file())

    def test_workspace_profile_and_identity(self):
        for k in d.MAPS:
            key = k + "-normal"
            s, n = self.catalog[key]
            verify_selected_package(s, n)
            w = WorkspaceController(self.catalog, lambda *_: None, key)
            self.assertEqual(w.runtime.scenario, s)
            self.assertEqual(w.geometry["map_hash"], n.map.content_hash())
            self.assertEqual(w.geometry["geometry_hash"], n.geometry_hash())
            self.assertTrue(
                next(x for x in w.catalog_message() if x["key"] == key)["label"].endswith(
                    "B0 NORMAL"
                )
            )
            self.assertLessEqual(len(encode_wire(w.map_message()).encode("utf-8")), MAX_BYTES)
            self.assertEqual(len(w.heads) == 0, k == "m04")

    def test_unsafe_profile_rejected(self):
        s, n = self.base["m01"]
        self.assertRaises(ValueError, d.resolve, replace(s, demand_profile="../evil"))
        self.assertRaises(
            ValueError, verify_selected_package, replace(s, demand_profile="normal", seed=102), n
        )


if __name__ == "__main__":
    unittest.main()
