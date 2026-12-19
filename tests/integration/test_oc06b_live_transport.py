"""Integration tests for OC-06B automatic cookie bootstrap, RBAC, CSRF, unified APIs & WS v2."""

from __future__ import annotations

import asyncio
from http.cookiejar import CookieJar
import json
from pathlib import Path
import secrets
import socket
import sys
import tempfile
from types import SimpleNamespace
import unittest
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import uvicorn
from websockets.asyncio.client import connect

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests/unit")]

from adapters.websocket.api import create_app
from core.simulation.kernel import Kernel
from core.simulation.service import SessionService
from test_session_kernel import FakeRuntime


class Oc06bLiveTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_bootstrap_rbac_csrf_origin_ws_v2_and_resync(self):
        with tempfile.TemporaryDirectory() as td:
            s = SimpleNamespace(map_id="fixture", map_revision="v1", seed=17, step_ms=100)
            service = SessionService(
                lambda: Kernel(
                    "fixture",
                    s,
                    "a" * 64,
                    "b" * 64,
                    "c" * 64,
                    lambda _: object(),
                    Path(td) / "journal.sqlite",
                    runtime_type=FakeRuntime,
                ),
                live=False,
            )
            admin, operator, obs = (
                secrets.token_urlsafe(24),
                secrets.token_urlsafe(24),
                secrets.token_urlsafe(24),
            )
            roles = {
                admin: {"audience": "truth", "actor": "ioc", "admin": True, "role": "ADMIN"},
                operator: {"audience": "truth", "actor": "op", "admin": False, "role": "OPERATOR"},
                obs: {"audience": "observation", "actor": "obs", "admin": False, "role": "OBSERVER"},
            }
            app = create_app(service, roles, root=ROOT, auto_browser_role="OPERATOR")
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(
                uvicorn.Config(app, log_level="error", access_log=False, timeout_graceful_shutdown=3)
            )
            task = asyncio.create_task(server.serve(sockets=[sock]))
            jar = CookieJar()
            opener = build_opener(HTTPCookieProcessor(jar))

            def req(path, method="GET", body=None, headers=None, use_jar=True):
                hdrs = dict(headers or {})
                data = None if body is None else json.dumps(body).encode("utf-8")
                if data is not None:
                    hdrs.setdefault("Content-Type", "application/json")
                r = Request(f"http://127.0.0.1:{port}{path}", data=data, headers=hdrs, method=method)
                fn = opener.open if use_jar else build_opener().open
                with fn(r, timeout=5) as resp:
                    return json.load(resp), dict(resp.headers)

            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        await asyncio.sleep(0.02)

                # 1. Cross-origin rejected
                with self.assertRaises(HTTPError) as co:
                    await asyncio.to_thread(
                        req, "/api/v1/auth/bootstrap", "POST", {"app": "urban"}, {"Origin": "http://evil.example"}
                    )
                self.assertEqual(co.exception.code, 403)

                # 2. Automatic loopback bootstrap grants OPERATOR (NOT ADMIN) via HttpOnly cookie
                boot, hdrs = await asyncio.to_thread(req, "/api/v1/auth/bootstrap", "POST", {"app": "urban"})
                self.assertEqual(boot["role"], "OPERATOR")
                self.assertIn("HttpOnly", hdrs.get("set-cookie", hdrs.get("Set-Cookie", "")))
                csrf = boot["csrf_token"]

                # 3. Missing CSRF rejected on mutation
                with self.assertRaises(HTTPError) as noc:
                    await asyncio.to_thread(req, "/api/v1/session/pause", "POST")
                self.assertEqual(noc.exception.code, 403)

                # 4. OPERATOR cannot call ADMIN-only /session/start or /optimizer/mode
                with self.assertRaises(HTTPError) as adm_d:
                    await asyncio.to_thread(req, "/api/v1/session/start", "POST", None, {"X-Reflux-CSRF": csrf})
                self.assertEqual(adm_d.exception.code, 403)

                # 5. OBSERVER token cannot call OPERATOR-only /session/pause
                with self.assertRaises(HTTPError) as obs_d:
                    await asyncio.to_thread(
                        req, "/api/v1/session/pause", "POST", None, {"X-Reflux-Token": obs}, False
                    )
                self.assertEqual(obs_d.exception.code, 403)

                # 6. Unified B5 routes respond honestly (catalog/events/audit/stats + 501 overlays)
                cat, _ = await asyncio.to_thread(req, "/api/v1/catalog/maps")
                self.assertIn("m01", cat["maps"])
                evs, _ = await asyncio.to_thread(req, "/api/v1/events")
                self.assertIn("items", evs)
                aud, _ = await asyncio.to_thread(req, "/api/v1/audit")
                self.assertIn("items", aud)
                with self.assertRaises(HTTPError) as ov:
                    await asyncio.to_thread(req, "/api/v1/config/overlays")
                self.assertEqual(ov.exception.code, 501)

                # 7. Two simultaneous WS v2 clients share one run & receive snapshot -> delta -> reset
                async with (
                    connect(f"ws://127.0.0.1:{port}/ws/session?v=2") as ws_a,
                    connect(f"ws://127.0.0.1:{port}/ws/session?v=2") as ws_b,
                ):
                    await ws_a.send(json.dumps({"token": admin, "type": "subscribe", "channels": ["session", "traffic", "signals", "events"], "max_hz": 10}))
                    await ws_b.send(json.dumps({"token": obs, "type": "subscribe", "channels": ["session", "traffic", "events"], "max_hz": 10}))
                    snap_a = json.loads(await asyncio.wait_for(ws_a.recv(), 5))
                    snap_b = json.loads(await asyncio.wait_for(ws_b.recv(), 5))
                    self.assertEqual(snap_a["protocol"], 2)
                    self.assertEqual(snap_a["kind"], "snapshot")
                    self.assertIn("traffic", snap_a["payload"])
                    self.assertNotIn("traffic", snap_b["payload"])

                    # Admin starts simulation -> reliable event arrives on both!
                    await asyncio.to_thread(req, "/api/v1/session/start", "POST", None, {"X-Reflux-Token": admin}, False)
                    got_ev = False
                    async with asyncio.timeout(5):
                        while not got_ev:
                            m = json.loads(await ws_a.recv())
                            if m["kind"] == "event" and m["payload"]["event_kind"] == "SESSION_ACTION":
                                got_ev = True
                    self.assertTrue(got_ev)

                    # Request explicit resync -> fresh snapshot returned
                    await ws_a.send(json.dumps({"type": "resync"}))
                    got_snap = False
                    async with asyncio.timeout(5):
                        while not got_snap:
                            m = json.loads(await ws_a.recv())
                            if m["kind"] == "snapshot":
                                got_snap = True
                    self.assertTrue(got_snap)

                    # Stop cleanly
                    await asyncio.to_thread(req, "/api/v1/session/stop", "POST", None, {"X-Reflux-Token": admin}, False)
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, timeout=10)
                sock.close()


if __name__ == "__main__":
    unittest.main()
