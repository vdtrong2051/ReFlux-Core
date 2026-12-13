"""C4-A Windows gates: real API process, real Godot manual, real SUMO owner.
Unit fixtures are not used for runtime acceptance. Reports outside repository.
"""

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "scripts"),
]
from shared.contracts.observer_v1 import digest, decode, MAX_BYTES


def check(ok, name):
    if not ok:
        raise AssertionError(name)


def write(p, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def api(port, path, method="GET", data=None, expected=200):
    req = Request(
        f"http://127.0.0.1:{port}" + path,
        data=json.dumps(data).encode() if data is not None else None,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urlopen(req, timeout=2) as res:
            status = res.status
            raw = res.read()
    except HTTPError as e:
        status = e.code
        raw = e.read()
    check(status == expected, f"{method} {path}: {status} != {expected}")
    return json.loads(raw)


class Backend:
    def __init__(self, out, port, observer, db):
        self.out = out
        self.port = port
        self.observer = observer
        self.db = db
        self.proc = None
        self.log = None

    def start(self):
        self.log = self.out.open("w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "scripts/run_command_center.py"),
                "--database",
                str(self.db),
                "--port",
                str(self.port),
                "--observer-port",
                str(self.observer),
                "--stdin-shutdown",
            ],
            stdin=subprocess.PIPE,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("backend exited; inspect " + str(self.out))
            try:
                if api(self.port, "/ready")["status"] == "ready":
                    return self
            except (OSError, AssertionError):
                pass
            time.sleep(0.1)
        raise TimeoutError("backend readiness timeout")

    def stop(self):
        if self.proc is None:
            return
        try:
            if self.proc.poll() is None:
                self.proc.stdin.write(b"stop\n")
                self.proc.stdin.flush()
                self.proc.stdin.close()
            try:
                code = self.proc.wait(12)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
                raise RuntimeError("backend forced shutdown")
            check(code == 0, "backend nonzero shutdown")
        finally:
            self.log.close()
            self.proc = None


async def wait_status(port, predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        s = await asyncio.to_thread(api, port, "/api/v1/status")
        if predicate(s):
            return s
        await asyncio.sleep(0.08)
    raise AssertionError("status timeout: " + str(s))


def registry_gate(port):
    route = "/api/v1/registry/"
    for id_, data in [
        ("ioc", {"kind": "IOC", "name": "IOC test"}),
        ("zone", {"kind": "ZONE", "name": "Zone test", "parent_id": "ioc"}),
        (
            "edge",
            {"kind": "EDGE_STATION", "name": "Edge test", "parent_id": "ioc", "zone_id": "zone"},
        ),
        ("uav", {"kind": "COMMAND_UAV", "name": "UAV test", "parent_id": "edge"}),
    ]:
        r = api(port, route + id_, "PUT", data)
        check(
            r["provenance"] == "configured" and r["observed_status"] is None,
            "false observed registry state",
        )
    api(port, route + "bad", "PUT", {"kind": "fake", "name": "x"}, 422)
    api(port, route + "bad", "PUT", {"kind": "EDGE_STATION", "name": "x", "parent_id": "uav"}, 409)
    api(port, route + "ioc", "DELETE", expected=409)
    check(len(api(port, "/api/v1/audit")) == 4, "audit transaction")


async def manual(out):
    out.mkdir(parents=True, exist_ok=False)
    port = 8767
    obs = 8766
    for candidate in (port, obs):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", candidate))
    b = Backend(out / "backend.log", port, obs, out / "manual.sqlite3")
    proc = None
    trace = []
    log = None
    try:
        await asyncio.to_thread(b.start)
        check(
            api(port, "/api/v1/status")["state"] == "Standby", "backend not independently standby"
        )
        print("\n[MANUAL] Open http://127.0.0.1:8767/docs (API docs, NOT C4-B UI).", flush=True)
        print(
            "[MANUAL] In Godot: Start -> wait 3 s -> Pause -> wait 3 s -> Resume -> wait 3 s -> Reset -> wait 3 s -> Stop -> close Godot.",
            flush=True,
        )
        print(
            "[MANUAL] Check GET /api/v1/status and /api/v1/metrics in Swagger if desired. Use local simulator controls only.",
            flush=True,
        )
        log = (out / "simulator-launcher.log").open("w", encoding="utf-8")
        proc = subprocess.Popen(
            [
                sys.executable,
                str(ROOT / "scripts/run_simulator_ui.py"),
                "--manual",
                "--world",
                "--observer-port",
                str(obs),
                "--output",
                str(out / "simulator"),
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 1800
        prev = None
        while proc.poll() is None:
            if time.monotonic() > deadline:
                raise TimeoutError("manual session expired")
            s = await asyncio.to_thread(api, port, "/api/v1/status")
            key = (s["state"], s["run_id"])
            if key != prev:
                trace.append(s)
                print("[OBSERVE]", key, flush=True)
                prev = key
            await asyncio.sleep(0.15)
        check(proc.returncode == 0, "manual Godot launcher failed")
        end = await wait_status(port, lambda s: s["state"] == "Disconnected")
        trace.append(end)
        states = [x["state"] for x in trace]
        runs = [x["run_id"] for x in trace if x["state"] == "Running"]
        check(
            "Paused" in states
            and states.count("Running") >= 3
            and len(set(runs)) >= 2
            and states[-1] == "Disconnected",
            "manual lifecycle incomplete",
        )
        pause = states.index("Paused")
        check("Running" in states[pause + 1 :], "resume not observed")
        # Cross-check actual C3 owner command journal; operator action cannot be replaced by status-only inference.
        r = json.loads((out / "simulator/manual/server.json").read_text(encoding="utf-8"))
        check(
            {"start", "pause", "resume", "reset", "stop"}
            <= {e["action"] for e in r["events"] if e["ok"]},
            "owner manual commands incomplete",
        )
        check(
            not r["failures"]
            and all(
                a["exit"] == 0 and not a["forced"] and a["process_closed"] for a in r["adapters"]
            ),
            "manual owner shutdown",
        )
        check(
            input("Confirm Godot operated normally and backend status matched. Type PASS: ").strip()
            == "PASS",
            "operator did not accept",
        )
        write(out / "manual_report.json", dict(status="PASS", trace=trace, operator="PASS"))
    finally:
        write(out / "status_trace.json", trace)
        if proc is not None and proc.poll() is None:
            # Do not terminate unrelated processes. Failure needs operator close of owned Godot.
            print("Manual launcher still running: close its Godot window before retry.", flush=True)
        if log:
            log.close()
        await asyncio.to_thread(b.stop)


async def benchmark(out):
    from websockets.asyncio.client import connect
    from core.traffic.sumo_adapter import SumoInstallation, SumoAdapter
    from simulator_ui.controller import WorkspaceController
    from simulator_ui.observer import Observer
    from geometry_pipeline.network import read_network
    from urban_world.world import write_fixture
    from urban_world.live import make_urban_load, mixed_routes, signal_vector
    from benchmark_c3c2 import check_load_tick, percentile, ProcessSampler

    out.mkdir(parents=True, exist_ok=False)
    install = SumoInstallation.from_environment()
    base = write_fixture(out / "sandbox", install)
    mixed_routes(base.config_file.parent / "routes.rou.xml")
    network = read_network(
        base.config_file.parent / "sandbox.net.xml", base.map_id, base.map_revision
    )
    db = out / "cc.sqlite3"
    port = free_port()
    obs = free_port()
    check(port != obs, "port collision")
    b = Backend(out / "backend-initial.log", port, obs, db)
    results = []
    lifecycle = []
    try:
        await asyncio.to_thread(b.start)
        check(api(port, "/api/v1/status")["state"] == "Standby", "independent start")
        registry_gate(port)
        await asyncio.to_thread(b.stop)
        b = Backend(out / "backend-restart.log", port, obs, db)
        await asyncio.to_thread(b.start)
        check(
            len(api(port, "/api/v1/registry")) == 4 and len(api(port, "/api/v1/audit")) == 4,
            "persistent registry and audit",
        )
        for n in (200, 500, 1000):
            print(f"[RUN] C4-A actual SUMO {n} / 600 ticks", flush=True)
            scenario = make_urban_load(out / f"load-{n}", base, n)
            ctrl = WorkspaceController(
                {"urban": (scenario, network)},
                lambda s, i: SumoAdapter(s, install, out / f"sumo-{n}-{i}.log"),
                "urban",
            )
            observer = Observer()
            observer.publish(ctrl)
            oracle = {}
            received = {}
            lags = []
            steps = []
            counts = []
            delivery = []
            backend_gaps = []
            publish_ms = []
            oracle_ms = []
            sampler = ProcessSampler()
            seq = 0

            def action(name):
                nonlocal seq
                seq += 1
                ctrl.command(dict(kind="control", action=name, request_id=str(seq)))
                observer.publish(ctrl)

            async def consume(ws):
                while True:
                    p = decode(await ws.recv())
                    f = p["frame"]
                    s = p["status"]
                    if (
                        f is None
                        or f["run_id"] != run
                        or f["tick"] not in oracle
                        or f["tick"] in received
                    ):
                        continue
                    tick = f["tick"]
                    expected = oracle[tick]
                    check(digest(f) == expected[0], "frame differs from owner")
                    check(p["metrics"]["signal_links"] == expected[1], "signal link mismatch")
                    check(p["metrics"]["vehicle_count"] == expected[2], "vehicle count mismatch")
                    check(s["state"] == "Running", "false stale/paused during active run")
                    lag = s["received_ms"] - f["sent_ms"]
                    check(0 <= lag <= 10000, "clock/receipt measurement invalid")
                    received[tick] = True
                    lags.append(lag)
                    backend_gaps.append(s["gaps"])
                    delivery.append(max(0.0, time.time_ns() / 1e6 - f["sent_ms"]))

            try:
                async with observer.listen(obs):
                    await wait_status(
                        port,
                        lambda s: s["state"] == "Connected"
                        and s["session_id"] == observer.session_id,
                    )
                    m = api(port, "/api/v1/map")["map"]
                    check(
                        m["map_hash"] == network.map.content_hash()
                        and m["map_revision"] == network.map.revision,
                        "map hash/revision mismatch",
                    )
                    action("start")
                    run = ctrl.frame["run_id"]
                    await wait_status(
                        port,
                        lambda s: s["run_id"] == run
                        and s["tick"] == 0
                        and s["state"] == "Resynchronizing",
                    )
                    uri = f"ws://127.0.0.1:{port}/api/v1/telemetry"
                    async with (
                        connect(
                            uri, proxy=None, max_size=MAX_BYTES, close_timeout=1, compression=None
                        ) as ws,
                        connect(
                            f"ws://127.0.0.1:{obs}/observe/v1",
                            proxy=None,
                            max_queue=1,
                            max_size=MAX_BYTES,
                            close_timeout=1,
                            compression=None,
                        ) as slow,
                    ):
                        task = asyncio.create_task(consume(ws))
                        start = time.monotonic()
                        try:
                            for i in range(1, 601):
                                t = time.perf_counter()
                                f = ctrl.step()
                                steps.append((time.perf_counter() - t) * 1000)
                                e = ctrl.runtime.snapshot.engine
                                a = ctrl.adapters[-1]
                                check_load_tick(
                                    i,
                                    len(e.vehicles),
                                    n,
                                    len(e.arrived),
                                    len(e.unavailable),
                                    a.conn.simulation.getCollidingVehiclesNumber(),
                                    a.conn.simulation.getStartingTeleportNumber(),
                                )
                                counts.append(len(e.vehicles))
                                ot = time.perf_counter()
                                oracle[i] = (
                                    digest(f),
                                    signal_vector(ctrl.heads, f["signals"]),
                                    len(e.vehicles),
                                )
                                oracle_ms.append((time.perf_counter() - ot) * 1000)
                                pt = time.perf_counter()
                                observer.publish(ctrl)
                                publish_ms.append((time.perf_counter() - pt) * 1000)
                                if i % 10 == 0:
                                    sampler.sample(
                                        i,
                                        {
                                            "simulator_python": os.getpid(),
                                            "sumo": a.proc.pid,
                                            "command_center": b.proc.pid,
                                        },
                                    )
                                if task.done():
                                    task.result()
                                await asyncio.sleep(max(0, start + i * 0.1 - time.monotonic()))
                            duration = time.monotonic() - start
                            deadline = time.monotonic() + 1
                            while 600 not in received and time.monotonic() < deadline:
                                if task.done():
                                    task.result()
                                await asyncio.sleep(0.025)
                            metrics = dict(
                                expected=n,
                                ticks=600,
                                received=len(received),
                                drop_pct=100 * (600 - len(received)) / 600,
                                p95_receipt_ms=percentile(lags, 0.95),
                                p95_step_ms=percentile(steps, 0.95),
                                duration_s=duration,
                                min_steady=min(counts[9:]),
                                map_hash=m["map_hash"],
                                signal_mismatches=0,
                                identity_mismatches=0,
                                slow_observer_present=True,
                            )
                            # Diagnostic after measured interval; not a replacement for browser receipt.
                            backend = await asyncio.to_thread(api, port, "/api/v1/status")
                            metrics.update(
                                backend_tick_at_end=backend["tick"],
                                backend_gaps_at_end=backend["gaps"],
                                backend_rejected=backend["rejected"],
                                backend_gaps_seen=max(backend_gaps, default=0),
                                missing_ticks=sorted(set(range(1, 601)) - received.keys()),
                                p95_delivery_ms=percentile(delivery, 0.95),
                                p95_publish_ms=percentile(publish_ms, 0.95),
                                p95_oracle_ms=percentile(oracle_ms, 0.95),
                            )
                            gates = {
                                "terminal_tick": 600 in received,
                                "drop": metrics["drop_pct"] <= 5,
                                "receipt": metrics["p95_receipt_ms"] <= 250,
                                "step": metrics["p95_step_ms"] <= 100,
                                "duration": 58 <= duration <= 63,
                            }
                            metrics["gates"] = gates
                            write(out / f"benchmark-{n}.json", metrics)
                            write(out / f"resources-{n}.json", sampler.report())
                            print(
                                "[METRICS] "
                                + json.dumps(
                                    {k: v for k, v in metrics.items() if k != "missing_ticks"}
                                ),
                                flush=True,
                            )
                            check(
                                all(gates.values()),
                                "observation performance gate: "
                                + str([k for k, v in gates.items() if not v]),
                            )
                            results.append(metrics)
                        finally:
                            task.cancel()
                            done = await asyncio.gather(task, return_exceptions=True)
                            if not isinstance(done[0], asyncio.CancelledError):
                                if isinstance(done[0], BaseException):
                                    raise done[0]
                    # Exercise real paused clock, resync and backend disconnect outside measured 600 ticks.
                    action("pause")
                    p = await wait_status(port, lambda s: s["state"] == "Paused")
                    await asyncio.sleep(1.5)
                    p2 = api(port, "/api/v1/status")
                    check(p2["state"] == "Paused" and p2["tick"] == p["tick"], "pause heartbeat")
                    action("resume")
                    ctrl.step()
                    observer.publish(ctrl)
                    await wait_status(port, lambda s: s["state"] == "Running" and s["tick"] == 601)
                    action("reset")
                    new = ctrl.frame["run_id"]
                    check(new != run, "new run")
                    await wait_status(
                        port,
                        lambda s: s["run_id"] == new
                        and s["tick"] == 0
                        and s["state"] == "Resynchronizing",
                    )
                    # Deliberate startup timeout must still become Stale despite healthy heartbeat.
                    stale = await wait_status(port, lambda s: s["state"] == "Stale")
                    check(
                        stale["heartbeat_age_ms"] < 1000 and stale["tick"] == 0,
                        "bounded startup timeout while heartbeat healthy",
                    )
                    ctrl.step()
                    observer.publish(ctrl)
                    await wait_status(port, lambda s: s["state"] == "Running" and s["tick"] == 1)
                    # Steady running must retain the original 1s stale gate.
                    await asyncio.sleep(1.3)
                    stale = await wait_status(port, lambda s: s["state"] == "Stale")
                    check(
                        stale["heartbeat_age_ms"] < 1000 and stale["tick"] == 1,
                        "active stale detection while heartbeat healthy",
                    )
                    ctrl.step()
                    observer.publish(ctrl)
                    await wait_status(port, lambda s: s["state"] == "Running" and s["tick"] == 2)
                    await asyncio.to_thread(b.stop)
                    for i in range(10):
                        ctrl.step()
                        observer.publish(ctrl)
                    check(
                        ctrl.status == "RUNNING" and ctrl.frame["tick"] == 12,
                        "backend close stopped owner",
                    )
                    b = Backend(out / f"backend-reconnect-{n}.log", port, obs, db)
                    await asyncio.to_thread(b.start)
                    await wait_status(port, lambda s: s["run_id"] == new and s["tick"] == 12)
                    action("stop")
                    await wait_status(
                        port, lambda s: s["state"] == "Connected" and s["run_id"] is None
                    )
                    lifecycle.append(
                        dict(
                            load=n,
                            pause=True,
                            resume=True,
                            reset=True,
                            stale_recovered=True,
                            backend_closed_owner_advanced=10,
                            reconnect=True,
                            stop=True,
                        )
                    )
                await wait_status(port, lambda s: s["state"] == "Disconnected")
            finally:
                ctrl.close()
                check(
                    all(
                        a.exit_code == 0 and not a.forced_shutdown and a.proc is None
                        for a in ctrl.adapters
                    ),
                    "SUMO clean shutdown",
                )
            print("[PASS] " + str(n), flush=True)
        check(len(api(port, "/api/v1/registry")) == 4, "registry persisted across live reconnects")
    finally:
        await asyncio.to_thread(b.stop)
    from cc_backend.storage import Store

    store = Store(db)
    store.backup(out / "backup.sqlite3")
    check(len(Store(out / "backup.sqlite3").list()) == 4, "backup roundtrip")
    write(
        out / "live_report.json",
        dict(
            status="PASS",
            scope="headless real SUMO + separate FastAPI process; not C4-B visual FPS",
            benchmarks=results,
            lifecycle=lifecycle,
            registry=True,
            backup=True,
            clean_shutdown=True,
        ),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--manual", action="store_true")
    a = p.parse_args()
    out = a.output.resolve()
    if out.is_relative_to(ROOT):
        raise ValueError("evidence outside repo")
    try:
        asyncio.run(manual(out) if a.manual else benchmark(out))
    except Exception as exc:
        traceback.print_exc()
        out.mkdir(parents=True, exist_ok=True)
        write(out / "failure.json", {"status": "FAIL", "error": repr(exc)})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
