"""Live C3-C2 benchmark: actual SUMO and Godot, same deterministic load per mode.
Run on target Windows with B09 WebSocket lock. No fake runtime or substituted result.
"""

import argparse, contextlib, ctypes, hashlib, json, math, os, shutil, statistics, subprocess, sys, tempfile, threading, time, traceback
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend"), str(ROOT / "scripts")]
from verify_native_traffic import make_fixture
from core.traffic.sumo_adapter import SumoInstallation, SumoAdapter
from core.traffic.runtime import SimulationRuntime
from core.traffic.scenario import Scenario
from geometry_pipeline.network import read_network
from geometry_pipeline.mesh import build_geometry
from render_stream.frames import FrameEncoder, LatestFrame

TARGETS = (200, 500, 1000)
TICKS = 600
STEP = 0.1


def gate(ok, name):
    if not ok:
        raise AssertionError(name)
    print("[PASS] " + name, flush=True)


def percentile(values, q):
    if not values or not all(math.isfinite(v) and v >= 0 for v in values):
        raise ValueError("invalid/empty measurement")
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def fixture_xml(count):
    if count not in (*TARGETS, 2000, 5000):
        raise ValueError("unsupported vehicle count")
    nodes, edges, routes = ET.Element("nodes"), ET.Element("edges"), ET.Element("routes")
    # 10 lanes, front-to-back insertion at rest, with generous 24 m headways.
    # 650 m reserve exceeds max 480 m travel in 60 s. Keep normal safety checks.
    length = math.ceil(count / 10) * 24 + 650
    ET.SubElement(
        routes,
        "vType",
        id="car",
        accel="2.6",
        decel="4.5",
        length="4.5",
        minGap="2.5",
        maxSpeed="8",
        sigma="0",
        speedFactor="1",
        speedDev="0",
    )
    for j in range(10):
        ET.SubElement(nodes, "node", id=f"A{j}", x="0", y=str(j * 18))
        ET.SubElement(nodes, "node", id=f"B{j}", x=str(length), y=str(j * 18))
        ET.SubElement(
            edges,
            "edge",
            id=f"E{j}",
            **{"from": f"A{j}", "to": f"B{j}", "numLanes": "1", "speed": "8"},
        )
        ET.SubElement(routes, "route", id=f"R{j}", edges=f"E{j}")
    for n in range(count - 1, -1, -1):
        j, k = n % 10, n // 10
        ET.SubElement(
            routes,
            "vehicle",
            id=f"V{n:05d}",
            type="car",
            route=f"R{j}",
            depart="0",
            departPos=str(10 + k * 24),
            departSpeed="0",
            departLane="0",
            speedFactor="1",
        )
    return nodes, edges, routes, length


def make_load(out, install, count):
    out.mkdir(parents=True, exist_ok=False)
    nodes, edges, routes, _ = fixture_xml(count)
    for xml, name in [
        (nodes, "nodes.nod.xml"),
        (edges, "edges.edg.xml"),
        (routes, "routes.rou.xml"),
    ]:
        ET.ElementTree(xml).write(out / name, encoding="utf-8", xml_declaration=True)
    with (out / "netconvert.log").open("w", encoding="utf-8") as log:
        subprocess.run(
            [
                str(install.netconvert),
                "--node-files",
                "nodes.nod.xml",
                "--edge-files",
                "edges.edg.xml",
                "--output-file",
                "load.net.xml",
                "--offset.disable-normalization",
                "true",
            ],
            cwd=out,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=45,
        )
    (out / "load.sumocfg").write_text(
        '<configuration><input><net-file value="load.net.xml"/><route-files value="routes.rou.xml"/></input><time><begin value="0"/><step-length value="0.1"/></time><processing><eager-insert value="true"/></processing></configuration>',
        encoding="utf-8",
    )
    (out / "scenario.json").write_text(
        json.dumps(
            dict(
                schema_version=1,
                map_id=f"c3c2-load-{count}",
                map_revision="1",
                config_file="load.sumocfg",
                step_ms=100,
                seed=42,
            )
        ),
        encoding="utf-8",
    )
    return Scenario.load(out / "scenario.json")


