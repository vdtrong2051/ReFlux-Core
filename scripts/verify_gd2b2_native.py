"""Headless native acceptance. One owned SUMO adapter at a time; no live app/DB writes.
M01 fixed probe traffic + independent direct native readback; tiny native detector fixture.
All traces are external evidence, not the GD2-R research batch.
"""

import argparse, csv, gzip, json, math, statistics, subprocess, sys, time, uuid, xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend")]
from core.infrastructure.catalog import need, digest, map_identity, heading
from core.perception.coverage import Camera, LaneIndex, compile_coverage, EPS
from core.perception.engine import Profile, TruthFrame, TruthVehicle, SensorEngine
from core.perception.observation import validate_observation
from scripts.compile_sensor_coverage import load, write
from core.traffic.sumo_adapter import SumoAdapter, SumoInstallation
from core.traffic.scenario import Scenario
from geometry_pipeline.network import read_network


def p95(v):
    return sorted(v)[max(0, math.ceil(0.95 * len(v)) - 1)] if v else None


def identity(n, cfg, run):
    d = map_identity(n)
    d.pop("network_sha256")
    return dict(d, config_hash=cfg, session_id=run, run_id=run)


def independent_station(lane, p):
    # Independent scalar projection on native lane polyline (no sensor cache).
    best = (float("inf"), 0.0)
    offset = 0.0
    for a, b in zip(lane.geometry.points, lane.geometry.points[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if not length:
            continue
        s = min(length, max(0.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
        u = s / length
        q = (a[0] + u * dx, a[1] + u * dy, a[2] + u * (b[2] - a[2]))
        best = min(best, (math.dist(p, q) ** 2, offset + s))
        offset += length
    return best[1]


def compare(adapter, index, engine, packets):
    native = adapter.conn.vehicle
    direct = {}
    checked = positive = 0
    # Direct API acquisition independently of SubscriptionManager. Re-project and compare same ROI.
    for vid in native.getIDList():
        lid = native.getLaneID(vid)
        if lid not in engine.targets:
            continue
        p = native.getPosition3D(vid)
        v = native.getSpeed(vid)
        s = independent_station(index.lanes[lid], p)
        direct.setdefault(lid, []).append((s, v))
    result = []
    for packet in packets:
        for m in packet["measurements"]:
            lid = m["lane_id"]
            a, b = m["start_m"], m["end_m"]
            rows = [v for s, v in direct.get(lid, []) if a - EPS <= s <= b + EPS]
            speed = sum(rows) / len(rows) if rows else None
            need(
                m["count_visible"] == len(rows),
                f"native count mismatch {lid}: {m['count_visible']} vs {len(rows)}",
            )
            need(
                (speed is None and m["mean_speed_mps"] is None)
                or (
                    speed is not None
                    and m["mean_speed_mps"] is not None
                    and abs(speed - m["mean_speed_mps"]) <= 1e-6
                ),
                f"native speed mismatch {lid}",
            )
            checked += 1
            positive += bool(rows)
            result.append(
                [
                    packet["sample_tick"],
                    packet["device_id"],
                    lid,
                    a,
                    b,
                    len(rows),
                    m["count_visible"],
                    speed,
                    m["mean_speed_mps"],
                ]
            )
    return checked, positive, result


def m01(out, install, deadline):
    folder, s, n, d, index, cams, cov, focus = load("m01")
    ident = identity(n, d["config_hash"], "gd2b2-m01-" + uuid.uuid4().hex)
    engine = SensorEngine(index=index, cameras=cams, coverage=cov, identity=ident)
    # Fixed, uncalibrated GD1 probe routes. Capture 90 simulated seconds, no control/event effects.
    out.mkdir()
    adapter = SumoAdapter(s, install, out / "sumo.log")
    steps = []
    sensor = []
    total = positive = packets_n = 0
    peak = 0
    crossings = 0
    trace_rows = 0
    last_seq = {}
    started = time.monotonic()
    with (
        gzip.open(out / "ground-truth-vehicles.csv.gz", "wt", encoding="utf-8", newline="") as tr,
        gzip.open(out / "observations.jsonl.gz", "wt", encoding="utf-8") as obs,
        gzip.open(out / "native-comparison.csv.gz", "wt", encoding="utf-8", newline="") as ref,
        (out / "ground-truth-frames.csv").open("w", encoding="utf-8", newline="") as fr,
    ):
        tw = csv.writer(tr)
        tw.writerow(
            [
                "tick",
                "simulation_ms",
                "vehicle_id",
                "lane_id",
                "x_m",
                "y_m",
                "z_m",
                "speed_mps",
                "length_m",
                "type_id",
                "heading_deg",
            ]
        )
        rw = csv.writer(ref)
        rw.writerow(
            [
                "tick",
                "device_id",
                "lane_id",
                "start_m",
                "end_m",
                "native_count",
                "observed_count",
                "native_speed_mps",
                "observed_speed_mps",
            ]
        )
        fw = csv.writer(fr)
        fw.writerow(
            [
                "tick",
                "simulation_ms",
                "vehicle_count",
                "unavailable_count",
                "departed_count",
                "arrived_count",
            ]
        )
        try:
            snap = adapter.open()
            for tick in range(901):
                need(
                    time.monotonic() < deadline,
                    "native wall budget exceeded; partial evidence retained",
                )
                if tick:
                    t = time.perf_counter()
                    snap = adapter.step()
                    steps.append((time.perf_counter() - t) * 1000)
                need(snap.simulation_ms == tick * 100, "native clock mismatch")
                need(not snap.unavailable, "native unavailable vehicle: truth trace incomplete")
                vehicles = tuple(TruthVehicle.from_native(v) for v in snap.vehicles)
                peak = max(peak, len(vehicles))
                fw.writerow(
                    [
                        tick,
                        snap.simulation_ms,
                        len(vehicles),
                        len(snap.unavailable),
                        len(snap.departed),
                        len(snap.arrived),
                    ]
                )
                for v in snap.vehicles:
                    tw.writerow(
                        [
                            tick,
                            snap.simulation_ms,
                            v.vehicle_id,
                            v.lane_id,
                            *v.position_sumo,
                            v.speed_mps,
                            v.length_m,
                            v.type_id,
                            v.heading_deg,
                        ]
                    )
                    trace_rows += 1
                t = time.perf_counter()
                packets = engine.ingest(
                    TruthFrame(tick, vehicles), wall_ms=time.time_ns() // 1000000
                )
                sensor.append((time.perf_counter() - t) * 1000)
                for p in packets:
                    c = engine.cameras[p["device_id"]]
                    validate_observation(
                        p,
                        ident,
                        c,
                        cov[c.device_id],
                        engine.profile_hash,
                        last_seq=last_seq.get(c.device_id, -1),
                    )
                    last_seq[c.device_id] = p["seq"]
                    obs.write(json.dumps(p, allow_nan=False, separators=(",", ":")) + "\n")
                    packets_n += 1
                    crossings += sum(m["crossing_count"] or 0 for m in p["measurements"])
                if packets:
                    a, b, rows = compare(adapter, index, engine, packets)
                    total += a
                    positive += b
                    rw.writerows(rows)
                if tick % 100 == 0:
                    print(
                        f"[M01] tick {tick}/900; peak {peak}; nonempty comparisons {positive}",
                        flush=True,
                    )
        finally:
            adapter.close()
    need(
        peak > 0 and positive > 0 and total > 0 and trace_rows > 0 and packets_n == 90 * len(cams),
        "native comparison vacuous or incomplete",
    )
    need(engine.stats["gaps"] == 0 and engine.stats["dropped"] == 0, "ideal native gaps/drop")
    need(adapter.exit_code == 0 and not adapter.forced_shutdown, "native cleanup")
    result = dict(
        status="PASS",
        scope="M01_FIXED_PROBE_NOT_CALIBRATED_NOT_TWO_APP_BENCHMARK",
        identity=ident,
        profile_hash=engine.profile_hash,
        map_network_sha256=n.raw_sha256,
        seed=s.seed,
        step_ms=100,
        horizon_sim_s=90,
        peak_vehicles=peak,
        trace_vehicle_rows=trace_rows,
        observation_packets=packets_n,
        comparison_rows=total,
        nonempty_comparison_rows=positive,
        aggregate_camera_crossings_not_deduplicated=crossings,
        count_mismatches=0,
        speed_mismatches=0,
        step_collect_p95_ms=p95(steps),
        sensor_worker_p95_ms=p95(sensor),
        sumo_version=list(adapter.version),
        elapsed_wall_s=round(time.monotonic() - started, 3),
        sumo_exit_code=adapter.exit_code,
        forced_shutdown=adapter.forced_shutdown,
        stats=engine.stats,
    )
    write(out / "report.json", result)
    return result


def detector_fixture(out, install, deadline):
    out.mkdir()
    nodes = out / "fixture.nod.xml"
    edges = out / "fixture.edg.xml"
    net = out / "fixture.net.xml"
    nodes.write_text(
        '<nodes><node id="a" x="0" y="0"/><node id="b" x="200" y="0"/><node id="c" x="400" y="0"/></nodes>',
        encoding="utf-8",
    )
    edges.write_text(
        '<edges><edge id="A" from="a" to="b" numLanes="1" speed="10"/><edge id="B" from="b" to="c" numLanes="1" speed="10"/></edges>',
        encoding="utf-8",
    )
    with (out / "netconvert.log").open("w", encoding="utf-8") as log:
        subprocess.run(
            [
                str(install.netconvert),
                "--node-files",
                str(nodes),
                "--edge-files",
                str(edges),
                "--output-file",
                str(net),
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=30,
        )
    n = read_network(net, "gd2b2-detector-fixture", "v1")
    lane = n.map.lane_index["A_0"]
    a, b = lane.geometry.points[0], lane.geometry.points[-1]
    index = LaneIndex(n, ["A_0"])
    c = Camera(
        "fixture-cam",
        "fixture-station",
        (a[0], a[1], a[2] + 6),
        heading(a, b),
        25.0,
        90.0,
        100.0,
        a[2],
        1000,
    )
    cov = compile_coverage(index, [c])
    spans = cov[c.device_id]["A_0"]
    need(len(spans) == 1, "fixture geometry")
    start, end = spans[0]
    geom = lane.geometry.stations()[-1]
    scale = lane.sumo_length_m / geom
    line = (start + end) / 2 * scale
    stop = (start + (end - start) * 0.8) * scale
    # E1 native induction loop and E2 lane area detector are independent SUMO measurements.
    (out / "fixture.add.xml").write_text(
        f'<additional><inductionLoop id="e1" lane="A_0" pos="{line:.9f}" period="1" file="e1.xml"/><laneAreaDetector id="e2" lane="A_0" pos="{max(0.0, start * scale):.9f}" endPos="{end * scale:.9f}" period="1" timeThreshold="1" speedThreshold="0.1" jamThreshold="10" file="e2.xml"/></additional>',
        encoding="utf-8",
    )
    (out / "fixture.rou.xml").write_text(
        f'<routes><vType id="car" vClass="passenger" length="4.5" minGap="2.5" maxSpeed="10" accel="2.6" decel="4.5" sigma="0" speedFactor="1" speedDev="0"/><vehicle id="probe" type="car" depart="0" departSpeed="5"><route edges="A B"/><stop lane="A_0" endPos="{stop:.9f}" duration="8"/></vehicle></routes>',
        encoding="utf-8",
    )
    cfg = out / "fixture.sumocfg"
    cfg.write_text(
        '<configuration><input><net-file value="fixture.net.xml"/><route-files value="fixture.rou.xml"/><additional-files value="fixture.add.xml"/></input></configuration>',
        encoding="utf-8",
    )
    s = Scenario("gd2b2-detector-fixture", "v1", cfg.resolve(), 100, 101)
    ident = identity(n, digest(cov), "gd2b2-detector-fixture")
    engine = SensorEngine(index=index, cameras=[c], coverage=cov, identity=ident)
    adapter = SumoAdapter(s, install, out / "sumo.log")
    entries = set()
    sensor_cross = 0
    both_queue = 0
    diffs = []
    samples = []
    try:
        snap = adapter.open()
        for tick in range(301):
            need(time.monotonic() < deadline, "native fixture wall budget exceeded")
            if tick:
                snap = adapter.step()
            need(snap.simulation_ms == tick * 100 and not snap.unavailable, "fixture native state")
            if tick:
                for row in adapter.conn.inductionloop.getVehicleData("e1"):
                    if row[2] >= 0:
                        entries.add((row[0], row[2]))
            for p in engine.ingest(
                TruthFrame(tick, tuple(TruthVehicle.from_native(v) for v in snap.vehicles))
            ):
                validate_observation(p, ident, c, cov[c.device_id], engine.profile_hash)
                m = p["measurements"][0]
                sensor_cross += m["crossing_count"] or 0
                e2 = adapter.conn.lanearea.getJamLengthMeters("e2")
                q = m["queue_visible_m"]
                samples.append([tick, len(entries), sensor_cross, e2, q, m["queue_censored"]])
                if e2 > 0 and q > 0:
                    both_queue += 1
                    diffs.append(abs(e2 - q))
    finally:
        adapter.close()
    with (out / "detector-comparison.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "tick",
                "e1_entries_cumulative",
                "sensor_crossings_cumulative",
                "e2_jam_m",
                "sensor_visible_queue_m",
                "queue_censored",
            ]
        )
        w.writerows(samples)
    need(
        len(entries) == sensor_cross == 1,
        f"E1 crossing fixture mismatch: native={len(entries)} sensor={sensor_cross}",
    )
    need(both_queue > 0, "E2 comparison lacks jointly positive stopped sample")
    need(adapter.exit_code == 0 and not adapter.forced_shutdown, "fixture cleanup")
    # E2 definition differs at ROI boundaries; report numerical differences, do not equate general queue metrics.
    r = dict(
        status="PASS",
        scope="NATIVE_SYNTHETIC_STRAIGHT_LANE_FIXTURE_NOT_M00_OR_R2",
        e1_entries=len(entries),
        sensor_crossings=sensor_cross,
        e2_joint_positive_samples=both_queue,
        e2_queue_abs_difference_m=diffs,
        queue_equivalence="NOT_GENERALIZED_E2_VS_VISIBLE_CHAIN",
        sumo_exit_code=adapter.exit_code,
        forced_shutdown=adapter.forced_shutdown,
    )
    write(out / "report.json", r)
    print("[PASS] native E1/E2 fixture", r, flush=True)
    return r


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    install = SumoInstallation.from_environment()
    deadline = time.monotonic() + 180
    a = m01(out / "m01", install, deadline)
    b = detector_fixture(out / "detector-fixture", install, deadline)
    write(out / "native-summary.json", dict(status="PASS", m01=a, detector_fixture=b))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    run(p.parse_args().out.resolve())
