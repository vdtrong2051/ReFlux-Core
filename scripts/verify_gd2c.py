"""GD2-C scoped acceptance. Actual Observer, WorkspaceController, SUMO and CC HTTP/WS.
No Godot/browser UI, no external control, no physical devices or old soak tests.
"""

import argparse, asyncio, csv, gzip, json, math, os, socket, sys, time, uuid, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
]
from core.infrastructure.catalog import need, canonical
from core.perception.station import load_layout, union_by_lane, length
from scripts.compile_sensor_coverage import load, write
from scripts.compile_infrastructure import MAPS


def static(out):
    result = {}
    for key in MAPS:
        _, s, n, d, index, cams, cov, focus = load(key)
        ident = {
            k: d["map_identity"][k] for k in ("map_id", "map_revision", "map_hash", "geometry_hash")
        }
        ident.update(config_hash=d["config_hash"], session_id="static", run_id=key)
        from core.perception.station import Layout, PerceptionReadModel, WORKER_KEYS
        from core.perception.engine import SensorEngine

        engine = SensorEngine(index=index, cameras=cams, coverage=cov, identity=ident)
        l = Layout(
            ident,
            {r["device_id"]: r for r in d["devices"]},
            {c.device_id: c for c in cams},
            cov,
            {lid: x.geometry.stations()[-1] for lid, x in index.lanes.items()},
            engine.profile_hash,
        )
        m = PerceptionReadModel()
        m.connect()
        m.accept(
            dict(
                schema_version=1,
                kind="perception_latest",
                session_id="static",
                seq=0,
                status="RUNNING",
                identity=ident,
                tick=0,
                profile_hash=engine.profile_hash,
                packets=[],
                faults={},
                tls={},
                vms={},
                worker={k: 0 for k in WORKER_KEYS},
            ),
            l,
        )
        p = m.projection()
        need(
            p["coverage"]["available_union_m"] == 0
            and all(x["count_visible"] is None for x in p["lanes"].values()),
            "no-sample state not unknown",
        )
        need(len(p["devices"]) == len(d["devices"]), "device projection count")
        for sid in l.stations:
            a = m.projection(sid)
            need(all(x["station_id"] == sid for x in a["stations"]), "station scope")
        result[key] = dict(
            map_identity=ident,
            stations=len(l.stations),
            cameras=len(cams),
            devices=len(l.devices),
            nominal_union_m=p["coverage"]["nominal_union_m"],
            unknown_target_m=p["coverage"]["unknown_target_m"],
        )
        print("[PASS] station layout", key, flush=True)
    out.mkdir(parents=True, exist_ok=True)
    write(out / "layout-summary.json", result)


def p95(v):
    return sorted(v)[max(0, math.ceil(0.95 * len(v)) - 1)] if v else None


def request(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}" + path, timeout=2) as r:
        return json.loads(r.read()), dict(r.headers)


