"""Native C2 acceptance: paired event experiments, exact TLS subscriptions and two apps.
Use 0.1s native physics for all runs; headless TraCI advances to 5s observation boundaries.
"""

import argparse, asyncio, contextlib, csv, json, math, os, shutil, socket, subprocess, sys, time, traceback
from pathlib import Path
from dataclasses import replace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "scripts"),
]
from scripts import compile_events as e
from scripts import generate_demand as d
from scripts.verify_gd1c1 import metrics, stats, verify_tls
from core.traffic.sumo_adapter import SumoInstallation, SumoAdapter
from geometry_pipeline.map_packages import extend_catalog
from simulator_ui.controller import WorkspaceController
from simulator_ui.observer import Observer
from shared.contracts.observer_v1 import MAX_BYTES


def qrows(out, net, plan):
    result = []
    for row in d.xml(out / "queue.xml", "queue-export").findall("data"):
        lanes = {
            x.get("id"): float(x.get("queueing_length", "0")) for x in row.findall("lanes/lane")
        }
        experimental = {
            x.get("id"): float(x.get("queueing_length_experimental", x.get("queueing_length", "0")))
            for x in row.findall("lanes/lane")
        }
        d.req(
            all(
                math.isfinite(x) and x >= 0
                for x in list(lanes.values()) + list(experimental.values())
            ),
            "native queue extent invalid",
        )
        c = plan["queue_corridor"]
        result.append(
            dict(
                time_s=float(row.get("timestep")),
                max_lane_queue_m=max(lanes.values(), default=0),
                corridor_queue_m=e.contiguous_queue(net, c, lanes) if c else 0,
                corridor_slow_queue_m=e.contiguous_queue(net, c, experimental) if c else 0,
            )
        )
    d.req(result, "empty queue series")
    with (out / "corridor-queue.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(result[0]))
        w.writeheader()
        w.writerows(result)
    return result


def paired_run(install, scenario, case, arm, out, *, experiment=None):
    out.mkdir(parents=True, exist_ok=False)
    s = replace(scenario, demand_profile=e.profile_name(case, arm))
    pkg = s.config_file.parent
    net = d.Network(pkg)
    plan_path = ROOT / "scenarios/_c2_events" / case / "plan.json"
    route, plan, _ = e.resolve(s)
    if experiment is not None:
        # Separate external headless-only experiment. Never alters the registered product plan.
        folder = Path(experiment).resolve()
        d.req(
            case == "highway" and not folder.is_relative_to(ROOT),
            "external highway experiment only",
        )
        plan_path = folder / "plan.json"
        plan = d.read(plan_path)
        routes = {a: folder / (a + ".rou.xml") for a in ("b0", "event")}
        d.req(
            all(
                p.is_file() and not p.is_symlink() and d.sha(p) == plan["route_sha256"][a]
                for a, p in routes.items()
            ),
            "external route digest",
        )
        d.req(
            e.valid_input(
                net, case, plan, d.xml(routes["b0"], "routes"), d.xml(routes["event"], "routes")
            )
            == plan["inventory"],
            "external experiment inventory",
        )
        d.req(plan["map_id"] == s.map_id and plan["seed"] == s.seed, "external experiment identity")
        route = routes[arm]
    traci, _ = install.api()
    horizon = plan["horizon_s"]
    conn = proc = engine = None
    trace = []
    t0 = time.monotonic()
    # Long native freeway stress is not comparable to the short urban cases in wall time.
    # Keep all 100ms physics, routes, safety and emissions; only extend the wall budget.
    budget = 900 if case == "highway" and experiment is None else 240
    deadline = t0 + budget
    next_progress = 0
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    args = [
        install.sumo,
        "-c",
        s.config_file,
        "--route-files",
        route,
        "--remote-port",
        str(port),
        "--seed",
        str(s.seed),
        "--step-length",
        "0.1",
        "--end",
        str(horizon),
        "--time-to-teleport",
        str(plan["teleport_wait_s"]),
        "--summary-output",
        out / "summary.xml",
        "--summary-output.period",
        "0.1",
        "--tripinfo-output",
        out / "tripinfo.xml",
        "--tripinfo-output.write-unfinished",
        "true",
        "--queue-output",
        out / "queue.xml",
        "--queue-output.period",
        "5",
        "--statistic-output",
        out / "statistics.xml",
        "--device.emissions.probability",
        "1",
        "--no-step-log",
        "true",
    ]
    d.write(
        out / "input.json",
        dict(
            case=case,
            arm=arm,
            network_sha256=plan["network_sha256"],
            route_sha256=d.sha(route),
            plan_sha256=d.sha(plan_path),
            seed=s.seed,
            step_ms=100,
            horizon_s=horizon,
            teleport_wait_s=plan["teleport_wait_s"],
            calibration="UNCALIBRATED_SYNTHETIC",
        ),
    )
    with (out / "sumo.log").open("w", encoding="utf-8") as f:
        try:
            proc = subprocess.Popen(
                [str(x) for x in args], cwd=pkg, stdout=f, stderr=subprocess.STDOUT
            )
            conn = traci.connect(
                port=port, host="127.0.0.1", numRetries=30, proc=proc, waitBetweenRetries=0.25
            )
            d.req(
                conn.getVersion()[0] == 22 and "1.28.0" in conn.getVersion()[1],
                "B09 SUMO/TraCI mismatch",
            )
            verify_tls(conn, net)
            engine = e.EventEngine(conn, plan, arm)
            now = 0.0
            # Every action hits its exact requested boundary; all native physics ticks occur.
            while now < horizon:
                d.req(
                    time.monotonic() < deadline,
                    "native run budget exceeded; preserve completed arms",
                )
                if now >= next_progress:
                    print(
                        f"[C2 native] {case}/{arm} sim={now:.0f}/{horizon}s wall={time.monotonic() - t0:.1f}s",
                        flush=True,
                    )
                    next_progress += 300
                engine.advance(now)
                if not trace or trace[-1]["phase"] != engine.phase:
                    trace.append(dict(sim_s=now, **engine.view()))
                # Five-second samples are independent of 100ms physics, with exact event boundaries.
                nxt = min(
                    horizon, now + 5, *(x for x in (plan["start_s"], plan["end_s"]) if x > now)
                )
                conn.simulationStep(nxt)
                actual = float(conn.simulation.getTime())
                d.req(abs(actual - nxt) < 1e-5, "native clock mismatch")
                now = actual
            d.req(abs(now - horizon) < 1e-5, "incomplete native horizon")
            engine.advance(now)
            d.req(
                engine.phase == ("RESTORED" if arm == "event" else "BASELINE"),
                "incomplete event lifecycle",
            )
            d.req(
                all(engine.same(engine.read(l), v) for l, v in engine.original.items()),
                "final native lane state not restored",
            )
            d.write(out / "event-audit.json", engine.report())
            d.write(out / "phase-trace.json", trace)
            verify_tls(conn, net)
        finally:
            if conn is not None:
                with contextlib.suppress(Exception):
                    conn.close(wait=False)
            if proc is not None:
                try:
                    proc.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                    raise RuntimeError("owned SUMO forced shutdown")
                d.req(proc.returncode == 0, "SUMO exit " + str(proc.returncode))
    r, h = metrics(out, route, horizon)
    q = qrows(out, net, plan)
    log = (out / "sumo.log").read_text(encoding="utf-8", errors="replace").lower()
    r.update(
        wall_s=round(time.monotonic() - t0, 2),
        traffic_output_sha256=h,
        emergency_braking_warnings=log.count("emergency braking"),
        max_corridor_queue_m=max(x["corridor_queue_m"] for x in q),
        max_corridor_slow_queue_m=max(x["corridor_slow_queue_m"] for x in q),
    )
    r["clean"] = not any(r[k] for k in ("collisions", "teleports", "discarded")) and not any(
        x in log for x in ("teleporting vehicle", "collision at", "error:")
    )
    d.write(out / "metrics.json", r)
    d.req(
        r["inserted"] > 0 and r["clean"], "native safety or insertion failure: " + case + " " + arm
    )
    if arm == "event":
        audit = d.read(out / "event-audit.json")
        d.req(
            len(audit["audit"]) == 2 * len(plan["actions"])
            and {x["operation"] for x in audit["audit"]} == {"APPLY", "RESTORE"},
            "missing action/restore native evidence",
        )
    return r


def comparison(out, case, *, experiment=None):
    plan = d.read(
        Path(experiment) / "plan.json"
        if experiment is not None
        else ROOT / "scenarios/_c2_events" / case / "plan.json"
    )
    a = d.read(out / "b0/metrics.json")
    b = d.read(out / "event/metrics.json")
    audit = d.read(out / "event/event-audit.json")
    d.req(
        a["scheduled_total"] == b["scheduled_total"] == plan["inventory"]["vehicles"],
        "paired native counts",
    )

    def readq(arm):
        with (out / arm / "corridor-queue.csv").open(encoding="utf-8", newline="") as f:
            return [{k: float(v) for k, v in x.items()} for x in csv.DictReader(f)]

    base = {x["time_s"]: x for x in readq("b0")}
    ev = readq("event")
    field = "corridor_queue_m" if case == "highway" else "max_lane_queue_m"
    end = audit["restored_s"]
    series = []
    for row in ev:
        t = row["time_s"]
        other = base.get(t)
        if other is not None:
            series.append((t, row[field], other[field], row[field] - other[field]))
    active = [x for x in series if audit["active_s"] <= x[0] < end]
    post = [x for x in series if x[0] >= end]
    excess = max((x[3] for x in active), default=0.0)
    active_max = max((x[1] for x in active), default=0.0)
    active_slow = max(
        (x["corridor_slow_queue_m"] for x in ev if audit["active_s"] <= x["time_s"] < end),
        default=0.0,
    )
    recovery = None
    # Three consecutive samples <= matched B0 +20m; not a claim that all vehicles arrived.
    if excess > 20:
        for i in range(len(post) - 2):
            if all(x[3] <= 20 for x in post[i : i + 3]):
                recovery = post[i][0] - end
                break
    r = dict(
        case=case,
        status="FUNCTIONAL_PASS",
        scheduled=a["scheduled_total"],
        planned_diversions=plan["inventory"]["diverted"],
        applied_s=audit["active_s"],
        restored_s=end,
        b0_arrived=a["arrived"],
        event_arrived=b["arrived"],
        b0_pending=a["not_inserted_due"] + a["unfinished_inserted"],
        event_pending=b["not_inserted_due"] + b["unfinished_inserted"],
        b0_max_queue_m=a["max_lane_queue_m"],
        event_max_queue_m=b["max_lane_queue_m"],
        queue_metric=field,
        max_active_excess_queue_m=round(excess, 2),
        recovery_s=recovery,
        recovery_status="NOT_OBSERVED_EXCESS"
        if excess <= 20
        else ("RECOVERY_OBSERVED" if recovery is not None else "RIGHT_CENSORED"),
        b0_corridor_queue_m=a["max_corridor_queue_m"],
        event_corridor_queue_m=b["max_corridor_queue_m"],
        event_slow_corridor_queue_m=b["max_corridor_slow_queue_m"],
        active_corridor_queue_m=active_max if case == "highway" else None,
        active_slow_corridor_queue_m=active_slow if case == "highway" else None,
        queue_4km_status=("MEASURED_4KM" if active_max >= 4000 else "NOT_REACHED_IN_SYNTHETIC_RUN")
        if case == "highway"
        else "NOT_APPLICABLE",
        interpretation="Event plus scheduled diversion versus identical demand without event; not isolated ReFlux benefit; lane-connected queue estimate, not field validation",
    )
    d.write(out / "comparison.json", r)
    with (out / "comparison.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_s", "event_queue_m", "b0_queue_m", "excess_m"])
        w.writerows(series)
    return r


