"""OC-06B live SUMO transport verification & benchmark (M01 dual WS v2 clients + M02-M04 init smoke)."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import time
from urllib.request import Request, urlopen

import uvicorn
from websockets.asyncio.client import connect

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


def _mem_mb() -> float | None:
    try:
        import psutil
        p = psutil.Process(os.getpid())
        return round(p.memory_info().rss / (1024 * 1024), 2)
    except Exception:
        return None


def _cpu_pct() -> float | None:
    try:
        import psutil
        return round(psutil.Process(os.getpid()).cpu_percent(interval=None), 2)
    except Exception:
        return None


async def run_m01_dual_ws_v2_benchmark() -> dict:
    t0 = time.monotonic()
    _cpu_pct()
    with tempfile.TemporaryDirectory() as td:
        rt = Path(td) / "m01_oc06b"
        scene, graph = await asyncio.to_thread(resolve_probe, SETUP, "m01", rt, profile="normal")
        admin, operator, observer = (
            secrets.token_urlsafe(24),
            secrets.token_urlsafe(24),
            secrets.token_urlsafe(24),
        )
        app = await asyncio.to_thread(
            lambda: make_app(
                SETUP,
                scene,
                rt,
                admin,
                observer,
                operator=operator,
                graph=graph,
                optimizer_mode="OBSERVE",
                auto_browser_role="OPERATOR",
            )
        )
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="error", access_log=False, timeout_graceful_shutdown=3)
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))

        def post(path: str, token: str):
            r = Request(f"http://127.0.0.1:{port}{path}", headers={"X-Reflux-Token": token}, method="POST")
            with urlopen(r, timeout=30) as resp:
                return json.load(resp)

        def get(path: str, token: str):
            r = Request(f"http://127.0.0.1:{port}{path}", headers={"X-Reflux-Token": token})
            with urlopen(r, timeout=30) as resp:
                return json.load(resp)

        try:
            async with asyncio.timeout(60):
                while not server.started:
                    await asyncio.sleep(0.05)

            await asyncio.to_thread(post, "/api/v1/session/start", admin)
            run_start = time.monotonic()

            snap_bytes_list: list[int] = []
            delta_bytes_list: list[int] = []
            shared_runs = set()
            max_sim_ms = 0
            urban_msgs = 0
            cmd_msgs = 0
            reconnect_ms = None

            async with (
                connect(f"ws://127.0.0.1:{port}/ws/session?v=2") as ws_urban,
                connect(f"ws://127.0.0.1:{port}/ws/session?v=2") as ws_cmd,
            ):
                await ws_urban.send(json.dumps({"token": operator, "type": "subscribe", "channels": ["session", "traffic", "signals", "uavs", "events"], "max_hz": 5}))
                await ws_cmd.send(json.dumps({"token": observer, "type": "subscribe", "channels": ["session", "signals", "uavs", "sensors", "optimizer", "coordination", "events"], "max_hz": 5}))

                # Collect ~30s simulated time (real-time pacing or step bursts; here live pacing runs ~30s)
                deadline = time.monotonic() + 30.0
                while time.monotonic() < deadline and max_sim_ms < 30000:
                    for name, ws in (("urban", ws_urban), ("cmd", ws_cmd)):
                        try:
                            raw = await asyncio.wait_for(ws.recv(), 0.25)
                            b = len(raw.encode("utf-8"))
                            m = json.loads(raw)
                            if name == "urban":
                                urban_msgs += 1
                            else:
                                cmd_msgs += 1
                            if m.get("run_id"):
                                shared_runs.add(m["run_id"])
                            max_sim_ms = max(max_sim_ms, int(m.get("simulation_ms", 0)))
                            if m.get("kind") == "snapshot":
                                snap_bytes_list.append(b)
                            elif m.get("kind") == "delta":
                                delta_bytes_list.append(b)
                        except asyncio.TimeoutError:
                            pass

            # Measure reconnect + snapshot resync latency
            t_rc = time.monotonic()
            async with connect(f"ws://127.0.0.1:{port}/ws/session?v=2") as ws_rc:
                await ws_rc.send(json.dumps({"token": operator, "type": "subscribe", "channels": ["session", "traffic", "uavs"], "max_hz": 5}))
                while True:
                    m = json.loads(await asyncio.wait_for(ws_rc.recv(), 10))
                    if m.get("kind") == "snapshot":
                        reconnect_ms = round((time.monotonic() - t_rc) * 1000.0, 2)
                        break

            elapsed_s = max(0.001, time.monotonic() - run_start)
            tstats = await asyncio.to_thread(get, "/api/v1/transport/stats", admin)
            cpu = _cpu_pct()
            mem = _mem_mb()
            await asyncio.to_thread(post, "/api/v1/session/stop", admin)

            ws_v2 = tstats["ws_v2"]
            out = {
                "map_key": "m01",
                "profile": "normal",
                "wall_s": round(time.monotonic() - t0, 2),
                "stream_wall_s": round(elapsed_s, 2),
                "max_simulation_ms": max_sim_ms,
                "shared_run_ids": sorted(shared_runs),
                "single_run_shared": len(shared_runs) == 1,
                "urban_msgs": urban_msgs,
                "command_msgs": cmd_msgs,
                "snapshot_bytes_mean": round(sum(snap_bytes_list) / len(snap_bytes_list), 1) if snap_bytes_list else 0,
                "snapshot_bytes_max": max(snap_bytes_list) if snap_bytes_list else 0,
                "delta_bytes_mean": round(sum(delta_bytes_list) / len(delta_bytes_list), 1) if delta_bytes_list else 0,
                "delta_bytes_max": max(delta_bytes_list) if delta_bytes_list else 0,
                "bytes_per_sec_per_client": round((ws_v2["total_bytes_sent"] / 2.0) / elapsed_s, 1),
                "last_serialization_ms": ws_v2["last_serialization_ms"],
                "max_serialization_ms": ws_v2["max_serialization_ms"],
                "dropped_vis_frames": ws_v2["dropped_vis_frames"],
                "reliable_events_published": ws_v2["reliable_events_published"],
                "reconnect_resync_latency_ms": reconnect_ms,
                "backend_cpu_pct": cpu,
                "backend_rss_mb": mem,
                "passed": bool(
                    len(shared_runs) == 1
                    and urban_msgs > 0
                    and cmd_msgs > 0
                    and len(snap_bytes_list) >= 2
                    and reconnect_ms is not None
                ),
            }
            print(
                f"[OC-06B M01 bench] sim={max_sim_ms}ms urban={urban_msgs} cmd={cmd_msgs} snap_max={out['snapshot_bytes_max']}B delta_mean={out['delta_bytes_mean']}B rc={reconnect_ms}ms passed={out['passed']}",
                flush=True,
            )
            return out
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=15)
            sock.close()


def run_m02_m04_init_smoke() -> list[dict]:
    rows = []
    for map_key, profile in (("m02", "construction-event"), ("m03", "normal"), ("m04", "highway-event")):
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / f"{map_key}_oc06b"
            resolve_probe(SETUP, map_key, rt, profile=profile)
            doc = json.loads((rt / "runtime.json").read_text(encoding="utf-8"))
            k = make_kernel(rt, doc, optimizer_config=OptimizerConfig(mode=OptimizerMode.OBSERVE), enable_infrastructure=True)
            try:
                k.action("start")
                for _ in range(5):
                    k.advance()
                sess = k.session()
                coord = k.infrastructure_coordination()
                k.action("stop")
                row = {
                    "map_key": map_key,
                    "profile": profile,
                    "map_revision": sess["map_revision"],
                    "simulation_ms": sess["simulation_ms"],
                    "cluster_station_mappings": coord["cluster_station_mappings"],
                    "wall_s": round(time.monotonic() - t0, 2),
                    "passed": bool(sess["simulation_ms"] == 500 and coord["cluster_station_mappings"] > 0),
                }
                print(f"[OC-06B init {map_key}] rev={row['map_revision']} sim={row['simulation_ms']}ms wall={row['wall_s']}s passed={row['passed']}", flush=True)
                rows.append(row)
            finally:
                k.close()
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="OC-06B live transport benchmark & M02-M04 init smoke")
    parser.add_argument("--out", default=str(SETUP / "Evidence/S1/OC-06B/PERFORMANCE_RESULTS.json"))
    args = parser.parse_args()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    m01 = asyncio.run(run_m01_dual_ws_v2_benchmark())
    m24 = run_m02_m04_init_smoke()
    payload = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "m01_dual_ws_v2_benchmark": m01,
        "m02_m04_init_smoke": m24,
        "all_passed": bool(m01["passed"] and all(r["passed"] for r in m24)),
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"[OC-06B] wrote {out_path} (all_passed={payload['all_passed']})", flush=True)
    return 0 if payload["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
