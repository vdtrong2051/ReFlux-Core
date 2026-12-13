"""C1 native probes, short B0 pilots and reproducible KPI exporter.
Native runtime is mandatory; load performance is measured, never fabricated.
"""

import argparse, collections, csv, hashlib, json, math, os, statistics, subprocess, sys, time, xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend"), str(ROOT / "scripts")]
from scripts import generate_demand as d


def stats(a):
    a = sorted(float(x) for x in a)
    return {
        "samples": len(a),
        "mean": round(statistics.mean(a), 4) if a else None,
        "p95": round(a[math.ceil(len(a) * 0.95) - 1], 4) if a else None,
        "max": round(a[-1], 4) if a else None,
    }


def metrics(out, route, expected_end):
    planned = d.xml(route, "routes").findall("vehicle")
    schedule = {
        v.get("id"): dict(kind=v.get("type"), depart=float(v.get("depart"))) for v in planned
    }
    steps = d.xml(out / "summary.xml", "summary").findall("step")
    d.req(steps, "empty native summary")
    last = steps[-1].attrib
    trips = d.xml(out / "tripinfo.xml", "tripinfos").findall("tripinfo")
    by = {v.get("id"): v for v in trips}
    d.req(len(by) == len(trips) and set(by) <= set(schedule), "unexpected tripinfo vehicle")
    done = [v for v in trips if float(v.get("arrival", "-1")) >= 0]
    started = [v for v in trips if float(v.get("depart", "-1")) >= 0]
    scheduled_due = sum(v["depart"] < expected_end for v in schedule.values())
    arrived = len(done)
    inserted = int(last["inserted"])
    d.req(
        arrived == int(last["arrived"]) and arrived <= inserted <= scheduled_due,
        "native vehicle accounting mismatch",
    )
    d.req(len(started) == inserted, "unfinished trip records missing")
    d.req(
        int(last["collisions"]) >= 0 and int(last["teleports"]) >= 0,
        "native safety counters missing",
    )
    queue_max = {}
    queue_series = []
    for frame in ET.parse(out / "queue.xml").getroot().findall("data"):
        lanes = frame.findall("lanes/lane")
        lengths = []
        for l in lanes:
            n = float(l.get("queueing_length", "0"))
            d.req(math.isfinite(n) and n >= 0, "queue length invalid")
            k = l.get("id")
            queue_max[k] = max(queue_max.get(k, 0), n)
            lengths.append(n)
        queue_series.append(
            dict(
                time_s=float(frame.get("timestep")),
                max_lane_queue_m=max(lengths, default=0),
                sum_lane_queue_m=sum(lengths),
            )
        )
    # Raw SUMO native tripinfo is the authoritative record. Never drop unfinished vehicles.
    by_kind = {}
    for k in d.KINDS:
        vv = [v for v in done if schedule[v.get("id")]["kind"] == k]
        entered = [v for v in started if schedule[v.get("id")]["kind"] == k]
        due = sum(x["kind"] == k and x["depart"] < expected_end for x in schedule.values())
        by_kind[k] = {
            "scheduled_due": due,
            "inserted": len(entered),
            "arrived": len(vv),
            "not_inserted": due - len(entered),
            "unfinished": len(entered) - len(vv),
            "travel_s_arrived": stats([float(v.get("duration")) for v in vv]),
            "waiting_s_arrived": stats([float(v.get("waitingTime")) for v in vv]),
            "time_loss_s_arrived": stats([float(v.get("timeLoss")) for v in vv]),
            "depart_delay_s_inserted": stats([float(v.get("departDelay")) for v in entered]),
        }
    emissions = {}
    em = [x.find("emissions") for x in started]
    covered = sum(x is not None for x in em)
    for k in ("CO2_abs", "CO_abs", "HC_abs", "NOx_abs", "PMx_abs", "fuel_abs"):
        vals = [float(x.get(k)) for x in em if x is not None and x.get(k) is not None]
        emissions[k] = {
            "sum": round(sum(vals), 4) if vals else None,
            "records": len(vals),
            "unit": "mg (native default mass units)",
        }
    # 30s arrival bins, cumulative insertion and queue series; travel KPI only for arrived.
    bins = collections.Counter(int(float(v.get("arrival")) // 30) * 30 for v in done)
    r = dict(
        scheduled_total=len(planned),
        scheduled_due=scheduled_due,
        inserted=inserted,
        arrived=arrived,
        unfinished_inserted=inserted - arrived,
        not_inserted_due=scheduled_due - inserted,
        not_yet_scheduled=len(planned) - scheduled_due,
        completion_fraction_of_due=arrived / max(1, scheduled_due),
        collisions=int(last["collisions"]),
        teleports=int(last["teleports"]),
        discarded=int(last["discarded"]),
        peak_running=max(int(s.get("running")) for s in steps),
        peak_halting=max(int(s.get("halting", "0")) for s in steps),
        max_lane_queue_m=max(queue_max.values(), default=0),
        queue_sample_count=len(queue_series),
        arrival_bins_30s=[
            {"begin_s": i, "arrivals": bins[i], "rate_veh_h": bins[i] * 120}
            for i in range(0, expected_end, 30)
        ],
        by_type=by_kind,
        emissions=emissions,
        emission_trip_coverage=covered,
        final_summary={k: v for k, v in last.items() if k != "duration"},
        horizon_s=expected_end,
        warning="Trip-time statistics are conditional on arrival; counts include unfinished and pending. Queue length is SUMO lane-level queue, not a network spillback length. Emissions are uncalibrated model outputs.",
    )
    d.write(out / "metrics.json", r)

    def table(name, rows, fields):
        with (out / name).open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)

    table(
        "summary.csv",
        [
            {
                k: s.get(k)
                for k in (
                    "time",
                    "loaded",
                    "inserted",
                    "running",
                    "waiting",
                    "arrived",
                    "halting",
                    "collisions",
                    "teleports",
                    "discarded",
                    "meanSpeed",
                )
            }
            for s in steps
        ],
        [
            "time",
            "loaded",
            "inserted",
            "running",
            "waiting",
            "arrived",
            "halting",
            "collisions",
            "teleports",
            "discarded",
            "meanSpeed",
        ],
    )
    table("queue.csv", queue_series, ["time_s", "max_lane_queue_m", "sum_lane_queue_m"])
    table(
        "queue-by-lane.csv",
        [{"lane_id": k, "max_queue_m": v} for k, v in sorted(queue_max.items())],
        ["lane_id", "max_queue_m"],
    )
    table(
        "trip-accounting.csv",
        [
            dict(
                id=k,
                kind=x["kind"],
                scheduled_depart_s=x["depart"],
                native_depart_s=by[k].get("depart") if k in by else None,
                arrival_s=by[k].get("arrival") if k in by else None,
                status=(
                    "ARRIVED"
                    if k in by and float(by[k].get("arrival", "-1")) >= 0
                    else "RUNNING_UNFINISHED"
                    if k in by and float(by[k].get("depart", "-1")) >= 0
                    else "PENDING"
                    if x["depart"] < expected_end
                    else "FUTURE"
                ),
            )
            for k, x in sorted(schedule.items())
        ],
        ["id", "kind", "scheduled_depart_s", "native_depart_s", "arrival_s", "status"],
    )
    # Exclude host-dependent wall duration and XML comments/timestamps, not traffic quantities.
    canonical = {
        "steps": [{k: v for k, v in s.attrib.items() if k != "duration"} for s in steps],
        "trips": [
            (v.attrib, [x.attrib for x in v]) for v in sorted(trips, key=lambda v: v.get("id"))
        ],
        "queue": queue_series,
    }
    digest = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    d.write(
        out / "reproducibility.json",
        dict(traffic_output_sha256=digest, excludes="XML headers and host step duration"),
    )
    return r, digest


def headless(install, pkg, route, out, end, seed=d.SEED, strict=False):
    out.mkdir(parents=True, exist_ok=False)
    net = d.Network(pkg)
    v = d.validate_routes(net, d.xml(route, "routes"))
    start = time.monotonic()
    args = [
        install.sumo,
        "-c",
        pkg / "simulation.sumocfg",
        "--route-files",
        route,
        "--seed",
        str(seed),
        "--step-length",
        "0.1",
        "--end",
        str(end),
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
            map_id=net.meta["map_id"],
            revision="r2",
            network_sha256=d.sha(pkg / "network.net.xml"),
            map_manifest_sha256=d.sha(pkg / "manifest.json"),
            route_sha256=d.sha(route),
            seed=seed,
            step_ms=100,
            horizon_s=end,
            baseline="B0_FIXED_REFERENCE",
            calibration="UNCALIBRATED_SYNTHETIC",
            scheduled=v["vehicles"],
            native_version="SUMO 1.28.0 (Doctor pinned)",
        ),
    )
    with (out / "sumo.log").open("w", encoding="utf-8") as f:
        subprocess.run(
            [str(x) for x in args],
            cwd=pkg,
            stdout=f,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=120,
        )
    r, h = metrics(out, route, end)
    r["wall_s"] = round(time.monotonic() - start, 3)
    log = (out / "sumo.log").read_text(encoding="utf-8", errors="replace").lower()
    r["safety_flags"] = [x for x in ("teleporting vehicle", "collision at", "error:") if x in log]
    r["clean"] = not r["safety_flags"] and not any(
        r[k] for k in ("collisions", "teleports", "discarded")
    )
    d.write(out / "metrics.json", r)
    if strict:
        d.req(
            r["clean"] and r["inserted"] == r["arrived"] == v["vehicles"],
            "clean native probe failed: "
            + out.name
            + " "
            + str(
                {
                    k: r[k]
                    for k in (
                        "inserted",
                        "arrived",
                        "collisions",
                        "teleports",
                        "discarded",
                        "safety_flags",
                    )
                }
            ),
        )
    else:
        d.req(r["inserted"] > 0, "no native insertion in pilot")
        d.req(r["clean"], "pilot safety failure: " + out.name)
    return r, h


