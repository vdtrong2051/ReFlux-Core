import asyncio
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "apps/urban-simulator/backend"),
]
from shared.contracts.observer_v1 import digest, decode, encode
from cc_backend.telemetry import ReadModel
from cc_backend.storage import Store
from cc_backend.api import RegistryInput, Settings, create_app
from simulator_ui.observer import Observer


def fixture():
    c = {"schema_version": 1, "map_id": "test", "revision": "1", "lanes": [{"lane_id": "L"}]}
    m = dict(
        schema_version=1,
        kind="observer_map",
        session_id="S",
        map_id="test",
        map_revision="1",
        map_hash=digest(c),
        geometry_hash="a" * 64,
        canonical=c,
        signal_heads=[{"id": "H", "tls": "T", "index": 0}],
    )
    return m


def observation(m, tick=0, seq=1, run="R", status="RUNNING"):
    ids = {k: m[k] for k in ("map_id", "map_revision", "map_hash", "geometry_hash")}
    f = dict(
        schema_version=1,
        kind="render_snapshot",
        source="SUMO",
        run_id=run,
        tick=tick,
        step_ms=100,
        simulation_ms=tick * 100,
        sent_ms=1000,
        **ids,
        vehicles=[
            dict(
                id="V",
                lane_id="L",
                type_id="car",
                speed_mps=0.05,
                length_m=4,
                yaw=0,
                front=[0, 0, 0],
                centre=[0, 0, 2],
            )
        ],
        signals=[dict(id="T", phase=0, state="G")],
    )
    if status not in ("RUNNING", "PAUSED"):
        f = run = tick = None
    return dict(
        schema_version=1,
        kind="observation",
        session_id=m["session_id"],
        seq=seq,
        status=status,
        scenario="fixture",
        run_id=run,
        tick=tick,
        frame=f,
        heartbeat_ms=1000,
        **ids,
    )


class ReadModelTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.r = ReadModel(lambda: self.now)
        self.m = fixture()
        self.r.connect()
        self.r.accept(self.m)

    def send(self, *a, **k):
        self.r.accept(observation(self.m, *a, **k))

    def test_metrics(self):
        self.send()
        m = self.r.metrics
        self.assertEqual(m["vehicle_count"], 1)
        self.assertEqual(m["stopped_count"], 1)
        self.assertEqual(m["mean_speed_mps"], 0.05)
        self.assertEqual(m["by_lane"], {"L": 1})
        self.assertEqual(m["signal_links"], {"H": "G"})

    def test_gap(self):
        self.send()
        self.send(4, 2)
        self.assertEqual(self.r.gaps, 3)

    def test_bad_map(self):
        self.send()
        f = observation(self.m, 1, 2)
        f["frame"]["map_hash"] = "bad"
        with self.assertRaises(ValueError):
            self.r.accept(f)
        self.assertEqual(self.r.frame["tick"], 0)

    def test_bad_map_digest(self):
        m = copy.deepcopy(self.m)
        m["canonical"]["lanes"] = []
        with self.assertRaises(ValueError):
            self.r.accept(m)

    def test_old_tick(self):
        self.send(4, 1)
        with self.assertRaises(ValueError):
            self.send(3, 2)

    def test_old_seq(self):
        self.send(4, 4)
        with self.assertRaises(ValueError):
            self.send(5, 3)

    def test_wrong_run(self):
        self.send()
        self.send(0, 2, "R2")
        with self.assertRaises(ValueError):
            self.send(1, 3, "R")
        self.assertEqual(self.r.run, "R2")

    def test_invalid_vehicle(self):
        f = observation(self.m)
        f["frame"]["vehicles"][0]["speed_mps"] = -1
        with self.assertRaises(ValueError):
            self.r.accept(f)

    def test_invalid_signal(self):
        f = observation(self.m)
        f["frame"]["signals"][0]["state"] = ""
        with self.assertRaises(ValueError):
            self.r.accept(f)

    def test_pause_vs_stale(self):
        self.send()
        self.now = 1.1
        self.assertEqual(self.r.status()["state"], "Stale")
        self.send(0, 2, status="PAUSED")
        self.now = 1.9
        self.assertEqual(self.r.status()["state"], "Paused")
        self.now = 4.2
        self.assertEqual(self.r.status()["state"], "Disconnected")

    def test_running_duplicate_does_not_refresh_frame(self):
        f = observation(self.m)
        self.r.accept(f)
        self.now = 1.1
        self.r.accept(f)
        self.assertEqual(self.r.status()["state"], "Stale")

    def test_disconnect_reconnect(self):
        self.send()
        self.r.disconnect()
        self.assertFalse(self.r.status()["fresh"])
        self.r.connect()
        self.assertIsNone(self.r.frame)
        self.r.accept(self.m)
        self.send(20, 4, "R2")
        self.assertEqual(self.r.status()["tick"], 20)

    def test_stop_clears(self):
        self.send()
        self.send(seq=2, status="STOPPED")
        self.assertIsNone(self.r.frame)
        self.assertIsNone(self.r.metrics)

    def test_strict_json(self):
        for bad in ('{"x":NaN}', '{"x":1,"x":2}'):
            with self.assertRaises(ValueError):
                decode(bad)


