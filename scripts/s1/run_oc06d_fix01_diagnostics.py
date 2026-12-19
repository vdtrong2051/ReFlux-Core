"""OC-06D.Fix01 diagnostics: Warm M04 benchmark, cache memory profile, and real switch fault recovery."""

from __future__ import annotations

import asyncio
import datetime as dt
import gc
import json
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "apps/urban-simulator/backend"),
]

from core.optimizer import OptimizerConfig, OptimizerMode
from core.simulation.native_session import make_kernel
from core.simulation.static_cache import STATIC_CACHE, process_memory_info
from maps.canonical import model
from scripts.s1 import run_native_session as rns


def run_step(setup: Path, work_root: Path, prev_kernel, mk: str, prof: str | None, label: str, *, start_sumo: bool = True):
    t_total0 = time.perf_counter()
    t0 = time.perf_counter()
    if prev_kernel is not None:
        prev_kernel.close()
    shutdown_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    rt_dir = work_root / f"diag-{mk}-{stamp}"
    t0 = time.perf_counter()
    scene, graph = rns.resolve_probe(setup, mk, rt_dir, prof)
    doc = model.load(rt_dir / "runtime.json")
    resolve_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    t0 = time.perf_counter()
    k = make_kernel(
        rt_dir,
        doc,
        optimizer_config=OptimizerConfig(mode=OptimizerMode.OBSERVE),
        enable_infrastructure=bool(doc.get("infrastructure")),
    )
    build_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    sumo_ms = 0.0
    view_ms = 0.0
    if start_sumo:
        t0 = time.perf_counter()
        sess = k.action("start")
        sumo_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        t0 = time.perf_counter()
        _ = k.view("truth")
        view_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    else:
        sess = k.session()

    total_ms = round((time.perf_counter() - t_total0) * 1000.0, 1)
    rec = {
        "label": label,
        "map_key": mk,
        "profile": prof,
        "run_id": sess.get("run_id"),
        "map_revision": sess.get("map_revision"),
        "old_shutdown_ms": shutdown_ms,
        "resolve_prepare_ms": resolve_ms,
        "kernel_build_ms": build_ms,
        "sumo_start_ms": sumo_ms,
        "first_view_ms": view_ms,
        "total_ms": total_ms,
        "cache": STATIC_CACHE.stats(),
        "memory": process_memory_info(),
    }
    print(
        f"[DIAG:{label}] {mk} ({prof}) resolve={resolve_ms}ms build={build_ms}ms "
        f"sumo={sumo_ms}ms total={total_ms}ms rss={rec['memory']['rss_mb']}MB "
        f"cache={rec['cache']['entries']} ({rec['cache']['estimated_mb']}MB)",
        flush=True,
    )
    return k, rec


