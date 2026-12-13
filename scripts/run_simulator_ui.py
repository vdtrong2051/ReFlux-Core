"""Local desktop launcher and live UI acceptance; no IOC or physical control."""

import argparse, asyncio, contextlib, json, math, os, secrets, shutil, subprocess, sys, tempfile, threading, time, traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend"), str(ROOT / "scripts")]
from benchmark_c3c2 import make_load, percentile, check_load_tick
from owner_pacing import receive_control, advance_deadline
from verify_native_traffic import make_fixture
from geometry_pipeline.network import read_network
from core.traffic.sumo_adapter import SumoInstallation, SumoAdapter
from simulator_ui.controller import WorkspaceController
from simulator_ui.observer import Observer
from urban_world.world import write_fixture, asset_check
from urban_world.live import mixed_routes, make_urban_load, CATALOG, signal_vector
from benchmark_c3c2 import preflight_load, ProcessSampler


def write(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def fixture_catalog(out, install):
    catalog = {}
    for key in ("cross", "200", "500", "1000"):
        s = (
            make_fixture(out / key, install)
            if key == "cross"
            else make_load(out / key, install, int(key))
        )
        n = read_network(
            s.config_file.parent / ("cross.net.xml" if key == "cross" else "load.net.xml"),
            s.map_id,
            s.map_revision,
        )
        catalog[key] = (s, n)
    s = write_fixture(out / "sandbox", install)
    mixed_routes(s.config_file.parent / "routes.rou.xml")
    catalog["sandbox"] = (
        s,
        read_network(s.config_file.parent / "sandbox.net.xml", s.map_id, s.map_revision),
    )
    return catalog


def validate_theme_report(ui):
    required = {
        "theme readable button states",
        "theme readable confirmation",
        "capture confirmation",
        "cancel preserves run",
    }
    checks = ui.get("checks", [])
    if (
        not isinstance(checks, list)
        or not all(isinstance(x, str) for x in checks)
        or not required <= set(checks)
    ):
        raise RuntimeError("theme/cancel evidence incomplete")


def validate_layout_report(ui, mode):
    """Independently reject missing/invalid layout or an undersized map."""
    layout = ui.get("layout_checks", [])
    if not isinstance(layout, list) or not layout:
        raise RuntimeError("missing measured layout evidence")
    tags = set()
    for row in layout:
        tag = row["tag"]
        tags.add(tag)
        w, h = row["root"]
        mw, mh = row["map"]
        hh = row["header_height"]
        th = row["toolbar_height"]
        fb = row["footer_bottom"]
        if not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for v in (w, h, mw, mh, hh, th, fb)
        ):
            raise RuntimeError("nonfinite layout measurement")
        if (
            row["problems"]
            or w <= 0
            or h <= 0
            or not 42 <= hh <= 80
            or (tag != "presentation" and not 42 <= th <= 80)
            or not w * 0.5 <= mw <= w
            or not h * 0.6 <= mh <= h
            or not 0 < fb <= h + 2
        ):
            raise RuntimeError("measured UI layout gate failed: " + tag)
    required = (
        {"initial", "restored", "presentation", "presentation-restored"}
        if mode == "smoke"
        else {"initial", "benchmark-end"}
    )
    if not required <= tags:
        raise RuntimeError("layout evidence incomplete")


