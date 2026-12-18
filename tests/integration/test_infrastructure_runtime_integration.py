"""Short live runtime integration test verifying InfrastructureRuntime + OC-04 Optimizer coexistence."""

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
class InfrastructureRuntimeIntegrationTests(unittest.TestCase):
    def test_single_clock_coexistence_with_oc04_optimizer_and_uav_step(self):
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "m01_infra"
            resolve_probe(SETUP, "m01", rt, profile="normal")
            doc = json.loads((rt / "runtime.json").read_text(encoding="utf-8"))
            k = make_kernel(
                rt,
                doc,
                optimizer_config=OptimizerConfig(mode=OptimizerMode.OBSERVE),
                enable_infrastructure=True,
            )
            try:
                k.action("start")
                # Dispatch one SCOUT UAV and step 300 ticks (30s at 100ms) on the single kernel clock
                st = k.infrastructure_stations()[0]
                st_id = st["station_id"]
                st_pos = st["position_xyz_m"]
                uav = k.infrastructure.station_manager.dispatch_uav(
                    st_id, "SCOUT", "smoke-mis-1", (st_pos[0] + 100.0, st_pos[1] + 50.0, 45.0), loiter_s=10.0
                )
                uav.transition(uav.state.__class__("TAKEOFF"))

                for _ in range(300):
                    k.advance()

                sess = k.session()
                infra_sum = k.infrastructure_summary()
                opt_st = k.optimizer_status()
                self.assertEqual(sess["simulation_ms"], 30_000)
                self.assertEqual(infra_sum["simulation_ms"], 30_000)
                self.assertEqual(opt_st["mode"], "OBSERVE")
                self.assertEqual(opt_st["counters"]["executed"], 0)
                self.assertLess(uav.battery_pct, 100.0)
                obs_page = k.infrastructure_observations(limit=50)
                self.assertGreater(obs_page["total"], 0)
                self.assertIn("observations_summary", k.infrastructure_telemetry())

                view = k.view("observation")
                self.assertNotIn("traffic", view)
                self.assertIn("infrastructure", view["observation"])
                self.assertIn("optimizer", view["observation"])
                k.action("stop")
            finally:
                k.close()


class InfrastructureHttpApiTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(SETUP.is_dir(), "Requires shared _setup_ReFlux runtime artifacts")
    async def test_infrastructure_and_optimizer_http_endpoints_and_clean_shutdown(self):
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "m02_infra_api"
            scene, graph = await asyncio.to_thread(
                resolve_probe, SETUP, "m02", rt, profile="construction-event"
            )
            admin = secrets.token_urlsafe(24)
            observer = secrets.token_urlsafe(24)
            app = await asyncio.to_thread(
                lambda: make_app(
                    SETUP, scene, rt, admin, observer, graph=graph, optimizer_mode="OBSERVE"
                )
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

            async def post(path, token, payload=None):
                def send():
                    data = None if payload is None else json.dumps(payload).encode("utf-8")
                    hdrs = {"X-Reflux-Token": token}
                    if data is not None:
                        hdrs["Content-Type"] = "application/json"
                    r = Request(f"http://127.0.0.1:{port}{path}", data=data, headers=hdrs, method="POST")
                    with urlopen(r, timeout=45) as resp:
                        return json.load(resp)

                return await asyncio.to_thread(send)

            try:
                async with asyncio.timeout(60):
                    while not server.started:
                        if task.done():
                            await task
                            raise RuntimeError("server failed early")
                        await asyncio.sleep(0.05)

                await post("/api/v1/session/start", admin)
                inf = await get("/api/v1/infrastructure/summary", observer)
                devs = await get("/api/v1/infrastructure/devices?limit=25", observer)
                uavs = await get("/api/v1/infrastructure/uavs", observer)
                stations = await get("/api/v1/infrastructure/stations", observer)
                opt = await get("/api/v1/optimizer", observer)

                self.assertEqual(inf["registry"]["map_key"], "m02")
                self.assertEqual(len(devs["items"]), 25)
                self.assertGreater(len(uavs), 0)
                self.assertEqual(len(stations), 2)
                self.assertEqual(opt["mode"], "OBSERVE")

                # New OC-05B endpoints
                obs = await get("/api/v1/infrastructure/observations?limit=20", observer)
                tel = await get("/api/v1/infrastructure/telemetry", observer)
                cmds = await get("/api/v1/infrastructure/commands", observer)
                self.assertGreater(obs["total"], 0)
                self.assertIn("observations_summary", tel)
                self.assertEqual(cmds["total"], 0)

                st0 = stations[0]
                mis_res = await post(
                    "/api/v1/infrastructure/mission",
                    admin,
                    {
                        "station_id": st0["station_id"],
                        "role": "SCOUT",
                        "mission_id": "api-mis-1",
                        "target_xyz_m": [st0["position_xyz_m"][0] + 60.0, st0["position_xyz_m"][1], 45.0],
                        "loiter_s": 5.0,
                    },
                )
                self.assertEqual(mis_res["mission_id"], "api-mis-1")

                from urllib.error import HTTPError
                with self.assertRaises(HTTPError) as ctx:
                    await post("/api/v1/infrastructure/vms", observer, {"device_id": "x"})
                self.assertEqual(ctx.exception.code, 403)

                await post("/api/v1/session/stop", admin)
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, timeout=15)


if __name__ == "__main__":
    unittest.main()
