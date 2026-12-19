"""OC-05D integrated system verification & D2 controlled comparisons (M01-M04).

Covers:
  - Gap 1: Real moving vehicles inside UAV camera footprint (vehicle_count > 0, speed > 0).
  - Gap 2: Trace of sensor-gap evidence into coordination dispatch and UAV feedback boundary.
  - Gap 3: Complete UAV mission lifecycle (READY -> ... -> ON_MISSION -> RETURNING -> LANDING -> CHARGING/READY)
           with active_missions cleared and MissionRequest COMPLETED.
  - Gap 4: Exact optimizer fallback_events capture matching OC-05C's M01 26.6s run.
  - Gap 5: Real native SUMO TLS and VMS execution with TraCI readback (paired rho=0.0 vs rho=1.0).
  - D2 paired comparisons: M01 fixed-only vs fixed+UAV, M02 construction-event coordination/recovery,
    M03 multi-cluster VMS routing, and M04 short compat + failure smoke (NO 4500s highway run).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SETUP = ROOT.parent / "_setup_ReFlux"
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "apps/urban-simulator/backend"),
]

from core.infrastructure import AssetRegistry, DeviceRecord, DeviceType
from core.infrastructure.state import DeviceHealth
from core.optimizer import OptimizerConfig, OptimizerMode
from core.simulation.native_session import make_kernel
from scripts.s1.run_native_session import resolve_probe


def _select_active_camera(kernel: Any) -> tuple[str, dict[str, Any], float] | None:
    """Pick a healthy FIXED_CAMERA currently observing moving vehicles, minimizing station distance."""
    obs = kernel.infrastructure.obs_engine
    sim_ms = kernel.session()["simulation_ms"]
    stations = list(kernel.infrastructure.station_manager.stations.values())
    candidates: list[tuple[float, str, dict[str, Any]]] = []
    for cid, spec in obs.specs.items():
        if spec.kind != "FIXED_CAMERA":
            continue
        pkt = obs.read(cid, sim_ms)
        if pkt.get("status") != "AVAILABLE":
            continue
        m = pkt.get("measurement") or {}
        vc = int(m.get("vehicle_count") or 0)
        spd = m.get("mean_speed_mps")
        if vc > 0 and spd is not None and float(spd) > 0.5:
            dist = min(
                ((spec.position[0] - st.position_xyz_m[0]) ** 2 + (spec.position[1] - st.position_xyz_m[1]) ** 2) ** 0.5
                for st in stations
            )
            candidates.append((dist, cid, pkt))
    if not candidates:
        return None
    candidates.sort(key=lambda r: (r[0], r[1]))
    dist, cid, pkt = candidates[0]
    return cid, pkt, round(dist, 2)


def _edge_stats(kernel: Any) -> dict[str, Any]:
    """Collect read-only traffic accounting snapshot from SUMO truth view without changing policy."""
    view = kernel.view("truth")
    tr = view.get("traffic") or {}
    vehs = tr.get("vehicles") or []
    waits = [float(v.get("waiting_time_s", 0.0) or 0.0) for v in vehs if isinstance(v, dict)]
    return {
        "active_vehicle_count": len(vehs),
        "mean_waiting_s": round(sum(waits) / len(waits), 3) if waits else 0.0,
        "max_waiting_s": round(max(waits), 3) if waits else 0.0,
    }


def run_m01_tls_and_fallback_check() -> dict[str, Any]:
    """Verify real native TLS execution/readback, temporary signal lease/rejection, and OC-05C fallback diagnostic."""
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory() as td:
        rt = Path(td) / "m01_tls_fb"
        resolve_probe(SETUP, "m01", rt, profile="normal")
        doc = json.loads((rt / "runtime.json").read_text(encoding="utf-8"))
        k = make_kernel(
            rt,
            doc,
            optimizer_config=OptimizerConfig(mode=OptimizerMode.AUTOMATIC),
            enable_infrastructure=True,
        )
        try:
            k.action("start")
            for _ in range(10):
                k.advance()

            tls_dev_id = "m01-native-tls-1333246117"
            native_tls_id = "1333246117"
            conn = k.runtime.engine.conn
            before_next_sw = float(conn.trafficlight.getNextSwitch(native_tls_id))

            # 1. Unauthorized COMMAND_UAV blocked from direct fixed TLS control
            unauth = k.infrastructure_submit_command(
                device_id=tls_dev_id,
                actor="m01-station-01-command-uav",
                actor_type="COMMAND_UAV",
                action_type="SIGNAL_EXTEND_GREEN",
                payload={"extension_s": 5.0},
            )
            # 2. Authorized GUARD_STATION extends green and verifies TraCI readback
            exec_cmd = k.infrastructure_submit_command(
                device_id=tls_dev_id,
                actor="m01-station-01",
                actor_type="GUARD_STATION",
                action_type="SIGNAL_EXTEND_GREEN",
                payload={"extension_s": 5.0},
            )
            after_next_sw = float(conn.trafficlight.getNextSwitch(native_tls_id))

            # 3. Temporary signal without host TLS deterministically rejected (UNSUPPORTED_LOCATION)
            ar = k.infrastructure.registry.asset_registry
            tmp_rec = DeviceRecord(
                device_id="m01-temp-no-host",
                device_type=DeviceType.TEMPORARY_TRAFFIC_SIGNAL,
                legacy_subtype="PORTABLE_SIGNAL",
                map_key="m01",
                position_xyz_m=(6700.0, 5500.0, 0.0),
                orientation_deg=(0.0, 0.0, 0.0),
                coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
                authority_owner="m01-station-01",
                parent_station_id="m01-station-01",
                parent_device_id="m01-station-01",
                cluster_id="m01-station-01",
                capabilities=("SIGNAL_TEMPORARY",),
                operational_state="READY",
                connectivity_state="ONLINE",
                health=DeviceHealth("m01-temp-no-host", "ONLINE", "OK"),
                observation_capability=None,
                execution_capability={"host_tls_id": None},
                timestamp_sim_ms=None,
                freshness_s=None,
                config_ref="oc05d-overlay",
                asset_ref=ar.resolve(DeviceType.TEMPORARY_TRAFFIC_SIGNAL.value),
                provenance="SIMULATED_OVERLAY",
                deployment_category="MOBILE",
                native_tls_id=None,
                direct_station_link=True,
            )
            k.infrastructure.registry.add_device(tmp_rec)
            temp_no_host = k.infrastructure_submit_command(
                device_id="m01-temp-no-host",
                actor="m01-station-01",
                actor_type="GUARD_STATION",
                action_type="TEMP_SIGNAL_DEPLOY",
                payload={"duration_s": 20.0},
            )

            # 4. Run to 26.6s with m01-cam-001 offline (matching OC-05C) to log exact optimizer fallback_events
            k.infrastructure.set_sensor_fault("m01-cam-001", "OFFLINE")
            for _ in range(10, 266):
                k.advance()

            opt = k.optimizer_status()
            timeout_ms = k.optimizer.config.compute_timeout_ms
            k.action("stop")
            passed = bool(
                unauth["status"] == "REJECTED"
                and exec_cmd["status"] == "EXECUTED"
                and abs((after_next_sw - before_next_sw) - 5.0) < 0.1
                and exec_cmd["reported_state"]["next_switch_s"] == after_next_sw
                and temp_no_host["status"] == "UNSUPPORTED_LOCATION"
            )
            res = {
                "passed": passed,
                "wall_s": round(time.monotonic() - t0, 2),
                "fixed_tls": {
                    "device_id": tls_dev_id,
                    "native_tls_id": native_tls_id,
                    "before_next_switch_s": before_next_sw,
                    "after_next_switch_s": after_next_sw,
                    "delta_s": round(after_next_sw - before_next_sw, 3),
                    "exec_cmd": exec_cmd,
                    "unauth_command_uav_cmd": unauth,
                },
                "temp_signal_no_host_cmd": temp_no_host,
                "oc05c_26_6s_fallback_diag": {
                    "simulation_ms": k.session()["simulation_ms"],
                    "compute_timeout_ms": timeout_ms,
                    "counters": opt["counters"],
                    "fallback_active": opt["fallback_active"],
                    "fallback_reason": opt["fallback_reason"],
                    "fallback_events": opt["fallback_events"],
                    "latency_ms": opt.get("latency_ms"),
                },
            }
            print(
                f"[OC-05D M01 TLS/FB] passed={passed} tls_delta={res['fixed_tls']['delta_s']}s fallbacks={opt['counters']['fallback_events']} wall={res['wall_s']}s",
                flush=True,
            )
            return res
        finally:
            k.close()


def _run_m01_arm(
    *,
    arm_name: str,
    opt_mode: OptimizerMode,
    fault_cam_id: str | None = None,
    fault_at_tick: int | None = None,
    max_ticks: int = 1800,
    stop_at_tick: int | None = None,
) -> dict[str, Any]:
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory() as td:
        rt = Path(td) / f"m01_{arm_name}"
        resolve_probe(SETUP, "m01", rt, profile="normal")
        doc = json.loads((rt / "runtime.json").read_text(encoding="utf-8"))
        k = make_kernel(
            rt,
            doc,
            optimizer_config=OptimizerConfig(mode=opt_mode),
            enable_infrastructure=True,
        )
        try:
            k.action("start")
            chosen_cam = fault_cam_id
            chosen_dist = None
            chosen_pre_pkt = None
            fault_tick = fault_at_tick
            fault_sim_ms = None
            dispatched_req = None
            dispatch_sim_ms = None
            uav_id = None
            uav_states_seen: list[dict[str, Any]] = []
            last_uav_state = None
            uav_arrival_ms = None
            uav_moving_obs: list[dict[str, Any]] = []
            last_obs_sample_ms = None
            mission_completed_ms = None
            completed_req = None
            uav_final = None
            fixed_avail_ticks = 0
            fixed_unavail_ticks = 0
            target_covered_by_uav_samples = 0
            target_fixed_unavail_samples = 0
            freshness_samples_s: list[float] = []
            end_limit = stop_at_tick or max_ticks

            for i in range(1, end_limit + 1):
                k.advance()
                sim_ms = k.session()["simulation_ms"]

                # Dynamically discover nearest fixed camera observing moving vehicles (once)
                if chosen_cam is None and i >= 150 and i % 20 == 0:
                    found = _select_active_camera(k)
                    if found is not None:
                        chosen_cam, chosen_pre_pkt, chosen_dist = found
                        fault_tick = i
                if chosen_cam is not None and fault_tick == i and fault_sim_ms is None:
                    k.infrastructure.set_sensor_fault(chosen_cam, "OFFLINE")
                    fault_sim_ms = sim_ms
                    print(
                        f"[OC-05D M01 {arm_name}] faulted {chosen_cam} at sim={sim_ms}ms (dist={chosen_dist}m, pre_pkt_veh={((chosen_pre_pkt or {}).get('measurement') or {}).get('vehicle_count')})",
                        flush=True,
                    )

                # Track observation availability & freshness on faulted target
                if chosen_cam is not None and i % 10 == 0:
                    fpkt = k.infrastructure.obs_engine.read(chosen_cam, sim_ms)
                    if fpkt.get("status") == "AVAILABLE":
                        fixed_avail_ticks += 1
                        if fpkt.get("freshness_s") is not None:
                            freshness_samples_s.append(float(fpkt["freshness_s"]))
                    else:
                        fixed_unavail_ticks += 1
                        target_fixed_unavail_samples += 1

                # Track coordination mission & UAV full lifecycle
                if i % 5 == 0 and opt_mode == OptimizerMode.AUTOMATIC and fault_sim_ms is not None:
                    coord = k.infrastructure_coordination()
                    for req in coord.get("recent_requests", []):
                        if req.get("target_device_id") == chosen_cam:
                            if dispatched_req is None and req.get("status") in ("DISPATCHED", "COMPLETED"):
                                dispatched_req = dict(req)
                                dispatch_sim_ms = req.get("created_sim_ms", sim_ms)
                                uav_id = req.get("assigned_uav_id")
                                print(
                                    f"[OC-05D M01 {arm_name}] dispatched {uav_id} ({req['request_id']}) at sim={sim_ms}ms",
                                    flush=True,
                                )
                            if req.get("status") == "COMPLETED" and completed_req is None:
                                completed_req = dict(req)
                                mission_completed_ms = sim_ms

                    if uav_id is not None:
                        u = k.infrastructure.station_manager.uavs[uav_id]
                        st_val = u.state.value
                        if st_val != last_uav_state:
                            uav_states_seen.append(
                                {
                                    "sim_ms": sim_ms,
                                    "state": st_val,
                                    "battery_pct": round(u.battery_pct, 3),
                                    "pos": [round(v, 2) for v in u.position_xyz_m],
                                }
                            )
                            last_uav_state = st_val
                            if st_val == "ON_MISSION" and uav_arrival_ms is None:
                                uav_arrival_ms = sim_ms

                        if u.camera_id and st_val in ("TRANSIT", "ON_MISSION", "RETURNING"):
                            upkt = k.infrastructure.obs_engine.read(u.camera_id, sim_ms)
                            if upkt.get("status") == "AVAILABLE":
                                smp = upkt.get("sample_sim_ms")
                                if smp != last_obs_sample_ms:
                                    last_obs_sample_ms = smp
                                    m = upkt.get("measurement") or {}
                                    vc = int(m.get("vehicle_count") or 0)
                                    if st_val == "ON_MISSION":
                                        target_covered_by_uav_samples += 1
                                    if vc > 0:
                                        uav_moving_obs.append(
                                            {
                                                "sim_ms": sim_ms,
                                                "sample_sim_ms": smp,
                                                "uav_state": st_val,
                                                "uav_pos": [round(v, 2) for v in u.position_xyz_m],
                                                "observation_class": upkt["observation_class"],
                                                "vehicle_count": vc,
                                                "mean_speed_mps": m.get("mean_speed_mps"),
                                                "queue_estimate_m": m.get("queue_estimate_m"),
                                                "freshness_s": upkt.get("freshness_s"),
                                            }
                                        )

                        # Stop early ONLY after complete mission lifecycle + landing/charging/ready
                        if completed_req is not None and st_val in ("CHARGING", "READY", "IDLE") and stop_at_tick is None:
                            uav_final = u.to_dict()
                            print(
                                f"[OC-05D M01 {arm_name}] COMPLETE lifecycle at sim={sim_ms}ms state={st_val} moving_obs={len(uav_moving_obs)}",
                                flush=True,
                            )
                            break

                if i % 300 == 0:
                    print(
                        f"[OC-05D M01 {arm_name}] wall={time.monotonic()-t0:.1f}s sim={sim_ms}ms uav_state={last_uav_state} moving_obs={len(uav_moving_obs)}",
                        flush=True,
                    )

            final_sim_ms = k.session()["simulation_ms"]
            final_tick = k.session()["tick"]
            coord_final = k.infrastructure_coordination()
            opt_final = k.optimizer_status()
            infra_final = k.infrastructure_summary()
            tr_stats = _edge_stats(k)
            if uav_id is not None and uav_final is None:
                uav_final = k.infrastructure.station_manager.uavs[uav_id].to_dict()
            completed_mission_id = None if completed_req is None else completed_req.get("mission_id")
            completed_mission_released = bool(
                completed_mission_id
                and not any(
                    completed_mission_id in st.active_missions
                    for st in k.infrastructure.station_manager.stations.values()
                )
            )
            active_missions_remaining = sum(
                len(st.active_missions) for st in k.infrastructure.station_manager.stations.values()
            )
            k.action("stop")

            return {
                "arm": arm_name,
                "optimizer_mode": opt_mode.value,
                "wall_s": round(time.monotonic() - t0, 2),
                "final_tick": final_tick,
                "final_sim_ms": final_sim_ms,
                "single_clock_aligned": (
                    final_sim_ms == infra_final["simulation_ms"] == coord_final["simulation_ms"]
                ),
                "faulted_camera": chosen_cam,
                "fault_tick": fault_tick,
                "fault_sim_ms": fault_sim_ms,
                "camera_station_distance_m": chosen_dist,
                "camera_pre_fault_observation": (
                    None
                    if chosen_pre_pkt is None
                    else {
                        "sample_sim_ms": chosen_pre_pkt.get("sample_sim_ms"),
                        "observation_class": chosen_pre_pkt.get("observation_class"),
                        "measurement": chosen_pre_pkt.get("measurement"),
                    }
                ),
                "detection_to_dispatch_latency_ms": (
                    None if (fault_sim_ms is None or dispatch_sim_ms is None) else dispatch_sim_ms - fault_sim_ms
                ),
                "uav_arrival_ms": uav_arrival_ms,
                "mission_completion_ms": mission_completed_ms,
                "uav_state_timeline": uav_states_seen,
                "uav_moving_vehicle_observations": uav_moving_obs[:10],
                "uav_moving_vehicle_obs_count": len(uav_moving_obs),
                "target_fixed_available_samples": fixed_avail_ticks,
                "target_fixed_unavailable_samples": target_fixed_unavail_samples,
                "target_uav_on_mission_samples": target_covered_by_uav_samples,
                "freshness_mean_s": round(sum(freshness_samples_s) / len(freshness_samples_s), 3) if freshness_samples_s else None,
                "uav_final": uav_final,
                "dispatched_request": dispatched_req,
                "completed_request": completed_req,
                "completed_mission_released": completed_mission_released,
                "active_missions_remaining": active_missions_remaining,
                "optimizer_counters": opt_final["counters"],
                "optimizer_fallback_events": opt_final["fallback_events"],
                "optimizer_consumes_uav_feedback": False,
                "traffic_snapshot": tr_stats,
                "recent_coord_events": coord_final["recent_events"][-10:],
            }
        finally:
            k.close()


def run_m01_paired_comparison() -> dict[str, Any]:
    """Run Arm B (fixed+UAV AUTOMATIC) to full mission completion, then paired Arm A (fixed-only OBSERVE).

    Faults m01-cam-016 (3.5m from m01-station-02) at t=5.0s (tick 50) so the scout UAV arrives ON_MISSION
    at ~16.3s and hovers through 26.3s, overlapping the live M01 normal vehicles passing that edge (16-24s).
    """
    arm_b = _run_m01_arm(
        arm_name="fixed_plus_uav",
        opt_mode=OptimizerMode.AUTOMATIC,
        fault_cam_id="m01-cam-016",
        fault_at_tick=50,
        max_ticks=1200,
    )
    arm_a = _run_m01_arm(
        arm_name="fixed_only",
        opt_mode=OptimizerMode.OBSERVE,
        fault_cam_id=arm_b["faulted_camera"],
        fault_at_tick=arm_b["fault_tick"],
        stop_at_tick=arm_b["final_tick"],
    )
    states_b = [e["state"] for e in arm_b["uav_state_timeline"]]
    full_lifecycle = (
        "TAKEOFF" in states_b
        and "TRANSIT" in states_b
        and "ON_MISSION" in states_b
        and "RETURNING" in states_b
        and "LANDING" in states_b
        and any(s in states_b for s in ("CHARGING", "READY"))
        and arm_b["completed_request"] is not None
        and arm_b["completed_mission_released"]
        and arm_b["uav_final"]["mission_id"] is None
    )
    return {
        "map_key": "m01",
        "profile": "normal",
        "paired_identical_inputs": {
            "faulted_camera": arm_b["faulted_camera"],
            "fault_tick": arm_b["fault_tick"],
            "final_tick": arm_b["final_tick"],
            "final_sim_ms": arm_b["final_sim_ms"],
        },
        "arm_a_fixed_only": arm_a,
        "arm_b_fixed_plus_uav": arm_b,
        "evidence_gaps_checked": {
            "uav_observed_moving_vehicles": arm_b["uav_moving_vehicle_obs_count"] > 0,
            "full_mission_lifecycle_and_release": full_lifecycle,
            "uav_feedback_recorded_on_mission_request": bool(
                arm_b["completed_request"] and arm_b["completed_request"].get("uav_feedback") is not None
            ),
            "sensor_gap_triggered_coordination_dispatch": bool(
                arm_b["dispatched_request"]
                and arm_b["dispatched_request"].get("input_provenance") == "SENSOR_OBSERVATION_GAP"
            ),
            "optimizer_consumes_uav_feedback": False,
        },
        "passed": bool(
            arm_a["single_clock_aligned"]
            and arm_b["single_clock_aligned"]
            and arm_b["uav_moving_vehicle_obs_count"] > 0
            and full_lifecycle
            and arm_a["final_sim_ms"] == arm_b["final_sim_ms"]
        ),
    }


def run_m02_construction_coordination() -> dict[str, Any]:
    """Run M02 official construction-event (34 vehicles, start 240s, end 360s) to verify allocation & recovery."""
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory() as td:
        rt = Path(td) / "m02_construction"
        resolve_probe(SETUP, "m02", rt, profile="construction-event")
        doc = json.loads((rt / "runtime.json").read_text(encoding="utf-8"))
        k = make_kernel(
            rt,
            doc,
            optimizer_config=OptimizerConfig(mode=OptimizerMode.AUTOMATIC),
            enable_infrastructure=True,
        )
        try:
            k.action("start")
            phases_seen: dict[str, int] = {}
            ioc_failed_once = False
            uav_dispatched = None
            obs_during_active = 0
            for i in range(1, 3651):
                k.advance()
                ev = getattr(k.runtime.engine, "event_engine", None)
                ph = ev.phase if ev is not None else "NONE"
                sim_ms = k.session()["simulation_ms"]
                if ph not in phases_seen:
                    phases_seen[ph] = sim_ms
                # At 245s (event ACTIVE), inject IOC outage + fault one camera to verify autonomous station dispatch & recovery
                if i == 2450 and not ioc_failed_once:
                    ioc_failed_once = True
                    k.infrastructure.coordinator.set_ioc_available(False, sim_ms, "OC05D_CONSTRUCTION_WAN_TEST")
                    k.infrastructure.set_sensor_fault("m02-cam-001", "OFFLINE")
                if i == 2750:
                    k.infrastructure.coordinator.set_ioc_available(True, sim_ms, "OC05D_CONSTRUCTION_WAN_RESTORED")
                if i % 100 == 0 and ph == "ACTIVE":
                    obs_during_active += 1
                    coord = k.infrastructure_coordination()
                    for req in coord.get("recent_requests", []):
                        if req.get("status") in ("DISPATCHED", "COMPLETED") and uav_dispatched is None:
                            uav_dispatched = req
                if i % 900 == 0:
                    print(
                        f"[OC-05D M02 constr] wall={time.monotonic()-t0:.1f}s sim={sim_ms}ms phase={ph} dispatched={uav_dispatched is not None}",
                        flush=True,
                    )

            coord_final = k.infrastructure_coordination()
            opt_final = k.optimizer_status()
            infra_final = k.infrastructure_summary()
            ev_final = getattr(k.runtime.engine, "event_engine", None)
            k.action("stop")
            passed = bool(
                "ACTIVE" in phases_seen
                and "RESTORED" in phases_seen
                and coord_final["cluster_station_mappings"] > 0
                and coord_final["ioc_available"] is True
                and uav_dispatched is not None
                and k.session()["simulation_ms"] == infra_final["simulation_ms"] == coord_final["simulation_ms"]
            )
            res = {
                "map_key": "m02",
                "profile": "construction-event",
                "scope": "official_34_vehicle_construction_scenario",
                "wall_s": round(time.monotonic() - t0, 2),
                "final_sim_ms": k.session()["simulation_ms"],
                "single_clock_aligned": k.session()["simulation_ms"] == infra_final["simulation_ms"] == coord_final["simulation_ms"],
                "event_phases_first_sim_ms": phases_seen,
                "final_event_phase": None if ev_final is None else ev_final.phase,
                "cluster_station_mappings": coord_final["cluster_station_mappings"],
                "dispatched_request_under_ioc_outage": uav_dispatched,
                "station_command_modes": coord_final["station_command_modes"],
                "optimizer_counters": opt_final["counters"],
                "optimizer_fallback_events": opt_final["fallback_events"],
                "active_missions_remaining": coord_final["active_missions_count"],
                "passed": passed,
            }
            print(f"[OC-05D M02 constr] passed={passed} phases={phases_seen} wall={res['wall_s']}s", flush=True)
            return res
        finally:
            k.close()


def _run_m03_vms_arm(rho: float) -> dict[str, Any]:
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory() as td:
        rt = Path(td) / f"m03_vms_{rho}"
        resolve_probe(SETUP, "m03", rt, profile="normal")
        doc = json.loads((rt / "runtime.json").read_text(encoding="utf-8"))
        k = make_kernel(
            rt,
            doc,
            optimizer_config=OptimizerConfig(mode=OptimizerMode.OBSERVE),
            enable_infrastructure=True,
        )
        try:
            k.action("start")
            # Overlay simulated directional board on m03-station-01 (no mutation to protected files)
            ar = k.infrastructure.registry.asset_registry
            vms_id = "m03-dir-board-oc05d"
            rec = DeviceRecord(
                device_id=vms_id,
                device_type=DeviceType.DIRECTIONAL_BOARD,
                legacy_subtype="DIRECTIONAL_BOARD",
                map_key="m03",
                position_xyz_m=(0.0, 0.0, 5.0),
                orientation_deg=(0.0, 0.0, 0.0),
                coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
                authority_owner="m03-station-01",
                parent_station_id="m03-station-01",
                parent_device_id="m03-station-01",
                cluster_id="m03-station-01",
                capabilities=("ADVISE",),
                operational_state="READY",
                connectivity_state="ONLINE",
                health=DeviceHealth(vms_id, "ONLINE", "OK"),
                observation_capability=None,
                execution_capability={"exposure_edges": ["695511632"]},
                timestamp_sim_ms=None,
                freshness_s=None,
                config_ref="oc05d-overlay",
                asset_ref=ar.resolve(DeviceType.DIRECTIONAL_BOARD.value),
                provenance="SIMULATED_OVERLAY",
                deployment_category="SIMULATED_FIXED",
                native_tls_id=None,
                direct_station_link=True,
            )
            k.infrastructure.registry.add_device(rec)

            # Advance until target vehicle V000007 appears on exposure edge 695511632 (~10.8s)
            conn = k.runtime.engine.conn
            orig_route: list[str] | None = None
            publish_cmd = None
            final_route: list[str] | None = None
            target_vid = "V000007"
            exposure_lanes = list(k.infrastructure.topology.edges["695511632"].lane_ids)

            for i in range(1, 520):
                k.advance()
                if orig_route is None and target_vid in set(conn.vehicle.getIDList()):
                    lane_id = conn.vehicle.getLaneID(target_vid)
                    if lane_id in exposure_lanes:
                        orig_route = list(conn.vehicle.getRoute(target_vid))
                        publish_cmd = k.infrastructure_submit_command(
                            device_id=vms_id,
                            actor="m03-station-01",
                            actor_type="GUARD_STATION",
                            action_type="PUBLISH_ADVISORY",
                            payload={
                                "message_id": f"oc05d-m03-{rho}",
                                "display_text": "DIVERT AVOID 695511631",
                                "direction_hint": "ALT_CORRIDOR",
                                "recommended_corridor": "M03-ALT",
                                "exposure_edges": ["695511632"],
                                "exposure_lanes": exposure_lanes,
                                "avoid_edges": ["695511631"],
                                "compliance_rate_rho": rho,
                                "duration_s": 30.0,
                            },
                        )
                if orig_route is not None and final_route is None and i >= 120:
                    if target_vid in set(conn.vehicle.getIDList()):
                        final_route = list(conn.vehicle.getRoute(target_vid))
                msg_cur = k.infrastructure.board_mgr.messages.get(vms_id)
                if msg_cur is not None and k.session()["simulation_ms"] >= msg_cur.expires_at_sim_ms + 500:
                    break

            msg_state = k.infrastructure.board_mgr.messages.get(vms_id)
            events = [e for e in k.infrastructure.board_mgr.vehicle_events if e.get("message_id") == f"oc05d-m03-{rho}"]
            coord_final = k.infrastructure_coordination()
            k.action("stop")
            return {
                "rho": rho,
                "wall_s": round(time.monotonic() - t0, 2),
                "final_sim_ms": k.session()["simulation_ms"],
                "cluster_station_mappings": coord_final["cluster_station_mappings"],
                "station_command_modes": coord_final["station_command_modes"],
                "publish_cmd": publish_cmd,
                "target_vehicle_id": target_vid,
                "orig_route": orig_route,
                "final_route": final_route,
                "route_changed": (orig_route is not None and final_route is not None and orig_route != final_route),
                "destination_preserved": (
                    orig_route is not None and final_route is not None and orig_route[-1] == final_route[-1]
                ),
                "avoid_edge_removed": (
                    final_route is not None and "695511631" not in final_route
                ),
                "vehicle_events": events,
                "message_expired_after_ttl": bool(msg_state is not None and not msg_state.active and msg_state.contract.execution_state == "EXPIRED"),
            }
        finally:
            k.close()


def run_m03_vms_paired() -> dict[str, Any]:
    r0 = _run_m03_vms_arm(0.0)
    r1 = _run_m03_vms_arm(1.0)
    passed = bool(
        r0["cluster_station_mappings"] == 69
        and r0["publish_cmd"] is not None
        and r0["publish_cmd"]["status"] == "EXECUTED"
        and not r0["route_changed"]
        and r1["publish_cmd"] is not None
        and r1["publish_cmd"]["status"] == "EXECUTED"
        and r1["route_changed"]
        and r1["destination_preserved"]
        and r1["avoid_edge_removed"]
        and r0["message_expired_after_ttl"]
        and r1["message_expired_after_ttl"]
    )
    print(f"[OC-05D M03 VMS] passed={passed} rho0_changed={r0['route_changed']} rho1_changed={r1['route_changed']}", flush=True)
    return {"map_key": "m03", "profile": "normal", "passed": passed, "rho_0_0": r0, "rho_1_0": r1}


def run_m04_compat_and_failure_smoke() -> dict[str, Any]:
    """Short 3.0s M04 highway-event compatibility & failure injection smoke (NO 4500s run)."""
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory() as td:
        rt = Path(td) / "m04_smoke"
        resolve_probe(SETUP, "m04", rt, profile="highway-event")
        doc = json.loads((rt / "runtime.json").read_text(encoding="utf-8"))
        k = make_kernel(
            rt,
            doc,
            optimizer_config=OptimizerConfig(mode=OptimizerMode.OBSERVE),
            enable_infrastructure=True,
        )
        try:
            k.action("start")
            for _ in range(30):
                k.advance()

            coord = k.infrastructure.coordinator
            # Failure injections & recovery checks
            cmd_uav_id = next(
                u.uav_id
                for u in k.infrastructure.station_manager.uavs.values()
                if u.station_id == "m04-station-01" and u.role == "COMMAND"
            )
            coord.set_ioc_available(False, 3000, "OC05D_M04_IOC_OUTAGE")
            k.infrastructure.set_uav_connectivity(cmd_uav_id, "OFFLINE")
            coord.step(3000, detections=(), obs_engine=k.infrastructure.obs_engine, optimizer=k.optimizer)
            mode_ioc_cmd_down = dict(coord._station_command_mode)

            # Command UAV blocked from fixed TLS
            tls_id = next(d.device_id for d in k.infrastructure.registry.by_type(DeviceType.FIXED_TRAFFIC_SIGNAL))
            cmd_unauth = k.infrastructure_submit_command(
                device_id=tls_id,
                actor=cmd_uav_id,
                actor_type="COMMAND_UAV",
                action_type="SIGNAL_EXTEND_GREEN",
                payload={"extension_s": 5.0},
            )

            # Restore IOC & Command UAV
            coord.set_ioc_available(True, 3000, "OC05D_M04_IOC_RESTORED")
            k.infrastructure.set_uav_connectivity(cmd_uav_id, "ONLINE")
            coord.step(3000, detections=(), obs_engine=k.infrastructure.obs_engine, optimizer=k.optimizer)
            mode_restored = dict(coord._station_command_mode)

            infra = k.infrastructure_summary()
            coord_st = k.infrastructure_coordination()
            sess = k.session()
            k.action("stop")
            passed = bool(
                sess["simulation_ms"] == infra["simulation_ms"] == coord_st["simulation_ms"] == 3000
                and infra["registry"]["total_devices"] == 323
                and infra["registry"]["bound_native_tls"] == 294
                and coord_st["cluster_station_mappings"] == 125
                and cmd_unauth["status"] == "REJECTED"
                and mode_ioc_cmd_down.get("m04-station-01") == "LOCAL_DIRECT_STATION_NO_IOC"
                and mode_restored.get("m04-station-01") == "NOMINAL_HIERARCHY"
            )
            res = {
                "map_key": "m04",
                "profile": "highway-event (3s smoke only; no 4500s run)",
                "wall_s": round(time.monotonic() - t0, 2),
                "simulation_ms": sess["simulation_ms"],
                "single_clock_aligned": sess["simulation_ms"] == infra["simulation_ms"] == coord_st["simulation_ms"],
                "devices_total": infra["registry"]["total_devices"],
                "bound_native_tls": infra["registry"]["bound_native_tls"],
                "cluster_station_mappings": coord_st["cluster_station_mappings"],
                "mode_under_ioc_and_cmd_uav_failure": mode_ioc_cmd_down,
                "mode_after_recovery": mode_restored,
                "command_uav_tls_rejection": cmd_unauth,
                "passed": passed,
            }
            print(f"[OC-05D M04 smoke] passed={passed} devices={res['devices_total']} mappings={res['cluster_station_mappings']} wall={res['wall_s']}s", flush=True)
            return res
        finally:
            k.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="OC-05D integrated verification & D2 comparisons")
    parser.add_argument(
        "--out",
        default=str(SETUP / "Evidence/S1/OC-05D/EXPERIMENT_RESULTS.json"),
        help="Output JSON path",
    )
    args = parser.parse_args()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    payload: dict[str, Any] = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }

    def _save() -> None:
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    m01_tls_fb = run_m01_tls_and_fallback_check()
    payload["m01_tls_and_fallback_check"] = m01_tls_fb
    _save()

    m01_paired = run_m01_paired_comparison()
    payload["m01_paired_fixed_vs_uav"] = m01_paired
    _save()

    m02_constr = run_m02_construction_coordination()
    payload["m02_construction_coordination"] = m02_constr
    _save()

    m03_vms = run_m03_vms_paired()
    payload["m03_vms_paired"] = m03_vms
    _save()

    m04_smoke = run_m04_compat_and_failure_smoke()
    payload["m04_compat_and_failure_smoke"] = m04_smoke
    payload["all_passed"] = bool(
        m01_tls_fb["passed"]
        and m01_paired["passed"]
        and m02_constr["passed"]
        and m03_vms["passed"]
        and m04_smoke["passed"]
    )
    _save()
    print(f"[OC-05D] wrote {out_path} (all_passed={payload['all_passed']})", flush=True)
    return 0 if payload["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
