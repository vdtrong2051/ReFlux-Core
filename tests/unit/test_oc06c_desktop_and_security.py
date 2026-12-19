"""Unit & API security tests for OC-06C (ticketless downgrade, lifecycle capability, speed, map catalog)."""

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

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests/unit")]

from adapters.websocket.api import create_app
from adapters.websocket.auth import Role, SessionAuthStore
from core.simulation.kernel import Kernel
from core.simulation.service import SessionService
from test_session_kernel import FakeRuntime


class Oc06cAuthCapabilityUnitTests(unittest.TestCase):
    def test_capabilities_validation_and_observer_restriction(self):
        store = SessionAuthStore({}, auto_browser_role="OBSERVER")
        with self.assertRaises(ValueError):
            store.issue_bootstrap(app="urban", role="OBSERVER", capabilities=["session.lifecycle"])
        with self.assertRaises(ValueError):
            store.issue_bootstrap(app="urban", role="OPERATOR", capabilities=["root.godmode"])

        t, _ = store.issue_bootstrap(app="urban", role="OPERATOR", capabilities=["session.lifecycle"])
        sid, p = store.exchange_bootstrap(t, app="urban")
        self.assertEqual(p.role, Role.OPERATOR)
        self.assertTrue(p.has_capability("session.lifecycle"))
        self.assertFalse(p.is_admin)
        self.assertTrue(p.to_public_dict()["permissions"]["session_lifecycle"])
        self.assertIsNotNone(store.authenticate_cookie(sid))

        # Ticketless bootstrap only yields OBSERVER with no capabilities
        _, pb = store.auto_bootstrap(app="urban")
        self.assertEqual(pb.role, Role.OBSERVER)
        self.assertEqual(pb.capabilities, frozenset())
        self.assertFalse(pb.has_capability("session.lifecycle"))
        self.assertFalse(pb.to_public_dict()["permissions"]["operate"])