async def serve_session(
    out,
    project,
    godot,
    install,
    catalog,
    mode,
    initial,
    size,
    observer_port=None,
    *,
    before_owner=None,
    window_position=None,
    shutdown_event=None,
    on_ready=None,
    gui_mode=None,
):
    from websockets.asyncio.server import serve

    out.mkdir(parents=True, exist_ok=False)
    control = None
    if shutdown_event is not None or on_ready is not None:
        from reflux_process import ManagedGuiControl

        control = ManagedGuiControl(out / "managed-control")
    controller = WorkspaceController(
        catalog, lambda s, n: SumoAdapter(s, install, out / f"sumo-{n}.log"), initial
    )
    observer = Observer()
    if observer_port is not None:
        observer.safe_publish(controller)
    token = secrets.token_urlsafe(24)
    active = False
    events = []
    steps = []
    counts = []
    failures = []
    clients = 0
    signal_trace = {}
    types_seen = set()
    sampler = ProcessSampler()
    godot_pid = None
    owner_identity = {}
    profile_enabled = os.environ.get("REFLUX_D1R_PROFILE") == "1"
    from scripts.owner_memory import OwnerMemory, real_manual
    from collections import deque

    owner_memory = OwnerMemory(audit=profile_enabled)
    # Manual production and external short reviews do not need full signal history.
    # Legacy automated tests retain their exact per-tick evidence.
    manual_history = mode == "manual"
    if manual_history:
        events = deque(maxlen=2048)
        steps = deque(maxlen=4096)
        counts = deque(maxlen=4096)
    profile_rows = deque(maxlen=4096)

    # A single connection owns the session; intentional disconnect stops SUMO.
    async def handler(ws):
        nonlocal active, clients
        if ws.request.path != "/" + token or active:
            await ws.close(1008, "local workspace only")
            return
        active = True
        clients += 1

        async def send(data):
            if observer_port is not None and data.get("kind") in (
                "map",
                "state",
                "render_snapshot",
            ):
                observer.safe_publish(controller)
            if command_control is not None and data.get("kind") in ("state", "render_snapshot"):
                data = {**data, "d3_control": command_control.display()}
            await asyncio.wait_for(
                ws.send(json.dumps(data, separators=(",", ":"), allow_nan=False)), 3
            )

        async def state():
            await send(controller.state())

        next_step = time.monotonic()
        seen = set()
        try:
            if before_owner is not None:
                await before_owner()
            await send(controller.map_message())
            await state()
            owner_memory.prepare(real_manual(mode, controller), "initial-map")
            while True:
                try:
                    raw = await receive_control(ws, next_step, controller.status == "RUNNING")
                except asyncio.TimeoutError:
                    if controller.status != "RUNNING":
                        await state()
                        continue
                    t = time.perf_counter()
                    frame = controller.step()
                    steps.append((time.perf_counter() - t) * 1000)
                    counts.append(len(frame["vehicles"]))
                    if (
                        observer_port is not None
                        and mode == "bench"
                        and "timed_start_ms" not in owner_identity
                    ):
                        owner_identity.update(
                            {
                                k: frame[k]
                                for k in (
                                    "map_id",
                                    "map_revision",
                                    "map_hash",
                                    "geometry_hash",
                                    "run_id",
                                )
                            },
                            session_id=observer.session_id,
                            timed_start_ms=frame["sent_ms"],
                        )
                    if observer_port is not None and mode == "bench" and frame["tick"] == 600:
                        owner_identity["timed_end_ms"] = frame["sent_ms"]
                    if controller.urban is not None:
                        if not manual_history:
                            signal_trace[str(frame["tick"])] = signal_vector(
                                controller.heads, frame["signals"]
                            )
                        types_seen.update(v["type_id"] for v in frame["vehicles"])
                    if mode == "bench":
                        e = controller.runtime.snapshot.engine
                        a = controller.adapters[-1]
                        check_load_tick(
                            frame["tick"],
                            len(e.vehicles),
                            int(initial),
                            len(e.arrived),
                            len(e.unavailable),
                            a.conn.simulation.getCollidingVehiclesNumber(),
                            a.conn.simulation.getStartingTeleportNumber(),
                        )
                    if mode == "bench" and frame["tick"] % 10 == 0 and godot_pid:
                        adapter = controller.adapters[-1]
                        sampler.sample(
                            frame["tick"],
                            {
                                "python": os.getpid(),
                                "sumo": adapter.proc.pid,
                                "godot_launcher": godot_pid,
                            },
                        )
                    send_start = time.perf_counter()
                    await send(frame)
                    if profile_enabled:
                        p = dict(controller.adapters[-1].last_step_profile)
                        p.update(
                            tick=frame["tick"],
                            vehicles=len(frame["vehicles"]),
                            step_ms=steps[-1],
                            send_ms=(time.perf_counter() - send_start) * 1000,
                            owner_ms=(time.perf_counter() - t) * 1000,
                        )
                        p["encode_and_runtime_ms"] = max(
                            0.0,
                            p["step_ms"]
                            - sum(
                                p.get(k, 0.0)
                                for k in (
                                    "event_ms",
                                    "native_step_ms",
                                    "vehicles_ms",
                                    "signals_ms",
                                    "counters_ms",
                                )
                            ),
                        )
                        p.update(
                            owner_start_s=t,
                            owner_end_s=time.perf_counter(),
                            gc_active=owner_memory.active,
                        )
                        profile_rows.append(p)
                    next_step = advance_deadline(next_step, time.monotonic())
                    if mode == "bench" and frame["tick"] == 600:
                        controller.runtime.pause()
                        await state()
                    continue
                req = None
                msg = None
                try:
                    msg = json.loads(raw)
                    req = msg.get("request_id") if isinstance(msg, dict) else None
                    if not isinstance(req, str) or req in seen:
                        raise ValueError("duplicate/invalid request ID")
                    seen.add(req)
                    if len(seen) > 10000:
                        raise ValueError("command budget exhausted; reconnect")
                    action = msg.get("action")
                    # Do not change GC for invalid commands issued while running.
                    if action == "select" and controller.status in ("NEW", "STOPPED"):
                        owner_memory.release("before-select")
                    if action in ("start", "reset") and controller.status in ("NEW", "STOPPED"):
                        owner_memory.prepare(real_manual(mode, controller), "before-start")
                    result = controller.command(msg)
                    action = msg["action"]
                    events.append(dict(action=action, ok=True, **result))
                    if action == "select":
                        await send(controller.map_message())
                        owner_memory.prepare(real_manual(mode, controller), "selected-map")
                    if action == "stop":
                        owner_memory.release("stopped")
                    if action in ("start", "reset"):
                        if observer_port is not None and mode == "bench":
                            owner_identity["startup_tick0_ms"] = controller.frame["sent_ms"]
                        await send(controller.frame)
                    await send(dict(kind="ack", request_id=req, ok=True))
                    await state()
                    if action in ("start", "reset", "resume"):
                        next_step = time.monotonic() + 0.1
                except (ValueError, RuntimeError) as exc:
                    events.append(
                        dict(
                            action=str(msg.get("action", "")) if isinstance(msg, dict) else "",
                            ok=False,
                            error=str(exc),
                            **controller.state(),
                        )
                    )
                    await send(dict(kind="ack", request_id=req, ok=False, error=str(exc)))
                    await state()
                    if controller.status == "FAILED":
                        failures.append(str(exc))
        except Exception as exc:
            from websockets.exceptions import ConnectionClosedOK

            if not isinstance(exc, ConnectionClosedOK):
                failures.append(repr(exc))
        finally:
            try:
                controller.close()
            except Exception as exc:
                failures.append(repr(exc))
            try:
                if observer_port is not None:
                    observer.safe_publish(controller)
            finally:
                owner_memory.release("disconnect")
                active = False

    watchdog_stop = threading.Event()
    heartbeat = [time.monotonic()]

    async def pulse():
        while True:
            heartbeat[0] = time.monotonic()
            await asyncio.sleep(0.5)

    def watchdog():
        while not watchdog_stop.wait(1):
            if time.monotonic() - heartbeat[0] < 30:
                continue
            for adapter in list(controller.adapters):
                proc = adapter.proc
                if proc is not None and proc.poll() is None:
                    adapter.forced_shutdown = True
                    with contextlib.suppress(OSError):
                        proc.kill()

    monitor = threading.Thread(target=watchdog, daemon=True)
    monitor.start()
    pulse_task = asyncio.create_task(pulse())
    try:
        with (out / "godot.log").open("w", encoding="utf-8") as log:
            from core.authority.gateway import managed_gateway

            async with (
                managed_gateway(observer, controller) as command_control,
                observer.listen(observer_port),
                serve(
                    handler,
                    "127.0.0.1",
                    0,
                    max_size=16384,
                    compression=None,
                    ping_interval=10,
                    ping_timeout=10,
                ) as server,
            ):
                port = server.sockets[0].getsockname()[1]
                cmd = [
                    str(godot),
                    "--path",
                    str(project),
                    "--resolution",
                    size,
                    "res://workspace.tscn",
                    "--",
                    f"ws://127.0.0.1:{port}/{token}",
                    gui_mode or mode,
                    str(out / "ui.json"),
                    initial,
                ]
                if control is not None:
                    cmd.append(control.directory.as_posix())
                if window_position is not None:
                    cmd[1:1] = ["--position", window_position]
                proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
                godot_pid = proc.pid
                deadline = time.monotonic() + (220 if mode != "manual" else 12 * 3600)
                try:
                    while proc.poll() is None:
                        if control is not None and control.poll(
                            shutdown_event is not None and shutdown_event.is_set(), on_ready
                        ):
                            deadline = min(deadline, time.monotonic() + 18)
                        if time.monotonic() > deadline:
                            raise TimeoutError("workspace deadline expired")
                        await asyncio.sleep(0.1)
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        await asyncio.to_thread(proc.wait, 8)
                # Closing server waits for handler's cleanup.
    finally:
        watchdog_stop.set()
        pulse_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pulse_task
        monitor.join(timeout=2)
    adapters = [
        dict(exit=a.exit_code, forced=a.forced_shutdown, process_closed=a.proc is None)
        for a in controller.adapters
    ]
    report = dict(
        mode=mode,
        scenario=initial,
        clients=clients,
        events=list(events),
        counts=list(counts),
        steps_ms=list(steps),
        adapters=adapters,
        failures=failures,
        godot_exit=proc.returncode,
        types_seen=sorted(types_seen),
    )
    if profile_enabled:
        write(out / "d1r-profile.json", list(profile_rows))
    write(out / "owner-memory.json", owner_memory.report())
    if signal_trace:
        write(out / "signal-trace.json", signal_trace)
    if owner_identity:
        write(out / "observer-identity.json", owner_identity)
    if mode == "bench":
        write(out / "process-resources.json", sampler.report())
    report["history_policy"] = {
        "manual_bounded": manual_history,
        "step_limit": 4096 if manual_history else None,
        "event_limit": 2048 if manual_history else None,
        "signal_history": not manual_history,
        "profile_limit": 4096 if profile_enabled else None,
    }
    write(out / "server.json", report)
    log_text = (out / "godot.log").read_text(encoding="utf-8", errors="replace")
    if (
        proc.returncode
        or failures
        or clients < 1
        or any(x in log_text for x in ("SCRIPT ERROR", "Parse Error", "Failed to load resource"))
        or any(a["exit"] != 0 or a["forced"] or not a["process_closed"] for a in adapters)
    ):
        raise RuntimeError("workspace runtime/lifecycle failed; inspect server.json and godot.log")
    if mode == "manual":
        return report
    ui = json.loads((out / "ui.json").read_text(encoding="utf-8"))
    report["ui"] = ui
    if controller.urban is not None:
        from urban_world.evidence import validate_live

        validate_live(ui, signal_trace, types_seen, mode)
    if ui.get("status") != "PASS":
        raise RuntimeError("UI self-test failed")
    if mode == "worldcheck":
        if not ui.get("layout_checks") or any(r["problems"] for r in ui["layout_checks"]):
            raise RuntimeError("sandbox layout invalid")
    else:
        validate_layout_report(ui, mode)
    if mode == "worldcheck":
        required = {
            "world built from pinned assets",
            "capture urban overview",
            "capture urban top",
            "sandbox live SUMO",
            "sandbox pause",
            "live vehicles in sandbox",
            "capture live sandbox",
            "sandbox stop",
            "live signal heads",
            "paused signal state",
            "hide signals",
            "show signals",
            "signal inspector",
            "capture signal inspector",
        }
        if not required <= set(ui.get("checks", [])):
            raise RuntimeError("incomplete urban world GUI evidence")
        if ui.get("world_stats", {}).get("buildings", 0) < 80:
            raise RuntimeError("missing buildings")
        if not {"start", "pause", "stop"} <= set(e["action"] for e in events if e["ok"]):
            raise RuntimeError("incomplete real sandbox lifecycle")
        for tag in ("urban-overview", "urban-top", "urban-live", "signal-inspector"):
            if not (out / ("layout-" + tag + ".png")).is_file():
                raise RuntimeError("missing screenshot " + tag)
    elif mode == "smoke":
        validate_theme_report(ui)
        successful = [e["action"] for e in events if e["ok"]]
        required = {"start", "pause", "resume", "reset", "stop", "select"}
        if not required <= set(successful) or len(adapters) < 2:
            raise AssertionError("real control sequence incomplete")
        resets = [e for e in events if e["ok"] and e["action"] == "reset"]
        if not resets or resets[0]["tick"] != 0:
            raise AssertionError("reset not tick zero")
    else:
        import statistics

        if len(counts) != 600 or min(counts[9:]) != int(initial) or max(counts) != int(initial):
            raise AssertionError("load not maintained")
        frames = ui["frame_ms"]
        lags = ui["lag_ms"]
        rec = ui["ticks"]
        if (
            sorted(set(rec)) != rec
            or not rec
            or rec[-1] != 600
            or len(lags) != len(rec)
            or len(frames) < 60
        ):
            raise AssertionError("incomplete UI benchmark")
        report["metrics"] = dict(
            fps_median=1000 / statistics.median(frames),
            p95_frame_ms=percentile(frames, 0.95),
            p95_latency_ms=percentile(lags, 0.95),
            drop_pct=100 * (600 - len(rec)) / 600,
            p95_step_ms=percentile(steps, 0.95),
            window=ui["window"],
            viewport=ui["viewport"],
            screen=ui["screen"],
            root_viewport=ui["root_viewport"],
            duration_ms=ui["duration_ms"],
            layout_checks=ui["layout_checks"],
        )
        m = report["metrics"]
        if controller.urban is not None:
            for name in ("overview", "close"):
                values = ui[name + "_frames"]
                if len(values) < 300:
                    raise AssertionError("incomplete camera segment " + name)
                metrics = dict(
                    fps_median=1000 / statistics.median(values),
                    p95_frame_ms=percentile(values, 0.95),
                    frame_samples=len(values),
                )
                if metrics["fps_median"] < 30 or metrics["p95_frame_ms"] > 50:
                    raise AssertionError("camera segment performance " + name)
                m[name] = metrics
            if any(ui.get("lod_seen", {}).get(k, 0) <= 0 for k in ("near", "far")):
                raise AssertionError("LOD paths not exercised")
            for tag in ("urban-overview", "urban-close"):
                if not (out / ("layout-" + tag + ".png")).is_file():
                    raise AssertionError("missing benchmark screenshot " + tag)
            if not ui.get("draw_samples") or not ui.get("primitive_samples"):
                raise AssertionError("missing render metrics")
            m["draw_calls_median"] = statistics.median(ui["draw_samples"])
            m["primitives_median"] = statistics.median(ui["primitive_samples"])
            m["video_memory_reported_bytes"] = max(ui["video_samples"], default=0)
            m["world_hash"] = ui["world_stats"]["world_hash"]
            m["vehicle_types"] = sorted(types_seen)
            m["lod_seen"] = ui["lod_seen"]
            m["evicted"] = ui["evicted"]
        write(out / "server.json", report)
        if not (
            m["fps_median"] >= 30
            and m["p95_frame_ms"] <= 50
            and m["p95_latency_ms"] <= 250
            and m["drop_pct"] <= 5
            and m["p95_step_ms"] <= 100
            and 58000 <= m["duration_ms"] <= 63000
            and ui["max_vehicles"] == int(initial)
            and ui["min_steady"] == int(initial)
            and ui["transfers"] > 0
            and ui["interpolated"] > 0
        ):
            raise AssertionError("UI performance gate failed")
    write(out / "server.json", report)
    return report


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--manual", action="store_true")
    p.add_argument("--size", default="1280x720")
    p.add_argument("--world", action="store_true")
    p.add_argument("--world-check", action="store_true")
    p.add_argument("--observer-port", type=int, default=8766)
    a = p.parse_args()
    if not 1 <= a.observer_port <= 65535:
        p.error("invalid observer port")
    out = a.output.resolve()
    if out.is_relative_to(ROOT):
        raise ValueError("output must be outside repository")
    out.mkdir(parents=True, exist_ok=False)
    try:
        import websockets

        if websockets.__version__ != "16.1.1":
            raise RuntimeError("B09 WebSocket lock required")
        godot = Path(os.environ["REFLUX_GODOT_CONSOLE"]).resolve()
        if not subprocess.check_output([str(godot), "--version"], text=True, timeout=15).startswith(
            "4.7.2"
        ):
            raise RuntimeError("Godot lock required")
        install = SumoInstallation.from_environment()
        asset_check()
        catalog = fixture_catalog(out / "fixtures", install)
        with tempfile.TemporaryDirectory(prefix="reflux-ui-") as temp:
            project = Path(temp) / "project"
            shutil.copytree(
                ROOT / "apps/urban-simulator/godot/rendering",
                project,
                ignore=shutil.ignore_patterns(".godot"),
            )
            with (out / "import.log").open("w", encoding="utf-8") as log:
                subprocess.run(
                    [str(godot), "--headless", "--editor", "--path", str(project), "--import"],
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    check=True,
                    timeout=120,
                )
            if any(
                x in (out / "import.log").read_text(encoding="utf-8", errors="replace")
                for x in ("SCRIPT ERROR", "Parse Error", "Failed to load resource")
            ):
                raise RuntimeError("Godot import failed")
            if a.manual:
                from geometry_pipeline.map_packages import extend_catalog

                extend_catalog(catalog)
                from scripts.generate_demand import extend_profiles

                extend_profiles(catalog)
                from scripts.compile_events import extend_events

                extend_events(catalog)
                asyncio.run(
                    serve_session(
                        out / "manual",
                        project,
                        godot,
                        install,
                        catalog,
                        "manual",
                        "sandbox" if a.world else "cross",
                        a.size,
                        a.observer_port,
                    )
                )
                r = {"status": "MANUAL_COMPLETE"}
            elif a.world_check:
                smoke = asyncio.run(
                    serve_session(
                        out / "smoke",
                        project,
                        godot,
                        install,
                        catalog,
                        "smoke",
                        "cross",
                        "1280x720",
                    )
                )
                urban = asyncio.run(
                    serve_session(
                        out / "urban",
                        project,
                        godot,
                        install,
                        catalog,
                        "worldcheck",
                        "sandbox",
                        a.size,
                    )
                )
                from verify_c3e1_world import verify_world

                headless = verify_world(out / "headless", install, catalog["sandbox"])
                if set(headless["vehicle_types"]) != set(CATALOG):
                    raise RuntimeError("mixed SUMO types missing")
                results = []
                preflights = []
                loads = {}
                for n in (200, 500, 1000):
                    s = make_urban_load(out / "fixtures" / f"urban-{n}", catalog["sandbox"][0], n)
                    loads[n] = (s, catalog["sandbox"][1])
                    preflights.append(preflight_load(out / f"preflight-{n}", install, s, n))
                for n in (200, 500, 1000):
                    print(f"[RUN] Urban benchmark {n}", flush=True)
                    b = asyncio.run(
                        serve_session(
                            out / f"urban-bench-{n}",
                            project,
                            godot,
                            install,
                            {**catalog, str(n): loads[n]},
                            "bench",
                            str(n),
                            "1920x1080" if n == 1000 else "1280x720",
                        )
                    )
                    results.append(dict(expected=n, **b["metrics"]))
                    print("[PASS] urban " + str(n), flush=True)
                if any(x["world_hash"] != headless["world_hash"] for x in results):
                    raise RuntimeError("urban benchmark world hash differs")
                r = dict(
                    status="PASS",
                    smoke=smoke["ui"],
                    urban=urban["ui"],
                    headless=headless,
                    benchmarks=results,
                    preflights=preflights,
                    scope="E2 full synthetic city; not real Da Nang corridor",
                )
            else:
                smoke = asyncio.run(
                    serve_session(
                        out / "smoke",
                        project,
                        godot,
                        install,
                        catalog,
                        "smoke",
                        "cross",
                        "1280x720",
                    )
                )
                results = []
                for n in ("200", "500", "1000"):
                    print("[RUN] Workspace Kenney " + n + " / 600 ticks", flush=True)
                    b = asyncio.run(
                        serve_session(
                            out / ("bench-" + n),
                            project,
                            godot,
                            install,
                            catalog,
                            "bench",
                            n,
                            "1920x1080" if n == "1000" else "1280x720",
                        )
                    )
                    results.append(dict(expected=int(n), **b["metrics"]))
                    print("[PASS] " + n + " " + str(b["metrics"]), flush=True)
                r = dict(
                    status="PASS",
                    smoke=smoke["ui"],
                    benchmarks=results,
                    full_hd_actual=(
                        results[-1]["window"] == [1920, 1080]
                        and results[-1]["root_viewport"] == [1920, 1080]
                    ),
                    scope="UI synthetic load; not full city; visual acceptance separate",
                )
    except Exception as exc:
        traceback.print_exc()
        r = {"status": "FAIL", "error": repr(exc)}
    write(out / "runtime_report.json", r)
    print(json.dumps(r, indent=2, ensure_ascii=False))
    return int(r["status"] == "FAIL")


if __name__ == "__main__":
    raise SystemExit("Retired entry point; use reflux.ps1 for S1")
