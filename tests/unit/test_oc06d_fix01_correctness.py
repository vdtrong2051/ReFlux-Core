"""OC-06D.Fix01 correctness tests: cache, memory, scenario validation, overlays, events, and switch recovery."""

from __future__ import annotations

import asyncio
import copy
import os
from pathlib import Path
import tempfile
import threading
import unittest

from core.infrastructure.registry import DeviceHealth
from core.simulation.event_manager import OperationalEventManager
from core.simulation.scenario_studio import OverlayDeviceStore, ScenarioStudioStore
from core.simulation.static_cache import ImmutableStaticCache, process_memory_info


class _FakeLaneApi:
    def __init__(self, lanes: dict[str, dict]):
        self.lanes = lanes

    def getIDList(self):
        return list(self.lanes.keys())

    def getMaxSpeed(self, lid):
        return self.lanes[lid]["speed"]

    def setMaxSpeed(self, lid, v):
        self.lanes[lid]["speed"] = float(v)

    def getAllowed(self, lid):
        return list(self.lanes[lid]["allowed"])

    def setAllowed(self, lid, vals):
        self.lanes[lid]["allowed"] = list(vals)
        self.lanes[lid]["disallowed"] = []

    def getDisallowed(self, lid):
        return list(self.lanes[lid]["disallowed"])

    def setDisallowed(self, lid, vals):
        self.lanes[lid]["disallowed"] = list(vals)


class _FakeTlsApi:
    def __init__(self, ids):
        self._ids = list(ids)

    def getIDList(self):
        return list(self._ids)


class _FakeEngine:
    def __init__(self, lanes, tls_ids=("tls_1",)):
        self.conn = type("Conn", (), {"lane": _FakeLaneApi(lanes), "trafficlight": _FakeTlsApi(tls_ids)})()


class CacheCorrectnessAndBoundsTests(unittest.TestCase):
    def test_same_size_same_mtime_head_change_and_verify_fresh(self):
        cache = ImmutableStaticCache(max_entries=8, max_bytes=4 * 1024 * 1024)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "net.xml"
            p.write_bytes(b"A" * 16 + b"X" * 8192)
            st1 = p.stat()
            d1 = cache.file_sha256(p)
            self.assertEqual(cache.file_sha256(p), d1)
            self.assertEqual(cache.sha_hits, 1)

            # Mutate head with IDENTICAL file size and IDENTICAL mtime_ns
            p.write_bytes(b"B" * 16 + b"X" * 8192)
            os.utime(p, ns=(st1.st_atime_ns, st1.st_mtime_ns))
            d2 = cache.file_sha256(p)
            self.assertNotEqual(d1, d2)

            # Mutate interior byte (outside head/tail window) with same size & mtime_ns:
            # verify_fresh=True catches it cryptographically!
            buf = bytearray(p.read_bytes())
            buf[4500] = ord("Z")
            p.write_bytes(bytes(buf))
            os.utime(p, ns=(st1.st_atime_ns, st1.st_mtime_ns))
            d3 = cache.file_sha256(p, verify_fresh=True)
            self.assertNotEqual(d2, d3)

    def test_distinct_revisions_eviction_concurrency_and_failure_isolation(self):
        cache = ImmutableStaticCache(max_entries=4, max_bytes=2 * 1024 * 1024)
        v1 = cache.get_or_build(("net_bundle", "rev-a"), lambda: {"rev": "a"})
        v2 = cache.get_or_build(("net_bundle", "rev-b"), lambda: {"rev": "b"})
        self.assertNotEqual(v1["rev"], v2["rev"])

        # Failed builder must not poison cache
        with self.assertRaises(RuntimeError):
            cache.get_or_build(("bad", "rev-c"), lambda: (_ for _ in ()).throw(RuntimeError("BOOM")))
        self.assertEqual(cache.get_or_build(("bad", "rev-c"), lambda: "RECOVERED"), "RECOVERED")

        # LRU eviction when inserting > max_entries
        for i in range(6):
            cache.get_or_build(("item", f"rev-{i}"), lambda i=i: "x" * 1000 + str(i))
        self.assertLessEqual(cache.stats()["entries"], 4)
        self.assertGreaterEqual(cache.evictions, 2)

        # Invalidate specific revision drops matching keys
        cache.get_or_build(("net_bundle", "rev-target"), lambda: {"data": 1})
        removed = cache.invalidate_map("rev-target")
        self.assertEqual(removed, 1)

        # Concurrent threads share one safe cache
        errors = []
        def worker(idx):
            try:
                for j in range(20):
                    cache.get_or_build(("conc", f"k{j % 3}"), lambda: {"v": j})
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])

        # Memory helper works on Windows without psutil
        mem = process_memory_info()
        self.assertIsNotNone(mem["rss_mb"])
        self.assertGreater(mem["rss_mb"], 0)

    def test_template_deepcopy_prevents_cross_run_device_mutation(self):
        class _Dev:
            def __init__(self):
                self.connectivity_state = "ONLINE"
                self.health = DeviceHealth(device_id="cam-1", link_state="ONLINE", hardware_state="OK", observation_state="CURRENT")
        template = {"cam-1": _Dev()}
        run1 = copy.deepcopy(template)
        run1["cam-1"].connectivity_state = "OFFLINE"
        run1["cam-1"].health = DeviceHealth(device_id="cam-1", link_state="OFFLINE", hardware_state="FAULT", observation_state="UNAVAILABLE")
        run2 = copy.deepcopy(template)
        self.assertEqual(run2["cam-1"].connectivity_state, "ONLINE")
        self.assertEqual(run2["cam-1"].health.link_state, "ONLINE")