async def native(out):
    import uvicorn
    from websockets.asyncio.client import connect
    from cc_backend.api import Settings, create_app
    from simulator_ui.observer import Observer
    from simulator_ui.controller import WorkspaceController
    from core.traffic.sumo_adapter import SumoAdapter, SumoInstallation
    from core.perception.station import load_layout
    from urllib.parse import quote

    # Do not bind production command credentials or DB.
    os.environ.pop("REFLUX_D1_ACCESS", None)
    os.environ.pop("REFLUX_D2_POLICY", None)
    out.mkdir(parents=True, exist_ok=False)
    deadline = time.monotonic() + 180
    install = SumoInstallation.from_environment()
    folder, s, n, d, index, cams, cov, focus = load("m01")
    s2, n2 = load("m04")[1:3]
    controller = WorkspaceController(
        {"m01": (s, n), "m04": (s2, n2)},
        lambda scenario, i: SumoAdapter(scenario, install, out / f"sumo-{i}.log"),
        "m01",
    )
    observer = Observer()
    checks = {}
    timeline = []
    owner_ms = []
    handoff_ms = []
    observed_positive = 0
    peak = 0
    server = server_task = None
    port = None

    def gate(name, ok):
        need(ok, name)
        checks[name] = "PASS"
        print("[PASS]", name, flush=True)

    def cmd(action, **kw):
        controller.command(dict(kind="control", action=action, request_id=uuid.uuid4().hex, **kw))
        observer.safe_publish(controller)

    async def start_center(obsport):
        nonlocal server, server_task, port
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(Settings(out / "acceptance.sqlite3", obsport)),
                host="127.0.0.1",
                port=port,
                log_level="warning",
                timeout_graceful_shutdown=5,
                ws_max_size=1024,
                ws_per_message_deflate=False,
            )
        )
        server_task = asyncio.create_task(server.serve(sockets=[sock]))
        limit = time.monotonic() + 10
        while not server.started:
            need(not server_task.done() and time.monotonic() < limit, "CC readiness")
            await asyncio.sleep(0.02)

    async def stop_center():
        nonlocal server, server_task
        if server_task is not None:
            server.should_exit = True
            await asyncio.wait_for(server_task, 12)
            server_task = None
            server = None

    async def read(path="/api/v1/perception/snapshot"):
        return (await asyncio.to_thread(request, port, path))[0]

    async def until(pred, name, seconds=12):
        end = min(deadline, time.monotonic() + seconds)
        last = None
        while time.monotonic() < end:
            last = await read()
            if pred(last):
                return last
            await asyncio.sleep(0.08)
        raise RuntimeError(
            name
            + " timeout; last status="
            + str(last and {k: last[k] for k in ("status", "tick", "coverage")})
        )

    def row(p, id):
        return next(x for x in p["devices"] if x["device_id"] == id)

    async def step_to(tick, record=True):
        nonlocal peak, observed_positive
        while controller.runtime.snapshot.session.tick < tick:
            need(time.monotonic() < deadline, "native budget exceeded")
            t = time.perf_counter()
            controller.step()
            owner_ms.append((time.perf_counter() - t) * 1000)
            t = time.perf_counter()
            observer.safe_publish(controller)
            handoff_ms.append((time.perf_counter() - t) * 1000)
            now = controller.runtime.snapshot.session.tick
            peak = max(peak, len(controller.runtime.snapshot.engine.vehicles))
            # Small pacing allows independent WS/read model and worker to consume; no owner wait in production.
            await asyncio.sleep(0.003)
            if record and now % 20 == 0:
                p = await until(
                    lambda x: x["tick"] is not None and x["tick"] >= now, "sample delivery"
                )
                timeline.append(p)
                observed_positive += sum((v["count_visible"] or 0) > 0 for v in p["lanes"].values())
                print(
                    "[NATIVE]",
                    now,
                    "available_m",
                    round(p["coverage"]["available_union_m"], 2),
                    flush=True,
                )

    try:
        async with observer.listen(0) as obsport:
            await start_center(obsport)
            observer.safe_publish(controller)
            cmd("start")
            # Wait for both independent layout loaders before evaluating samples.
            await until(
                lambda p: p["status"] == "RUNNING"
                and p["identity"]
                and p["identity"]["map_id"] == n.map.map_id,
                "M01 bootstrap",
                20,
            )
            await step_to(50)
            p = await until(
                lambda p: p["tick"] is not None
                and p["tick"] >= 50
                and p["coverage"]["available_union_m"] > 0,
                "active samples",
            )
            base = p["coverage"]["available_union_m"]
            timeline.append(p)
            gate(
                "native_transport_and_station_agents",
                len(p["stations"]) == 3
                and sum(x["available_camera_count"] for x in p["stations"]) == 18,
            )
            gate(
                "no_ground_truth_fields",
                all(
                    k not in p for k in ("vehicles", "frame", "metrics", "min_expected", "c2_event")
                )
                and all("id" not in m for x in p["lanes"].values() for m in x["selected"]),
            )
            gate(
                "no_uav_active",
                all(
                    not x["active_capabilities"]
                    for x in p["devices"]
                    if x["subtype"].endswith("_UAV")
                ),
            )
            gate(
                "native_tls_readback",
                sum(
                    x["readback"] is not None
                    for x in p["devices"]
                    if x["subtype"] == "TRAFFIC_LIGHT"
                )
                == 272,
            )
            gate(
                "vms_modeled_readback",
                all(
                    x["readback"]["ack_status"] == "CONFIRMED"
                    for x in p["devices"]
                    if x["subtype"] == "VARIABLE_MESSAGE_SIGN"
                ),
            )
            unknown = next(k for k in index.lanes if k not in p["lanes"])
            q = await read("/api/v1/perception/lanes/" + quote(unknown, safe=""))
            gate("unknown_not_zero", q["lanes"][unknown]["count_visible"] is None)
            sid = cams[0].station_id
            st = await read("/api/v1/perception/stations/" + sid)
            gate(
                "station_scope",
                len(st["stations"]) == 1
                and all(
                    x["device_id"] in {c.device_id for c in cams if c.station_id == sid}
                    for v in st["lanes"].values()
                    for x in v["selected"]
                )
                and all(
                    x["station_id"] == sid for x in st["devices"] if x["subtype"] == "CCTV_CAMERA"
                ),
            )
            _, headers = await asyncio.to_thread(request, port, "/api/v1/snapshot")
            gate(
                "legacy_diagnostic_header",
                next((v for k, v in headers.items() if k.lower() == "x-reflux-data-mode"), None)
                == "LEGACY_DIAGNOSTIC",
            )
            # Select device with nonredundant length, verify actual geometry difference, not fixed magic threshold.
            cid = max(
                cov,
                key=lambda k: base
                - sum(
                    length(v)
                    for v in union_by_lane({i: r for i, r in cov.items() if i != k}).values()
                ),
            )
            expected = sum(
                length(v)
                for v in union_by_lane({i: r for i, r in cov.items() if i != cid}).values()
            )
            need(base - expected > 0.01, "fixture lacks exclusive camera")
            observer.perception.set_fault(cid, "LINK_OFFLINE")
            q = await until(lambda x: row(x, cid)["link_state"] == "OFFLINE", "camera fault")
            timeline.append(q)
            gate(
                "camera_loss_union",
                abs(q["coverage"]["available_union_m"] - expected) < 1e-5
                and row(q, cid)["last_sample_sim_ms"] is None,
            )
            observer.perception.set_fault(cid, None)
            q = await until(lambda x: row(x, cid)["reason"] == "RECOVERING", "recovering")
            timeline.append(q)
            gate(
                "no_old_sample_on_reconnect",
                row(q, cid)["observation_state"] == "UNKNOWN"
                and abs(q["coverage"]["available_union_m"] - expected) < 1e-5,
            )
            await step_to(70)
            q = await until(
                lambda x: row(x, cid)["observation_state"] in ("OBSERVED", "PARTIAL", "ESTIMATED"),
                "camera recovery",
            )
            timeline.append(q)
            gate(
                "fresh_sample_recovery",
                row(q, cid)["last_sample_sim_ms"] > 5000
                and abs(q["coverage"]["available_union_m"] - base) < 1e-5,
            )
            observer.perception.set_fault(sid, "LINK_OFFLINE")
            q = await until(
                lambda x: next(z for z in x["stations"] if z["station_id"] == sid)["link_state"]
                == "OFFLINE",
                "station outage",
            )
            timeline.append(q)
            gate(
                "station_offline",
                next(z for z in q["stations"] if z["station_id"] == sid)["available_camera_count"]
                == 0,
            )
            observer.perception.set_fault(sid, None)
            await until(
                lambda x: next(z for z in x["stations"] if z["station_id"] == sid)["link_state"]
                == "UNKNOWN",
                "station recovery pending",
            )
            await step_to(90)
            q = await until(
                lambda x: next(z for z in x["stations"] if z["station_id"] == sid)[
                    "available_camera_count"
                ]
                > 0,
                "station recovery",
            )
            gate("station_fresh_recovery", abs(q["coverage"]["available_union_m"] - base) < 1e-5)
            cmd("pause")
            q = await until(lambda x: x["status"] == "PAUSED", "pause")
            await asyncio.sleep(1.1)
            r = await read()
            gate(
                "pause_preserves_sim_time",
                r["tick"] == q["tick"]
                and r["status"] == "PAUSED"
                and r["coverage"] == q["coverage"],
            )
            cmd("resume")
            await step_to(900)
            gate("nonempty_native_observation", observed_positive > 0 and peak > 0)
            async with connect(
                f"ws://127.0.0.1:{port}/api/v1/perception/stream",
                max_size=8 * 1024 * 1024,
                proxy=None,
            ) as ws:
                v = json.loads(await asyncio.wait_for(ws.recv(), 3))
                gate(
                    "operational_stream",
                    v["identity"]["run_id"] == q["identity"]["run_id"] and v["source"] == "P_SIM",
                )
            await stop_center()
            await step_to(920, False)
            gate(
                "center_disconnect_owner_continues", controller.runtime.snapshot.session.tick == 920
            )
            await start_center(obsport)
            q = await until(
                lambda x: x["tick"] is not None
                and x["tick"] >= 920
                and x["coverage"]["available_union_m"] > 0,
                "CC reconnect",
                20,
            )
            gate(
                "center_reconnect",
                q["identity"]["run_id"] == controller.runtime.snapshot.session.run_id,
            )
            old_run = q["identity"]["run_id"]
            cmd("reset")
            q = await until(
                lambda x: x["identity"] is not None and x["identity"]["run_id"] != old_run, "reset"
            )
            gate("reset_clears_samples", q["tick"] == 0 and q["coverage"]["available_union_m"] == 0)
            await step_to(20, False)
            await until(
                lambda x: x["tick"] is not None
                and x["tick"] >= 20
                and x["coverage"]["available_union_m"] > 0,
                "new run data",
            )
            cmd("stop")
            await until(lambda x: x["status"] == "STOPPED", "stop")
            cmd("select", scenario="m04")
            cmd("start")
            q = await until(
                lambda x: x["identity"] and x["identity"]["map_id"] == n2.map.map_id,
                "M04 switch",
                20,
            )
            gate(
                "map_switch_isolation",
                q["tick"] == 0
                and len(q["stations"]) == 2
                and not any(x["subtype"] == "TRAFFIC_LIGHT" for x in q["devices"]),
            )
            await step_to(20, False)
            await until(
                lambda x: x["tick"] is not None
                and x["tick"] >= 20
                and x["coverage"]["available_union_m"] > 0,
                "M04 observation",
            )
            cmd("stop")
            await stop_center()
    finally:
        if server_task is not None:
            await stop_center()
        controller.close()
        with gzip.open(out / "station-observations.jsonl.gz", "wt", encoding="utf-8") as f:
            for p in timeline:
                f.write(canonical(p) + "\n")
        with (out / "coverage-timeline.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(
                ["tick", "nominal_union_m", "available_union_m", "missing_nominal_m", "status"]
            )
            w.writerows(
                [
                    p["tick"],
                    p["coverage"]["nominal_union_m"],
                    p["coverage"]["available_union_m"],
                    p["coverage"]["missing_nominal_m"],
                    p["status"],
                ]
                for p in timeline
            )
        with (out / "device-health.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(
                [
                    "tick",
                    "device_id",
                    "station_id",
                    "subtype",
                    "link_state",
                    "hardware_state",
                    "observation_state",
                    "last_sample_sim_ms",
                    "reason",
                ]
            )
            for p in timeline:
                for d in p["devices"]:
                    w.writerow(
                        [
                            p["tick"],
                            d["device_id"],
                            d["station_id"],
                            d["subtype"],
                            d["link_state"],
                            d["hardware_state"],
                            d["observation_state"],
                            d.get("last_sample_sim_ms"),
                            d["reason"],
                        ]
                    )
        with (out / "observation-latency.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(
                [
                    "sample_sim_ms",
                    "device_id",
                    "produced_wall_ms",
                    "received_wall_ms",
                    "wall_delta_ms",
                ]
            )
            seen = set()
            for p in timeline:
                for d in p["devices"]:
                    a, b = d.get("produced_wall_ms"), d.get("received_wall_ms")
                    k = (d["device_id"], d.get("last_sample_sim_ms"))
                    if a is not None and b is not None and k not in seen:
                        seen.add(k)
                        w.writerow([k[1], k[0], a, b, b - a])
        with (out / "worker-performance.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            keys = sorted(timeline[0]["worker"]) if timeline else []
            w.writerow(["tick", *keys])
            w.writerows([p["tick"], *[p["worker"][k] for k in keys]] for p in timeline)
        write(
            out / "fault-recovery.json",
            [dict(tick=p["tick"], events=p["events"]) for p in timeline if p["events"]],
        )
        # No runtime DB shipped as evidence; temporary DB isolated in evidence, then removed after service close.
        for suffix in ("", "-wal", "-shm", "-journal"):
            db = out / ("acceptance.sqlite3" + suffix)
            if db.is_file():
                db.unlink()
        write(
            out / "native-progress.json",
            dict(
                checks=checks,
                owner_step_p95_ms=p95(owner_ms),
                observer_publish_p95_ms=p95(handoff_ms),
                peak_vehicles=peak,
                observed_positive=observed_positive,
                worker_samples=[p["worker"] for p in timeline],
                owned_adapters=[
                    dict(exit_code=a.exit_code, forced_shutdown=a.forced_shutdown)
                    for a in controller.adapters
                ],
            ),
        )
    gate(
        "owned_clean_shutdown",
        all(a.exit_code == 0 and not a.forced_shutdown for a in controller.adapters)
        and observer.perception.thread is not None
        and not observer.perception.thread.is_alive(),
    )
    write(
        out / "native-summary.json",
        dict(
            status="PASS",
            checks=checks,
            owner_step_p95_ms=p95(owner_ms),
            observer_publish_p95_ms=p95(handoff_ms),
            peak_vehicles=peak,
            observed_positive=observed_positive,
            scope="HEADLESS_NATIVE_OWNER_AND_ACTUAL_CC_API_NOT_TWO_GUI_LOAD",
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mode", choices=["static", "native"], required=True)
    a = p.parse_args()
    static(a.out) if a.mode == "static" else asyncio.run(native(a.out))