def verify_tls(conn, net):
    actual = set(conn.trafficlight.getIDList())
    expected = {x["id"] for x in net.tls}
    d.req(actual == expected, "TLS inventory mismatch")
    plans = collections.defaultdict(dict)
    for x in net.tls:
        plans[x["id"]][x["program"]] = x
    for ident in sorted(actual):
        t = conn.trafficlight
        prog = t.getProgram(ident)
        d.req(prog in plans[ident], "unexpected active B0 program")
        phase = t.getPhase(ident)
        ref = plans[ident][prog]
        d.req(
            t.getRedYellowGreenState(ident) == ref["phases"][phase]["state"],
            "B0 signal state mismatch",
        )
        native = [x for x in t.getAllProgramLogics(ident) if x.programID == prog]
        d.req(len(native) == 1 and native[0].type == 0, "B0 native program not fixed")
        d.req(
            [(round(float(x.duration), 6), x.state) for x in native[0].phases]
            == [(round(x["duration_s"], 6), x["state"]) for x in ref["phases"]],
            "B0 phase plan changed",
        )
    return len(actual)


def native(out, install):
    results = {}
    errors = []
    for key, mid in d.MAPS.items():
        print("[C1] native", key, flush=True)
        pkg = ROOT / "scenarios" / mid / "r2"
        p = ROOT / "scenarios/_c1_demand" / key
        folder = out / key
        folder.mkdir(parents=True)
        net = d.Network(pkg)
        try:
            r, _ = headless(
                install,
                pkg,
                p / "probe.rou.xml",
                folder / "probe",
                2400 if key == "m04" else 900,
                strict=True,
            )
            q, h = headless(install, pkg, p / "pilot.rou.xml", folder / "pilot", 300)
            results[key] = {"status": "PASS", "probe": r, "pilot": q}
            if key == "m01":
                q2, h2 = headless(install, pkg, p / "pilot.rou.xml", folder / "pilot-repeat", 300)
                d.req(h == h2, "same seed pilot not reproducible")
                results[key]["same_seed_replay"] = h
        except Exception as e:
            errors.append(key + ": " + str(e))
            results[key] = {"status": "FAIL", "error": str(e)}
        d.write(out / "native-results.json", results)
    d.req(not errors, "; ".join(errors))
    return results


