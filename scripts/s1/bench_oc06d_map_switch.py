"""Reusable OC-06D backend map-switch stage benchmark (cold & warm transitions).

Measures strictly real monotonic wall-clock durations across:
  m01 -> m02 -> m03 -> m04 -> m01 (cold) + m01 -> m02 (warm).
Never skips integrity checks or starts a second concurrent SUMO kernel.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "apps/urban-simulator/backend"),
]

from core.optimizer import OptimizerConfig, OptimizerMode
from core.simulation.native_session import make_kernel
from scripts.s1.run_native_session import resolve_probe
from maps.canonical import model


def run_transition(
    setup: Path,
    work_root: Path,
    prev_kernel,
    map_key: str,
    profile: str | None,
    label: str,
    opt_mode: str = "OBSERVE",
    *,
    start_sumo: bool = True,
) -> tuple[object, dict]:
    t_total0 = time.perf_counter()

    # 1. Stop old kernel cleanly (single authoritative kernel)
    t0 = time.perf_counter()
    if prev_kernel is not None:
        prev_kernel.close()
    old_shutdown_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    # 2. Resolve & prepare runtime config + validate manifests/coordination
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    rt_dir = work_root / f"bench-{map_key}-{stamp}"
    t0 = time.perf_counter()
    scene, graph = resolve_probe(setup, map_key, rt_dir, profile)
    doc = model.load(rt_dir / "runtime.json")
    resolve_prepare_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    # 3. Build IntegratedKernel (topology, infra template, optimizer factory)
    t0 = time.perf_counter()
    opt_cfg = OptimizerConfig(mode=OptimizerMode(opt_mode))
    kernel = make_kernel(
        rt_dir,
        doc,
        optimizer_config=opt_cfg,
        enable_infrastructure=bool(doc.get("infrastructure")),
    )
    kernel_build_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    # 4. Start SUMO + TraCI + first authoritative snapshot
    sumo_start_ms = 0.0
    first_view_ms = 0.0
    if start_sumo:
        t0 = time.perf_counter()
        sess = kernel.action("start")
        sumo_start_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        t0 = time.perf_counter()
        _ = kernel.view("truth")
        first_view_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    else:
        sess = kernel.session()

    total_ms = round((time.perf_counter() - t_total0) * 1000.0, 1)
    rec = {
        "label": label,
        "map_key": map_key,
        "profile": profile,
        "run_id": sess.get("run_id"),
        "map_revision": sess.get("map_revision"),
        "old_shutdown_ms": old_shutdown_ms,
        "resolve_prepare_ms": resolve_prepare_ms,
        "kernel_build_ms": kernel_build_ms,
        "sumo_start_ms": sumo_start_ms,
        "first_view_ms": first_view_ms,
        "backend_non_sumo_ms": round(old_shutdown_ms + resolve_prepare_ms + kernel_build_ms, 1),
        "total_ms": total_ms,
    }
    print(
        f"[BENCH:{label}] {map_key} ({profile}) "
        f"shutdown={old_shutdown_ms}ms resolve={resolve_prepare_ms}ms "
        f"build={kernel_build_ms}ms sumo={sumo_start_ms}ms "
        f"view={first_view_ms}ms TOTAL={total_ms}ms",
        flush=True,
    )
    return kernel, rec


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--setup", type=Path, default=Path(r"E:\1_BigProject\_setup_ReFlux"))
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--csv", type=Path)
    p.add_argument("--tag", default="baseline")
    p.add_argument("--no-sumo", action="store_true")
    a = p.parse_args()

    setup = a.setup.resolve()
    sequence = [
        ("m01", "normal", "cold_init_m01"),
        ("m02", "construction-event", "cold_m01_to_m02"),
        ("m03", "normal", "cold_m02_to_m03"),
        ("m04", "highway-event", "cold_m03_to_m04"),
        ("m01", "normal", "warm_m04_to_m01"),
        ("m02", "construction-event", "warm_m01_to_m02"),
        ("m03", "normal", "warm_m02_to_m03"),
    ]
    rows: list[dict] = []
    kernel = None
    with tempfile.TemporaryDirectory(prefix="reflux-bench-") as td:
        work_root = Path(td)
        try:
            for mk, prof, lbl in sequence:
                kernel, rec = run_transition(
                    setup, work_root, kernel, mk, prof, lbl, start_sumo=not a.no_sumo
                )
                rows.append(rec)
        finally:
            if kernel is not None:
                kernel.close()

    non_sumo = [r["backend_non_sumo_ms"] for r in rows[1:]]
    totals = [r["total_ms"] for r in rows[1:]]
    warm_totals = [r["total_ms"] for r in rows if r["label"].startswith("warm_")]
    cold_totals = [r["total_ms"] for r in rows if r["label"].startswith("cold_m")]
    summary = {
        "schema_version": 1,
        "tag": a.tag,
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "with_sumo": not a.no_sumo,
        "median_cold_switch_ms": sorted(cold_totals)[len(cold_totals) // 2] if cold_totals else None,
        "median_warm_switch_ms": sorted(warm_totals)[len(warm_totals) // 2] if warm_totals else None,
        "median_backend_non_sumo_ms": sorted(non_sumo)[len(non_sumo) // 2] if non_sumo else None,
        "median_total_switch_ms": sorted(totals)[len(totals) // 2] if totals else None,
        "transitions": rows,
    }
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    if a.csv:
        with a.csv.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    print(f"[BENCH:{a.tag}] SAVED -> {a.out} (median_cold={summary['median_cold_switch_ms']}ms, median_warm={summary['median_warm_switch_ms']}ms)", flush=True)


if __name__ == "__main__":
    main()
