"""Integration tests for OC-05C live SUMO closed-loop and HTTP coordination endpoint."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import unittest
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
class DistributedCoordinationRuntimeTests(unittest.TestCase):
    def test_closed_loop_sumo_mission_and_uav_feedback(self):
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "m01_coord_loop"
            resolve_probe(SETUP, "m01", rt, profile="normal")
            doc = json.loads((rt / "runtime.json").read_text(encoding="utf-8"))
            k = make_kernel(
                rt,
                doc,
                optimizer_config=OptimizerConfig(mode=OptimizerMode.AUTOMATIC),
                enable_infrastructure=True,
            )
            try:
                k.action("start")
                for _ in range(100):
                    k.advance()

                stations = list(k.infrastructure.station_manager.stations.values())
                cam_id = min(
                    (
                        min(
                            (sp.position[0] - st.position_xyz_m[0]) ** 2 + (sp.position[1] - st.position_xyz_m[1]) ** 2
                            for st in stations
                        ),
                        did,
                    )
                    for did, sp in k.infrastructure.obs_engine.specs.items()
                    if sp.kind == "FIXED_CAMERA"
                )[1]
                k.infrastructure.set_sensor_fault(cam_id, "OFFLINE")

                feedback = None
                for _ in range(550):
                    k.advance()
                    coord = k.infrastructure_coordination()
                    for req in coord.get("recent_requests", []):
                        if req.get("uav_feedback") is not None:
                            feedback = req["uav_feedback"]
                            break
                    if feedback is not None:
                        break

                self.assertIsNotNone(feedback)
                self.assertEqual(feedback["observation_class"], "UAV_SENSOR_OBSERVATION")
                self.assertEqual(k.session()["simulation_ms"], k.infrastructure_coordination()["simulation_ms"])
                k.action("stop")
            finally:
                k.close()


class DistributedCoordinationHttpTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(SETUP.is_dir(), "Requires shared _setup_ReFlux runtime artifacts")
    async def test_coordination_http_endpoint_and_shutdown(self):
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "m01_coord_http"
            scene, graph = await asyncio.to_thread(resolve_probe, SETUP, "m01", rt, profile="normal")
            admin = secrets.token_urlsafe(24)
            observer = secrets.token_urlsafe(24)
            app = await asyncio.to_thread(
                lambda: make_app(SETUP, scene, rt, admin, observer, graph=graph, optimizer_mode="OBSERVE")
            )
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(
                uvicorn.Config(app, log_level="error", access_log=False, timeout_graceful_shutdown=3)
            )
            task = asyncio.create_task(server.serve(sockets=[sock]))

            async def get(path, token):
                def send():
                    r = Request(f"http://127.0.0.1:{port}{path}", headers={"X-Reflux-Token": token})
                    with urlopen(r, timeout=45) as resp:
                        return json.load(resp)

                return await asyncio.to_thread(send)

            async def post(path, token):
                def send():
                    r = Request(f"http://127.0.0.1:{port}{path}", headers={"X-Reflux-Token": token}, method="POST")
                    with urlopen(r, timeout=45) as resp:
                        return json.load(resp)

                return await asyncio.to_thread(send)

            try:
                async with asyncio.timeout(60):
                    while not server.started:
                        await asyncio.sleep(0.05)

                await post("/api/v1/session/start", admin)
                coord = await get("/api/v1/infrastructure/coordination", observer)
                self.assertEqual(coord["optimizer_mode"], "OBSERVE")
                self.assertGreater(coord["cluster_station_mappings"], 0)
                await post("/api/v1/session/stop", admin)
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, timeout=15)


if __name__ == "__main__":
    unittest.main()