def check_load_tick(tick, active, expected, arrivals, unavailable, collisions, teleports):
    if any((arrivals, unavailable, collisions, teleports)):
        raise AssertionError(
            f"unsafe/incomplete load at tick {tick}: arrivals={arrivals}, unavailable={unavailable}, collisions={collisions}, teleports={teleports}"
        )
    if active > expected or (tick >= 10 and active != expected):
        raise AssertionError(
            f"load preflight tick {tick}: expected {expected} active, observed {active}; do not start rendering benchmark"
        )


def preflight_load(out, install, scenario, expected):
    """Unpaced actual SUMO run for every required tick, before starting Godot.
    No safety overrides or forced insertion. Same adapter/config/seed as live runs.
    """
    out.mkdir(parents=True, exist_ok=False)
    adapter = SumoAdapter(scenario, install, out / "sumo.log")
    runtime = SimulationRuntime(scenario, lambda _: adapter)
    counts = []
    report = {"status": "FAIL", "expected": expected, "ticks": 0}

    def watchdog():
        if adapter.proc is not None and adapter.proc.poll() is None:
            adapter.forced_shutdown = True
            with contextlib.suppress(OSError):
                adapter.proc.kill()

    timer = threading.Timer(120, watchdog)
    timer.daemon = True
    timer.start()
    try:
        runtime.start()
        with (out / "ticks.jsonl").open("w", encoding="utf-8") as trace:
            for i in range(1, TICKS + 1):
                snapshot = runtime.step()
                e = snapshot.engine
                active = len(e.vehicles)
                counts.append(active)
                collisions = adapter.conn.simulation.getCollidingVehiclesNumber()
                teleports = adapter.conn.simulation.getStartingTeleportNumber()
                row = dict(
                    tick=i,
                    active=active,
                    departed=len(e.departed),
                    arrivals=len(e.arrived),
                    unavailable=len(e.unavailable),
                    min_expected=e.min_expected,
                    collisions=collisions,
                    teleports=teleports,
                )
                trace.write(json.dumps(row) + "\n")
                trace.flush()
                check_load_tick(
                    i, active, expected, len(e.arrived), len(e.unavailable), collisions, teleports
                )
        runtime.stop()
        if adapter.exit_code != 0 or adapter.forced_shutdown:
            raise RuntimeError("load preflight SUMO shutdown failed")
        report["status"] = "PASS"
    except Exception as exc:
        report["error"] = repr(exc)
        raise
    finally:
        try:
            runtime.stop()
        finally:
            timer.cancel()
            report.update(
                ticks=len(counts),
                min_steady=min(counts[9:], default=None),
                max_active=max(counts, default=0),
                exit_code=adapter.exit_code,
            )
            (out / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    gate(
        report["status"] == "PASS"
        and report["ticks"] == TICKS
        and report["min_steady"] == expected,
        f"load preflight {expected} cars / {TICKS} ticks",
    )
    return report


class ProcessSampler:
    """Windows process CPU seconds and working set. CPU % = share of one logical core.
    Unsupported counters recorded as unavailable; never fabricate GPU or process metrics.
    """

    def __init__(self):
        self.last = {}
        self.rows = []
        self.error = None
        if os.name != "nt":
            self.error = "Win32 process sampling unavailable on this OS"
            return
        from ctypes import wintypes as w

        self.w = w

        class Counters(ctypes.Structure):
            _fields_ = [("cb", w.DWORD), ("PageFaultCount", w.DWORD)] + [
                (name, ctypes.c_size_t)
                for name in (
                    "PeakWorkingSetSize",
                    "WorkingSetSize",
                    "QuotaPeakPagedPoolUsage",
                    "QuotaPagedPoolUsage",
                    "QuotaPeakNonPagedPoolUsage",
                    "QuotaNonPagedPoolUsage",
                    "PagefileUsage",
                    "PeakPagefileUsage",
                )
            ]

        self.Counters = Counters
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.p = ctypes.WinDLL("psapi", use_last_error=True)
        self.k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        self.k.OpenProcess.restype = w.HANDLE
        self.k.CloseHandle.argtypes = [w.HANDLE]
        self.k.CloseHandle.restype = w.BOOL
        self.k.GetProcessTimes.argtypes = [w.HANDLE, *([ctypes.POINTER(w.FILETIME)] * 4)]
        self.k.GetProcessTimes.restype = w.BOOL
        self.p.GetProcessMemoryInfo.argtypes = [w.HANDLE, ctypes.POINTER(Counters), w.DWORD]
        self.p.GetProcessMemoryInfo.restype = w.BOOL

    def read(self, pid):
        w = self.w
        h = self.k.OpenProcess(0x1000 | 0x0400 | 0x0010, False, pid)
        if not h:
            raise OSError(ctypes.get_last_error(), "OpenProcess")
        try:
            t = [w.FILETIME() for _ in range(4)]
            c = self.Counters()
            c.cb = ctypes.sizeof(c)
            if not self.k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
                raise OSError(ctypes.get_last_error(), "GetProcessTimes")
            if not self.p.GetProcessMemoryInfo(h, ctypes.byref(c), c.cb):
                raise OSError(ctypes.get_last_error(), "GetProcessMemoryInfo")
            cpu = sum((x.dwHighDateTime << 32) + x.dwLowDateTime for x in t[2:]) / 1e7
            return cpu, c.WorkingSetSize
        finally:
            self.k.CloseHandle(h)

    def sample(self, tick, pids):
        if self.error and os.name != "nt":
            return
        for role, pid in pids.items():
            try:
                cpu, rss = self.read(pid)
                now = time.monotonic()
                prev = self.last.get(role)
                self.last[role] = (now, cpu)
                pct = (
                    None
                    if prev is None or now <= prev[0]
                    else max(0.0, (cpu - prev[1]) / (now - prev[0]) * 100)
                )
                self.rows.append(
                    dict(tick=tick, role=role, pid=pid, cpu_one_core_pct=pct, working_set_bytes=rss)
                )
            except OSError as e:
                self.error = repr(e)

    def report(self):
        return dict(samples=self.rows, error=self.error)


def metrics(r, sent, counts, steps, expected, ticks):
    # Gate measurements are based on actual renderer process intervals, not Engine FPS counters.
    rec = r["received_ticks"]
    intervals = r["frame_ms"]
    lags = r["lag_ms"]
    if not all(
        isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x == int(x)
        for x in rec
    ):
        raise ValueError("invalid received ticks")
    rec = [int(x) for x in rec]
    if (
        not rec
        or sorted(set(rec)) != rec
        or rec[-1] != ticks
        or rec[0] < 1
        or r["received"] != len(rec)
        or not set(rec) <= set(sent)
    ):
        raise ValueError("inconsistent receive trace")
    if len(lags) != len(rec) or len(counts) != ticks or len(steps) != ticks:
        raise ValueError("incomplete measurement")
    if len(intervals) < 60 or any(not math.isfinite(x) or x <= 0 for x in intervals):
        raise ValueError("insufficient/invalid render intervals")
    fps = 1000 / statistics.median(intervals)
    result = dict(
        fps_median=fps,
        p95_frame_ms=percentile(intervals, 0.95),
        p95_latency_ms=percentile(lags, 0.95),
        drop_pct=100 * (ticks - len(rec)) / ticks,
        p95_step_ms=percentile(steps, 0.95),
        min_steady_vehicles=min(counts[9:]),
        max_vehicles=max(counts),
        duration_ms=r["duration_ms"],
        draw_calls_median=statistics.median(r["draw_calls"]) if r["draw_calls"] else None,
        render_primitives_median=statistics.median(r["primitives"]) if r["primitives"] else None,
        video_memory_reported_bytes=max(r["video_mem"], default=0),
        transfers=r["transfers"],
        parts=r["parts"],
        peak_groups=r["peak_groups"],
        peak_capacity=r["peak_capacity"],
    )
    # Steady state must be reached by tick 10, not merely a peak count.
    result["checks"] = {
        "steady_sumo": result["min_steady_vehicles"] == expected
        and result["max_vehicles"] == expected,
        "steady_renderer": r["max_cars"] == expected
        and r["min_steady"] == expected
        and r["last_count"] == expected
        and r["last_part_instances"] == expected * r["parts"],
        "fps": fps >= 30,
        "frame_time": result["p95_frame_ms"] <= 50,
        "latency": result["p95_latency_ms"] <= 250,
        "delivery": result["drop_pct"] <= 5,
        "simulation_step": result["p95_step_ms"] <= 100,
        "realtime": 58000 <= r["duration_ms"] <= 62000,
        "resolution": r["viewport"] == [1920, 1080],
        "movement_interpolation": bool(r["moving"]) and r["interpolated_frames"] > 0,
        "chunk_transfer": r["transfers"] > 0 and r["peak_groups"] > r["parts"],
        "draw_metrics": bool(r["draw_calls"])
        and max(r["draw_calls"]) > 0
        and bool(r["primitives"])
        and max(r["primitives"]) > 0,
    }
    result["status"] = "PASS" if all(result["checks"].values()) else "FAIL"
    return result


def one(out, install, godot, project, scenario, network, mode, expected, ticks):
    out.mkdir(parents=True, exist_ok=False)
    geometry = build_geometry(network)
    (out / "geometry.json").write_text(json.dumps(geometry), encoding="utf-8")
    enc = FrameEncoder(network)
    mail = LatestFrame()
    connected = threading.Event()
    ack = threading.Event()
    errors = []
    client_lock = threading.Lock()
    sent = []
    counts = []
    steps = []
    encode_ms = []
    bytes_sent = []
    adapters = []
    sampler = ProcessSampler()
    godot_pid = []
    digest = hashlib.sha256()
    from websockets.sync.server import serve

    def handler(ws):
        if not client_lock.acquire(blocking=False):
            ws.close(code=1008, reason="one viewer")
            return
        try:
            if connected.is_set():
                ws.close(code=1008, reason="one session")
                return
            hello = json.loads(ws.recv(timeout=10))
            pid = hello.get("pid")
            if (
                hello.get("kind") != "ready"
                or not isinstance(pid, (int, float))
                or isinstance(pid, bool)
                or not math.isfinite(pid)
                or pid != int(pid)
                or pid <= 0
            ):
                raise ValueError("invalid viewer ready handshake")
            godot_pid.append(int(pid))
            connected.set()
            seq = 0
            while True:
                item = mail.read_after(seq, timeout=5)
                if item is None:
                    if mail.closed:
                        return
                    continue
                seq, txt = item
                ws.send(txt)
                data = json.loads(txt)
                sent.append(data["tick"])
                bytes_sent.append(len(txt.encode("utf-8")))
                if data["complete"]:
                    response = json.loads(ws.recv(timeout=5))
                    if response == {"received_tick": ticks, "run_id": data["run_id"]}:
                        ack.set()
                    else:
                        errors.append("invalid final acknowledgement")
                    return
        except Exception as e:
            errors.append(repr(e))
        finally:
            client_lock.release()

    def factory(s):
        a = SumoAdapter(s, install, out / "sumo.log")
        adapters.append(a)
        return a

    runtime = SimulationRuntime(scenario, factory)
    with serve(handler, "127.0.0.1", 0, close_timeout=2, ping_interval=10) as server:
        port = server.socket.getsockname()[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        proc = None
        timer = None

        def watchdog():
            for a in adapters:
                if a.proc is not None and a.proc.poll() is None:
                    a.forced_shutdown = True
                    with contextlib.suppress(OSError):
                        a.proc.kill()

        try:
            with (out / "godot-runtime.log").open("w", encoding="utf-8") as log:
                proc = subprocess.Popen(
                    [
                        str(godot),
                        "--path",
                        str(project),
                        "res://scalable.tscn",
                        "--",
                        str(out / "geometry.json"),
                        f"ws://127.0.0.1:{port}",
                        str(out / "godot-report.json"),
                        mode,
                        str(expected),
                    ],
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
                gate(connected.wait(25), mode + " Godot connected")
                timer = threading.Timer(100, watchdog)
                timer.daemon = True
                timer.start()
                runtime.start()
                t0 = time.monotonic()
                with (out / "ticks.jsonl").open("w", encoding="utf-8") as trace:
                    for i in range(1, ticks + 1):
                        if proc.poll() is not None:
                            raise RuntimeError("Godot exited early")
                        delay = t0 + i * STEP - time.monotonic()
                        if delay > 0:
                            time.sleep(delay)
                        t1 = time.perf_counter()
                        snap = runtime.step()
                        steps.append((time.perf_counter() - t1) * 1000)
                        if snap.engine.unavailable:
                            raise RuntimeError("SUMO unavailable vehicle state")
                        counts.append(len(snap.engine.vehicles))
                        t1 = time.perf_counter()
                        frame = enc.encode(snap, complete=i == ticks)
                        encode_ms.append((time.perf_counter() - t1) * 1000)
                        # Hash only authoritative vehicle states, ignoring wall-clock timestamps/run IDs.
                        data = json.loads(frame)
                        digest.update(
                            json.dumps(
                                data["vehicles"], sort_keys=True, separators=(",", ":")
                            ).encode()
                        )
                        digest.update(b"\n")
                        trace.write(
                            json.dumps(
                                dict(
                                    tick=i,
                                    active=counts[-1],
                                    step_ms=steps[-1],
                                    encode_ms=encode_ms[-1],
                                    elapsed_ms=(time.monotonic() - t0) * 1000,
                                    bytes=len(frame.encode("utf-8")),
                                )
                            )
                            + "\n"
                        )
                        mail.publish(frame)
                        if i % 10 == 0:
                            sampler.sample(
                                i,
                                {
                                    "python": os.getpid(),
                                    "sumo": adapters[0].proc.pid,
                                    "godot": godot_pid[0],
                                },
                            )
                gate(ack.wait(10), mode + " final acknowledgement")
                gate(proc.wait(timeout=15) == 0, mode + " Godot clean exit")
        finally:
            mail.close()
            try:
                runtime.stop()
            finally:
                if timer:
                    timer.cancel()
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                server.shutdown()
                thread.join(timeout=5)
                (out / "process_metrics.json").write_text(
                    json.dumps(sampler.report(), indent=2), encoding="utf-8"
                )
        gate(not errors and not thread.is_alive(), mode + " WebSocket lifecycle clean")
    r = json.loads((out / "godot-report.json").read_text(encoding="utf-8"))
    log = (out / "godot-runtime.log").read_text(encoding="utf-8", errors="replace")
    gate(
        not any(x in log for x in ("SCRIPT ERROR", "Parse Error", "ERROR:")),
        mode + " runtime clean log",
    )
    gate(
        r["status"] == "PASS"
        and r["mode"] == mode
        and r["last_tick"] == ticks
        and r["run_id"] == runtime.snapshot.session.run_id
        and r["geometry_hash"] == geometry["geometry_hash"],
        mode + " frame identity",
    )
    gate(adapters[0].exit_code == 0 and not adapters[0].forced_shutdown, mode + " SUMO clean exit")
    gate(
        r["parts"] >= 1
        and (
            mode == "primitive"
            or all(abs(a - b) < 0.002 for a, b in zip(r["asset_bounds"], [1.5, 1.3, 2.55]))
        ),
        mode + " mesh parts and bounds",
    )
    if mode == "inspect":
        gate(
            r["received"] >= ticks * 0.95
            and r["moving"]
            and r["interpolated_frames"] > 0
            and r["max_cars"] == max(counts),
            "inspection live vehicle/interpolation",
        )
        result = {
            "status": "PASS",
            "visual_orientation": "REQUIRES_OPERATOR",
            "received": r["received"],
            "peak_vehicles": r["max_cars"],
        }
    else:
        result = metrics(r, sent, counts, steps, expected, ticks)
        resource_ok = sampler.error is None and all(
            sum(x["role"] == role for x in sampler.rows) >= 50
            for role in ("python", "sumo", "godot")
        )
        result["checks"]["process_metrics"] = resource_ok
        if not resource_ok:
            result["status"] = "FAIL"
    result.update(
        mode=mode,
        expected=expected,
        vehicle_state_sha256=digest.hexdigest(),
        sent=len(sent),
        received=r["received"],
        bytes_sent=sum(bytes_sent),
        p95_encode_ms=percentile(encode_ms, 0.95),
        process_metrics_error=sampler.error,
        process_samples=len(sampler.rows),
        sumo_exit=adapters[0].exit_code,
        asset_bounds=r["asset_bounds"],
        viewport=r["viewport"],
        window=r["window"],
    )
    (out / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)
    return result


def run(out, stress=()):
    import websockets

    gate(websockets.__version__ == "16.1.1", "locked WebSocket dependency")
    godot = Path(os.environ["REFLUX_GODOT_CONSOLE"]).resolve()
    v = subprocess.check_output([str(godot), "--version"], text=True, timeout=15).strip()
    gate(v.startswith("4.7.2."), "Godot 4.7.2")
    m = json.loads((ROOT / "third_party/kenney-car-kit.json").read_text(encoding="utf-8"))
    for x in m["files"]:
        gate(
            hashlib.sha256((ROOT / m["destination"] / x["path"]).read_bytes()).hexdigest()
            == x["sha256"],
            "pinned " + x["path"],
        )
    install = SumoInstallation.from_environment()
    results = []
    fixtures = {}
    preflights = []
    for count in (*TARGETS, *stress):
        s = make_load(out / f"fixture-{count}", install, count)
        fixtures[count] = s
        print(f"[RUN] Load preflight {count} / {TICKS} ticks, headless", flush=True)
        preflights.append(preflight_load(out / f"preflight-{count}", install, s, count))
        (out / "load_preflights.json").write_text(
            json.dumps(preflights, indent=2), encoding="utf-8"
        )
    with tempfile.TemporaryDirectory(prefix="reflux-c3c2-") as temp:
        project = Path(temp) / "project"
        shutil.copytree(
            ROOT / "apps/urban-simulator/godot/rendering",
            project,
            ignore=shutil.ignore_patterns(".godot"),
        )
        with (out / "godot-import.log").open("w", encoding="utf-8") as log:
            subprocess.run(
                [str(godot), "--headless", "--editor", "--path", str(project), "--import"],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=120,
            )
        log = (out / "godot-import.log").read_text(encoding="utf-8", errors="replace")
        gate(
            not any(
                x in log
                for x in ("SCRIPT ERROR", "Parse Error", "Failed to load resource", "ERROR:")
            ),
            "clean Godot import",
        )
        s = make_fixture(out / "inspection-fixture", install)
        n = read_network(out / "inspection-fixture/cross.net.xml", s.map_id, s.map_revision)
        print(
            "[RUN] Inspection: cyan marker indicates expected front; capture a screenshot.",
            flush=True,
        )
        inspection = one(out / "inspect", install, godot, project, s, n, "inspect", 16, 300)
        for count in (*TARGETS, *stress):
            s = fixtures[count]
            n = read_network(s.config_file.parent / "load.net.xml", s.map_id, s.map_revision)
            pair = []
            for mode in ("primitive", "kenney"):
                print(f"[RUN] {count} vehicles / {mode} / 600 ticks", flush=True)
                result = one(
                    out / f"{count}-{mode}", install, godot, project, s, n, mode, count, TICKS
                )
                result["mandatory"] = count in TARGETS
                results.append(result)
                pair.append(result)
            same = pair[0]["vehicle_state_sha256"] == pair[1]["vehicle_state_sha256"]
            for r in pair:
                r["paired_state_equal"] = same
            (out / "partial_results.json").write_text(
                json.dumps(results, indent=2), encoding="utf-8"
            )
    passed = all(
        r["status"] == "PASS" and r["paired_state_equal"] for r in results if r["mandatory"]
    )
    return dict(
        status="PASS" if passed else "FAIL",
        inspection=inspection,
        load_preflights=preflights,
        benchmarks=results,
        scope="synthetic straight-corridor load; no full city or Command Center; visual front not automated",
        optional_stress=list(stress),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--stress", type=int, choices=(2000, 5000), nargs="*", default=[])
    a = p.parse_args()
    out = a.output.resolve()
    if out.is_relative_to(ROOT):
        raise ValueError("evidence outside repo required")
    out.mkdir(parents=True, exist_ok=False)
    try:
        r = run(out, tuple(dict.fromkeys(a.stress)))
    except Exception as e:
        traceback.print_exc()
        r = {"status": "FAIL", "error": repr(e)}
    (out / "runtime_report.json").write_text(json.dumps(r, indent=2), encoding="utf-8")
    print(json.dumps(r, indent=2))
    return 0 if r["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