def stress(out, install):
    out.mkdir(parents=True, exist_ok=False)
    catalog = extend_catalog({})
    s, n = catalog["m01"]
    scenario = replace(s, demand_profile="stress1000")
    key = "m01-stress1000"
    ws = WorkspaceController(
        {key: (scenario, n)}, lambda a, i: SumoAdapter(a, install, out / "sumo.log"), key
    )
    obs = Observer()
    rows = []
    checks = 0
    coll = tele = 0
    try:
        ws.command(dict(kind="control", action="start", request_id="start"))
        c = ws.adapters[-1].conn
        for i in range(100):
            t = time.perf_counter()
            frame = ws.step()
            t1 = time.perf_counter()
            obs.publish(ws)
            _, wire = obs.wire(obs.latest, obs.map, time.time_ns() / 1e6)
            t2 = time.perf_counter()
            d.req(
                len(wire.encode()) <= MAX_BYTES and not frame["unavailable"],
                "native state/payload mismatch",
            )
            rows.append(
                dict(
                    tick=frame["tick"],
                    active=len(frame["vehicles"]),
                    step_encode_ms=(t1 - t) * 1000,
                    observer_ms=(t2 - t1) * 1000,
                    combined_ms=(t2 - t) * 1000,
                    wire_bytes=len(wire.encode()),
                )
            )
            coll += c.simulation.getCollidingVehiclesNumber()
            tele += c.simulation.getStartingTeleportNumber()
            if i in (0, 9, 49, 99):
                native = {
                    x: (
                        c.trafficlight.getProgram(x),
                        c.trafficlight.getPhase(x),
                        c.trafficlight.getRedYellowGreenState(x),
                    )
                    for x in c.trafficlight.getIDList()
                }
                sub = {
                    x.signal_id: (x.program_id, x.phase_index, x.state)
                    for x in ws.runtime.snapshot.engine.signals
                }
                d.req(native == sub, "TLS subscription mismatch")
                checks += len(native)
        ws.command(dict(kind="control", action="pause", request_id="pause"))
        tick = ws.state()["tick"]
        ws.command(dict(kind="control", action="resume", request_id="resume"))
        d.req(ws.state()["tick"] == tick, "pause/resume tick")
        ws.command(dict(kind="control", action="stop", request_id="stop"))
        d.req(ws.status == "STOPPED", "clean stop")
    finally:
        ws.close()
    valid = rows[10:]
    d.req(
        len(valid) == 90
        and min(x["active"] for x in valid) >= 950
        and not coll
        and not tele
        and checks > 0,
        "stress safety/capacity/readback gate",
    )
    result = dict(
        status="PASS",
        requested=1000,
        peak_active=max(x["active"] for x in rows),
        mean_active=stats([x["active"] for x in valid])["mean"],
        p95_step_encode_ms=stats([x["step_encode_ms"] for x in valid])["p95"],
        p95_combined_ms=stats([x["combined_ms"] for x in valid])["p95"],
        native_signal_readbacks=checks,
        collisions=coll,
        teleports=tele,
        previous_c1_p95_combined_ms=181.9356,
        scope="100 ticks, same C1 car-only M01 workload; host-dependent comparison, not sustained certification",
    )
    result["timing_flag"] = "WITHIN_100MS" if result["p95_combined_ms"] <= 100 else "OVER_100MS"
    d.write(out / "ticks.json", rows)
    d.write(out / "stress-report.json", result)


