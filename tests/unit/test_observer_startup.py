"""Explicit bounded initial synchronization. Existing v1 unmarked behavior retained."""

import asyncio
import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "tests/unit"),
]
from cc_backend.telemetry import ReadModel
from simulator_ui.observer import Observer
from shared.contracts.observer_v1 import STARTUP_TIMEOUT_S, digest, decode
from test_observer_and_registry import fixture, observation


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.m = fixture()
        self.model = ReadModel(lambda: self.now)
        self.model.connect()
        self.model.accept(self.m)

    def emit(self, tick=0, seq=1, run="R", status="RUNNING", initializing=None):
        o = observation(self.m, tick, seq, run, status)
        o["initializing"] = (
            (status == "RUNNING" and tick == 0) if initializing is None else initializing
        )
        self.model.accept(o)
        return o

    def test_measured_1_22_second_initial_stall(self):
        self.emit()
        self.assertEqual(self.model.status()["state"], "Resynchronizing")
        self.assertFalse(self.model.status()["fresh"])
        self.now = 1.22
        self.assertEqual(self.model.status()["state"], "Resynchronizing")
        self.emit(1, 2)
        self.assertEqual(self.model.status()["state"], "Running")
        self.assertTrue(self.model.status()["fresh"])
        self.assertIsNone(self.model.status()["startup_age_ms"])

    def test_startup_deadline_despite_duplicate_heartbeat(self):
        o = self.emit()
        self.now = 2.9
        self.model.accept(o)
        self.assertEqual(self.model.status()["state"], "Resynchronizing")
        self.now = STARTUP_TIMEOUT_S + 0.01
        self.model.accept(o)
        self.assertEqual(self.model.status()["state"], "Stale")
        self.assertFalse(self.model.status()["fresh"])
        self.emit(1, 2)
        self.assertEqual(self.model.status()["state"], "Running")

    def test_startup_deadline_not_refreshed_by_new_sequence(self):
        self.emit()
        self.now = 2.8
        self.emit(0, 2)
        self.now = 3.1
        self.emit(0, 3)
        self.assertEqual(self.model.status()["state"], "Stale")

    def test_missing_heartbeat_still_offline(self):
        self.emit()
        self.now = 3.01
        self.assertEqual(self.model.status()["state"], "Disconnected")

    def test_active_stall_remains_one_second(self):
        self.emit()
        self.now = 1.22
        o = self.emit(1, 2)
        self.now = 2.23
        self.model.accept(o)
        self.assertEqual(self.model.status()["state"], "Stale")
        self.assertLess(self.model.status()["heartbeat_age_ms"], 1)

    def test_paused_heartbeat_and_resume_tick_zero(self):
        self.emit()
        self.now = 0.3
        o = self.emit(0, 2, status="PAUSED")
        self.now = 4
        self.model.accept(o)
        self.assertEqual(self.model.status()["state"], "Paused")
        self.emit(0, 3)
        self.assertEqual(self.model.status()["state"], "Resynchronizing")
        self.now = 5.2
        self.emit(1, 4)
        self.assertEqual(self.model.status()["state"], "Running")

    def test_reset_new_run_and_retired_run(self):
        self.emit()
        self.emit(1, 2)
        self.now = 2
        self.emit(0, 3, "R2")
        self.assertEqual(self.model.status()["state"], "Resynchronizing")
        with self.assertRaises(ValueError):
            self.emit(1, 4, "R")
        self.emit(1, 4, "R2")
        self.assertEqual(self.model.status()["state"], "Running")

    def test_invalid_marker_cannot_mask_running_fault(self):
        self.emit()
        for args in (
            dict(tick=1, seq=2, initializing=True),
            dict(seq=2, status="PAUSED", initializing=True),
            dict(seq=2, initializing=1),
            dict(seq=2, initializing=False),
            dict(seq=1, initializing=False),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.emit(**args)
        self.assertEqual(self.model.status()["state"], "Resynchronizing")
        self.assertEqual(self.model.status()["rejected"], 5)

    def test_legacy_unmarked_tick_zero_semantics_unchanged(self):
        self.model.accept(observation(self.m))
        self.assertEqual(self.model.status()["state"], "Running")
        self.now = 1.01
        self.assertEqual(self.model.status()["state"], "Stale")

    def test_stop_and_reconnect_clear_initialization(self):
        self.emit()
        self.emit(seq=2, status="STOPPED")
        self.assertEqual(self.model.status()["state"], "Connected")
        self.assertIsNone(self.model.status()["startup_age_ms"])
        self.model.disconnect()
        self.model.connect()
        self.assertIsNone(self.model.startup_since)
        self.assertEqual(self.model.status()["state"], "Resynchronizing")


class ProducerTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_observer_wire_marker_and_recovery(self):
        from websockets.asyncio.client import connect

        m = fixture()
        c = m["canonical"]
        network = SimpleNamespace(
            map=SimpleNamespace(
                map_id="test", revision="1", content_hash=lambda: digest(c), to_dict=lambda: c
            ),
            geometry_hash=lambda: "a" * 64,
        )
        ctrl = SimpleNamespace(
            catalog={"fixture": (None, network)},
            key="fixture",
            heads=m["signal_heads"],
            frame=observation(m)["frame"],
            state=lambda: {"status": "RUNNING"},
        )
        observer = Observer()
        observer.publish(ctrl)
        model = ReadModel()
        model.connect()
        async with observer.listen(0) as port:
            async with connect(f"ws://127.0.0.1:{port}/observe/v1", proxy=None) as ws:
                model.accept(decode(await ws.recv()))
                p = decode(await ws.recv())
                self.assertIs(p["initializing"], True)
                model.accept(p)
                self.assertEqual(model.status()["state"], "Resynchronizing")
                ctrl.frame = observation(m, 1)["frame"]
                observer.publish(ctrl)
                for _ in range(5):
                    p = decode(await asyncio.wait_for(ws.recv(), 2))
                    model.accept(p)
                    if p["tick"] == 1:
                        break
                self.assertIs(p["initializing"], False)
                self.assertEqual(model.status()["state"], "Running")
                self.assertEqual(model.status()["tick"], 1)
