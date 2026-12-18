"""OC-05C live closed-loop SUMO smoke and M01-M04 compatibility runner."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
SETUP = ROOT.parent / "_setup_ReFlux"
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "apps/urban-simulator/backend"),
]

from core.optimizer import OptimizerConfig, OptimizerMode
from core.simulation.native_session import make_kernel
from scripts.s1.run_native_session import resolve_probe


MAP_PROFILES: tuple[tuple[str, str], ...] = (
    ("m01", "normal"),
    ("m02", "construction-event"),
    ("m03", "normal"),
    ("m04", "highway-event"),
)


def run_closed_loop_m01() -> dict:
    """Prove Observe -> Detect -> Allocate -> Dispatch -> UAV Observe -> Optimize -> Execute on native M01."""
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory() as td:
        rt = Path(td) / "m01_closed_loop"
        resolve_probe(SETUP, "m01", rt, profile="normal")
        doc = json.loads((rt / "runtime.json").read_text(encoding="utf-8"))
        k = make_kernel(
            rt,
            doc,
            optimizer_config=OptimizerConfig(mode=OptimizerMode.AUTOMATIC),
            enable_infrastructure=True,
        )
        feedback_seen = None
        dispatched_req = None
        faulted_cam = None
        try:
            k.action("start")
            # Warm up 10s (100 ticks) of native M01 SUMO traffic
            for i in range(1, 101):
                k.advance()
                if i % 50 == 0:
                    st = k.session()
                    opt_st = k.optimizer_status()
                    print(
                        f"[OC-05C closed-loop] wall={time.monotonic()-t0:.1f}s sim={st['simulation_ms']}ms est_obs={bool(opt_st.get('latest_estimate'))}",
                        flush=True,
                    )

            # Fault nearest fixed camera to its station so UAV reaches ON_MISSION fast in bounded smoke
            stations = list(k.infrastructure.station_manager.stations.values())
            cam_candidates = [
                (
                    min(
                        ((sp.position[0] - st.position_xyz_m[0]) ** 2 + (sp.position[1] - st.position_xyz_m[1]) ** 2)
                        for st in stations
                    ),
                    did,
                )
                for did, sp in k.infrastructure.obs_engine.specs.items()
                if sp.kind == "FIXED_CAMERA"
            ]
            if cam_candidates:
                cam_candidates.sort()
                faulted_cam = cam_candidates[0][1]
                k.infrastructure.set_sensor_fault(faulted_cam, "OFFLINE")

            # Advance up to +55s (to 65s sim) until UAV arrives ON_MISSION and records UAV_SENSOR_OBSERVATION feedback
            for i in range(101, 651):
                k.advance()
                coord = k.infrastructure_coordination()
                for req in coord.get("recent_requests", []):
                    if req.get("status") in ("DISPATCHED", "COMPLETED") and dispatched_req is None:
                        dispatched_req = req
                    if req.get("uav_feedback") is not None and feedback_seen is None:
                        feedback_seen = req
                if i % 50 == 0:
                    st = k.session()
                    print(
                        f"[OC-05C closed-loop] wall={time.monotonic()-t0:.1f}s sim={st['simulation_ms']}ms active_missions={coord['active_missions_count']} obs_feedback={feedback_seen is not None}",
                        flush=True,
                    )
                if feedback_seen is not None:
                    break

            sess = k.session()
            infra_sum = k.infrastructure_summary()
            coord_final = k.infrastructure_coordination()
            opt_final = k.optimizer_status()
            k.action("stop")
            return {
                "map_key": "m01",
                "profile": "normal",
                "optimizer_mode": opt_final["mode"],
                "wall_s": round(time.monotonic() - t0, 2),
                "simulation_ms": sess["simulation_ms"],
                "infra_simulation_ms": infra_sum["simulation_ms"],
                "coord_simulation_ms": coord_final["simulation_ms"],
                "single_clock_aligned": (
                    sess["simulation_ms"] == infra_sum["simulation_ms"] == coord_final["simulation_ms"]
                ),
                "faulted_fixed_camera": faulted_cam,
                "cluster_station_mappings": coord_final["cluster_station_mappings"],
                "dispatched_request": dispatched_req,
                "uav_feedback_sample": feedback_seen,
                "optimizer_counters": opt_final["counters"],
                "station_command_modes": coord_final["station_command_modes"],
                "recent_events": coord_final["recent_events"][-10:],
                "passed": bool(
                    sess["simulation_ms"] == infra_sum["simulation_ms"] == coord_final["simulation_ms"]
                    and coord_final["cluster_station_mappings"] > 0
                    and dispatched_req is not None
                    and feedback_seen is not None
                ),
            }
        finally:
            k.close()


def run_m01_m04_compatibility() -> list[dict]:
    """Verify coordination binder, registry, and clean single-clock shutdown on all four maps (1s smoke each)."""
    results: list[dict] = []
    for map_key, profile in MAP_PROFILES:
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / f"{map_key}_compat"
            resolve_probe(SETUP, map_key, rt, profile=profile)
            doc = json.loads((rt / "runtime.json").read_text(encoding="utf-8"))
            k = make_kernel(
                rt,
                doc,
                optimizer_config=OptimizerConfig(mode=OptimizerMode.OBSERVE),
                enable_infrastructure=True,
            )
            try:
                k.action("start")
                for _ in range(10):
                    k.advance()
                sess = k.session()
                coord = k.infrastructure_coordination()
                infra = k.infrastructure_summary()
                k.action("stop")
                row = {
                    "map_key": map_key,
                    "profile": profile,
                    "simulation_ms": sess["simulation_ms"],
                    "single_clock_aligned": (
                        sess["simulation_ms"] == infra["simulation_ms"] == coord["simulation_ms"] == 1000
                    ),
                    "devices_total": infra["registry"]["total_devices"],
                    "uav_count": infra["stations"]["uav_count"],
                    "cluster_station_mappings": coord["cluster_station_mappings"],
                    "station_command_modes": coord["station_command_modes"],
                    "wall_s": round(time.monotonic() - t0, 2),
                    "passed": bool(
                        sess["simulation_ms"] == infra["simulation_ms"] == coord["simulation_ms"] == 1000
                        and coord["cluster_station_mappings"] > 0
                        and infra["stations"]["uav_count"] > 0
                    ),
                }
                print(
                    f"[OC-05C compat {map_key}] devices={row['devices_total']} mappings={row['cluster_station_mappings']} wall={row['wall_s']}s passed={row['passed']}",
                    flush=True,
                )
                results.append(row)
            finally:
                k.close()
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="OC-05C SUMO closed-loop and M01-M04 compatibility smoke")
    parser.add_argument(
        "--out",
        default=str(SETUP / "Evidence/S1/OC-05C/BEHAVIORAL_RESULTS.json"),
        help="Path to write JSON output",
    )
    args = parser.parse_args()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    closed_loop = run_closed_loop_m01()
    compat = run_m01_m04_compatibility()
    payload = {
        "schema_version": 1,
        "generated_at_utc": datetime.datetime.now(timezone.utc).isoformat()
        if hasattr(datetime, "datetime")
        else datetime.now(timezone.utc).isoformat(),
        "closed_loop_smoke": closed_loop,
        "m01_m04_compatibility": compat,
        "all_passed": bool(closed_loop["passed"] and all(r["passed"] for r in compat)),
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"[OC-05C] wrote {out_path} (all_passed={payload['all_passed']})", flush=True)
    return 0 if payload["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