class StoreTests(unittest.TestCase):
    def test_registry_restart_constraints_backup(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cc.sqlite3"
            s = Store(p)

            def data(kind, **kw):
                return RegistryInput(kind=kind, name="Test", **kw).model_dump()

            s.put("ioc", data("IOC"))
            s.put("zone", data("ZONE", parent_id="ioc"))
            s.put("edge", data("EDGE_STATION", parent_id="ioc", zone_id="zone"))
            s.put("uav", data("COMMAND_UAV", parent_id="edge"))
            with self.assertRaises(ValueError):
                s.put("edge", data("EDGE_STATION", parent_id="uav"))
            import sqlite3

            with self.assertRaises(sqlite3.IntegrityError):
                s.delete("ioc")
            self.assertEqual(len(Store(p).list()), 4)
            self.assertEqual(len(s.history("audit", 100)), 4)
            b = Path(td) / "backup.sqlite3"
            s.backup(b)
            self.assertEqual(Store(b).list(), s.list())
            s.delete("uav")
            self.assertEqual(len(s.history("audit", 100)), 5)

    def test_input(self):
        for kw in (
            {"kind": "unknown", "name": "x"},
            {"kind": "IOC", "name": " "},
            {"kind": "IOC", "name": "x", "observed_status": "LIVE"},
        ):
            with self.assertRaises(ValueError):
                RegistryInput(**kw)

    def test_routes(self):
        with tempfile.TemporaryDirectory() as td:
            a = create_app(Settings(Path(td) / "cc.sqlite3"))
            paths = {r.path for r in a.routes}
            self.assertTrue(
                {"/health", "/ready", "/api/v1/telemetry", "/api/v1/registry/{id_}"} <= paths
            )
            self.assertFalse(any("command" in x or "control" in x for x in paths))


class ObserverTests(unittest.IsolatedAsyncioTestCase):
    async def test_independent_observers(self):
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
        o = Observer()
        o.publish(ctrl)
        async with o.listen(0) as port:
            uri = f"ws://127.0.0.1:{port}/observe/v1"
            async with (
                connect(uri, proxy=None) as a,
                connect(uri, proxy=None, max_queue=1, close_timeout=1) as slow,
            ):
                model = ReadModel()
                model.connect()
                model.accept(decode(await a.recv()))
                model.accept(decode(await a.recv()))
                self.assertEqual(model.status()["tick"], 0)
                ctrl.frame = observation(m, 1)["frame"]
                o.publish(ctrl)
                for _ in range(5):
                    model.accept(decode(await asyncio.wait_for(a.recv(), 2)))
                    if model.status()["tick"] == 1:
                        break
                self.assertEqual(model.status()["tick"], 1)
            self.assertEqual(o.latest["tick"], 1)
        self.assertEqual(o.clients, 0)


class Fix02Tests(unittest.TestCase):
    def test_wire_is_lossless_and_canonical_hash_unchanged(self):
        from shared.contracts.observer_v1 import encode_wire

        sample = {"z": [1, 1.25, "Việt Nam"], "a": {"b": True}}
        self.assertEqual(decode(encode_wire(sample)), sample)
        self.assertEqual(digest(decode(encode_wire(sample))), digest(sample))
        for bad in ('{"x":{"a":1,"a":2}}', '{"x":NaN}'):
            with self.assertRaises(ValueError):
                decode(bad)

    def test_observer_wire_cache_shared_and_heartbeat_fresh(self):
        from unittest.mock import patch
        from shared.contracts.observer_v1 import encode_wire

        m = fixture()
        current = observation(m)
        current.pop("heartbeat_ms")
        o = Observer()
        with patch("simulator_ui.observer.encode_wire", wraps=encode_wire) as enc:
            a, b = o.wire(current, m, 1)
            a2, b2 = o.wire(current, m, 2)
            self.assertEqual(enc.call_count, 4)  # map, current, two heartbeat numbers
            self.assertIs(a, a2)
            self.assertEqual(decode(b), dict(current, heartbeat_ms=1))
            self.assertEqual(decode(b2), dict(current, heartbeat_ms=2))
            next_ = observation(m, 1, 2)
            next_.pop("heartbeat_ms")
            self.assertEqual(decode(o.wire(next_, m, 3)[1])["tick"], 1)
            self.assertIs(o._wire_current, next_)

    def test_browser_wire_status_and_clear(self):
        from cc_backend.api import TelemetryWire

        w = TelemetryWire()
        f = observation(fixture())["frame"]
        m = {"vehicle_count": 1}
        a = decode(w.packet({"state": "Running"}, f, m))
        tail = w.tail
        b = decode(w.packet({"state": "Paused"}, f, m))
        self.assertIs(w.tail, tail)
        self.assertEqual(a["frame"], b["frame"])
        self.assertEqual(b["status"]["state"], "Paused")
        c = decode(w.packet({"state": "Connected"}, None, None))
        self.assertIsNone(c["frame"])
        self.assertIsNone(c["metrics"])

    def test_read_model_event_only_new_state(self):
        m = fixture()
        r = ReadModel()
        r.connect()
        r.accept(m)
        before = r.changed
        o = observation(m)
        r.accept(o)
        self.assertTrue(before.is_set())
        self.assertFalse(r.changed.is_set())
        after = r.changed
        r.accept(o)
        self.assertIs(after, r.changed)
        self.assertFalse(after.is_set())
        r.disconnect()
        self.assertTrue(after.is_set())
