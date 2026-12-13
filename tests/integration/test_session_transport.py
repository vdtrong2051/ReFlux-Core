"""Actual loopback REST and WebSocket transport; engine injected for portable CI."""

import asyncio
import json
import secrets
import socket
import tempfile
import unittest
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from types import SimpleNamespace
import sys

import uvicorn
from websockets.asyncio.client import connect
from adapters.websocket.api import create_app
from core.simulation.kernel import Kernel
from core.simulation.service import SessionService

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
from test_session_kernel import FakeRuntime


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_clients_one_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            s = SimpleNamespace(map_id="fixture", map_revision="v1", seed=17, step_ms=100)
            service = SessionService(
                lambda: Kernel(
                    "fixture",
                    s,
                    "a" * 64,
                    "b" * 64,
                    "c" * 64,
                    lambda _: object(),
                    Path(directory) / "journal.sqlite",
                    runtime_type=FakeRuntime,
                ),
                live=False,
            )
            admin, obs = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
            roles = {
                admin: dict(audience="truth", actor="ioc", admin=True),
                obs: dict(audience="observation", actor="observer", admin=False),
            }
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(
                uvicorn.Config(
                    create_app(service, roles),
                    log_level="error",
                    access_log=False,
                    timeout_graceful_shutdown=3,
                )
            )
            task = asyncio.create_task(server.serve(sockets=[sock]))

            async def req(path, token, method="GET"):
                def send():
                    request = Request(
                        f"http://127.0.0.1:{port}" + path,
                        headers={"X-Reflux-Token": token},
                        method=method,
                    )
                    with urlopen(request, timeout=5) as response:
                        return json.load(response)

                return await asyncio.to_thread(send)

            async def read(ws, predicate):
                async with asyncio.timeout(5):
                    while True:
                        view = json.loads(await ws.recv())
                        if predicate(view["session"]):
                            return view

            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        if task.done():
                            await task
                            raise RuntimeError("server stopped early")
                        await asyncio.sleep(0.02)
                with self.assertRaises(HTTPError) as invalid:
                    await req("/api/v1/session", "invalid")
                self.assertEqual(invalid.exception.code, 401)
                with self.assertRaises(HTTPError) as denied:
                    await req("/api/v1/session/start", obs, "POST")
                self.assertEqual(denied.exception.code, 403)
                async with (
                    connect(f"ws://127.0.0.1:{port}/ws/session") as a,
                    connect(f"ws://127.0.0.1:{port}/ws/session") as b,
                ):
                    await a.send(json.dumps({"token": admin}))
                    await b.send(json.dumps({"token": obs}))
                    await req("/api/v1/session/start", admin, "POST")
                    x = await read(a, lambda s: s["status"] == "RUNNING")
                    y = await read(b, lambda s: s["status"] == "RUNNING")
                    self.assertEqual(x["session"], y["session"])
                    self.assertIn("traffic", x)
                    self.assertNotIn("traffic", y)
                    old = x["session"]["run_id"]
                    await req("/api/v1/session/pause", admin, "POST")
                    await req("/api/v1/session/step", admin, "POST")
                    x = await read(a, lambda s: s["tick"] == 1)
                    y = await read(b, lambda s: s["tick"] == 1)
                    self.assertEqual(x["session"], y["session"])
                    await req("/api/v1/session/reset", admin, "POST")
                    x = await read(a, lambda s: s["run_id"] != old)
                    y = await read(b, lambda s: s["run_id"] != old)
                    self.assertEqual(x["session"], y["session"])
                    self.assertEqual(x["session"]["tick"], 0)
                    self.assertTrue(all(e["run_id"] == x["session"]["run_id"] for e in x["events"]))
                    await req("/api/v1/session/stop", admin, "POST")
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, 10)
                sock.close()
            self.assertTrue(service.closed)
            self.assertIsNone(service.kernel.runtime.engine)


if __name__ == "__main__":
    unittest.main()