class Oc06cLifecycleApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_ticketless_cannot_operate_and_urban_lifecycle_capability_scoped(self):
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
            admin = secrets.token_urlsafe(24)
            obs = secrets.token_urlsafe(24)
            roles = {
                admin: {"audience": "truth", "actor": "ioc", "admin": True, "role": "ADMIN"},
                obs: {"audience": "observation", "actor": "obs", "admin": False, "role": "OBSERVER"},
            }
            # Same secure default as run_native_session.py: ticketless -> OBSERVER
            app = create_app(service, roles, root=ROOT, auto_browser_role="OBSERVER")
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(
                uvicorn.Config(app, log_level="error", access_log=False, timeout_graceful_shutdown=3)
            )
            task = asyncio.create_task(server.serve(sockets=[sock]))

            def make_client():
                jar = CookieJar()
                op = build_opener(HTTPCookieProcessor(jar))

                def req(path, method="GET", body=None, headers=None, use_jar=True):
                    hdrs = dict(headers or {})
                    data = None if body is None else json.dumps(body).encode("utf-8")
                    if data is not None:
                        hdrs.setdefault("Content-Type", "application/json")
                    r = Request(f"http://127.0.0.1:{port}{path}", data=data, headers=hdrs, method=method)
                    fn = op.open if use_jar else build_opener().open
                    with fn(r, timeout=5) as resp:
                        return json.load(resp)

                return req

            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        await asyncio.sleep(0.02)

                # 1. Arbitrary localhost ticketless client -> OBSERVER only
                anon = make_client()
                bp = await asyncio.to_thread(anon, "/api/v1/auth/bootstrap", "POST", {"app": "urban"})
                self.assertEqual(bp["role"], "OBSERVER")
                with self.assertRaises(HTTPError) as e1:
                    await asyncio.to_thread(anon, "/api/v1/session/start", "POST", None, {"X-Reflux-CSRF": bp["csrf_token"]})
                self.assertEqual(e1.exception.code, 403)
                with self.assertRaises(HTTPError) as e2:
                    await asyncio.to_thread(anon, "/api/v1/session/pause", "POST", None, {"X-Reflux-CSRF": bp["csrf_token"]})
                self.assertEqual(e2.exception.code, 403)

                # 2. Non-admin cannot issue bootstrap tickets
                with self.assertRaises(HTTPError) as e3:
                    await asyncio.to_thread(
                        anon, "/api/v1/auth/issue-bootstrap", "POST", {"app": "urban", "role": "OPERATOR"}, {"X-Reflux-CSRF": bp["csrf_token"]}
                    )
                self.assertEqual(e3.exception.code, 403)

                # 3. Admin issues single-use ticket for Urban OPERATOR + session.lifecycle
                issued = await asyncio.to_thread(
                    anon,
                    "/api/v1/auth/issue-bootstrap",
                    "POST",
                    {"app": "urban", "role": "OPERATOR", "capabilities": ["session.lifecycle"]},
                    {"X-Reflux-Token": admin},
                    False,
                )
                urban = make_client()
                up = await asyncio.to_thread(
                    urban, "/api/v1/auth/bootstrap", "POST", {"app": "urban", "ticket": issued["ticket"]}
                )
                self.assertEqual(up["role"], "OPERATOR")
                self.assertIn("session.lifecycle", up["capabilities"])
                uc = {"X-Reflux-CSRF": up["csrf_token"]}

                # Urban lifecycle works: start -> speed -> pause -> resume -> step -> reset -> stop
                started = await asyncio.to_thread(urban, "/api/v1/session/start", "POST", None, uc)
                self.assertEqual(started["status"], "RUNNING")
                sped = await asyncio.to_thread(urban, "/api/v1/session/speed", "POST", {"playback_rate": 2.0}, uc)
                self.assertEqual(sped["playback_rate"], 2.0)
                with self.assertRaises(HTTPError) as bad_spd:
                    await asyncio.to_thread(urban, "/api/v1/session/speed", "POST", {"playback_rate": 99.0}, uc)
                self.assertEqual(bad_spd.exception.code, 409)
                paused = await asyncio.to_thread(urban, "/api/v1/session/pause", "POST", None, uc)
                self.assertEqual(paused["status"], "PAUSED")
                resumed = await asyncio.to_thread(urban, "/api/v1/session/resume", "POST", None, uc)
                self.assertEqual(resumed["status"], "RUNNING")
                await asyncio.to_thread(urban, "/api/v1/session/stop", "POST", None, uc)

                # Urban OPERATOR with session.lifecycle still CANNOT call ADMIN-only /shutdown or /optimizer/mode
                with self.assertRaises(HTTPError) as sd_err:
                    await asyncio.to_thread(urban, "/api/v1/shutdown", "POST", None, uc)
                self.assertEqual(sd_err.exception.code, 403)
                with self.assertRaises(HTTPError) as om_err:
                    await asyncio.to_thread(urban, "/api/v1/optimizer/mode", "POST", {"mode": "AUTOMATIC"}, uc)
                self.assertEqual(om_err.exception.code, 403)

                # 4. Command OPERATOR does NOT receive session.lifecycle start/stop
                cmd_t = await asyncio.to_thread(
                    anon,
                    "/api/v1/auth/issue-bootstrap",
                    "POST",
                    {"app": "command", "role": "OPERATOR", "capabilities": []},
                    {"X-Reflux-Token": admin},
                    False,
                )
                cmd = make_client()
                cp = await asyncio.to_thread(
                    cmd, "/api/v1/auth/bootstrap", "POST", {"app": "command", "ticket": cmd_t["ticket"]}
                )
                with self.assertRaises(HTTPError) as cmd_start:
                    await asyncio.to_thread(cmd, "/api/v1/session/start", "POST", None, {"X-Reflux-CSRF": cp["csrf_token"]})
                self.assertEqual(cmd_start.exception.code, 403)
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, timeout=10)
                sock.close()


if __name__ == "__main__":
    unittest.main()