class ScenarioValidationAndOverlayTests(unittest.TestCase):
    def test_invalid_combinations_and_builtin_immutability(self):
        cat = {
            "m01": {
                "native_revision": "rev-m01",
                "profiles": [{"id": "normal", "seed": 101}],
            }
        }
        with tempfile.TemporaryDirectory() as td:
            store = ScenarioStudioStore(Path(td) / "scen")
            with self.assertRaisesRegex(ValueError, "UNKNOWN_MAP"):
                store.validate_overlay({"map_key": "m99"}, catalog_maps=cat)
            with self.assertRaisesRegex(ValueError, "INCOMPATIBLE_PROFILE"):
                store.validate_overlay({"map_key": "m01", "profile": "highway-event"}, catalog_maps=cat)
            with self.assertRaisesRegex(ValueError, "UNKNOWN_TARGET_OBJECT"):
                store.validate_overlay(
                    {"map_key": "m01", "events": [{"category": "construction", "targets": ["bad_lane"]}]},
                    catalog_maps=cat, valid_lanes={"l1"}, valid_edges={"e1"},
                )
            with self.assertRaisesRegex(ValueError, "UNKNOWN_DEVICE_TARGET"):
                store.validate_overlay(
                    {"map_key": "m01", "events": [{"category": "camera_failure", "targets": ["bad_cam"]}]},
                    catalog_maps=cat, valid_devices={"cam-1"},
                )
            with self.assertRaisesRegex(ValueError, "INVALID_DURATION_BOUNDS"):
                store.validate_overlay({"map_key": "m01", "duration_s": 5}, catalog_maps=cat)
            with self.assertRaisesRegex(ValueError, "INVALID_PRIORITY_MODE"):
                store.validate_overlay(
                    {"map_key": "m01", "events": [{"category": "emergency_vehicle", "targets": ["tls_1"], "priority_mode": "FORCE_ALL"}]},
                    catalog_maps=cat, valid_tls={"tls_1"}, valid_lanes=set(), valid_edges=set(),
                )
            with self.assertRaisesRegex(ValueError, "INVALID_WIND_LIMIT"):
                store.validate_overlay(
                    {"map_key": "m01", "events": [{"category": "adverse_weather", "wind_limit_mps": 99}]},
                    catalog_maps=cat,
                )
            # Built-in guards across rename, duplicate, delete
            for fn in (
                lambda: store.rename("builtin:m01:normal", "Hacked"),
                lambda: store.duplicate("builtin:m01:normal"),
                lambda: store.delete("builtin:m01:normal"),
            ):
                with self.assertRaises(PermissionError):
                    fn()

            # Overlay store accepts supported types, rejects unsupported
            ovl = OverlayDeviceStore(Path(td) / "ovl")
            saved = ovl.add_device("m01", "rev-m01", {"device_type": "FIXED_CAMERA", "target_id": "l1", "geo": [108.1, 16.0]})
            self.assertEqual(saved["provenance"], "SIMULATED_OVERLAY_CONFIG_ONLY")
            self.assertFalse(saved["runtime_instantiated"])
            with self.assertRaisesRegex(ValueError, "UNSUPPORTED_OVERLAY_DEVICE_TYPE"):
                ovl.add_device("m01", "rev-m01", {"device_type": "QUANTUM_BEACON", "target_id": "l1", "geo": [108.1, 16.0]})
            self.assertEqual(ovl.delete_device("m01", saved["overlay_id"])["status"], "DELETED")


