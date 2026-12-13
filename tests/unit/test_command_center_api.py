"""C4-B additive compatibility tests. No dependencies outside B09."""

import asyncio
import json
import socket
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/command-center/backend"), str(ROOT / "tests/unit")]
from cc_backend.api import RegistryInput, Settings, create_app, SpatialInput
from cc_backend.storage import Store
from test_observer_and_registry import fixture, observation


def spatial(m, shape="point", coordinates=None):
    return {
        **{k: m[k] for k in ("map_id", "map_revision", "map_hash")},
        "shape": shape,
        "coordinates": coordinates if coordinates is not None else [10.0, 20.0],
    }


class SpatialTests(unittest.TestCase):
    def test_point_rectangle_schema(self):
        m = fixture()
        self.assertEqual(SpatialInput(**spatial(m)).coordinates, [10.0, 20.0])
        self.assertEqual(
            SpatialInput(**spatial(m, "rectangle", [0.0, 0.0, 20.0, 10.0])).shape, "rectangle"
        )
        for x in ([0.0], [0.0, float("nan")], [0.0, True], [0.0, 1e9], [0.0, 0.0, 1.0]):
            with self.assertRaises(ValueError):
                SpatialInput(**spatial(m, coordinates=x))
        for x in ([2.0, 0.0, 0.0, 2.0], [0.0, 0.0, 0.5, 1.0], [0.0, 0.0]):
            with self.assertRaises(ValueError):
                SpatialInput(**spatial(m, "rectangle", x))

    def test_kind_geometry_validation(self):
        m = fixture()
        with self.assertRaises(ValueError):
            RegistryInput(kind="ZONE", name="z", spatial=spatial(m))
        with self.assertRaises(ValueError):
            RegistryInput(
                kind="IOC", name="i", spatial=spatial(m, "rectangle", [0.0, 0.0, 5.0, 5.0])
            )

    def test_v1_migration_preserves_existing_registry_and_history(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "old.sqlite3"
            db = sqlite3.connect(p)
            # Exact C4-A schema before additive migration.
            db.executescript("""CREATE TABLE registry(id TEXT PRIMARY KEY,kind TEXT NOT NULL,name TEXT NOT NULL,parent_id TEXT REFERENCES registry(id) ON DELETE RESTRICT,zone_id TEXT REFERENCES registry(id) ON DELETE RESTRICT,availability TEXT NOT NULL,capabilities TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE TABLE events(id INTEGER PRIMARY KEY,at TEXT NOT NULL,kind TEXT NOT NULL,detail TEXT NOT NULL);
                CREATE TABLE audit(id INTEGER PRIMARY KEY,at TEXT NOT NULL,action TEXT NOT NULL,entity_id TEXT NOT NULL,before_json TEXT,after_json TEXT);
                INSERT INTO registry VALUES('old','IOC','Original',NULL,NULL,'UNKNOWN','[]','2026-12-01T00:00:00Z');
                INSERT INTO audit VALUES(1,'2026-12-01T00:00:00Z','create','old','null','{}');
                PRAGMA user_version=1;""")
            db.commit()
            db.close()
            store = Store(p)
            row = store.list()[0]
            self.assertEqual(row["name"], "Original")
            self.assertIsNone(row["spatial"])
            self.assertEqual(len(store.history("audit", 10)), 1)
            with store.connect() as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(Store(p).list(), store.list())

    def test_spatial_persistence_and_backup(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "db.sqlite3"
            s = Store(p)
            m = fixture()
            d = RegistryInput(
                kind="ZONE", name="Zone", spatial=spatial(m, "rectangle", [1.0, 1.0, 10.0, 20.0])
            ).model_dump()
            s.put("z", d)
            self.assertEqual(Store(p).list()[0]["spatial"], d["spatial"])
            self.assertEqual(
                json.loads(s.history("audit", 1)[0]["after_json"])["spatial"], d["spatial"]
            )
            target = Path(td) / "backup.sqlite3"
            s.backup(target)
            self.assertEqual(Store(target).list(), s.list())


class HttpWireTests(unittest.IsolatedAsyncioTestCase):
    async def test_compact_legacy_wire_spatial_api(self):
        import uvicorn
        from websockets.asyncio.client import connect

        m = fixture()
        f = observation(m)

        async def fake_follow(model, uri):
            model.connect()
            model.accept(m)
            model.accept(f)
            # fixture heartbeats, not real SUMO acceptance
            while True:
                await asyncio.sleep(0.1)
                model.accept(f)

        with tempfile.TemporaryDirectory() as td, patch("cc_backend.api.follow", fake_follow):
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            sock.listen(8)
            port = sock.getsockname()[1]
            app = create_app(Settings(Path(td) / "cc.sqlite3"))
            server = uvicorn.Server(
                uvicorn.Config(app, log_level="error", lifespan="on", ws_per_message_deflate=False)
            )
            task = asyncio.create_task(server.serve(sockets=[sock]))

            def request(path, method="GET", data=None):
                req = Request(
                    f"http://127.0.0.1:{port}" + path,
                    method=method,
                    data=json.dumps(data).encode() if data is not None else None,
                    headers={"Content-Type": "application/json"} if data is not None else {},
                )
                try:
                    with urlopen(req, timeout=3) as r:
                        return r.status, json.loads(r.read())
                except HTTPError as e:
                    return e.code, json.loads(e.read())

            try:
                for _ in range(100):
                    if server.started:
                        break
                    await asyncio.sleep(0.03)
                self.assertTrue(server.started)
                self.assertEqual(
                    (await asyncio.to_thread(request, "/ready"))[1]["database_schema"], 2
                )
                url = f"ws://127.0.0.1:{port}/api/v1/telemetry"
                async with (
                    connect(url + "?mode=compact", proxy=None) as ws,
                    connect(url, proxy=None) as legacy,
                ):
                    first = json.loads(await asyncio.wait_for(ws.recv(), 2))
                    self.assertEqual(first["map_identity"]["map_hash"], m["map_hash"])
                    self.assertEqual(first["frame"], f["frame"])
                    second = json.loads(await asyncio.wait_for(ws.recv(), 2))
                    self.assertTrue(second["unchanged"])
                    self.assertNotIn("frame", second)
                    old = json.loads(await asyncio.wait_for(legacy.recv(), 2))
                    self.assertEqual(old["frame"], f["frame"])
                    self.assertNotIn("unchanged", old)
                    d = {"kind": "EDGE_STATION", "name": "Station", "spatial": spatial(m)}
                    code, row = await asyncio.to_thread(request, "/api/v1/registry/e", "PUT", d)
                    self.assertEqual(code, 200)
                    self.assertEqual(row["spatial"], d["spatial"])
                    self.assertIsNone(row["observed_status"])
                    bad = {**d, "spatial": {**d["spatial"], "map_hash": "0" * 64}}
                    self.assertEqual(
                        (await asyncio.to_thread(request, "/api/v1/registry/e", "PUT", bad))[0], 409
                    )
                    legacy_update = {"kind": "EDGE_STATION", "name": "Changed"}
                    self.assertEqual(
                        (
                            await asyncio.to_thread(
                                request, "/api/v1/registry/e", "PUT", legacy_update
                            )
                        )[1]["spatial"],
                        d["spatial"],
                    )
                    explicit_null = {**legacy_update, "spatial": None}
                    self.assertIsNone(
                        (
                            await asyncio.to_thread(
                                request, "/api/v1/registry/e", "PUT", explicit_null
                            )
                        )[1]["spatial"]
                    )
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, 10)
                sock.close()


if __name__ == "__main__":
    unittest.main()
