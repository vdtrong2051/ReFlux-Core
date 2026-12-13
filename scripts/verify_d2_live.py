"""D2 Windows acceptance: native SUMO + Godot owner + FastAPI, independent owned Jobs.
No UI operator interaction, no browser workload claim, no actual traffic outside simulator.
"""

import argparse, contextlib, json, os, secrets, sqlite3, sys, time, traceback
from pathlib import Path
from urllib.request import build_opener, ProxyHandler, Request
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
]
from shared.contracts.command_v1 import IDENTITY, now_ms
from shared.contracts.control_v1 import (
    COMMANDS,
    CLASSES,
    MAP_KEYS,
    policy_from_registry,
    policy_hash,
)
from cc_backend.storage import Store
from core.traffic.sumo_adapter import SumoInstallation
from geometry_pipeline.network import read_network
from urban_world.world import write_fixture
from reflux_process import Owned, handoff_io
import reflux as r


def need(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def p95(values):
    return sorted(values)[max(0, (95 * len(values) + 99) // 100 - 1)]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source-home", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    out = a.output.resolve()
    need(os.name == "nt", "actual Windows acceptance required")
    need(not out.is_relative_to(ROOT), "external evidence required")
    out.mkdir(parents=True, exist_ok=False)
    private = out.parent / (out.name + "-private")
    private.mkdir()
    cfg, env = r.config(a.source_home)
    env.pop("REFLUX_D1_ACCESS", None)
    env.pop("REFLUX_D2_POLICY", None)
    ports = (cfg["observer_port"], cfg["center_port"])
    opener = build_opener(ProxyHandler({}))
    token = secrets.token_hex(32)
    access = private / "d1-access.json"
    r.write(access, {"token": token})
    policy_path = private / "d2-policy.json"
    db = private / "registry.sqlite3"
    ready = private / "sim-ready.json"
    checks = {}
    events = []
    measurements = []
    shutdown = []
    processes = {}
    started = set()
    backend_count = 0
    report = {
        "status": "FAIL",
        "checks": checks,
        "events": events,
        "shutdown": shutdown,
        "scope": "actual SUMO/Godot and FastAPI, synthetic sandbox, no browser benchmark",
    }

    def mark(name):
        checks[name] = True
        print("[PASS] " + name, flush=True)

    def wait(fn, seconds, label, interval=0.15, owned=None):
        end = time.monotonic() + seconds
        last = None
        while time.monotonic() < end:
            if owned is not None and owned.proc.poll() is not None:
                raise RuntimeError(label + " process exited early: " + str(owned.proc.returncode))
            try:
                value = fn()
                if value:
                    return value
            except (OSError, ValueError, RuntimeError, KeyError) as exc:
                last = repr(exc)
            time.sleep(interval)
        raise RuntimeError(label + " timed out; last error: " + str(last))

    def free(port):
        try:
            r.port_free(port)
            return True
        except OSError:
            return False

    def http(path, method="GET", body=None, expected=200, auth=True):
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["X-Reflux-D1-Token"] = token
        req = Request(
            f"http://127.0.0.1:{ports[1]}" + path,
            data=json.dumps(body).encode() if body is not None else None,
            method=method,
            headers=headers,
        )
        try:
            with opener.open(req, timeout=20) as response:
                status = response.status
                raw = response.read()
        except HTTPError as exc:
            status = exc.code
            raw = exc.read()
        need(status == expected, f"{method} {path}: HTTP {status}, expected {expected}")
        return json.loads(raw)

    def ctx():
        return http("/api/v1/d1/context")

    def running():
        x = ctx()
        t = http("/api/v1/status", auth=False)
        return (
            x
            if x.get("status") == "RUNNING"
            and x.get("tick", 0) >= 10
            and t.get("state") == "Running"
            and t["run_id"] == x["run_id"]
            else False
        )

    def command(action, target, actor="edge-west", payload=None, **kw):
        x = ctx()
        return (
            dict(
                schema_version=1,
                command_id="d2-" + secrets.token_hex(10),
                issuer_id=actor,
                target_id=target,
                command_type=action,
                issued_ms=now_ms(),
                ttl_ms=10000,
                payload=payload or {},
                **{k: x[k] for k in IDENTITY},
            )
            | kw
        )

    def submit(cmd):
        result = http("/api/v1/d1/commands", "POST", cmd)
        events.append(
            {
                "command_id": cmd["command_id"],
                "action": cmd["command_type"],
                "issuer": cmd["issuer_id"],
                "target": cmd["target_id"],
                "state": result["state"],
                "code": (result["result"] or {}).get("code"),
                "result": result.get("result"),
            }
        )
        if result["state"] == "APPLIED":
            times = {e["state"]: e["at_ms"] for e in result["events"]}
            need(
                set(times) == {"QUEUED", "SENT", "ACKNOWLEDGED", "APPLIED"}
                and result["attempts"] == 1,
                "unexpected applied lifecycle",
            )
            if cmd["command_type"] != "INSPECT_TARGET":
                measurements.append(
                    {
                        "action": cmd["command_type"],
                        "ack_ms": times["ACKNOWLEDGED"] - times["SENT"],
                        "decision_ms": times["APPLIED"] - times["SENT"],
                    }
                )
        return result

    def applied(action, target, actor="edge-west", payload=None):
        c = command(action, target, actor, payload)
        x = submit(c)
        need(x["state"] == "APPLIED", f"{action} failed: {x.get('result')}")
        return c, x, x["result"]["detail"]["readback"]

    def reject(action, target, code, actor="edge-west", payload=None, **kw):
        x = submit(command(action, target, actor, payload, **kw))
        need(
            x["state"] == "REJECTED" and x["result"]["code"] == code,
            f"{action}: expected {code}, got {x.get('result')}",
        )

    def inspect(target, actor="ioc"):
        return applied("INSPECT_TARGET", target, actor)[2]

    def stop(name):
        owned = processes.pop(name)
        row = owned.stop(timeout=45)
        shutdown.append({"service": name, **row})
        need(
            row["clean"]
            and row["job_verified"]
            and not row["forced"]
            and row["job_active_before_cleanup"] == 0,
            name + " unclean shutdown",
        )
        return row

    def start_backend():
        nonlocal backend_count
        backend_count += 1
        wait(lambda: free(ports[1]), 15, "backend port release")
        path = private / f"backend-{backend_count}"
        path.mkdir()
        process = Owned(
            sys.executable,
            ROOT / "scripts/run_command_center.py",
            ["--database", db, "--port", ports[1], "--observer-port", ports[0], "--stdin-shutdown"],
            path / "console.log",
            env,
        )
        processes["backend"] = process
        started.add("backend")
        need(process.job_verified, "backend Job not verified")
        wait(lambda: r.ready(ports[1]), 45, "backend readiness", owned=process)
        return process.proc.pid

    try:
        for port in ports:
            need(free(port), f"port {port} occupied; no unrelated process stopped")
        # Compute actual canonical map identity using the same pinned NetConvert and
        # source definition; the subsequent owner context must independently match.
        install = SumoInstallation(env["SUMO_HOME"])
        scenario = write_fixture(private / "policy-map", install)
        net = read_network(
            scenario.config_file.parent / "sandbox.net.xml", scenario.map_id, scenario.map_revision
        )
        map_identity = dict(
            map_id=net.map.map_id,
            map_revision=net.map.revision,
            map_hash=net.map.content_hash(),
            geometry_hash=net.geometry_hash(),
        )
        candidates = [
            "J00_W0_0",
            "J00_W0_1",
            "J01_W1_0",
            "J01_W1_1",
            "J21_E1_0",
            "J21_E1_1",
            "W0_J00_0",
            "W0_J00_1",
            "J00_J10_0",
            "J00_J10_1",
            "J01_J11_0",
            "J01_J11_1",
            "W1_J01_0",
            "W1_J01_1",
        ]
        east = "J10_J20_0"
        one = "J00_J01_0"
        tls = "J10"
        lane_ids = {x["lane_id"] for x in net.map.to_dict()["lanes"]}
        need(set(candidates + [east, one]) <= lane_ids, "expected synthetic lanes missing")
        targets = {k: {"kind": "LANE", "zone": "west"} for k in candidates + [one]}
        targets[east] = {"kind": "LANE", "zone": "east"}
        targets[tls] = {"kind": "SIGNAL", "zone": "west"}
        store = Store(db)

        def registry(id_, kind, parent=None, zone=None, caps=()):
            store.put(
                id_,
                dict(
                    kind=kind,
                    name=id_,
                    parent_id=parent,
                    zone_id=zone,
                    availability="AVAILABLE",
                    capabilities=list(caps),
                    spatial=None,
                ),
            )

        registry("ioc", "IOC", caps=sorted(COMMANDS))
        registry("west", "ZONE", "ioc")
        registry("east", "ZONE", "ioc")
        registry(
            "edge-west", "EDGE_STATION", "ioc", "west", sorted(COMMANDS - {"ACTIVATE_FALLBACK"})
        )
        registry(
            "command-uav",
            "COMMAND_UAV",
            "edge-west",
            "west",
            ["INSPECT_TARGET", "REQUEST_SIGNAL_PHASE"],
        )
        registry(
            "signal-uav",
            "SIGNAL_UAV",
            "command-uav",
            "west",
            ["INSPECT_TARGET", "REQUEST_SIGNAL_PHASE"],
        )
        registry("scout-uav", "SCOUT_UAV", "command-uav", "west", ["INSPECT_TARGET"])
        registry(
            "ground",
            "GROUND_INFRASTRUCTURE",
            "edge-west",
            "west",
            ["INSPECT_TARGET", "SET_SPEED_LIMIT"],
        )
        policy = policy_from_registry(
            store.list(),
            ["ioc", "edge-west", "command-uav", "signal-uav", "scout-uav", "ground"],
            targets,
            map_identity,
            dict(
                min_speed_mps=2,
                max_speed_mps=13.89,
                min_green_s=5,
                max_green_s=60,
                max_lease_ms=30000,
                heartbeat_timeout_ms=3000,
            ),
        )
        r.write(policy_path, policy)
        r.write(out / "policy.json", policy)
        mark("registry_delegation_and_map_policy")
        env["REFLUX_D1_ACCESS"] = str(access)
        env["REFLUX_D2_POLICY"] = str(policy_path)
        old_backend = start_backend()
        sp = private / "simulator"
        sp.mkdir()
        sim = Owned(
            sys.executable,
            ROOT / "scripts/reflux_managed_gui.py",
            [
                "simulator",
                "--output",
                sp / "runtime",
                "--ready",
                ready,
                "--port",
                ports[1],
                "--observer-port",
                ports[0],
                "--size",
                cfg["simulator_size"],
                "--auto-start",
            ],
            sp / "console.log",
            env,
        )
        processes["simulator"] = sim
        started.add("simulator")
        need(sim.job_verified, "simulator Job not verified")
        wait(lambda: ready.is_file(), 180, "actual Godot owner readiness", owned=sim)
        x = wait(running, 60, "SUMO owner and observer convergence", owned=sim)
        need(
            all(x[k] == map_identity[k] for k in MAP_KEYS)
            and x["d2"]["policy_hash"] == policy_hash(policy),
            "policy does not match actual runtime",
        )
        need(sim.job.count() >= 3, "SUMO/Godot descendants missing")
        initial_run = x["run_id"]
        mark("actual_owner_and_policy_identity")
        # Wait one heartbeat interval after owner startup before issuing changes.
        time.sleep(0.8)
        # Negative commands must pass through gateway and create real journal decisions.
        lane = candidates[0]
        reject(
            "SET_SPEED_LIMIT",
            lane,
            "AUTHORITY_DENIED",
            "scout-uav",
            {"speed_mps": 5, "lease_ms": 10000},
        )
        reject(
            "SET_SPEED_LIMIT",
            east,
            "OUTSIDE_JURISDICTION",
            payload={"speed_mps": 5, "lease_ms": 10000},
        )
        reject(
            "SET_SPEED_LIMIT",
            lane,
            "SPEED_OUT_OF_BOUNDS",
            payload={"speed_mps": 99, "lease_ms": 10000},
        )
        reject(
            "SET_SPEED_LIMIT",
            lane,
            "CONTEXT_MISMATCH",
            payload={"speed_mps": 5, "lease_ms": 10000},
            run_id="obsolete",
        )
        reject(
            "CLOSE_LANE", lane, "EXPIRED", payload={"lease_ms": 10000}, issued_ms=now_ms() - 11000
        )
        mark("negative_authority_context_and_bounds")
        original = inspect(lane)
        c, x, row = applied("SET_SPEED_LIMIT", lane, payload={"speed_mps": 5, "lease_ms": 15000})
        need(
            abs(row["speed_mps"] - 5) < 0.02 and abs(inspect(lane)["speed_mps"] - 5) < 0.02,
            "SUMO speed readback mismatch",
        )
        duplicate = http("/api/v1/d1/commands", "POST", c)
        need(duplicate == x, "mutating command replay changed journal")
        reject(
            "SET_SPEED_LIMIT", lane, "CONFLICTING_LEASE", "ioc", {"speed_mps": 4, "lease_ms": 10000}
        )
        applied("RESTORE_DEFAULT", lane, "ioc")
        need(
            abs(inspect(lane)["speed_mps"] - original["speed_mps"]) < 0.02, "speed restore mismatch"
        )
        mark("real_speed_idempotency_and_conflict")

        # Require an actual empty, multi-lane candidate; no fake occupancy changes.
        def permission(action, body):
            # Try each real candidate at most twice; never relax occupancy or
            # topology interlocks if a lane has an exclusive turn movement.
            for _ in range(2):
                for k in candidates:
                    b = inspect(k)
                    if b["vehicle_count"] or set(b["disallowed"]) & CLASSES:
                        continue
                    x = submit(command(action, k, payload=body))
                    if x["state"] == "REJECTED" and x["result"]["code"] in (
                        "LANE_OCCUPIED",
                        "NO_ALTERNATIVE_LANE",
                    ):
                        continue
                    need(x["state"] == "APPLIED", action + " failed " + str(x.get("result")))
                    return k, b, x["result"]["detail"]["readback"]
                time.sleep(0.4)
            raise RuntimeError("no safe empty candidate after bounded lane attempts")

        k, b, row = permission("RESTRICT_LANE", {"disallow": ["truck"], "lease_ms": 10000})
        need(
            "truck" in row["disallowed"] and "truck" in inspect(k)["disallowed"],
            "restriction not in SUMO",
        )
        applied("REOPEN_LANE", k)
        need(inspect(k)["disallowed"] == b["disallowed"], "restriction restore mismatch")
        mark("actual_lane_restriction_and_reopen")
        k, b, row = permission("CLOSE_LANE", {"lease_ms": 10000})
        need(
            "all" in row["disallowed"] or CLASSES <= set(row["disallowed"]),
            "full closure not in SUMO",
        )
        applied("REOPEN_LANE", k)
        need(inspect(k)["disallowed"] == b["disallowed"], "closure restore mismatch")
        mark("actual_empty_lane_closure_and_restore")

        # Independent phase oracle: obtain native program, then observe actual
        # phase progression through the read-only C4 snapshot (not command ACK).
        def eligible():
            q = inspect(tls)
            g = lambda s: {i for i, c in enumerate(s) if c in "gG"}
            if (
                not g(q["state"])
                or any(c in "yY" for c in q["state"])
                or not 5.2 <= q["spent_s"] <= 40
                or q["next_switch_s"] - q["simulation_s"] < 3
            ):
                return False
            phases = q["phases"]
            sequence = []
            start = g(q["state"])
            cleared = set()
            for j in range(1, len(phases)):
                v = phases[(q["phase"] + j) % len(phases)]
                s = v["state"]
                sequence.append(v)
                y = {i for i, c in enumerate(s) if c in "yY"}
                green = g(s)
                if green and not y:
                    if len(sequence) > 1 and start - green <= cleared and start != green:
                        return q, sequence
                    return False
                if green - start or (y and v["duration_s"] < 2):
                    return False
                cleared |= y
            return False

        q, seq = wait(eligible, 100, "native green eligible for safe timing", 0.4)
        total = min(60.0, q["spent_s"] + 7)
        _, _, timed = applied(
            "SET_SIGNAL_TIMING", tls, payload={"total_green_s": total, "lease_ms": 15000}
        )
        need(
            abs(timed["next_switch_s"] - (timed["phase_started_s"] + total)) <= 0.12,
            "native timer readback",
        )
        applied("RESTORE_DEFAULT", tls, "ioc")
        mark("real_signal_timing_restore")
        q, seq = wait(eligible, 100, "native green eligible for safe transition", 0.4)
        wrong = seq[0]["index"]
        reject(
            "REQUEST_SIGNAL_PHASE",
            tls,
            "NON_NATIVE_PHASE_REQUEST",
            "signal-uav",
            {"phase_index": wrong, "lease_ms": 15000},
        )
        target = seq[-1]["index"]
        _, _, transition = applied(
            "REQUEST_SIGNAL_PHASE", tls, "signal-uav", {"phase_index": target, "lease_ms": 20000}
        )
        need(
            transition["phase_change_pending"] and transition["phase"] == q["phase"],
            "unsafe immediate phase change",
        )
        trace = []
        end = time.monotonic() + sum(v["duration_s"] for v in seq[:-1]) + 8
        while time.monotonic() < end:
            snapshot = http("/api/v1/snapshot", auth=False)
            frame = snapshot["frame"]
            need(frame and frame["run_id"] == initial_run, "signal observation run mismatch")
            s = next(v for v in frame["signals"] if v["id"] == tls)
            if not trace or trace[-1]["tick"] != frame["tick"]:
                trace.append({"tick": frame["tick"], "phase": s["phase"], "state": s["state"]})
            if s["phase"] == target:
                break
            time.sleep(0.08)
        r.write(out / "signal-transition.json", {"native": q, "expected": seq, "observed": trace})
        need(trace and trace[-1]["phase"] == target, "requested native green not observed")
        seen = []
        for t in trace:
            if t["phase"] == q["phase"]:
                continue
            if not seen or seen[-1] != t["phase"]:
                seen.append(t["phase"])
            need(t["state"] == q["phases"][t["phase"]]["state"], "non-native signal state")
        need(seen == [v["index"] for v in seq], "missing/skipped clearance phase " + str(seen))
        for v in seq[:-1]:
            ticks = [t["tick"] for t in trace if t["phase"] == v["index"]]
            need(
                ticks and (max(ticks) - min(ticks) + 1) * 0.1 >= v["duration_s"] - 0.5,
                "clearance duration shortened",
            )
        applied("RESTORE_DEFAULT", tls, "ioc")
        mark("actual_native_clearance_and_phase_observed")
        # Lease expires even with healthy backend.
        applied("SET_SPEED_LIMIT", lane, payload={"speed_mps": 5, "lease_ms": 1500})
        wait(
            lambda: abs(inspect(lane)["speed_mps"] - original["speed_mps"]) < 0.02,
            6,
            "lease expiry restore",
            0.25,
        )
        mark("real_lease_expiry")
        applied("SET_SPEED_LIMIT", lane, payload={"speed_mps": 5, "lease_ms": 25000})
        applied("ACTIVATE_FALLBACK", "simulator", "ioc")
        need(
            abs(inspect(lane)["speed_mps"] - original["speed_mps"]) < 0.02
            and ctx()["d2"]["fallback"] == "IOC_REQUEST",
            "IOC fallback failed",
        )
        reject(
            "SET_SPEED_LIMIT", lane, "FALLBACK_LATCHED", payload={"speed_mps": 5, "lease_ms": 10000}
        )
        applied("RESTORE_DEFAULT", "simulator", "ioc")
        mark("manual_fallback_latch_and_restore")
        # Kill no process: gracefully stop only the independently owned backend.
        # Simulator Job and run stay alive, heartbeat disappears and lease is restored.
        c, x, _ = applied("SET_SPEED_LIMIT", lane, payload={"speed_mps": 5, "lease_ms": 30000})
        before = ctx()
        stop("backend")
        time.sleep(3.6)
        need(
            sim.proc.poll() is None and sim.job.count() >= 3,
            "Simulator did not survive CC disconnect",
        )
        new_backend = start_backend()
        after = wait(running, 60, "backend recovery", owned=processes["backend"])
        need(
            old_backend != new_backend
            and after["run_id"] == before["run_id"] == initial_run
            and after["tick"] > before["tick"],
            "backend restart changed SUMO run",
        )
        need(
            after["d2"]["fallback"] == "HEARTBEAT_LOST" and after["d2"]["active_leases"] == 0,
            "heartbeat fallback not latched",
        )
        need(
            abs(inspect(lane)["speed_mps"] - original["speed_mps"]) < 0.02,
            "heartbeat loss did not restore SUMO",
        )
        need(http("/api/v1/d1/commands/" + c["command_id"]) == x, "durable mutation journal lost")
        applied("RESTORE_DEFAULT", "simulator", "ioc")
        mark("actual_backend_loss_fallback_and_journal_recovery")
        need(
            len(measurements) >= 10
            and min(x["ack_ms"] for x in measurements) >= 0
            and min(x["decision_ms"] for x in measurements) >= 0,
            "latency samples missing",
        )
        report["latency"] = {
            "samples": len(measurements),
            "ack_p95_ms": p95([x["ack_ms"] for x in measurements]),
            "decision_p95_ms": p95([x["decision_ms"] for x in measurements]),
            "measurements": measurements,
        }
        need(
            report["latency"]["ack_p95_ms"] <= 250 and report["latency"]["decision_p95_ms"] <= 500,
            "latency gate",
        )
        mark("command_latency")
        with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
            need(
                conn.execute("PRAGMA user_version").fetchone()[0] == 2
                and conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                and not conn.execute("PRAGMA foreign_key_check").fetchall(),
                "SQLite integrity",
            )
            need(
                conn.execute("SELECT COUNT(*) FROM d1_commands").fetchone()[0]
                == len({x["command_id"] for x in events}),
                "journal command count mismatch",
            )
        mark("sqlite_integrity")
    except Exception as exc:
        report["error"] = repr(exc)
        traceback.print_exc()
    finally:
        errors = []
        # Try every owned service even when another stop fails. No process names,
        # no fabricated simulator report for a service which never started.
        for name in ("simulator", "backend"):
            if name in processes:
                try:
                    stop(name)
                except Exception as exc:
                    errors.append(f"{name} cleanup: {exc!r}")
                    traceback.print_exc()
        try:
            for port in ports:
                wait(lambda port=port: free(port), 15, "port release")
            need(not (private / "d1-endpoint.json").exists(), "stale command endpoint")
            if "simulator" in started:
                sr = private / "simulator/runtime/session/server.json"
                need(sr.is_file(), "missing real simulator shutdown report")
                server = r.read(sr)
                need(
                    server["godot_exit"] == 0
                    and not server["failures"]
                    and server["adapters"]
                    and all(
                        x["exit"] == 0 and not x["forced"] and x["process_closed"]
                        for x in server["adapters"]
                    ),
                    "actual SUMO/Godot not clean",
                )
                r.write(out / "simulator-shutdown.json", server)
                logs = list((private / "simulator/runtime/session").glob("sumo-*.log"))
                need(logs, "missing actual SUMO logs")
                for log in logs:
                    text = log.read_text(encoding="utf-8", errors="replace")
                    (out / log.name).write_text(text, encoding="utf-8")
                    need(
                        "Teleporting vehicle" not in text and "Collision" not in text,
                        "traffic safety warning during D2 test",
                    )
                need(not errors, "owned process cleanup failed")
                mark("zero_owned_processes_and_sumo_safety")
            else:
                report["simulator_shutdown"] = "NOT_STARTED"
        except Exception as exc:
            errors.append(repr(exc))
            traceback.print_exc()
        for source in private.glob("*/console.log"):
            try:
                text = handoff_io(
                    lambda: source.read_text(encoding="utf-8", errors="replace"),
                    time.monotonic() + 5,
                    "live console export",
                ).replace(token, "[REDACTED]")
                (out / (source.parent.name + "-console.log")).write_text(text, encoding="utf-8")
            except Exception as exc:
                errors.append(f"console export: {exc!r}")
        report["started_services"] = sorted(started)
        if errors:
            report["cleanup_error"] = "; ".join(errors)
        report["status"] = (
            "PASS"
            if "error" not in report and "cleanup_error" not in report and len(checks) == 14
            else "FAIL"
        )
        r.write(out / "live_report.json", report)
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
