"""Unit tests for OC-06D static cache, Scenario Studio CRUD/validation, and Event Manager overlap/restore."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]

from core.simulation.event_manager import OperationalEventManager
from core.simulation.scenario_studio import EVENT_CAPABILITY_MATRIX, ScenarioStudioStore
from core.simulation.static_cache import ImmutableStaticCache


class FakeLaneApi:
    def __init__(self, lanes: dict[str, dict]):
        self.lanes = lanes

    def getIDList(self):
        return list(self.lanes.keys())

    def getMaxSpeed(self, lid):
        return self.lanes[lid]["max_speed"]

    def setMaxSpeed(self, lid, val):
        self.lanes[lid]["max_speed"] = float(val)

    def getAllowed(self, lid):
        return list(self.lanes[lid]["allowed"])

    def setAllowed(self, lid, classes):
        self.lanes[lid]["allowed"] = list(classes)

    def getDisallowed(self, lid):
        return list(self.lanes[lid]["disallowed"])

    def setDisallowed(self, lid, classes):
        self.lanes[lid]["disallowed"] = list(classes)


class Oc06dStaticCacheTests(unittest.TestCase):
    def test_sha_cache_invalidates_on_file_modification(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sample.txt"
            p.write_text("alpha", encoding="utf-8")
            cache = ImmutableStaticCache(max_entries=4)
            h1 = cache.file_sha256(p)
            h2 = cache.file_sha256(p)
            self.assertEqual(h1, h2)
            self.assertEqual(cache.sha_hits, 1)
            p.write_text("beta-longer-content", encoding="utf-8")
            h3 = cache.file_sha256(p)
            self.assertNotEqual(h1, h3)

    def test_artifact_lru_and_map_invalidation(self):
        cache = ImmutableStaticCache(max_entries=4)
        builds = 0

        def make():
            nonlocal builds
            builds += 1
            return {"v": builds}

        a1 = cache.get_or_build(("net", "rev-m01"), make)
        a2 = cache.get_or_build(("net", "rev-m01"), make)
        self.assertIs(a1, a2)
        self.assertEqual(builds, 1)
        removed = cache.invalidate_map("rev-m01")
        self.assertEqual(removed, 1)
        a3 = cache.get_or_build(("net", "rev-m01"), make)
        self.assertEqual(a3["v"], 2)


class Oc06dScenarioStudioTests(unittest.TestCase):
    def test_crud_validation_immutability_and_config_hash(self):
        with tempfile.TemporaryDirectory() as td:
            store = ScenarioStudioStore(Path(td) / "scenarios")
            cat = {
                "m01": {
                    "native_revision": "rev-m01",
                    "profiles": [{"id": "normal"}],
                }
            }
            valid = store.validate_overlay(
                {
                    "name": "Morning Peak",
                    "map_key": "m01",
                    "profile": "normal",
                    "optimizer_mode": "OBSERVE",
                    "events": [
                        {
                            "category": "construction",
                            "targets": ["L1_0"],
                            "activate_s": 10,
                            "restore_s": 60,
                            "speed_mps": 3.0,
                        }
                    ],
                },
                catalog_maps=cat,
                valid_lanes={"L1_0"},
                valid_edges={"L1"},
            )
            saved = store.save(valid)
            self.assertEqual(saved["source"], "USER")
            self.assertEqual(len(saved["config_hash"]), 64)

            dup = store.duplicate(saved["scenario_id"], "Morning Peak Copy")
            self.assertNotEqual(dup["scenario_id"], saved["scenario_id"])
            ren = store.rename(dup["scenario_id"], "Renamed Copy")
            self.assertEqual(ren["name"], "Renamed Copy")
            self.assertEqual(len(store.list_user_scenarios("m01")), 2)
            store.delete(dup["scenario_id"])
            self.assertEqual(len(store.list_user_scenarios("m01")), 1)

            # Invalid target / incompatible profile / restore before activate rejected
            with self.assertRaises(ValueError):
                store.validate_overlay(
                    {"name": "Bad Target", "map_key": "m01", "profile": "normal", "events": [{"category": "construction", "targets": ["NO_SUCH_LANE"]}]},
                    catalog_maps=cat,
                    valid_lanes={"L1_0"},
                    valid_edges={"L1"},
                )
            with self.assertRaises(ValueError):
                store.validate_overlay(
                    {"name": "Bad Profile", "map_key": "m01", "profile": "highway-event"},
                    catalog_maps=cat,
                )
            with self.assertRaises(ValueError):
                store.validate_overlay(
                    {"name": "Bad Time", "map_key": "m01", "profile": "normal", "events": [{"category": "flooding", "targets": ["L1_0"], "activate_s": 50, "restore_s": 20}]},
                    catalog_maps=cat,
                    valid_lanes={"L1_0"},
                    valid_edges={"L1"},
                )
            # Builtin immutable
            with self.assertRaises(PermissionError):
                store.save({**saved, "source": "BUILTIN"})
            # All 9 event categories declared accurately
            self.assertEqual(len(EVENT_CAPABILITY_MATRIX), 9)
            self.assertEqual(EVENT_CAPABILITY_MATRIX["emergency_vehicle"]["support"], "PARTIAL")
            self.assertEqual(EVENT_CAPABILITY_MATRIX["adverse_weather"]["support"], "PARTIAL")


class Oc06dEventManagerOverlapTests(unittest.TestCase):
    def test_overlapping_lane_restrictions_and_clean_restoration(self):
        lanes = {"E1_0": {"max_speed": 13.89, "allowed": ["passenger", "bus"], "disallowed": []}}
        engine = SimpleNamespace(conn=SimpleNamespace(lane=FakeLaneApi(lanes)))
        mgr = OperationalEventManager()
        mgr.bind_run("run-A")

        # Event 1: immediate speed cap 5.0 + close bus
        e1 = mgr.submit(
            {"name": "WorkZone", "category": "construction", "targets": ["E1_0"], "immediate": True, "speed_mps": 5.0, "closed_classes": ["bus"]},
            sim_s=10.0,
            engine=engine,
        )
        self.assertEqual(e1["status"], "ACTIVE")
        self.assertAlmostEqual(lanes["E1_0"]["max_speed"], 5.0)
        self.assertEqual(lanes["E1_0"]["allowed"], ["passenger"])

        # Event 2: overlapping tighter speed cap 2.0
        e2 = mgr.submit(
            {"name": "Incident", "category": "traffic_incident", "targets": ["E1_0"], "immediate": True, "speed_mps": 2.0},
            sim_s=15.0,
            engine=engine,
        )
        self.assertEqual(e2["status"], "ACTIVE")
        self.assertAlmostEqual(lanes["E1_0"]["max_speed"], 2.0)

        # Restoring E2 MUST keep E1's 5.0 speed cap and bus closure!
        r2 = mgr.restore(e2["event_id"], sim_s=20.0, engine=engine)
        self.assertEqual(r2["status"], "RESTORED")
        self.assertAlmostEqual(lanes["E1_0"]["max_speed"], 5.0)
        self.assertEqual(lanes["E1_0"]["allowed"], ["passenger"])

        # Restoring E1 returns baseline 13.89 and passenger+bus!
        r1 = mgr.restore(e1["event_id"], sim_s=25.0, engine=engine)
        self.assertEqual(r1["status"], "RESTORED")
        self.assertAlmostEqual(lanes["E1_0"]["max_speed"], 13.89)
        self.assertEqual(sorted(lanes["E1_0"]["allowed"]), ["bus", "passenger"])

        # Scheduled event activates and auto-restores on simulation clock
        e3 = mgr.submit(
            {"name": "Flood", "category": "flooding", "targets": ["E1_0"], "activate_s": 40.0, "restore_s": 60.0, "speed_mps": 1.5},
            sim_s=30.0,
            engine=engine,
        )
        self.assertEqual(e3["status"], "SCHEDULED")
        mgr.step(40.0, engine=engine)
        self.assertEqual(mgr.events[e3["event_id"]].status, "ACTIVE")
        self.assertAlmostEqual(lanes["E1_0"]["max_speed"], 1.5)
        mgr.step(60.0, engine=engine)
        self.assertEqual(mgr.events[e3["event_id"]].status, "RESTORED")
        self.assertAlmostEqual(lanes["E1_0"]["max_speed"], 13.89)

        # Weather partial constraint
        ew = mgr.submit(
            {"name": "HeavyRain", "category": "adverse_weather", "targets": [], "immediate": True, "severity": "HIGH"},
            sim_s=65.0,
            engine=engine,
        )
        self.assertEqual(ew["support_level"], "PARTIAL")
        self.assertIn(ew["event_id"], mgr.weather_constraints)

        # New run clears event history completely
        mgr.bind_run("run-B")
        self.assertEqual(len(mgr.events), 0)
        self.assertEqual(len(mgr.audit), 0)
        self.assertEqual(len(mgr.weather_constraints), 0)


if __name__ == "__main__":
    unittest.main()