def run_switch_fault_recovery(setup: Path, out_dir: Path) -> dict:
    """Actually execute transactional switch fault injection via app.state.switch_map_internal."""
    print("[RECOVERY] Running deterministic fault-injection checks on switch_map_internal...", flush=True)
    with tempfile.TemporaryDirectory(prefix="reflux-rec-") as td:
        rt0 = Path(td) / "init-m01"
        scene0, graph0 = rns.resolve_probe(setup, "m01", rt0, "normal")
        app = rns.make_app(
            setup, scene0, rt0,
            admin="a" * 24, observer="b" * 24, operator="c" * 24,
            graph=graph0, optimizer_mode="OBSERVE",
        )
        sw = app.state.switch_map_internal
        results = {}

        async def _exercise():
            # 1. Fault at PREPARING (before old kernel destroyed)
            def fail_prep(phase):
                if phase == "PREPARING":
                    raise RuntimeError("INJECTED_PREP_FAILURE")
            try:
                await sw("m02", "construction-event", "OBSERVE", _fault_hook=fail_prep)
                results["prep_failure"] = {"raised": False}
            except RuntimeError as e:
                results["prep_failure"] = {
                    "raised": True,
                    "error": str(e),
                    "switch_phase": (await _get_sw_status()),
                }

            # 2. Fault at STARTING_NEW_SESSION (after old kernel destroyed -> triggers RECOVERING!)
            def fail_start(phase):
                if phase == "STARTING_NEW_SESSION":
                    raise RuntimeError("INJECTED_START_FAILURE")
            try:
                await sw("m03", "normal", "OBSERVE", _fault_hook=fail_start)
                results["start_failure"] = {"raised": False}
            except RuntimeError as e:
                results["start_failure"] = {
                    "raised": True,
                    "error": str(e),
                    "switch_phase": (await _get_sw_status()),
                }

            # 3. Fault at SYNCHRONIZING
            def fail_sync(phase):
                if phase == "SYNCHRONIZING":
                    raise RuntimeError("INJECTED_SYNC_FAILURE")
            try:
                await sw("m03", "normal", "OBSERVE", _fault_hook=fail_sync)
                results["sync_failure"] = {"raised": False}
            except RuntimeError as e:
                results["sync_failure"] = {
                    "raised": True,
                    "error": str(e),
                    "switch_phase": (await _get_sw_status()),
                }

            # 4. Subsequent valid switch MUST succeed (lock released, recoverable!)
            ok_res = await sw("m03", "normal", "OBSERVE")
            results["subsequent_valid_switch"] = {
                "status": ok_res.get("status"),
                "map_key": ok_res.get("map_key"),
                "generation": ok_res.get("transition_generation"),
            }
            # Clean shutdown of SessionService created inside make_app
            await app.state.service.close()

        async def _get_sw_status():
            return dict(app.state.switch_state)

        # Start and close cleanly via lifespan
        async def _main():
            async with app.router.lifespan_context(app):
                await _exercise()

        try:
            asyncio.run(_main())
        except Exception as exc:
            results["lifespan_note"] = str(exc)

        ok_all = (
            results.get("prep_failure", {}).get("raised") is True
            and results.get("prep_failure", {}).get("switch_phase", {}).get("recovered_as_new_run") is False
            and results.get("start_failure", {}).get("raised") is True
            and results.get("start_failure", {}).get("switch_phase", {}).get("recovered_as_new_run") is True
            and results.get("sync_failure", {}).get("raised") is True
            and results.get("subsequent_valid_switch", {}).get("status") == "SWITCHED"
        )
        out = {
            "schema_version": 1,
            "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "all_passed": ok_all,
            "scenarios": results,
        }
        (out_dir / "MAP_SWITCH_RECOVERY_RESULTS.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[RECOVERY] all_passed={ok_all}", flush=True)
        return out


def main():
    setup = Path(r"E:\1_BigProject\_setup_ReFlux").resolve()
    out_dir = Path(r"E:\1_BigProject\_setup_ReFlux\Evidence\S1\OC-06D-Fix01\20261219T062608Z")
    out_dir.mkdir(parents=True, exist_ok=True)

    STATIC_CACHE.invalidate_map()
    gc.collect()
    mem_before = process_memory_info()
    print(f"[DIAG] Memory before loading any maps: {mem_before}", flush=True)

    rows = []
    k = None
    with tempfile.TemporaryDirectory(prefix="reflux-diag-") as td:
        work = Path(td)
        try:
            # Also run a clean true warm M04 cycle right after M04 cold so cache hit is guaranteed
            for mk, prof, lbl, start_s in [
                ("m01", "normal", "cold_m01_prep", False),
                ("m04", "highway-event", "cold_m04_with_sumo", True),
                ("m01", "normal", "warm_m01_prep", False),
                ("m04", "highway-event", "warm_m04_with_sumo", True),
            ]:
                k, rec = run_step(setup, work, k, mk, prof, lbl, start_sumo=start_s)
                rows.append(rec)
        finally:
            if k is not None:
                k.close()

    mem_after_warm = process_memory_info()
    evicted = STATIC_CACHE.invalidate_map()
    gc.collect()
    mem_after_evict = process_memory_info()

    mem_profile = {
        "schema_version": 1,
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "before_maps": mem_before,
        "after_all_4_maps_and_warm_m04": mem_after_warm,
        "after_cache_clear_and_gc": mem_after_evict,
        "entries_cleared": evicted,
        "max_entries": STATIC_CACHE.stats()["max_entries"],
        "max_mb": STATIC_CACHE.stats()["max_mb"],
    }
    (out_dir / "CACHE_MEMORY_PROFILE.json").write_text(json.dumps(mem_profile, indent=2, ensure_ascii=False), encoding="utf-8")

    supp = {
        "schema_version": 1,
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "note": "Warm M04 transition benchmark (missing from prior OC-06D benchmark) + cold M04 confirmation with Windows RSS/private memory.",
        "transitions": rows,
        "warm_m04": next((r for r in rows if r["label"] == "warm_m04_with_sumo"), None),
        "cold_m04": next((r for r in rows if r["label"] == "cold_m04_with_sumo"), None),
    }
    (out_dir / "MAP_SWITCH_SUPPLEMENTAL_BENCHMARK.json").write_text(json.dumps(supp, indent=2, ensure_ascii=False), encoding="utf-8")

    # Run real fault-injection recovery test
    run_switch_fault_recovery(setup, out_dir)


if __name__ == "__main__":
    main()