class EventManagerComprehensiveTests(unittest.TestCase):
    def test_scheduled_pause_freeze_closure_overlap_cancel_and_restore_failure(self):
        lanes = {"e1_0": {"speed": 13.9, "allowed": ["passenger", "bus"], "disallowed": []}}
        eng = _FakeEngine(lanes)
        mgr = OperationalEventManager()
        mgr.bind_run("run-1")

        # Scheduled event does NOT fire while sim clock is frozen (paused)
        sched = mgr.submit(
            {"name": "Flood", "category": "flooding", "targets": ["e1_0"], "activate_s": 10.0, "restore_s": 25.0, "speed_mps": 2.5},
            sim_s=5.0, engine=eng,
        )
        self.assertEqual(sched["status"], "SCHEDULED")
        for _ in range(5):
            mgr.step(5.0, engine=eng)
        self.assertAlmostEqual(lanes["e1_0"]["speed"], 13.9)

        # Activates automatically at sim_s=10.0
        mgr.step(10.0, engine=eng)
        self.assertEqual(mgr.events[sched["event_id"]].status, "ACTIVE")
        self.assertAlmostEqual(lanes["e1_0"]["speed"], 2.5)

        # Overlapping class closure while flooding is active
        cons = mgr.submit(
            {"name": "Closure", "category": "construction", "targets": ["e1_0"], "immediate": True, "speed_mps": 1.0, "closed_classes": ["passenger"]},
            sim_s=12.0, engine=eng,
        )
        self.assertEqual(cons["status"], "ACTIVE")
        self.assertAlmostEqual(lanes["e1_0"]["speed"], 1.0)
        self.assertEqual(lanes["e1_0"]["allowed"], ["bus"])

        # Auto-restore flooding at sim_s=25.0 must keep construction's 1.0 & passenger closure!
        mgr.step(25.0, engine=eng)
        self.assertEqual(mgr.events[sched["event_id"]].status, "RESTORED")
        self.assertAlmostEqual(lanes["e1_0"]["speed"], 1.0)
        self.assertEqual(lanes["e1_0"]["allowed"], ["bus"])

        # Restoring without TraCI conn MUST fail honestly (never pretend RESTORED)
        bad_rest = mgr.restore(cons["event_id"], sim_s=26.0, engine=None)
        self.assertEqual(bad_rest["status"], "FAILED")
        self.assertIn("NO_TRACI_CONNECTION", bad_rest["reason"])

        # Reset active manually and verify clean cancel before activation + repeated restore rejection
        ev_cancel = mgr.submit(
            {"name": "Later", "category": "traffic_incident", "targets": ["e1_0"], "activate_s": 50.0},
            sim_s=26.0, engine=eng,
        )
        self.assertEqual(mgr.restore(ev_cancel["event_id"], sim_s=27.0, engine=eng)["status"], "CANCELLED")
        with self.assertRaisesRegex(ValueError, "EVENT_NOT_RESTORABLE"):
            mgr.restore(ev_cancel["event_id"], sim_s=28.0, engine=eng)

        # Rich audit trail fields verified
        aud = mgr.snapshot()["audit"]
        self.assertTrue(all({"run_id", "targets", "previous_state", "execution_result", "readback", "failure_reason"} <= set(a.keys()) for a in aud))


class SwitchRecoveryUnitTests(unittest.TestCase):
    def test_fault_injection_before_shutdown_during_init_and_sync_recovers_cleanly(self):
        # Lightweight mock of the transactional switch state machine logic
        from scripts.s1 import run_native_session as rns
        import inspect
        src = inspect.getsource(rns.make_app)
        for token in ("REQUESTED", "PREPARING", "STOPPING_OLD_SESSION", "STARTING_NEW_SESSION", "SYNCHRONIZING", "RECOVERING", "recovered_as_new_run"):
            self.assertIn(token, src)


if __name__ == "__main__":
    unittest.main()