def stress(out, install):
    from geometry_pipeline.map_packages import extend_catalog
    from core.traffic.sumo_adapter import SumoAdapter
    from simulator_ui.controller import WorkspaceController
    from simulator_ui.observer import Observer
    from shared.contracts.observer_v1 import MAX_BYTES

    catalog = extend_catalog({})
    results = {}
    errors = []
    # Readback fixed programs on all maps, without rerunning prior map geometry gates.
    for key, (s, n) in catalog.items():
        if key not in d.MAPS:
            continue
        net = d.Network(s.config_file.parent)
        a = SumoAdapter(replace(s, demand_profile="probe"), install, out / (key + "-tls.log"))
        try:
            a.open()
            d.write(
                out / (key + "-tls.json"),
                dict(
                    status="PASS",
                    fixed_program_count=verify_tls(a.conn, net),
                    no_synthetic_signals=not bool(net.tls),
                ),
            )
        finally:
            a.close()
    s, n = catalog["m01"]
    net = d.Network(s.config_file.parent)
    for count in (200, 500, 1000, 2000):
        print("[C1] stress requested", count, flush=True)
        folder = out / str(count)
        folder.mkdir()
        scenario = replace(s, demand_profile="stress" + str(count))
        key = "m01-stress" + str(count)
        ws = WorkspaceController(
            {key: (scenario, n)}, lambda a, i: SumoAdapter(a, install, folder / "sumo.log"), key
        )
        obs = Observer()
        rows = []
        coll = tele = 0
        failure = None
        try:
            ws.command(dict(kind="control", action="start", request_id="start"))
            a = ws.adapters[-1]
            c = a.conn
            verify_tls(c, net)
            # 100 ticks per load, including first 10 warmup. No claim of sustained throughput.
            for i in range(100):
                t = time.perf_counter()
                frame = ws.step()
                t1 = time.perf_counter()
                obs.publish(ws)
                _, wire = obs.wire(obs.latest, obs.map, time.time_ns() / 1e6)
                t2 = time.perf_counter()
                size = len(wire.encode("utf-8"))
                d.req(size <= MAX_BYTES, "frame payload bound")
                coll += c.simulation.getCollidingVehiclesNumber()
                tele += c.simulation.getStartingTeleportNumber()
                d.req(
                    not ws.runtime.snapshot.engine.unavailable, "unavailable native vehicle state"
                )
                rows.append(
                    dict(
                        tick=frame["tick"],
                        active=len(frame["vehicles"]),
                        step_encode_ms=(t1 - t) * 1000,
                        observer_publish_serialize_ms=(t2 - t1) * 1000,
                        combined_ms=(t2 - t) * 1000,
                        wire_bytes=size,
                    )
                )
        except Exception as e:
            failure = str(e)
            errors.append(str(count) + ": " + failure)
        finally:
            ws.close()
        measured = rows[10:]
        p95 = stats([x["combined_ms"] for x in measured])
        active = stats([x["active"] for x in measured])
        peak = max((x["active"] for x in rows), default=0)
        r = dict(
            requested=count,
            peak_active=peak,
            active_after_warmup=active,
            step_encode_ms=stats([x["step_encode_ms"] for x in measured]),
            observer_publish_serialize_ms=stats(
                [x["observer_publish_serialize_ms"] for x in measured]
            ),
            combined_ms=p95,
            max_frame_bytes=max((x["wire_bytes"] for x in rows), default=0),
            colliding_vehicle_samples=coll,
            teleport_starts=tele,
            samples=len(measured),
            error=failure,
            scope="car-only distributed stopped insertion; not real demand; no Godot/browser in this stage",
            capacity_flag="MEASURED_AT_REQUEST"
            if active["mean"] is not None and active["mean"] >= 0.95 * count
            else "BELOW_REQUEST",
            timing_flag="WITHIN_100MS"
            if p95["p95"] is not None and p95["p95"] <= 100
            else "OVER_100MS_OR_INCOMPLETE",
        )
        d.write(folder / "ticks.json", rows)
        d.write(folder / "stress.json", r)
        results[str(count)] = r
        if coll or tele or len(measured) != 90 or peak == 0:
            errors.append(str(count) + ": native stress safety/measurement incomplete")
        d.write(out / "stress-results.json", results)
    d.req(not errors, "; ".join(errors))
    return results


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--stage", choices=("native", "stress", "experiment"), required=True)
    p.add_argument("--map", choices=d.MAPS)
    p.add_argument("--profile", choices=d.PROFILES)
    p.add_argument("--seed", type=int, default=d.SEED)
    p.add_argument("--rate", type=int)
    p.add_argument("--duration", type=int, default=900)
    p.add_argument("--horizon", type=int, default=1200)
    a = p.parse_args()
    out = a.output.resolve()
    d.req(
        not out.is_relative_to(ROOT) and not out.exists(),
        "new external evidence directory required",
    )
    out.mkdir(parents=True)
    from core.traffic.sumo_adapter import SumoInstallation

    install = SumoInstallation.from_environment()
    if a.stage == "native":
        native(out, install)
    elif a.stage == "stress":
        stress(out, install)
    else:
        d.req(
            a.map is not None
            and (a.profile is not None) != (a.rate is not None)
            and a.duration <= a.horizon <= 7200,
            "experiment parameters",
        )
        pkg = ROOT / "scenarios" / d.MAPS[a.map] / "r2"
        net = d.Network(pkg)
        pool, _ = net.pool()
        rate = a.rate if a.rate is not None else round(d.RATES[a.map] * d.PROFILES[a.profile])
        r = d.scheduled(a.map, pool, rate, a.duration, a.seed)
        route = out / "demand.rou.xml"
        d.dump(route, r)
        headless(install, pkg, route, out / "run", a.horizon, a.seed)


if __name__ == "__main__":
    main()
