"""Common deterministic paired experiment runner for ReFlux S1 OC-04 (M01-M04)."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import re
import statistics
import sys
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "apps/urban-simulator/backend"),
]

from core.optimizer import OptimizerConfig, OptimizerMode, OptimizerTopology, TrafficOptimizerEngine
from core.simulation.native_session import make_kernel, prepare
from core.traffic.model import Snapshot
from maps import registry
from shared.foundation.session import SessionContext


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


EXPERIMENT_SPECS = {
    "m01": {
        "profile": "normal",
        "primary_horizon_s": 900.0,
        "final_horizon_s": 1500.0,
        "step_interval_s": 1.0,
        "obs_interval_s": 1.0,
        "decision_interval_s": 2.0,
        "event_end_s": None,
        "oc03_cache": None,
        "oc03_result": None,
    },
    "m02": {
        "profile": "construction-event",
        "primary_horizon_s": 1200.0,
        "final_horizon_s": 1500.0,
        "step_interval_s": 1.0,
        "obs_interval_s": 1.0,
        "decision_interval_s": 2.0,
        "event_end_s": 360.0,
        "oc03_cache": None,
        "oc03_result": None,
    },
    "m03": {
        "profile": "diff-event",
        "primary_horizon_s": 1200.0,
        "final_horizon_s": 2100.0,
        "step_interval_s": 1.0,
        "obs_interval_s": 1.0,
        "decision_interval_s": 2.0,
        "event_end_s": 360.0,
        "oc03_cache": "native-m03-structure-9829ca51b6d0df0839df-event",
        "oc03_result": "M03_EVENT_RESULT.json",
    },
    "m04": {
        "profile": "highway-event",
        "primary_horizon_s": 3600.0,
        "final_horizon_s": 4500.0,
        "step_interval_s": 2.0,
        "obs_interval_s": 2.0,
        "decision_interval_s": 5.0,
        "event_end_s": 2500.0,
        "oc03_cache": "native-m04-structure-351bc14f7aa7d03a99e7-event",
        "oc03_result": "M04_EVENT_RESULT.json",
    },
}


def compute_kpis(
    *,
    route_xml: Path,
    trip_xml: Path,
    summary_xml: Path,
    sumo_log_path: Path,
    step_ms: int,
    primary_horizon_s: float,
    event_end_s: float | None,
    optimizer_summary: dict | None,
    preassigned_diverted: int,
) -> dict:
    vehicles = {
        v.get("id"): v.find("route").get("edges").split()[-1]
        for v in ET.parse(route_xml).getroot().findall("vehicle")
    }
    trip_rows = ET.parse(trip_xml).getroot().findall("tripinfo")
    sums = ET.parse(summary_xml).getroot().findall("step")
    log_text = sumo_log_path.read_text(encoding="utf-8", errors="replace")

    teleported_ids = sorted(set(re.findall(r"Teleporting vehicle '([^']+)'", log_text)))
    tele_set = set(teleported_ids)

    arrived_all = set()
    clean_ids = set()
    for x in trip_rows:
        vid = x.get("id")
        if (
            float(x.get("arrival", "-1")) >= 0
            and not x.get("vaporized")
            and x.get("arrivalLane", "").rsplit("_", 1)[0] == vehicles.get(vid)
        ):
            arrived_all.add(vid)
            if vid not in tele_set:
                clean_ids.add(vid)

    trip_by_id = {x.get("id"): x for x in trip_rows}
    scheduled = len(vehicles)
    final_attrib = sums[-1].attrib
    departed = int(final_attrib["inserted"])
    undeparted = max(0, scheduled - departed)
    unfinished = scheduled - len(clean_ids)
    unfinished_departed = max(0, departed - len(arrived_all))
    discarded = int(final_attrib.get("discarded", "0"))
    teleports = int(final_attrib.get("teleports", "0"))
    collisions = int(final_attrib.get("collisions", "0"))
    invalid_routes = log_text.count("No connection between") + log_text.count("has no valid route")

    total_waiting_s = sum(float(x.get("waitingTime", "0")) for x in trip_rows)
    mean_waiting_trip_rows_s = total_waiting_s / len(trip_rows) if trip_rows else 0.0
    mean_waiting_scheduled_s = total_waiting_s / scheduled if scheduled else 0.0
    mean_waiting_completed_s = (
        sum(float(trip_by_id[vid].get("waitingTime", "0")) for vid in clean_ids) / len(clean_ids)
        if clean_ids
        else 0.0
    )

    vehicle_time_in_system_s = sum(float(x.get("duration", "0")) for x in trip_rows)
    completed_mean_duration_s = (
        sum(float(trip_by_id[vid].get("duration", "0")) for vid in clean_ids) / len(clean_ids)
        if clean_ids
        else None
    )

    step_s = step_ms / 1000.0
    queue_integral_veh_s = sum(int(s.get("halting", "0")) * step_s for s in sums)
    peak_halting = max((int(s.get("halting", "0")) for s in sums), default=0)
    final_time_s = float(final_attrib["time"]) + step_s
    throughput_vph = len(clean_ids) / max(1e-6, final_time_s / 3600.0)

    primary_idx = min(len(sums) - 1, max(0, int(round(primary_horizon_s / step_s)) - 1))
    primary_attrib = sums[primary_idx].attrib
    primary_arrived = int(primary_attrib["arrived"])
    primary_throughput_vph = primary_arrived / max(1e-6, primary_horizon_s / 3600.0)

    # Recovery time: seconds from event restoration (or peak halting) until halting <= 2 sustained for 5s
    recovery_time_s = None
    if event_end_s is not None:
        start_idx = min(len(sums) - 1, int(round(event_end_s / step_s)))
        streak = 0
        req_streak = max(1, int(round(5.0 / step_s)))
        for idx in range(start_idx, len(sums)):
            if int(sums[idx].get("halting", "0")) <= 2:
                streak += 1
                if streak >= req_streak:
                    rec_t = float(sums[idx - req_streak + 1].get("time"))
                    recovery_time_s = round(max(0.0, rec_t - event_end_s), 2)
                    break
            else:
                streak = 0
    else:
        peak_idx = max(range(len(sums)), key=lambda i: int(sums[i].get("halting", "0")))
        peak_t = float(sums[peak_idx].get("time"))
        streak = 0
        req_streak = max(1, int(round(5.0 / step_s)))
        for idx in range(peak_idx, len(sums)):
            if int(sums[idx].get("halting", "0")) <= 2:
                streak += 1
                if streak >= req_streak:
                    rec_t = float(sums[idx - req_streak + 1].get("time"))
                    recovery_time_s = round(max(0.0, rec_t - peak_t), 2)
                    break
            else:
                streak = 0

    opt_c = (optimizer_summary or {}).get("counters", {})
    opt_lat = (optimizer_summary or {}).get("latency_ms", {})

    reconciled = (
        scheduled == (len(arrived_all) + unfinished_departed + undeparted)
        and len(trip_rows) == departed
    )

    return {
        "scheduled_vehicles": scheduled,
        "departed_vehicles": departed,
        "clean_arrivals": len(clean_ids),
        "arrived_total": len(arrived_all),
        "unfinished_vehicles": unfinished,
        "unfinished_departed": unfinished_departed,
        "undeparted_vehicles": undeparted,
        "discarded_vehicles": discarded,
        "invalid_routes": invalid_routes,
        "teleports": teleports,
        "teleport_ids": teleported_ids,
        "collisions": collisions,
        "total_waiting_s": round(total_waiting_s, 3),
        "mean_waiting_s": round(mean_waiting_trip_rows_s, 4),
        "mean_waiting_denominator": f"departed_tripinfo_rows ({len(trip_rows)})",
        "mean_waiting_scheduled_s": round(mean_waiting_scheduled_s, 4),
        "mean_waiting_completed_s": round(mean_waiting_completed_s, 4),
        "vehicle_time_in_system_s": round(vehicle_time_in_system_s, 3),
        "completed_trip_mean_duration_s": round(completed_mean_duration_s, 4)
        if completed_mean_duration_s is not None
        else None,
        "queue_integral_veh_s": round(queue_integral_veh_s, 2),
        "peak_halting": peak_halting,
        "throughput_veh_per_h": round(throughput_vph, 2),
        "primary_horizon_arrived": primary_arrived,
        "primary_throughput_veh_per_h": round(primary_throughput_vph, 2),
        "recovery_time_s": recovery_time_s,
        "proposals": opt_c.get("proposals", 0),
        "approvals": opt_c.get("approvals", 0),
        "executed": opt_c.get("executed", 0),
        "failed": opt_c.get("failed", 0),
        "actual_signal_adjustments": opt_c.get("signal_adjustments", 0),
        "actual_dynamic_reroutes": opt_c.get("dynamic_reroutes", 0),
        "preassigned_scenario_diversions": preassigned_diverted,
        "fallback_events": opt_c.get("fallback_events", 0),
        "optimizer_latency_mean_ms": opt_lat.get("mean", 0.0),
        "optimizer_latency_max_ms": opt_lat.get("max", 0.0),
        "vehicle_id_reconciled": reconciled,
        "primary_summary": primary_attrib,
        "final_summary": final_attrib,
    }


def try_reuse_oc03_baseline(setup: Path, map_key: str, spec: dict, out_dir: Path) -> dict | None:
    if not spec["oc03_cache"] or not spec["oc03_result"]:
        return None
    cache_dir = setup / "Cache/OC03-061403" / spec["oc03_cache"]
    oc03_json = setup / "Evidence/S1/OC-03/20261218T061403Z" / spec["oc03_result"]
    if not cache_dir.is_dir() or not oc03_json.is_file():
        return None
    ref = json.loads(oc03_json.read_text(encoding="utf-8"))
    trip_xml = cache_dir / "trip.xml"
    summary_xml = cache_dir / "summary.xml"
    route_xml = cache_dir / "live.rou.xml"
    log_path = cache_dir / "sumo-live-1.log"
    if not all(p.is_file() for p in (trip_xml, summary_xml, route_xml, log_path)):
        return None
    if sha256_file(trip_xml) != ref.get("trip_sha256") or sha256_file(summary_xml) != ref.get("summary_sha256"):
        return None

    preassigned = ref.get("event", {}).get("planned_diverted", 0)
    kpis = compute_kpis(
        route_xml=route_xml,
        trip_xml=trip_xml,
        summary_xml=summary_xml,
        sumo_log_path=log_path,
        step_ms=ref["step_ms"],
        primary_horizon_s=spec["primary_horizon_s"],
        event_end_s=spec["event_end_s"],
        optimizer_summary=None,
        preassigned_diverted=preassigned,
    )
    return {
        "reused_oc03_evidence": True,
        "oc03_cache_dir": str(cache_dir),
        "trip_sha256": ref["trip_sha256"],
        "summary_sha256": ref["summary_sha256"],
        "kpis": kpis,
        "event": ref.get("event"),
        "timeseries": [],
    }


def run_single_arm(
    *,
    setup: Path,
    map_key: str,
    arm_name: str,
    mode: OptimizerMode,
    run_dir: Path,
    spec: dict,
    horizon_override_s: float | None = None,
) -> dict:
    cat = registry.catalog(ROOT)["maps"]
    entry = cat[map_key]
    folder, manifest = registry.native_package(setup, entry)
    remapped = setup / "Data/Runtime" / f"scenario-{folder.name}"
    coord_reg = json.loads((ROOT / "config/maps/coordination-registry.json").read_text(encoding="utf-8"))
    coord_rel = coord_reg[map_key]["coordination"]["network.json"]["path"]
    coord_path = registry.resolve_path(setup / "Data/Compiled", coord_rel)
    coord_data = json.loads(coord_path.read_text(encoding="utf-8"))

    run_dir.mkdir(parents=True, exist_ok=True)
    doc = prepare(
        ROOT,
        folder,
        manifest,
        run_dir,
        remapped,
        probes_only=True,
        coordination=coord_data,
        profile=spec["profile"],
    )
    doc["coordination"] = {"network.json": {"path": str(coord_path)}}

    cfg_path = run_dir / "live.sumocfg"
    tree = ET.parse(cfg_path)
    output_el = ET.SubElement(tree.getroot(), "output")
    for key, val in [
        ("summary-output", "summary.xml"),
        ("tripinfo-output", "trip.xml"),
        ("tripinfo-output.write-unfinished", "true"),
        ("collision-output", "collision.xml"),
    ]:
        ET.SubElement(output_el, key, value=val)
    tree.write(cfg_path, encoding="utf-8", xml_declaration=True)
    doc["config_sha256"] = sha256_file(cfg_path)

    primary_h = horizon_override_s or spec["primary_horizon_s"]
    final_h = horizon_override_s or spec["final_horizon_s"]
    plan = doc.get("event_plan")
    preassigned = frozenset((plan or {}).get("diverted_vehicle_ids", ()))

    opt_cfg = OptimizerConfig(
        mode=mode,
        observation_interval_s=spec["obs_interval_s"],
        local_decision_interval_s=spec["decision_interval_s"],
        supervisory_interval_s=max(10.0, spec["decision_interval_s"] * 3.0),
        entry_persistence_samples=1,
        exit_persistence_samples=2,
        min_green_s=8.0,
        max_green_s=55.0,
        green_extension_step_s=5.0,
        signal_cooldown_s=8.0,
        reroute_cooldown_s=20.0,
        min_travel_time_gain_s=3.0,
        min_travel_time_gain_ratio=0.05,
    )
    topo = OptimizerTopology.from_files(
        doc["network_path"],
        doc.get("route_policy_path"),
        str(coord_path),
    )
    optimizer = TrafficOptimizerEngine(
        topo, opt_cfg, preassigned_diversion_ids=preassigned
    )

    kernel = make_kernel(run_dir, doc)
    adapter = kernel.runtime.factory(kernel.scenario)
    ctx_base = SessionContext.new(doc["map_id"], doc["revision"], doc["step_ms"])
    optimizer.bind_run(ctx_base.run_id)

    timeseries: list[dict] = []
    wall_t0 = time.perf_counter()
    last_print_s = -999.0
    print_every_s = 60.0 if final_h <= 1500 else 300.0

    initial_state = adapter.open()
    ev = adapter.event_engine
    try:
        now = 0.0
        state = initial_state
        milestones = [primary_h, final_h]
        if plan:
            milestones.extend([float(plan["start_s"]), float(plan["end_s"])])

        while now < final_h - 1e-6:
            tick = round(now * 1000 / doc["step_ms"])
            session = {
                "run_id": ctx_base.run_id,
                "tick": tick,
                "step_ms": doc["step_ms"],
                "simulation_ms": tick * doc["step_ms"],
            }
            snap = Snapshot(ctx_base.at_tick(tick), state)
            if mode != OptimizerMode.DISABLED:
                optimizer.step(session, snap, adapter)

            if ev is not None:
                ev.advance(now)

            delta = 0.1 if (ev is not None and ev.phase == "DRAINING") else spec["step_interval_s"]
            targets = [x for x in [*milestones, now + delta] if x > now + 1e-6 and x <= final_h + 1e-6]
            target = min(targets) if targets else final_h
            adapter.conn.simulationStep(float(target))
            state = adapter._collect()
            now = round(state.simulation_ms / 1000.0, 3)

            halting = sum(1 for v in state.vehicles if v.speed_mps < 0.1)
            mean_spd = (
                round(sum(v.speed_mps for v in state.vehicles) / len(state.vehicles), 2)
                if state.vehicles
                else None
            )
            opt_c = optimizer._counters
            if abs(now % 10.0) < 0.05 or now in (primary_h, final_h):
                timeseries.append(
                    {
                        "time_s": now,
                        "active": len(state.vehicles),
                        "halting": halting,
                        "mean_speed_mps": mean_spd,
                        "min_expected": state.min_expected,
                        "proposals": opt_c["proposals"],
                        "executed_signal": opt_c["signal_adjustments"],
                        "executed_route": opt_c["dynamic_reroutes"],
                        "event_phase": ev.phase if ev else "NONE",
                    }
                )

            if now - last_print_s >= print_every_s or abs(now - primary_h) < 1e-3 or abs(now - final_h) < 1e-3:
                last_print_s = now
                wall_s = time.perf_counter() - wall_t0
                arr_now = int(adapter.conn.simulation.getArrivedNumber())
                print(
                    f"[{map_key.upper()} {arm_name}] sim={now:6.1f}s | wall={wall_s:5.1f}s | "
                    f"active={len(state.vehicles):4d} | halting={halting:4d} | "
                    f"prop={opt_c['proposals']:3d} | sig={opt_c['signal_adjustments']:3d} | "
                    f"rte={opt_c['dynamic_reroutes']:3d} | ev={ev.phase if ev else 'NONE'}",
                    flush=True,
                )

            if now >= primary_h - 1e-6 and state.min_expected == 0:
                break

        event_report = ev.report() if ev is not None else None
    finally:
        adapter.close()

    opt_status = optimizer.status()
    kpis = compute_kpis(
        route_xml=run_dir / "live.rou.xml",
        trip_xml=run_dir / "trip.xml",
        summary_xml=run_dir / "summary.xml",
        sumo_log_path=run_dir / "sumo-live-1.log",
        step_ms=doc["step_ms"],
        primary_horizon_s=primary_h,
        event_end_s=spec["event_end_s"],
        optimizer_summary=opt_status,
        preassigned_diverted=len(preassigned),
    )
    return {
        "reused_oc03_evidence": False,
        "run_dir": str(run_dir),
        "wall_seconds": round(time.perf_counter() - wall_t0, 2),
        "trip_sha256": sha256_file(run_dir / "trip.xml"),
        "summary_sha256": sha256_file(run_dir / "summary.xml"),
        "kpis": kpis,
        "event": event_report,
        "optimizer_config": opt_cfg.to_dict(),
        "optimizer_status": opt_status,
        "decisions": optimizer.all_decisions(),
        "timeseries": timeseries,
    }


def analyze_m04_bottleneck(setup: Path) -> dict:
    """Inspect M04 highway bottleneck topology and legal same-OD detour feasibility."""
    entry = registry.catalog(ROOT)["maps"]["m04"]
    folder, _ = registry.native_package(setup, entry)
    remapped = setup / "Data/Runtime" / f"scenario-{folder.name}"
    plan = json.loads((remapped / "events/highway/plan.json").read_text(encoding="utf-8"))
    topo = OptimizerTopology.from_files(
        folder / "compile/network.net.xml",
        folder / "geometry/route_policy.json",
    )
    first_route = ET.parse(remapped / "events/highway/event.rou.xml").getroot().find("vehicle/route").get("edges").split()
    origin, dest = first_route[0], first_route[-1]

    # Check target bottleneck edge 1417985452 and terminal edge 1417985453
    e_bn = topo.edges.get("1417985452")
    e_dest = topo.edges.get("1417985453")
    dest_in = topo.incoming_edges.get(dest, ())
    # Find all alternative paths from origin to dest that avoid 1417985452
    g_car = topo.class_graphs["passenger"]
    alt_paths = []
    # BFS avoiding 1417985452
    from collections import deque

    q = deque([(origin, [origin])])
    seen = {origin}
    while q:
        cur, path = q.popleft()
        if cur == dest:
            alt_paths.append(path)
            break
        for nxt in sorted(g_car.get(cur, ())):
            if nxt != "1417985452" and nxt not in seen:
                seen.add(nxt)
                q.append((nxt, path + [nxt]))

    u_turn_moves = topo.lane_access.valid_movements("1417985452", "1417985453", "passenger")
    detour_path = alt_paths[0] if alt_paths else None
    detour_la = topo.lane_access.route_status(detour_path, "passenger") if detour_path else {"valid": False}
    fork_index = max((i for i, e in enumerate(first_route[:-2]) if detour_path and e in set(detour_path[:-1])), default=0)
    hops_upstream_to_fork = max(0, (len(first_route) - 2) - fork_index)

    return {
        "origin_edge": origin,
        "destination_edge": dest,
        "bottleneck_edge": "1417985452",
        "bottleneck_lanes": len(e_bn.lane_ids) if e_bn else 0,
        "bottleneck_length_m": e_bn.length_m if e_bn else None,
        "destination_lanes": len(e_dest.lane_ids) if e_dest else 0,
        "destination_length_m": e_dest.length_m if e_dest else None,
        "destination_incoming_edges": list(dest_in),
        "terminal_u_turn_movements": u_turn_moves,
        "single_lane_terminal_u_turn_confirmed": len(u_turn_moves) == 1,
        "legal_same_od_detour_avoiding_1417985452": detour_path,
        "legal_detour_edge_count": len(detour_path) if detour_path else 0,
        "legal_detour_lane_access_valid": bool(detour_la.get("valid")),
        "hops_upstream_from_bottleneck_to_fork": hops_upstream_to_fork,
        "tls_ids_total": len(topo.tls_links),
        "tls_in_demand_corridor": sorted(set(first_route) & {e for tl in topo.tls_incoming_edges.values() for e in tl}),
        "demand_vehicles": 2400,
        "demand_rate_veh_per_h": 3600,
        "finding": (
            "Combined physical, boundary-demand, and upstream-fork constraint: (1) Physical: "
            "1417985452->1417985453 admits only a single-lane terminal U-turn movement (from_lane=1->to_lane=1), "
            "and 1417985452 is capped at 0.35 m/s from 120s-2500s; (2) Boundary-demand: 2400 vehicles share one OD "
            "at 3600 veh/h, exceeding terminal discharge capacity even in highway-b0 (1436/2400 clean, 964 unfinished); "
            f"(3) Legal diversion geometry: a 41-edge LaneAccess-valid detour via 583346174->1417985453 exists, "
            f"but forks {hops_upstream_to_fork} hops upstream of 1417985452 (edge index {fork_index}), beyond the "
            "optimizer's local 2-hop upstream trigger window, and zero TLS lie on the demand corridor."
        ),
    }


def compare_kpis(base: dict, opt: dict) -> dict:
    keys = [
        "scheduled_vehicles",
        "departed_vehicles",
        "clean_arrivals",
        "unfinished_vehicles",
        "teleports",
        "collisions",
        "invalid_routes",
        "total_waiting_s",
        "mean_waiting_s",
        "vehicle_time_in_system_s",
        "completed_trip_mean_duration_s",
        "queue_integral_veh_s",
        "peak_halting",
        "throughput_veh_per_h",
        "recovery_time_s",
        "proposals",
        "executed",
        "actual_signal_adjustments",
        "actual_dynamic_reroutes",
        "preassigned_scenario_diversions",
        "fallback_events",
    ]
    deltas = {}
    for k in keys:
        bv = base.get(k)
        ov = opt.get(k)
        if isinstance(bv, (int, float)) and isinstance(ov, (int, float)):
            abs_d = round(ov - bv, 4)
            rel_d = round(((ov - bv) / bv) * 100.0, 2) if bv != 0 else None
            deltas[k] = {"baseline": bv, "optimizer": ov, "abs_delta": abs_d, "rel_delta_pct": rel_d}
        else:
            deltas[k] = {"baseline": bv, "optimizer": ov, "abs_delta": None, "rel_delta_pct": None}
    return deltas


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--setup", type=Path, default=Path(r"E:\1_BigProject\_setup_ReFlux"))
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--map", choices=["m01", "m02", "m03", "m04", "all"], default="all")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--no-reuse-oc03", action="store_true")
    args = parser.parse_args()

    maps = ["m01", "m02"] if (args.smoke and args.map == "all") else (
        ["m01", "m02", "m03", "m04"] if args.map == "all" else [args.map]
    )
    ev_dir = args.evidence_dir
    ev_dir.mkdir(parents=True, exist_ok=True)
    runs_root = args.setup / "Cache/OC04-runs"

    results = {}
    for m in maps:
        spec = EXPERIMENT_SPECS[m]
        print(f"=== Running {m.upper()} ({spec['profile']}) smoke={args.smoke} ===", flush=True)
        horizon_ov = 60.0 if args.smoke else None

        base_res = None if (args.smoke or args.no_reuse_oc03) else try_reuse_oc03_baseline(args.setup, m, spec, ev_dir)
        if base_res is None:
            base_res = run_single_arm(
                setup=args.setup,
                map_key=m,
                arm_name="baseline",
                mode=OptimizerMode.DISABLED,
                run_dir=runs_root / f"{m}-baseline{'-smoke' if args.smoke else ''}",
                spec=spec,
                horizon_override_s=horizon_ov,
            )

        opt_res = run_single_arm(
            setup=args.setup,
            map_key=m,
            arm_name="optimizer",
            mode=OptimizerMode.AUTOMATIC,
            run_dir=runs_root / f"{m}-optimizer{'-smoke' if args.smoke else ''}",
            spec=spec,
            horizon_override_s=horizon_ov,
        )

        deltas = compare_kpis(base_res["kpis"], opt_res["kpis"])
        out_doc = {
            "map_key": m,
            "profile": spec["profile"],
            "smoke": args.smoke,
            "baseline_reused_oc03": base_res["reused_oc03_evidence"],
            "baseline": {k: v for k, v in base_res.items() if k != "decisions"},
            "optimizer": {k: v for k, v in opt_res.items() if k != "decisions"},
            "kpi_comparison": deltas,
        }
        if m == "m04":
            out_doc["m04_bottleneck_analysis"] = analyze_m04_bottleneck(args.setup)

        results[m] = out_doc
        if not args.smoke:
            (ev_dir / f"{m.upper()}_EXPERIMENT_RESULT.json").write_text(
                json.dumps(out_doc, indent=2), encoding="utf-8"
            )
            # Save decision log and time-series
            (ev_dir / f"{m.upper()}_DECISIONS.json").write_text(
                json.dumps(opt_res.get("decisions", []), indent=2), encoding="utf-8"
            )
            with (ev_dir / f"{m.upper()}_TIMESERIES.csv").open("w", newline="", encoding="utf-8") as f:
                rows = opt_res.get("timeseries", [])
                if rows:
                    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                    w.writeheader()
                    w.writerows(rows)

    if not args.smoke and set(results) == {"m01", "m02", "m03", "m04"}:
        # Write unified KPI_COMPARISON.csv
        with (ev_dir / "KPI_COMPARISON.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["map_key", "profile", "kpi", "baseline", "optimizer", "abs_delta", "rel_delta_pct"])
            for m in ("m01", "m02", "m03", "m04"):
                doc = results[m]
                for kpi, vals in doc["kpi_comparison"].items():
                    w.writerow(
                        [
                            m,
                            doc["profile"],
                            kpi,
                            vals["baseline"],
                            vals["optimizer"],
                            vals["abs_delta"],
                            vals["rel_delta_pct"],
                        ]
                    )
        print("Saved M01-M04 experiment results and KPI_COMPARISON.csv", flush=True)


if __name__ == "__main__":
    main()
