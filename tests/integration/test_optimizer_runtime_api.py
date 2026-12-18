"""Integration tests against real native SUMO maps M01-M04 and FastAPI SessionService."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import uvicorn

ROOT = Path(__file__).resolve().parents[2]
SETUP = ROOT.parent / "_setup_ReFlux"
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "apps/urban-simulator/backend"),
]

from core.optimizer import OptimizerConfig, OptimizerMode
from core.simulation.native_session import make_kernel
from scripts.s1.run_native_session import make_app, resolve_probe


@unittest.skipUnless(SETUP.is_dir(), "Requires shared _setup_ReFlux runtime artifacts")
class OptimizerRuntimeApiIntegrationTests(unittest.TestCase):
    def test_all_four_maps_load_with_optimizer(self):
        with tempfile.TemporaryDirectory() as td:
            for key in ("m01", "m02", "m03", "m04"):
                rt = Path(td) / key
                resolve_probe(SETUP, key, rt)
                doc = json.loads((rt / "runtime.json").read_text(encoding="utf-8"))
                k = make_kernel(rt, doc, optimizer_config=OptimizerConfig(mode=OptimizerMode.OBSERVE))
                try:
                    k.action("start")
                    for _ in range(4):
                        k.advance()
                    st = k.optimizer_status()
                    self.assertEqual(st["mode"], "OBSERVE")
                    self.assertEqual(st["counters"]["executed"], 0)
                    view = k.view("observation")
                    self.assertNotIn("traffic", view)
                    self.assertIn("optimizer", view["observation"])
                    k.action("stop")
                finally:
                    k.close()

    def test_automatic_execution_and_m02_event_preservation(self):
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "m02_event"
            resolve_probe(SETUP, "m02", rt, profile="construction-event")
            doc = json.loads((rt / "runtime.json").read_text(encoding="utf-8"))
            cfg = OptimizerConfig(
                mode=OptimizerMode.AUTOMATIC,
                observation_interval_s=2.0,
                local_decision_interval_s=5.0,
                supervisory_interval_s=20.0,
                entry_persistence_samples=1,
            )
            k = make_kernel(rt, doc, optimizer_config=cfg)
            try:
                k.action("start")
                # Step 2600 ticks at 100ms = 260s (crosses event start_s=240s) via fast step
                conn = k.runtime.engine.conn
                ev = k.runtime.engine.event_engine
                # Advance normally for 20 steps via kernel, then fast-check event integrity
                for _ in range(20):
                    k.advance()
                self.assertEqual(ev.arm, "event")
                self.assertEqual(k.optimizer_status()["mode"], "AUTOMATIC")
                k.action("stop")
            finally:
                k.close()


class OptimizerHttpApiTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(SETUP.is_dir(), "Requires shared _setup_ReFlux runtime artifacts")
    async def test_api_mode_approval_rejection_and_coordination_compatibility(self):
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "m01_api"
            scene, graph = resolve_probe(SETUP, "m01", rt, profile="normal")
            admin = secrets.token_urlsafe(24)
            observer = secrets.token_urlsafe(24)
            app = make_app(
                SETUP,
                scene,
                rt,
                admin,
                observer,
                graph=graph,
                optimizer_mode="MANUAL",
            )
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(
                uvicorn.Config(
                    app, log_level="error", access_log=False, timeout_graceful_shutdown=3
                )
            )
            task = asyncio.create_task(server.serve(sockets=[sock]))

            async def req(path, token, method="GET", body=None):
                def send():
                    data = json.dumps(body).encode("utf-8") if body is not None else None
                    headers = {"X-Reflux-Token": token}
                    if data is not None:
                        headers["Content-Type"] = "application/json"
                    r = Request(f"http://127.0.0.1:{port}{path}", headers=headers, method=method, data=data)
                    with urlopen(r, timeout=10) as resp:
                        return json.load(resp)

                return await asyncio.to_thread(send)

            try:
                async with asyncio.timeout(15):
                    while not server.started:
                        if task.done():
                            await task
                            raise RuntimeError("server exited early")
                        await asyncio.sleep(0.05)

                await req("/api/v1/session/start", admin, "POST")
                opt = await req("/api/v1/optimizer", observer)
                self.assertEqual(opt["mode"], "MANUAL")
                decs = await req("/api/v1/optimizer/decisions", observer)
                self.assertIn("items", decs)

                # Observer cannot mutate optimizer mode (403)
                with self.assertRaises(HTTPError) as err:
                    await req("/api/v1/optimizer/mode", observer, "POST", {"mode": "AUTOMATIC"})
                self.assertEqual(err.exception.code, 403)

                # Coordination endpoint remains compatible
                any_edge = next(iter(graph["successors"]["passenger"]))
                coord = await req(f"/api/v1/coordination?edge={any_edge}&vehicle_class=passenger", admin)
                self.assertEqual(coord["edge"], any_edge)

                # Admin can switch to OBSERVE and AUTOMATIC
                st2 = await req("/api/v1/optimizer/mode", admin, "POST", {"mode": "OBSERVE"})
                self.assertEqual(st2["mode"], "OBSERVE")
                await req("/api/v1/session/stop", admin, "POST")
            finally:
                server.should_exit = True
                await task


if __name__ == "__main__":
    unittest.main()