async def live(out, install):
    from run_simulator_ui import serve_session, asset_check
    from verify_c4a_live import api, free_port
    from verify_c4b_live import Browser

    out.mkdir(parents=True, exist_ok=False)
    asset_check()
    godot = Path(os.environ["REFLUX_GODOT_CONSOLE"])
    runtime = out / "_runtime"
    runtime.mkdir()
    project = runtime / "godot-project"
    shutil.copytree(
        ROOT / "apps/urban-simulator/godot/rendering",
        project,
        ignore=shutil.ignore_patterns(".godot"),
    )
    with (out / "godot-import.log").open("w", encoding="utf-8") as f:
        await asyncio.to_thread(
            subprocess.run,
            [str(godot), "--headless", "--editor", "--path", str(project), "--import"],
            stdout=f,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=120,
        )
    d.req(
        not any(
            x in (out / "godot-import.log").read_text(encoding="utf-8", errors="replace")
            for x in ("SCRIPT ERROR", "Parse Error", "Failed to load resource")
        ),
        "Godot import error",
    )
    catalog = e.extend_events(extend_catalog({}))
    s, n = catalog["m01"]
    key = "m01-c2-demo-event"
    catalog[key] = (replace(s, demand_profile="c2-demo-event"), n)
    expected = n.map
    port, obs = free_port(), free_port()
    d.req(port != obs, "port collision")
    proc = browser = task = None
    trace = []
    session = out / "session"
    for k in ("REFLUX_D1_ACCESS", "REFLUX_D2_POLICY"):
        os.environ.pop(k, None)
    with (out / "backend.log").open("w", encoding="utf-8") as log:
        try:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    str(ROOT / "scripts/run_command_center.py"),
                    "--database",
                    str(runtime / "registry.sqlite3"),
                    "--port",
                    str(port),
                    "--observer-port",
                    str(obs),
                    "--frontend",
                    str(ROOT / "apps/command-center/frontend/dist"),
                    "--stdin-shutdown",
                ],
                stdin=subprocess.PIPE,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                d.req(proc.poll() is None, "CC exited")
                try:
                    if (await asyncio.to_thread(api, port, "/ready"))["status"] == "ready":
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.15)
            else:
                raise RuntimeError("CC readiness timeout")
            browser = Browser(out / "browser", port, (1280, 720))
            await browser.start(require_probe=True)
            task = asyncio.create_task(
                serve_session(
                    session,
                    project,
                    godot,
                    install,
                    catalog,
                    "manual",
                    key,
                    "1280x720",
                    obs,
                    gui_mode="gd1c2",
                )
            )
            for tag, phase_name in (("active", "ACTIVE"), ("restored", "RESTORED")):
                marker = session / ("phase-" + tag + ".json")
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    if task.done():
                        await task
                        raise RuntimeError("Godot finished before " + tag)
                    try:
                        phase = d.read(marker)
                        break
                    except (FileNotFoundError, json.JSONDecodeError):
                        await asyncio.sleep(0.1)
                else:
                    raise RuntimeError("Godot phase timeout " + tag)
                d.req(
                    phase["scenario"] == key
                    and phase["map_hash"] == expected.content_hash()
                    and phase["run_id"],
                    "Godot map/run mismatch",
                )
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    try:
                        snap = await asyncio.to_thread(api, port, "/api/v1/snapshot")
                        f = snap["frame"]
                        status = snap["status"]
                        if (
                            status["fresh"]
                            and status["state"] == "Paused"
                            and f["run_id"] == phase["run_id"]
                            and f["tick"] == phase["tick"]
                            and f["map_hash"] == phase["map_hash"]
                            and f["geometry_hash"] == phase["geometry_hash"]
                            and f["c2_event"]["phase"] == phase_name
                        ):
                            break
                    except (OSError, KeyError, TypeError, AssertionError):
                        pass
                    await asyncio.sleep(0.15)
                else:
                    raise RuntimeError("CC event identity mismatch " + tag)
                await browser.wait(
                    "document.querySelector('[data-testid=c2-event]')?.textContent?.includes("
                    + json.dumps(phase_name)
                    + ")",
                    timeout=8,
                )
                await browser.screenshot(out / f"cc-{tag}.png")
                trace.append(dict(godot=phase, status=status, event=f["c2_event"]))
                d.write(out / "cc-trace.json", trace)
                (session / ("ack-" + tag)).write_text("ok", encoding="ascii")
            server = await asyncio.wait_for(task, 40)
            task = None
            ui = d.read(session / "ui.json")
            d.req(
                ui["status"] == "PASS"
                and len(trace) == 2
                and trace[0]["godot"]["run_id"] == trace[1]["godot"]["run_id"],
                "C2 live evidence missing",
            )
            d.req(
                all(
                    x["exit"] == 0 and x["process_closed"] and not x["forced"]
                    for x in server["adapters"]
                ),
                "native process cleanup",
            )
            d.req(
                (session / "layout-c2-active.png").is_file()
                and (session / "layout-c2-restored.png").is_file(),
                "missing native screenshots",
            )
            d.write(
                out / "live-report.json",
                dict(
                    status="PASS",
                    checks=ui["checks"],
                    native_steps=len(server["steps_ms"]),
                    p95_step_ms=stats(server["steps_ms"])["p95"],
                    max_active=max(server["counts"], default=0),
                    scope="short event demo, simultaneous Godot/CC; headless paired experiments use full event timing",
                ),
            )
        finally:
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            try:
                if browser is not None:
                    await browser.stop()
            finally:
                if proc is not None:
                    if proc.poll() is None:
                        proc.stdin.write(b"stop\n")
                        proc.stdin.flush()
                        proc.stdin.close()
                    try:
                        code = await asyncio.to_thread(proc.wait, 12)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        await asyncio.to_thread(proc.wait, 5)
                        raise RuntimeError("CC forced shutdown")
                    d.req(code == 0, "CC exit")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--stage", choices=("arm", "pair", "compare", "stress", "live"), required=True)
    p.add_argument("--case", choices=tuple(e.CASES))
    p.add_argument("--arm", choices=("b0", "event"))
    p.add_argument("--b0", type=Path)
    p.add_argument("--event", type=Path)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    out = a.output.resolve()
    d.req(not out.is_relative_to(ROOT) and not out.exists(), "external fresh evidence required")
    install = SumoInstallation.from_environment()
    if a.stage == "compare":
        d.req(a.case and a.b0 and a.event, "case and paired arm paths required")
        out.mkdir(parents=True)
        for arm, source in (("b0", a.b0), ("event", a.event)):
            d.req(not source.resolve().is_relative_to(ROOT), "external arm evidence required")
            (out / arm).mkdir()
            for name in ("metrics.json", "corridor-queue.csv", "event-audit.json"):
                shutil.copyfile(source / name, out / arm / name)
        comparison(out, a.case)
    elif a.stage == "arm":
        d.req(a.case is not None and a.arm is not None, "case and arm required")
        catalog = extend_catalog({})
        s, _ = catalog[e.CASES[a.case]]
        paired_run(install, s, a.case, a.arm, out)
    elif a.stage == "pair":
        d.req(a.case is not None, "case required")
        out.mkdir(parents=True)
        catalog = extend_catalog({})
        s, _ = catalog[e.CASES[a.case]]
        for arm in ("b0", "event"):
            print("[C2]", a.case, arm, flush=True)
            paired_run(install, s, a.case, arm, out / arm)
        comparison(out, a.case)
    elif a.stage == "stress":
        stress(out, install)
    else:
        asyncio.run(live(out, install))


if __name__ == "__main__":
    main()
