"""Local native live preview and observation on one SessionService owner (OC-06B)."""

from __future__ import annotations

import argparse
import mimetypes
import os
from pathlib import Path
import secrets
import sys
import json

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "apps/urban-simulator/backend"),
]

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from adapters.websocket.api import create_app
from adapters.websocket.auth import Role, is_valid_host_and_origin
from core.simulation.native_session import make_kernel, prepare
from core.simulation.scenario_studio import (
    EVENT_CAPABILITY_MATRIX,
    OverlayDeviceStore,
    ScenarioStudioStore,
)
from core.simulation.service import SessionService
from core.simulation.static_cache import STATIC_CACHE, process_memory_info
from maps import registry
from maps.canonical import model
from maps.urban_scene import build, server
from maps.urban_scene.reconstruct import verified_manifest


def resolve_probe(setup: Path, key: str, runtime: Path, profile=None):
    entry = registry.catalog(ROOT)["maps"][key]
    folder, native = registry.native_package(setup, entry)
    pin = entry["scene"]
    scene = registry.resolve_path(setup / "Data/Compiled", pin["revision"])
    manifest = STATIC_CACHE.get_or_build(
        ("scene_manifest", pin["revision"], pin["manifest_sha256"]),
        lambda: verified_manifest(setup, scene, pin["manifest_sha256"]),
    )
    identity = dict(
        map_key=key,
        native_revision=native["revision"],
        network_sha256=native["network_sha256"],
    )
    bound = STATIC_CACHE.get_or_build(
        ("scene_json", pin["revision"], pin["scene_sha256"]),
        lambda: model.load(scene / "scene.json"),
    )
    for record in (manifest, bound):
        if any(record.get(k) != v for k, v in identity.items()):
            raise ValueError("scene/native identity")
    if (
        manifest["geometry_sha256"] != native["geometry_sha256"]
        or manifest["scene_sha256"] != pin["scene_sha256"]
        or STATIC_CACHE.file_sha256(scene / "scene.json") != pin["scene_sha256"]
    ):
        raise ValueError("scene geometry or checksum")

    source = ROOT / "config/maps/coordination-registry.json"
    record = model.load(source)[key]
    if record["native"] != folder.name or record["scene"] != scene.name:
        raise ValueError("coordination registry revision")
    if "coordination" in entry and entry["coordination"] != record["coordination"]:
        raise ValueError("coordination catalog mismatch")
    artifacts = {k: dict(v) for k, v in record["coordination"].items()}
    identity["native_manifest_sha256"] = entry["native"]["manifest_sha256"]
    for name in ("network.json", "road-lines.json", "report.json"):
        path = registry.resolve_path(setup / "Data/Compiled", artifacts[name]["path"])
        if STATIC_CACHE.file_sha256(path) != artifacts[name]["sha256"]:
            raise ValueError("coordination checksum " + name)
        artifacts[name]["path"] = str(path)
        data = STATIC_CACHE.get_or_build(
            ("coord_file", name, artifacts[name]["sha256"]),
            lambda p=path: model.load(p),
        )
        if any(data.get(k) != v for k, v in identity.items()):
            raise ValueError("coordination identity " + name)
        if name == "network.json":
            graph = data
    remapped = setup / "Data/Runtime" / ("scenario-" + native["revision"]) if profile else None
    if remapped is not None and "runtime" in entry:
        binding = entry["runtime"]
        if (
            binding["path"] != remapped.name
            or STATIC_CACHE.file_sha256(remapped / "manifest.json") != binding["manifest_sha256"]
        ):
            raise ValueError("scenario catalog mismatch")
    runtime.mkdir(parents=True, exist_ok=False)
    doc = prepare(
        ROOT,
        folder,
        native,
        runtime,
        remapped,
        probes_only=True,
        coordination=graph,
        profile=profile,
    )
    doc.update(scene=pin, coordination=artifacts, registry=str(source))
    model.save(runtime / "runtime.json", doc)
    return scene, graph


def _extract_event_lanes(plan: dict) -> list[str]:
    lanes: list[str] = []
    if plan.get("lane_id"):
        lanes.append(str(plan["lane_id"]))
    for x in plan.get("affected_lanes") or []:
        if str(x) not in lanes:
            lanes.append(str(x))
    for act in plan.get("actions") or []:
        if isinstance(act, dict) and act.get("lane_id"):
            lid = str(act["lane_id"])
            if lid not in lanes:
                lanes.append(lid)
    for eid in plan.get("full_closed_edges") or []:
        s = str(eid)
        if s not in lanes:
            lanes.append(s)
    return lanes


def _build_map_preview_svg(setup: Path, map_key: str) -> str | None:
    """Generate a lightweight, accurate SVG preview directly from coordination road-lines.json."""
    reg_path = ROOT / "config/maps/coordination-registry.json"
    if not reg_path.is_file():
        return None
    reg = model.load(reg_path)
    entry = reg.get(map_key)
    if not entry:
        return None
    rl_rel = entry["coordination"]["road-lines.json"]["path"]
    rl_path = registry.resolve_path(setup / "Data/Compiled", rl_rel)
    if not rl_path.is_file():
        return None
    data = model.load(rl_path)
    lines = data.get("lines") or []
    xs: list[float] = []
    ys: list[float] = []
    # Sample bounds from main/secondary roads
    for _lvl, pts in lines[:4000]:
        for p in pts[::2]:
            xs.append(float(p[0]))
            ys.append(float(p[1]))
    if not xs or not ys:
        return None
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    dx = max(1e-6, maxx - minx)
    dy = max(1e-6, maxy - miny)
    w, h, pad = 420, 170, 12
    scale = min((w - 2 * pad) / dx, (h - 2 * pad) / dy)
    ox = (w - dx * scale) / 2.0
    oy = (h - dy * scale) / 2.0
    major_paths: list[str] = []
    minor_paths: list[str] = []
    # Draw continuous road network (no sparse cap), simplifying long colinear polylines slightly for fast SVG render
    for lvl, pts in lines:
        if len(pts) < 2:
            continue
        is_major = int(lvl) <= 2
        if len(pts) > 8:
            step = max(1, len(pts) // 8)
            sampled = pts[::step]
            if sampled[-1] != pts[-1]:
                sampled.append(pts[-1])
            pts = sampled
        coords = [f"{ox + (float(p[0]) - minx) * scale:.1f},{oy + (maxy - float(p[1])) * scale:.1f}" for p in pts]
        d = "M" + "L".join(coords)
        if is_major:
            major_paths.append(d)
        else:
            minor_paths.append(d)
    minor_d = " ".join(minor_paths)
    major_d = " ".join(major_paths)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" '
        f'aria-label="Bản đồ xem trước {map_key.upper()}">'
        f'<rect width="{w}" height="{h}" fill="#e6ecf2"/>'
        f'<path d="{minor_d}" fill="none" stroke="#94a3b8" stroke-width="0.9" stroke-linecap="round"/>'
        f'<path d="{major_d}" fill="none" stroke="#1e3a5f" stroke-width="1.8" stroke-linecap="round"/>'
        f'</svg>'
    )


def _select_operational_presets(map_key: str, cameras: list[dict], events: list[dict]) -> list[dict]:
    """Build curated Vietnamese scenario-specific presets derived strictly from actual scene.json cameras."""
    by_id = {str(c.get("id")): c for c in cameras}
    out: list[dict] = []

    def add(preset_id: str, cam_id: str | None, label: str, kind: str, range_override: float | None = None):
        c = by_id.get(cam_id or "") if cam_id else None
        if not c:
            return
        out.append({
            "preset_id": preset_id,
            "camera_id": c["id"],
            "label": label,
            "kind": kind,
            "focus": c.get("focus"),
            "eye": c.get("eye"),
            "heading": c.get("heading", 25),
            "pitch": c.get("pitch", -45),
            "range": range_override if range_override is not None else c.get("range", 250),
            "overview": bool(c.get("overview", False)) and range_override is None,
        })

    if map_key == "m01":
        add("main_area", "RB01", "Khu vực chính — Ngã ba Huế", "operational", 360)
        add("junction", "CAM02", "Nút giao đô thị trung tâm", "junction", 240)
        add("corridor", "CAM03", "Cận cảnh mặt đường", "street", 120)
        add("overview", "CAM01", "Toàn cảnh bản đồ M01", "overview")
    elif map_key == "m02":
        add("event_area", "BR004", "Khu vực công trường — Cầu Hòa Xuân", "event", 300)
        add("corridor", "BR005", "Hành lang bị hạn chế làn", "corridor", 240)
        add("junction", "CAM02", "Nút giao vận hành chính", "junction", 240)
        add("street", "CAM03", "Cận cảnh mặt đường", "street", 120)
        add("overview", "CAM01", "Toàn cảnh bản đồ M02", "overview")
    elif map_key == "m03":
        # Match actual DIFF bridge 1164109462/1164109461
        br_diff = next((c["id"] for c in cameras if "1164109462" in str(c.get("label", ""))), "BR003")
        add("event_area", br_diff, "Khu vực sự kiện sông Hàn", "event", 320)
        add("junction", "CAM02", "Nút giao trung tâm ven sông", "junction", 240)
        add("street", "CAM03", "Cận cảnh mặt đường", "street", 120)
        add("overview", "CAM01", "Toàn cảnh bản đồ M03", "overview")
    elif map_key == "m04":
        # Match TCJ / bridge near highway incident corridor (~108.144, 15.997)
        tcj = next((c["id"] for c in cameras if c.get("id") == "TCJ13"), None) or next(
            (c["id"] for c in cameras if str(c.get("id", "")).startswith("TCJ")), "CAM02"
        )
        add("event_area", tcj, "Vị trí sự cố cao tốc Túy Loan", "event", 420)
        add("corridor", "TCJ07", "Hành lang tiếp cận cao tốc", "corridor", 520)
        add("junction", "CAM02", "Nút giao kết nối chính", "junction", 260)
        add("street", "CAM03", "Cận cảnh mặt đường", "street", 140)
        add("overview", "CAM01", "Toàn cảnh hành lang M04", "overview")
    return out


def _build_catalog_profiles(setup: Path) -> dict:
    """Build real read-only metadata for m01..m04 from catalog, coordination registry, scene, and runtime manifests."""
    cat = registry.catalog(ROOT)
    coord_reg = {}
    coord_path = ROOT / "config/maps/coordination-registry.json"
    if coord_path.is_file():
        coord_reg = model.load(coord_path)
    meta_labels = {
        "m01": ("Trục giao thông đô thị Ngã ba Huế", "Khu vực trục đô thị trung tâm và nút giao khác mức Ngã ba Huế, Đà Nẵng"),
        "m02": ("Khu vực công trường Hòa Xuân", "Khu vực cầu Hòa Xuân và các tuyến tiếp cận có kịch bản thi công, hạn chế làn"),
        "m03": ("Khu vực sự kiện sông Hàn", "Khu vực trung tâm ven sông Hàn và cầu vượt có kịch bản sự kiện DIFF và ngập cục bộ"),
        "m04": ("Hành lang cao tốc Túy Loan", "Hành lang giao thông cao tốc Túy Loan với kịch bản sự cố giảm năng lực thông qua"),
    }
    items = []
    for key in ("m01", "m02", "m03", "m04"):
        entry = cat["maps"].get(key)
        if not entry:
            continue
        title, desc = meta_labels.get(key, (key.upper(), entry.get("slug", "")))
        native = entry["native"]
        scene_pin = entry["scene"]
        scene_dir = registry.resolve_path(setup / "Data/Compiled", scene_pin["revision"])
        scene_ok = (scene_dir / "scene.json").is_file()
        cameras = []
        bounds = None
        signal_heads_count = 0
        signal_controllers_count = 0
        if scene_ok:
            sc = model.load(scene_dir / "scene.json")
            cameras = sc.get("cameras", [])
            bounds = sc.get("bounds")
            sh_path = scene_dir / "roads/signal_heads.json"
            if sh_path.is_file():
                heads = json.loads(sh_path.read_text(encoding="utf-8"))
                signal_heads_count = len(heads)
                signal_controllers_count = len({h.get("tls") for h in heads if h.get("tls")})
        remapped = setup / "Data/Runtime" / ("scenario-" + native["revision"])
        profiles = []
        events = []
        device_count = 0
        if remapped.is_dir():
            pf = remapped / "demand/profiles.json"
            if pf.is_file():
                pdata = model.load(pf)
                for pname, pmeta in sorted(pdata.get("profiles", {}).items()):
                    profiles.append({
                        "id": pname,
                        "kind": "demand",
                        "label": pname.upper(),
                        "seed": pmeta.get("seed"),
                        "vehicles": pmeta.get("vehicles") or pmeta.get("count"),
                    })
            ev_dir = remapped / "events"
            if ev_dir.is_dir():
                for plan_path in sorted(ev_dir.glob("*/plan.json")):
                    try:
                        pl = model.load(plan_path)
                        case = pl.get("case") or plan_path.parent.name
                        affected = _extract_event_lanes(pl)
                        events.append({
                            "case": case,
                            "seed": pl.get("seed"),
                            "step_ms": pl.get("step_ms"),
                            "activate_s": pl.get("activate_s") or pl.get("start_s"),
                            "restore_s": pl.get("restore_s") or pl.get("end_s"),
                            "teleport_wait_s": pl.get("teleport_wait_s"),
                            "affected_lanes": affected,
                            "full_closed_edges": list(pl.get("full_closed_edges") or []),
                            "actions_count": len(pl.get("actions") or []),
                        })
                        for arm in ("b0", "event"):
                            if (plan_path.parent / f"{arm}.rou.xml").is_file():
                                profiles.append({
                                    "id": f"{case}-{arm}",
                                    "kind": "event_arm",
                                    "case": case,
                                    "arm": arm,
                                    "label": f"{case.upper()} ({'Cơ sở' if arm == 'b0' else 'Sự kiện'})",
                                    "seed": pl.get("seed"),
                                })
                    except Exception:
                        pass
            inf_path = remapped / "infrastructure.json"
            if inf_path.is_file():
                try:
                    inf = model.load(inf_path)
                    device_count = len(inf.get("devices", []))
                except Exception:
                    pass
        presets = _select_operational_presets(key, cameras, events)
        items.append({
            "map_key": key,
            "map_id": f"{key}-{entry.get('slug', '')}",
            "slug": entry.get("slug"),
            "title": title,
            "description": desc,
            "native_revision": native["revision"],
            "network_sha256": native["network_sha256"],
            "geometry_sha256": native["geometry_sha256"],
            "scene_revision": scene_pin["revision"],
            "scene_sha256": scene_pin["scene_sha256"],
            "scene_available": scene_ok,
            "runtime_available": remapped.is_dir(),
            "has_coordination": (key in coord_reg) or ("coordination" in entry),
            "preview_url": f"/api/v1/catalog/preview/{key}.svg",
            "bounds": bounds,
            "cameras_count": len(cameras),
            "signal_heads_count": signal_heads_count,
            "signal_controllers_count": signal_controllers_count,
            "tls_count": signal_controllers_count,
            "device_count": device_count,
            "presets": presets,
            "profiles": profiles,
            "events": events,
            "visual_status": scene_pin.get("visual_status"),
        })
    return {"schema_version": 1, "maps": items}


def make_app(
    setup,
    scene,
    runtime,
    admin,
    observer,
    *,
    operator=None,
    graph=None,
    shutdown=None,
    optimizer_mode="OBSERVE",
    auto_browser_role: str | None = "OBSERVER",
    active_file: Path | None = None,
):
    mimetypes.add_type("text/javascript", ".mjs")
    doc = model.load(runtime / "runtime.json")
    types = {"car": "passenger"}
    m = verified_manifest(setup, scene, model.sha(scene / "manifest.json")) if graph is None else graph
    if m["network_sha256"] != doc["network_sha256"]:
        raise ValueError("live scene/native mismatch")
    scene_doc = model.load(scene / "scene.json")
    ref = build.Reference(scene_doc["native_location"])
    from core.optimizer import OptimizerConfig, OptimizerMode

    ctx: dict = {
        "doc": doc,
        "scene": Path(scene),
        "scene_doc": scene_doc,
        "ref": ref,
        "graph": graph,
        "runtime": Path(runtime),
        "optimizer_mode": optimizer_mode,
    }

    opt_cfg = OptimizerConfig(mode=OptimizerMode(optimizer_mode))
    service = SessionService(
        lambda: make_kernel(
            ctx["runtime"],
            ctx["doc"],
            optimizer_config=opt_cfg,
            enable_infrastructure=bool(ctx["doc"].get("infrastructure")),
        ),
        live=True,
    )
    tokens = {
        admin: {
            "audience": "truth",
            "actor": "ioc",
            "admin": True,
            "role": "ADMIN",
            "app": "cli",
            "capabilities": ["session.lifecycle"],
        },
        observer: {
            "audience": "observation",
            "actor": "observer",
            "admin": False,
            "role": "OBSERVER",
            "app": "command",
        },
    }
    if operator:
        tokens[operator] = {
            "audience": "truth",
            "actor": "operator",
            "admin": False,
            "role": "OPERATOR",
            "app": "urban",
            "capabilities": ["session.lifecycle"],
        }

    def map_summary():
        d = ctx["doc"]
        sc_doc = ctx["scene_doc"]
        sc_dir = ctx["scene"]
        heads = []
        sh_path = sc_dir / "roads/signal_heads.json"
        if sh_path.is_file():
            heads = json.loads(sh_path.read_text(encoding="utf-8"))
        return {
            "map_key": d.get("map_key"),
            "native_revision": d.get("native_revision"),
            "network_sha256": d.get("network_sha256"),
            "scene_revision": sc_doc.get("revision"),
            "native_location": sc_doc.get("native_location"),
            "bounds": sc_doc.get("bounds"),
            "signal_heads_count": len(heads),
            "profile": d.get("profile"),
            "event_arm": d.get("event_arm"),
            "event_plan": d.get("event_plan") or d.get("event"),
        }

    def _safe_geo(xyz):
        try:
            if xyz is None or len(xyz) < 2:
                return None
            p = (float(xyz[0]), float(xyz[1]), float(xyz[2]) if len(xyz) >= 3 else 0.0)
            return ctx["ref"].geographic(p)
        except Exception:
            return None

    import asyncio as _asyncio

    switch_lock = _asyncio.Lock()
    switch_state: dict = {
        "phase": "READY",
        "generation": 0,
        "target_map": None,
        "target_profile": None,
        "scenario_id": None,
        "recovered_as_new_run": False,
        "error": None,
        "timings_ms": None,
    }
    scenario_store = ScenarioStudioStore(Path(setup).resolve() / "Data/Scenarios")
    overlay_store = OverlayDeviceStore(Path(setup).resolve() / "Data/Scenarios/overlays")
    catalog_cache: dict = {"data": None}

    def get_catalog_profiles() -> dict:
        if catalog_cache["data"] is None:
            catalog_cache["data"] = _build_catalog_profiles(Path(setup).resolve())
        return catalog_cache["data"]

    async def switch_map_handler(
        map_key: str,
        profile: str | None,
        next_opt_mode: str | None,
        *,
        scenario_doc: dict | None = None,
        _fault_hook=None,
    ):
        if map_key not in registry.MAPS:
            raise ValueError(f"UNKNOWN_MAP:{map_key}")
        if switch_lock.locked():
            raise ValueError("SWITCH_IN_PROGRESS")
        import datetime
        import shutil as _shutil
        import time as _time

        async with switch_lock:
            t_start = _time.perf_counter()
            gen = int(switch_state.get("generation", 0)) + 1
            prev_snapshot = dict(
                map_key=ctx["doc"].get("map_key"),
                profile=ctx["doc"].get("profile"),
                optimizer_mode=ctx["optimizer_mode"],
                doc=ctx["doc"],
                scene=ctx["scene"],
                scene_doc=ctx["scene_doc"],
                ref=ctx["ref"],
                graph=ctx["graph"],
                runtime=ctx["runtime"],
            )
            switch_state.update(
                phase="REQUESTED",
                generation=gen,
                target_map=map_key,
                target_profile=profile,
                scenario_id=scenario_doc.get("scenario_id") if scenario_doc else None,
                recovered_as_new_run=False,
                error=None,
            )
            next_runtime = None
            old_destroyed = False
            try:
                switch_state["phase"] = "PREPARING"
                mode_val = (
                    (scenario_doc.get("optimizer_mode") if scenario_doc else None)
                    or next_opt_mode
                    or ctx["optimizer_mode"]
                ).upper()
                next_cfg = OptimizerConfig(mode=OptimizerMode(mode_val))

                if _fault_hook:
                    _fault_hook("PREPARING")

                # Validate & prepare immutable target resources BEFORE stopping active kernel!
                stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                next_runtime = Path(ctx["runtime"]).parent / f"switch-{map_key}-{stamp}"
                t_res0 = _time.perf_counter()
                next_scene, next_graph = await _asyncio.to_thread(
                    resolve_probe, Path(setup).resolve(), map_key, next_runtime, profile
                )
                next_doc = model.load(next_runtime / "runtime.json")
                next_scene_doc = model.load(next_scene / "scene.json")
                next_ref = build.Reference(next_scene_doc["native_location"])
                if scenario_doc:
                    next_doc["active_scenario"] = {
                        "scenario_id": scenario_doc.get("scenario_id"),
                        "name": scenario_doc.get("name"),
                        "config_hash": scenario_doc.get("config_hash"),
                        "coordination_mode": scenario_doc.get("coordination_mode", "ENABLED"),
                        "duration_s": scenario_doc.get("duration_s"),
                        "events": scenario_doc.get("events", []),
                    }
                resolve_prepare_ms = round((_time.perf_counter() - t_res0) * 1000.0, 1)

                switch_state["phase"] = "STOPPING_OLD_SESSION"
                t_swap0 = _time.perf_counter()
                old_destroyed = True

                def _build_next():
                    switch_state["phase"] = "STARTING_NEW_SESSION"
                    if _fault_hook:
                        _fault_hook("STARTING_NEW_SESSION")
                    k = make_kernel(
                        next_runtime,
                        next_doc,
                        optimizer_config=next_cfg,
                        enable_infrastructure=bool(next_doc.get("infrastructure")),
                    )
                    # Schedule any custom scenario overlay events onto the new run's EventManager
                    if scenario_doc and scenario_doc.get("events") and hasattr(k, "event_manager"):
                        for ev_def in scenario_doc["events"]:
                            try:
                                k.event_manager.submit(ev_def, sim_s=0.0, actor="scenario_studio", engine=None)
                            except Exception:
                                pass
                    return k

                sess = await service.swap_kernel(_build_next)
                switch_state["phase"] = "SYNCHRONIZING"
                if _fault_hook:
                    _fault_hook("SYNCHRONIZING")
                kernel_swap_ms = round((_time.perf_counter() - t_swap0) * 1000.0, 1)
                total_switch_ms = round((_time.perf_counter() - t_start) * 1000.0, 1)

                ctx.update(
                    doc=next_doc,
                    scene=Path(next_scene),
                    scene_doc=next_scene_doc,
                    ref=next_ref,
                    graph=next_graph,
                    runtime=next_runtime,
                    optimizer_mode=mode_val,
                )
                if active_file is not None and active_file.is_file():
                    try:
                        cur_a = json.loads(active_file.read_text(encoding="utf-8"))
                        cur_a["map"] = map_key
                        cur_a["profile"] = profile
                        cur_a["out"] = str(next_runtime)
                        active_file.write_text(json.dumps(cur_a), encoding="utf-8")
                    except Exception:
                        pass
                timings = {
                    "resolve_prepare_ms": resolve_prepare_ms,
                    "kernel_swap_ms": kernel_swap_ms,
                    "total_switch_ms": total_switch_ms,
                    "cache": STATIC_CACHE.stats(),
                    "memory": process_memory_info(),
                }
                switch_state.update(phase="READY", error=None, timings_ms=timings)
                return {
                    "status": "SWITCHED",
                    "transition_generation": gen,
                    "map_key": map_key,
                    "profile": profile,
                    "scenario_id": scenario_doc.get("scenario_id") if scenario_doc else None,
                    "optimizer_mode": mode_val,
                    "native_revision": next_doc.get("native_revision"),
                    "scene_revision": next_scene_doc.get("revision"),
                    "timings_ms": timings,
                    "session": sess,
                }
            except Exception as exc:
                err_msg = str(exc)
                # Clean up partially created target runtime dir on failure
                if next_runtime is not None and next_runtime != prev_snapshot["runtime"] and next_runtime.exists():
                    try:
                        _shutil.rmtree(next_runtime, ignore_errors=True)
                    except Exception:
                        pass
                if old_destroyed and service.kernel is None:
                    switch_state.update(phase="RECOVERING", error=err_msg)
                    try:
                        prev_cfg = OptimizerConfig(mode=OptimizerMode(prev_snapshot["optimizer_mode"]))
                        await service.swap_kernel(
                            lambda: make_kernel(
                                prev_snapshot["runtime"],
                                prev_snapshot["doc"],
                                optimizer_config=prev_cfg,
                                enable_infrastructure=bool(prev_snapshot["doc"].get("infrastructure")),
                            )
                        )
                        ctx.update(
                            doc=prev_snapshot["doc"],
                            scene=prev_snapshot["scene"],
                            scene_doc=prev_snapshot["scene_doc"],
                            ref=prev_snapshot["ref"],
                            graph=prev_snapshot["graph"],
                            runtime=prev_snapshot["runtime"],
                            optimizer_mode=prev_snapshot["optimizer_mode"],
                        )
                        # Explicitly mark recovery as a NEW run (not exact continuation of destroyed SUMO state)
                        switch_state.update(phase="FAILED", recovered_as_new_run=True, error=err_msg)
                    except Exception as rec_exc:
                        switch_state.update(phase="FAILED", recovered_as_new_run=False, error=f"{err_msg} | RECOVERY_FAILED:{rec_exc}")
                else:
                    switch_state.update(phase="FAILED", recovered_as_new_run=False, error=err_msg)
                raise

    def get_infrastructure_reconciliation() -> dict:
        from collections import Counter
        from core.infrastructure.runtime import InfrastructureRuntime

        d = ctx["doc"]
        mk = str(d.get("map_key") or "m01").lower()
        rev = str(d.get("native_revision") or d.get("revision") or "")
        infra = d.get("infrastructure")
        scen_devs = infra.get("devices") if isinstance(infra, dict) else None
        if not isinstance(scen_devs, list) or not scen_devs:
            return {
                "schema_version": 1,
                "status": "UNAVAILABLE",
                "reason": "NO_ACTIVE_INFRASTRUCTURE_CATALOG",
                "map_key": mk,
                "native_revision": rev,
                "profile": d.get("profile"),
                "counts": None,
                "note": "Probe-mode session has no remapped scenario infrastructure catalog; no empty catalog fabricated.",
            }
        scen_ids = {str(x.get("device_id")) for x in scen_devs if x.get("device_id")}
        scen_tls = {str(x.get("native_tls_id")) for x in scen_devs if x.get("native_tls_id")}
        try:
            reg = STATIC_CACHE.get_or_build(
                ("infra_registry_template", d["network_sha256"], d.get("remap_manifest_sha256")),
                lambda: InfrastructureRuntime.from_runtime_doc({**d, "revision": rev}).registry,
            )
        except ValueError as exc:
            return {
                "schema_version": 1,
                "status": "UNAVAILABLE",
                "reason": f"INVALID_INFRASTRUCTURE_CATALOG:{exc}",
                "map_key": mk,
                "native_revision": rev,
                "profile": d.get("profile"),
                "counts": None,
            }
        all_devs = reg.all_devices()
        native_tls_total = sum(1 for dv in all_devs if dv.device_type.value == "FIXED_TRAFFIC_SIGNAL")
        derived = [dv for dv in all_devs if dv.device_id not in scen_ids]
        derived_non_tls = [dv for dv in derived if dv.device_type.value != "FIXED_TRAFFIC_SIGNAL"]
        studio_overlays = overlay_store.list_devices(mk)
        return {
            "schema_version": 1,
            "status": "AVAILABLE",
            "map_key": mk,
            "native_revision": rev,
            "profile": d.get("profile"),
            "source_of_truth": "InfrastructureRegistry (OC-05 unified registry)",
            "rules": {
                "scenario_catalog": "Scenario infrastructure.json modeled devices (provenance=MODELED_GD2_NOT_SURVEYED + pre-bound TRAFFIC_LIGHT subset).",
                "native_tls_controllers": "Authoritative SUMO tls_programs; mapped 1:1 to FIXED_TRAFFIC_SIGNAL without duplication.",
                "derived_overlays": "Runtime UAV_CAMERA and UAV_DOCK records generated per station/UAV (provenance=SIMULATED_OVERLAY).",
                "studio_config_only_overlays": "User-defined Scenario Studio overlays; NEVER counted as active runtime actuators.",
            },
            "counts": {
                "scenario_devices": len(scen_ids),
                "scenario_prebound_tls": len(scen_tls),
                "native_tls_controllers": native_tls_total,
                "unbound_native_tls_added": max(0, native_tls_total - len(scen_tls)),
                "derived_overlays_total": len(derived_non_tls),
                "oc05_registry_total": len(all_devs),
                "studio_config_only_overlays": len(studio_overlays),
            },
            "derived_by_type": dict(sorted(Counter(dv.device_type.value for dv in derived_non_tls).items())),
            "registry_by_type": dict(sorted(Counter(dv.device_type.value for dv in all_devs).items())),
            "registry_by_provenance": dict(sorted(Counter(dv.provenance for dv in all_devs).items())),
            "registry_by_state": dict(sorted(Counter(dv.operational_state for dv in all_devs).items())),
        }

    # Expose internal fault-test helper on app.state (NOT an unrestricted HTTP route)
    _switch_internal_ref = switch_map_handler

    app = create_app(
        service,
        tokens,
        root=ROOT,
        shutdown=shutdown,
        auto_browser_role=auto_browser_role,
        map_summary_provider=map_summary,
        catalog_profiles_provider=get_catalog_profiles,
        geo_fn_provider=lambda: _safe_geo,
        switch_map_provider=switch_map_handler,
        reconciliation_provider=get_infrastructure_reconciliation,
    )
    auth_store = app.state.auth_store
    app.state.service = service
    app.state.switch_map_internal = _switch_internal_ref
    app.state.switch_state = switch_state

    @app.get("/favicon.ico")
    async def favicon_empty():
        from fastapi.responses import Response as _Resp
        return _Resp(status_code=204)

    def _auth_any(request: Request, min_role: Role = Role.OBSERVER, *, require_truth: bool = False):
        ok_ho, ho_err = is_valid_host_and_origin(request.headers)
        if not ok_ho:
            raise HTTPException(403, ho_err)
        p = auth_store.authenticate(headers=request.headers, cookies=request.cookies)
        if p is None:
            raise HTTPException(401, "TOKEN_REQUIRED")
        if p.role < min_role:
            raise HTTPException(403, "ROLE_INSUFFICIENT")
        if require_truth and p.audience != "truth":
            raise HTTPException(403, "TRUTH_TOKEN_REQUIRED")
        return p

    @app.get("/coordination/road-lines.json")
    async def roads():
        g = ctx["doc"].get("coordination")
        if not g:
            raise HTTPException(404, "COORDINATION_UNAVAILABLE")
        return FileResponse(g["road-lines.json"]["path"])

    @app.get("/api/v1/coordination")
    async def turns(request: Request, edge: str, vehicle_class: str = "passenger"):
        _auth_any(request, Role.OBSERVER)
        g = ctx["graph"]
        if g is None:
            raise HTTPException(404, "COORDINATION_UNAVAILABLE")
        session = (await service.call("view", "observation"))["session"]
        if (
            session["network_hash"] != g["network_sha256"]
            or session["map_revision"] != g["native_revision"]
        ):
            raise HTTPException(409, "SESSION_NETWORK_MISMATCH")
        successors = g["successors"].get(vehicle_class, {})
        if edge not in successors:
            raise HTTPException(404, "EDGE_OR_CLASS_NOT_RETAINED")
        return dict(
            session_id=session["session_id"],
            network_sha256=session["network_hash"],
            edge=edge,
            mapping=g["edges"][edge],
            successors=successors[edge],
        )

    @app.get("/api/v1/scene/overlay-devices")
    async def scene_overlay_devices(request: Request, limit: int = 500):
        _auth_any(request, Role.OBSERVER)
        lim = max(1, min(2000, limit))
        items = []
        try:
            page = await service.call("infrastructure_devices", None, None, 0, lim)
            raw_items = page.get("items", []) if isinstance(page, dict) else []
        except Exception:
            raw_items = []
        r = ctx["ref"]
        for d in raw_items:
            pos_xyz = d.get("position_xyz_m") or d.get("position")
            geo = None
            if isinstance(pos_xyz, (list, tuple)) and len(pos_xyz) >= 2:
                try:
                    p3 = (float(pos_xyz[0]), float(pos_xyz[1]), float(pos_xyz[2]) if len(pos_xyz) >= 3 else 0.0)
                    geo = r.geographic(p3)
                except Exception:
                    geo = None
            row = dict(d)
            if geo is not None:
                row["geo"] = [round(geo[0], 7), round(geo[1], 7), round(geo[2], 2)]
            items.append(row)
        return {
            "schema_version": 1,
            "map_key": ctx["doc"].get("map_key"),
            "native_revision": ctx["doc"].get("native_revision"),
            "total": len(items),
            "items": items,
        }

    _preview_cache: dict[str, str] = {}

    @app.get("/api/v1/catalog/preview/{map_key}.svg")
    async def catalog_preview_svg(map_key: str):
        key = map_key.lower()
        if key not in registry.MAPS:
            raise HTTPException(404, "UNKNOWN_MAP")
        if key not in _preview_cache:
            svg = _build_map_preview_svg(Path(setup).resolve(), key)
            if not svg:
                raise HTTPException(404, "PREVIEW_UNAVAILABLE")
            _preview_cache[key] = svg
        from fastapi.responses import Response as _Resp

        return _Resp(content=_preview_cache[key], media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/api/v1/events/scenario")
    async def events_scenario(request: Request):
        _auth_any(request, Role.OBSERVER)
        d = ctx["doc"]
        plan = d.get("event_plan") or d.get("event")
        obs = None
        try:
            v = await service.call("view", "observation")
            obs = v.get("observation")
        except Exception:
            obs = None
        enriched_plan = dict(plan) if isinstance(plan, dict) else None
        if enriched_plan is not None:
            enriched_plan["affected_lanes"] = _extract_event_lanes(enriched_plan)
        return {
            "schema_version": 1,
            "map_key": d.get("map_key"),
            "profile": d.get("profile"),
            "event_arm": d.get("event_arm"),
            "event_plan": enriched_plan,
            "road_notice": (obs or {}).get("road_notice"),
            "seed": d.get("seed"),
            "step_ms": d.get("step_ms"),
            "scope": d.get("scope"),
        }

    # ------------------------------------------------------------------ OC-06D: Cache, Scenario Studio, Events & Spatial Search
    def _auth_mutate(request: Request, min_role: Role = Role.OPERATOR):
        p = _auth_any(request, min_role)
        if not auth_store.verify_csrf(p, request.headers):
            raise HTTPException(403, "CSRF_REQUIRED")
        return p

    def _active_map_object_sets() -> tuple[set[str], set[str], set[str]]:
        d = ctx["doc"]
        geo_path = d.get("geometry_path") or str(Path(d["network_path"]).resolve().parents[1] / "geometry/native_geometry.json")
        lanes: set[str] = set()
        edges: set[str] = set()
        if Path(geo_path).is_file():
            _, byid = STATIC_CACHE.get_or_build(
                ("geo_bundle", d["geometry_sha256"]),
                lambda: (lambda g: (sorted({c["tl"] for c in g["connections"] if c.get("tl")}), {l["id"]: l for l in g["lanes"]}))(model.load(Path(geo_path))),
            )
            lanes = set(byid.keys())
            edges = {lid.rsplit("_", 1)[0] for lid in lanes if "_" in lid}
        devs = {str(x.get("device_id")) for x in (d.get("infrastructure") or {}).get("devices", []) if x.get("device_id")}
        return lanes, edges, devs

    @app.get("/api/v1/cache/stats")
    async def cache_stats(request: Request):
        _auth_any(request, Role.OBSERVER)
        st = STATIC_CACHE.stats()
        st["memory"] = process_memory_info()
        return st

    @app.get("/api/v1/session/switch-status")
    async def session_switch_status(request: Request):
        _auth_any(request, Role.OBSERVER)
        return dict(switch_state)

    @app.get("/api/v1/scenarios")
    async def scenarios_list(request: Request, map_key: str | None = None):
        _auth_any(request, Role.OBSERVER)
        cat = get_catalog_profiles()["maps"]
        builtins = []
        for m in cat:
            if map_key and m["map_key"] != map_key:
                continue
            for prof in m.get("profiles", []):
                builtins.append({
                    "scenario_id": f"builtin:{m['map_key']}:{prof['id']}",
                    "source": "BUILTIN",
                    "name": f"{m['map_key'].upper()} — {prof['label']}",
                    "map_key": m["map_key"],
                    "native_revision": m["native_revision"],
                    "profile": prof["id"],
                    "seed": prof.get("seed") or 101,
                    "optimizer_mode": "OBSERVE",
                    "coordination_mode": "ENABLED",
                    "events": [],
                })
        return {
            "schema_version": 1,
            "builtins": builtins,
            "user": scenario_store.list_user_scenarios(map_key),
        }

    @app.post("/api/v1/scenarios/validate")
    async def scenarios_validate(request: Request):
        _auth_mutate(request, Role.OBSERVER)
        body = await request.json()
        cat_map = {m["map_key"]: m for m in get_catalog_profiles()["maps"]}
        mk = str(body.get("map_key", "")).lower()
        vl, ve, vd = _active_map_object_sets() if mk == ctx["doc"].get("map_key") else (None, None, None)
        try:
            doc = scenario_store.validate_overlay(body, catalog_maps=cat_map, valid_lanes=vl, valid_edges=ve, valid_devices=vd)
            return {"valid": True, "scenario": doc}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/v1/scenarios")
    async def scenarios_save(request: Request):
        _auth_mutate(request, Role.OPERATOR)
        body = await request.json()
        cat_map = {m["map_key"]: m for m in get_catalog_profiles()["maps"]}
        mk = str(body.get("map_key", "")).lower()
        vl, ve, vd = _active_map_object_sets() if mk == ctx["doc"].get("map_key") else (None, None, None)
        try:
            validated = scenario_store.validate_overlay(body, catalog_maps=cat_map, valid_lanes=vl, valid_edges=ve, valid_devices=vd)
            return scenario_store.save(validated)
        except (ValueError, PermissionError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/v1/scenarios/{scenario_id}/duplicate")
    async def scenarios_duplicate(scenario_id: str, request: Request):
        _auth_mutate(request, Role.OPERATOR)
        raw = await request.body()
        body = json.loads(raw) if raw else {}
        try:
            return scenario_store.duplicate(scenario_id, body.get("name"))
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/api/v1/scenarios/{scenario_id}/rename")
    async def scenarios_rename(scenario_id: str, request: Request):
        _auth_mutate(request, Role.OPERATOR)
        body = await request.json()
        try:
            return scenario_store.rename(scenario_id, str(body.get("name", "")))
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.delete("/api/v1/scenarios/{scenario_id}")
    async def scenarios_delete(scenario_id: str, request: Request):
        _auth_mutate(request, Role.OPERATOR)
        try:
            return scenario_store.delete(scenario_id)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/v1/events/capabilities")
    async def events_capabilities(request: Request):
        _auth_any(request, Role.OBSERVER)
        return {"schema_version": 1, "categories": EVENT_CAPABILITY_MATRIX}

    @app.get("/api/v1/events/managed")
    async def events_managed_list(request: Request):
        _auth_any(request, Role.OBSERVER)
        try:
            return await service.call("managed_events_snapshot")
        except Exception:
            return {"schema_version": 1, "run_id": None, "active_count": 0, "scheduled_count": 0, "events": [], "weather_constraints": {}, "audit": []}

    @app.post("/api/v1/scenarios/{scenario_id}/apply")
    async def scenarios_apply(scenario_id: str, request: Request):
        p = _auth_mutate(request, Role.OPERATOR)
        if not (p.is_admin or (p.app == "urban" and p.has_capability("session.lifecycle"))):
            raise HTTPException(403, "LIFECYCLE_CAPABILITY_REQUIRED")
        try:
            doc = scenario_store.get(scenario_id)
        except (KeyError, ValueError) as exc:
            raise HTTPException(404, str(exc)) from exc
        try:
            res = await switch_map_handler(doc["map_key"], doc.get("profile"), doc.get("optimizer_mode"), scenario_doc=doc)
            app.state.transport_hub.publish_reliable_event("SESSION_MAP_SWITCHED", {"actor": p.actor, "role": p.role.name, **res})
            return res
        except (ValueError, KeyError, FileNotFoundError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/v1/events/managed")
    async def events_managed_submit(request: Request):
        p = _auth_mutate(request, Role.OPERATOR)
        expected_run = request.headers.get("X-Reflux-Expected-Run-Id")
        if expected_run:
            cur_sess = await service.call("session")
            if cur_sess.get("run_id") != expected_run:
                raise HTTPException(409, f"RUN_EXPIRED:{expected_run}!={cur_sess.get('run_id')}")
        body = await request.json()
        try:
            res = await service.call("managed_event_submit", body, p.actor)
            app.state.transport_hub.publish_reliable_event("MANAGED_EVENT_UPDATED", {"actor": p.actor, "run_id": res.get("run_id"), "event": res})
            return res
        except (ValueError, KeyError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/v1/events/managed/{event_id}/restore")
    async def events_managed_restore(event_id: str, request: Request):
        p = _auth_mutate(request, Role.OPERATOR)
        expected_run = request.headers.get("X-Reflux-Expected-Run-Id")
        if expected_run:
            cur_sess = await service.call("session")
            if cur_sess.get("run_id") != expected_run:
                raise HTTPException(409, f"RUN_EXPIRED:{expected_run}!={cur_sess.get('run_id')}")
        try:
            res = await service.call("managed_event_restore", event_id)
            app.state.transport_hub.publish_reliable_event("MANAGED_EVENT_UPDATED", {"actor": p.actor, "run_id": res.get("run_id"), "event": res})
            return res
        except (ValueError, KeyError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/v1/map/overlays")
    async def map_overlays_list(request: Request, map_key: str | None = None):
        _auth_any(request, Role.OBSERVER)
        mk = (map_key or ctx["doc"].get("map_key") or "m01").lower()
        return {"map_key": mk, "devices": overlay_store.list_devices(mk)}

    @app.post("/api/v1/map/overlays")
    async def map_overlays_add(request: Request):
        _auth_mutate(request, Role.OPERATOR)
        body = await request.json()
        mk = str(body.get("map_key") or ctx["doc"].get("map_key") or "m01").lower()
        try:
            return overlay_store.add_device(mk, str(ctx["doc"].get("native_revision") or ""), body)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.delete("/api/v1/map/overlays/{overlay_id}")
    async def map_overlays_delete(overlay_id: str, request: Request, map_key: str | None = None):
        _auth_mutate(request, Role.OPERATOR)
        mk = (map_key or ctx["doc"].get("map_key") or "m01").lower()
        try:
            return overlay_store.delete_device(mk, overlay_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/v1/map/road-network")
    async def map_road_network(request: Request, map_key: str | None = None):
        _auth_any(request, Role.OBSERVER)
        mk = (map_key or ctx["doc"].get("map_key") or "m01").lower()
        if mk not in registry.MAPS:
            raise HTTPException(404, "UNKNOWN_MAP")
        g = ctx["doc"].get("coordination")
        rn_path = Path(g["road-lines.json"]["path"]) if (mk == ctx["doc"].get("map_key") and g and Path(g["road-lines.json"]["path"]).is_file()) else None
        if rn_path is None:
            entry = registry.catalog(ROOT)["maps"][mk]
            nat_rev = entry["native"]["revision"]
            cand = Path(setup).resolve() / "Data/Compiled/coordination" / nat_rev / "road-lines.json"
            rn_path = cand if cand.is_file() else None
        if rn_path is None:
            return {"map_key": mk, "lines": [], "bounds": None}
        data = STATIC_CACHE.get_or_build(("road_lines_raw", str(rn_path)), lambda: model.load(rn_path))
        raw_lines = data.get("lines", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        xs: list[float] = []
        ys: list[float] = []
        compact = []
        for item in raw_lines:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                lvl = int(item[0])
                pts = item[1]
            elif isinstance(item, dict):
                lvl = int(item.get("level", 3))
                pts = item.get("points") or []
            else:
                continue
            if len(pts) < 2:
                continue
            if lvl > 2 and len(compact) >= 6000:
                continue
            step = max(1, len(pts) // 6)
            sub = [[round(float(p[0]), 6), round(float(p[1]), 6)] for p in pts[::step]]
            end = [round(float(pts[-1][0]), 6), round(float(pts[-1][1]), 6)]
            if sub[-1] != end:
                sub.append(end)
            for x, y in sub:
                xs.append(x)
                ys.append(y)
            compact.append({"lvl": lvl, "pts": sub})
        bounds = {"minx": min(xs), "maxx": max(xs), "miny": min(ys), "maxy": max(ys)} if xs else None
        return {"map_key": mk, "bounds": bounds, "lines": compact}

    _gis_overview_cache: dict[tuple[str, str], dict] = {}

    @app.get("/api/v1/gis/overview")
    async def gis_overview(request: Request):
        _auth_any(request, Role.OBSERVER)
        d = ctx["doc"]
        mk = str(d.get("map_key") or "m01").lower()
        nat_rev = str(d.get("native_revision") or d.get("revision") or "")
        sc_rev = str(ctx["scene_doc"].get("revision") or "")
        r = ctx["ref"]
        ck = (mk, nat_rev)
        base_gis = _gis_overview_cache.get(ck)
        if base_gis is None:
            g = d.get("coordination")
            rn_path = Path(g["road-lines.json"]["path"]) if (g and Path(g["road-lines.json"]["path"]).is_file()) else None
            if rn_path is None:
                cand = Path(setup).resolve() / "Data/Compiled/coordination" / nat_rev / "road-lines.json"
                rn_path = cand if cand.is_file() else None
            lines_out: list[list] = []
            lons: list[float] = []
            lats: list[float] = []
            if rn_path is not None:
                rl_data = STATIC_CACHE.get_or_build(("road_lines_raw", str(rn_path)), lambda: model.load(rn_path))
                raw_lines = rl_data.get("lines", []) if isinstance(rl_data, dict) else []
                # Prioritize major roads (lvl <= 2), include continuous secondary roads up to compact budget
                ordered = sorted(raw_lines, key=lambda x: int(x[0]) if isinstance(x, (list, tuple)) and x else 9)
                for item in ordered:
                    if not (isinstance(item, (list, tuple)) and len(item) >= 2):
                        continue
                    lvl = int(item[0])
                    pts = item[1]
                    if len(pts) < 2:
                        continue
                    if lvl > 2 and len(lines_out) >= 9000:
                        continue
                    max_pts = 8 if lvl <= 2 else 4
                    step = max(1, len(pts) // max_pts)
                    sub = [[round(float(p[0]), 5), round(float(p[1]), 5)] for p in pts[::step]]
                    end = [round(float(pts[-1][0]), 5), round(float(pts[-1][1]), 5)]
                    if sub[-1] != end:
                        sub.append(end)
                    lons.append(sub[0][0]); lons.append(end[0])
                    lats.append(sub[0][1]); lats.append(end[1])
                    lines_out.append([lvl, sub])

            # Non-internal junctions & signal controllers from cached geometry bundle
            junc_out: list[list] = []
            tls_out: list[dict] = []
            geo_path = d.get("geometry_path") or str(Path(d["network_path"]).resolve().parents[1] / "geometry/native_geometry.json")
            if Path(geo_path).is_file():
                geo_sha = d["geometry_sha256"]
                raw_j = STATIC_CACHE.get_or_build(
                    ("geo_raw_junctions", geo_sha),
                    lambda: model.load(Path(geo_path)).get("junctions", []),
                )
                for j in raw_j:
                    jid = str(j.get("id", ""))
                    if not jid or jid.startswith(":"):
                        continue
                    pos = j.get("pos_xyz_m") or (j.get("shape_xyz_m")[0] if j.get("shape_xyz_m") else None)
                    gp = _safe_geo(pos)
                    if gp is None:
                        continue
                    junc_out.append([jid, round(gp[0], 6), round(gp[1], 6), str(j.get("type") or "")])
                def _build_tls_centers():
                    g_obj = model.load(Path(geo_path))
                    jmap = {
                        str(j.get("id", "")): (j.get("pos_xyz_m") or (j.get("shape_xyz_m")[0] if j.get("shape_xyz_m") else None))
                        for j in g_obj.get("junctions", [])
                        if j.get("id") and not str(j.get("id", "")).startswith(":")
                    }
                    lmap = {
                        l["id"]: l["shape_xyz_m"][-1]
                        for l in g_obj.get("lanes", [])
                        if l.get("shape_xyz_m")
                    }
                    acc: dict[str, list] = {}
                    tl_ids: set[str] = set()
                    for c in g_obj.get("connections", []):
                        tl = c.get("tl")
                        if not tl:
                            continue
                        tl_s = str(tl)
                        tl_ids.add(tl_s)
                        frm = c.get("from")
                        frm_lane = f"{frm}_{c.get('fromLane', '0')}" if frm else ""
                        via = c.get("via") or ""
                        pt = lmap.get(frm_lane) or lmap.get(via) or jmap.get(tl_s)
                        if pt is not None:
                            acc.setdefault(tl_s, []).append(pt)
                    # Fallback for joined TLS controllers whose connections reference non-lane keys
                    for tl_id in tl_ids:
                        if tl_id in acc:
                            continue
                        pos = jmap.get(tl_id)
                        if pos is not None:
                            acc.setdefault(tl_id, []).append(pos)
                    return {
                        tl: [
                            sum(p[0] for p in pts) / len(pts),
                            sum(p[1] for p in pts) / len(pts),
                            len(pts),
                        ]
                        for tl, pts in acc.items()
                        if pts
                    }

                tls_conns = STATIC_CACHE.get_or_build(("geo_tls_centers", geo_sha), _build_tls_centers)
                for tl_id, xyz_n in tls_conns.items():
                    gp = _safe_geo([xyz_n[0], xyz_n[1], 0.0])
                    if gp is not None:
                        tls_out.append({"tls_id": tl_id, "lon": round(gp[0], 6), "lat": round(gp[1], 6), "heads": int(xyz_n[2])})

            # Configured infrastructure devices (always visible even in READY state!)
            devices_out: list[dict] = []
            infra = d.get("infrastructure") or {}
            for dv in infra.get("devices", []):
                pos = dv.get("position_xyz_m")
                gp = _safe_geo(pos)
                if gp is None:
                    continue
                devices_out.append({
                    "device_id": str(dv.get("device_id", "")),
                    "device_type": str(dv.get("device_type") or dv.get("subtype") or "UNKNOWN"),
                    "legacy_subtype": str(dv.get("subtype") or ""),
                    "display_name": str(dv.get("display_name") or dv.get("device_id") or ""),
                    "station_id": dv.get("parent_station_id") or dv.get("station_id"),
                    "cluster_id": dv.get("cluster_id"),
                    "lon": round(gp[0], 6),
                    "lat": round(gp[1], 6),
                    "z": round(gp[2], 2),
                    "operational_state": str(dv.get("deployment_state") or dv.get("operational_state") or "CONFIGURED_ONLY"),
                    "provenance": str(dv.get("provenance") or "MAP_NATIVE_BOUND"),
                })

            bounds = {
                "minLon": min(lons) if lons else 108.15,
                "maxLon": max(lons) if lons else 108.26,
                "minLat": min(lats) if lats else 15.98,
                "maxLat": max(lats) if lats else 16.08,
            }
            origin = {
                "lon": round((bounds["minLon"] + bounds["maxLon"]) / 2.0, 6),
                "lat": round((bounds["minLat"] + bounds["maxLat"]) / 2.0, 6),
            }
            base_gis = {
                "schema_version": 1,
                "map_key": mk,
                "native_revision": nat_rev,
                "scene_revision": sc_rev,
                "bounds": bounds,
                "origin": origin,
                "lines": lines_out,
                "lines_total_in_source": len(raw_lines) if rn_path is not None else 0,
                "junctions": junc_out,
                "signal_controllers": tls_out,
                "devices": devices_out,
                "clusters": list(infra.get("clusters") or []),
                "service_links_count": len(infra.get("service_links") or []),
            }
            _gis_overview_cache[ck] = base_gis

        # Attach scenario event plan & affected lane geometry (lightweight per request)
        plan = d.get("event_plan") or d.get("event")
        ev_info = None
        if isinstance(plan, dict):
            aff = _extract_event_lanes(plan)
            ev_lines: list[list] = []
            geo_path = d.get("geometry_path") or str(Path(d["network_path"]).resolve().parents[1] / "geometry/native_geometry.json")
            if aff and Path(geo_path).is_file():
                _, byid = STATIC_CACHE.get_or_build(
                    ("geo_bundle", d["geometry_sha256"]),
                    lambda: (lambda g: (sorted({c["tl"] for c in g["connections"] if c.get("tl")}), {l["id"]: l for l in g["lanes"]}))(model.load(Path(geo_path))),
                )
                for lid in aff[:120]:
                    lobj = byid.get(lid)
                    if not lobj:
                        continue
                    pts = lobj.get("shape_xyz_m") or []
                    coords = []
                    for pt in pts[::max(1, len(pts) // 8)]:
                        gp = _safe_geo(pt)
                        if gp is not None:
                            coords.append([round(gp[0], 6), round(gp[1], 6)])
                    if len(coords) >= 2:
                        ev_lines.append(coords)
            ev_info = {
                "case": plan.get("case"),
                "start_s": plan.get("start_s") or plan.get("activate_s"),
                "end_s": plan.get("end_s") or plan.get("restore_s"),
                "affected_lanes": aff,
                "polylines": ev_lines,
            }

        return {
            **base_gis,
            "profile": d.get("profile"),
            "event_arm": d.get("event_arm"),
            "event_plan": ev_info,
        }

    @app.get("/api/v1/map/objects")
    async def map_objects_search(request: Request, q: str = "", kind: str = "all", limit: int = 40):
        _auth_any(request, Role.OBSERVER)
        lim = max(1, min(150, limit))
        ql = q.strip().lower()
        d = ctx["doc"]
        r = ctx["ref"]
        out: list[dict] = []

        # Devices
        if kind in ("all", "device"):
            for dv in (d.get("infrastructure") or {}).get("devices", []):
                did = str(dv.get("device_id", ""))
                if ql and ql not in did.lower():
                    continue
                pos = dv.get("position_xyz_m")
                geo = _safe_geo(pos)
                out.append({"kind": "device", "id": did, "subtype": dv.get("device_type") or dv.get("subtype"), "geo": [round(geo[0], 7), round(geo[1], 7), round(geo[2], 2)] if geo else None})
                if len(out) >= lim:
                    return {"map_key": d.get("map_key"), "items": out}

        # Junctions & corridors from cached net bundle / coordination graph
        if kind in ("all", "junction"):
            geo_p = d.get("geometry_path") or str(Path(d["network_path"]).resolve().parents[1] / "geometry/native_geometry.json")
            if Path(geo_p).is_file():
                g_full = STATIC_CACHE.get_or_build(("geo_raw_junctions", d["geometry_sha256"]), lambda: model.load(Path(geo_p)).get("junctions", []))
                for j in g_full:
                    jid = str(j.get("id", ""))
                    if not jid or jid.startswith(":") or (ql and ql not in jid.lower()):
                        continue
                    pos = j.get("pos_xyz_m") or (j.get("shape_xyz_m")[0] if j.get("shape_xyz_m") else None)
                    geo = _safe_geo(pos)
                    out.append({"kind": "junction", "id": jid, "subtype": j.get("type"), "geo": [round(geo[0], 7), round(geo[1], 7), round(geo[2], 2)] if geo else None})
                    if len(out) >= lim:
                        return {"map_key": d.get("map_key"), "native_revision": d.get("native_revision"), "items": out}

        if kind in ("all", "corridor"):
            g = ctx["graph"]
            if g and isinstance(g.get("edges"), dict):
                seen_corr: set[str] = set()
                for eid, row in g["edges"].items():
                    cname = str(row.get("corridor") or row.get("name") or "")
                    if not cname or cname in seen_corr or (ql and ql not in cname.lower()):
                        continue
                    seen_corr.add(cname)
                    out.append({"kind": "corridor", "id": cname, "edge_id": eid, "geo": None})
                    if len(out) >= lim:
                        return {"map_key": d.get("map_key"), "native_revision": d.get("native_revision"), "items": out}

        # Lanes & edges from cached geometry bundle
        geo_path = d.get("geometry_path") or str(Path(d["network_path"]).resolve().parents[1] / "geometry/native_geometry.json")
        if kind in ("all", "lane", "edge") and Path(geo_path).is_file():
            _, byid = STATIC_CACHE.get_or_build(
                ("geo_bundle", d["geometry_sha256"]),
                lambda: (lambda g: (sorted({c["tl"] for c in g["connections"] if c.get("tl")}), {l["id"]: l for l in g["lanes"]}))(model.load(Path(geo_path))),
            )
            seen_edges: set[str] = set()
            for lid, lobj in byid.items():
                if lid.startswith(":"):
                    continue
                eid = lid.rsplit("_", 1)[0]
                if kind in ("all", "lane") and (not ql or ql in lid.lower()):
                    pts = lobj.get("shape_xyz_m") or []
                    mid = pts[len(pts) // 2] if pts else None
                    geo = _safe_geo(mid)
                    out.append({"kind": "lane", "id": lid, "edge_id": eid, "length_m": round(float(lobj.get("length_m", 0.0)), 1), "geo": [round(geo[0], 7), round(geo[1], 7), round(geo[2], 2)] if geo else None})
                    if len(out) >= lim:
                        break
                if kind == "edge" and eid not in seen_edges and (not ql or ql in eid.lower()):
                    seen_edges.add(eid)
                    pts = lobj.get("shape_xyz_m") or []
                    mid = pts[len(pts) // 2] if pts else None
                    geo = _safe_geo(mid)
                    out.append({"kind": "edge", "id": eid, "geo": [round(geo[0], 7), round(geo[1], 7), round(geo[2], 2)] if geo else None})
                    if len(out) >= lim:
                        break
        return {"map_key": d.get("map_key"), "native_revision": d.get("native_revision"), "items": out}

    @app.get("/")
    async def home():
        return RedirectResponse(
            "/preview/index.html?live=1" + ("&coordination=1" if ctx["graph"] is not None else "")
        )

    @app.get("/api/v1/native-frame")
    async def native_frame(request: Request):
        _auth_any(request, Role.OPERATOR, require_truth=True)
        d = await service.call("view", "truth")
        t = d["traffic"] or {}
        s = d["session"]
        r = ctx["ref"]
        vs = []
        for v in t.get("vehicles", []):
            xyz = v["position_sumo"]
            p = r.geographic(xyz)
            vs.append(
                {
                    "id": v["vehicle_id"],
                    "class": types.get(v["type_id"], v["type_id"]),
                    "lane": v["lane_id"],
                    "xyz": xyz,
                    "position": p,
                    "ecef": r.point(xyz),
                    "heading": v["heading_deg"],
                    "speed": v["speed_mps"],
                }
            )
        return {
            "status": s["status"],
            "time": s["simulation_ms"] / 1000,
            "vehicles": vs,
            "signals": t.get("signals", []),
            "network_sha256": s["network_hash"],
            "identity": {
                k: s[k]
                for k in ("session_id", "run_id", "map_revision", "network_hash", "tick", "simulation_ms")
            },
            "profile": ctx["doc"].get("profile"),
            "road_notice": (d.get("observation") or {}).get("road_notice"),
            "event_sequence": [e["seq"] for e in d["events"]],
        }

    @app.get("/native-observation", response_class=HTMLResponse)
    async def observation():
        return """<!doctype html><html lang=vi><meta charset=utf-8><title>ReFlux — Native observation & Optimizer</title>
<style>body{font:15px system-ui;margin:20px;color:#17334a}table{border-collapse:collapse;width:100%;margin-bottom:16px}td,th{padding:6px;border-bottom:1px solid #ddd;text-align:left}button,select{padding:4px 8px;margin-right:6px}.card{border:1px solid #d5e0ea;border-radius:6px;padding:12px;margin-bottom:14px}</style>
<h1>ReFlux — Command Center</h1><p id=s>Đang xác thực phiên…</p><p id=role></p><p id=e></p>
<div class=card><strong>Traffic Optimizer</strong> | Mode: <span id=om>-</span> | Fallback: <span id=of>-</span> | Proposals: <span id=op>0</span> | Executed: <span id=oe>0</span>
<div><label>Mode <select id=msel><option>OBSERVE</option><option>MANUAL</option><option>AUTOMATIC</option><option>DISABLED</option></select></label><button onclick="setMode()">Apply Mode (Admin)</button></div>
<h3>Congestion & Incidents</h3><table><thead><tr><th>Edge</th><th>State</th><th>Source</th><th>Speed m/s</th><th>Halting</th></tr></thead><tbody id=det></tbody></table>
<h3>Optimizer Decisions</h3><table><thead><tr><th>ID</th><th>Target</th><th>Action</th><th>Approval</th><th>Execution</th><th>Reason</th><th>Action</th></tr></thead><tbody id=dec></tbody></table></div>
<h3>Native Lanes</h3><table><thead><tr><th>Native lane</th><th>Xe</th><th>Tốc độ m/s</th><th>Đang dừng</th><th>Lượt vào/tick</th></tr></thead><tbody id=t></tbody></table>
<script>let csrf='';
async function boot(){const r=await fetch('/api/v1/auth/bootstrap',{method:'POST',credentials:'same-origin',headers:{'content-type':'application/json'},body:JSON.stringify({app:'command'})});if(!r.ok)throw Error('Bootstrap '+r.status);const p=await r.json();csrf=p.csrf_token||'';document.querySelector('#role').textContent='Role: '+p.role+' | Actor: '+p.actor+' | Audience: '+p.audience;tick();}
async function post(url,body){const h={'x-reflux-csrf':csrf};if(body!==undefined)h['content-type']='application/json';const r=await fetch(url,{method:'POST',credentials:'same-origin',headers:h,body:body===undefined?undefined:JSON.stringify(body)});if(!r.ok)document.querySelector('#e').textContent='HTTP '+r.status+': '+await r.text();}
async function setMode(){const mode=document.querySelector('#msel').value;await post('/api/v1/optimizer/mode',{mode});}
async function actDec(id,verb){await post('/api/v1/optimizer/decisions/'+id+'/'+verb);}
async function tick(){try{const r=await fetch('/api/v1/session',{credentials:'same-origin'});if(!r.ok)throw Error(r.status);const d=await r.json(),o=d.observation;document.querySelector('#s').textContent=d.session.status+' | tick '+d.session.tick+' | '+o.status;document.querySelector('#e').textContent=o.road_notice?JSON.stringify(o.road_notice):'';const tbody=document.querySelector('#t');tbody.replaceChildren();for(const x of o.traffic||[]){const tr=document.createElement('tr');for(const v of [x.lane_id,x.count,x.speed_mps?.toFixed(2)??'—',x.halting_count,x.entries_this_tick]){const td=document.createElement('td');td.textContent=v;tr.append(td)}tbody.append(tr)}
const ro=await fetch('/api/v1/optimizer',{credentials:'same-origin'});if(ro.ok){const opt=await ro.json();document.querySelector('#om').textContent=opt.mode;document.querySelector('#of').textContent=opt.fallback_active?(opt.fallback_reason||'ACTIVE'):'OK';document.querySelector('#op').textContent=opt.counters.proposals;document.querySelector('#oe').textContent=opt.counters.executed;const db=document.querySelector('#det');db.replaceChildren();for(const x of opt.detections||[]){const tr=document.createElement('tr');for(const v of [x.location.edge_id,x.state,x.source,x.supporting_measurements.speed_mps??'—',x.supporting_measurements.halting_count]){const td=document.createElement('td');td.textContent=v;tr.append(td)}db.append(tr)}}
const rd=await fetch('/api/v1/optimizer/decisions?limit=15',{credentials:'same-origin'});if(rd.ok){const dj=await rd.json();const dc=document.querySelector('#dec');dc.replaceChildren();for(const x of dj.items||[]){const tr=document.createElement('tr');for(const v of [x.decision_id,x.target,x.action_type,x.approval_state,x.execution_result,x.reason]){const td=document.createElement('td');td.textContent=v;tr.append(td)}const td=document.createElement('td');if(x.approval_state==='PROPOSED'){const b1=document.createElement('button');b1.textContent='Approve';b1.onclick=()=>actDec(x.decision_id,'approve');const b2=document.createElement('button');b2.textContent='Reject';b2.onclick=()=>actDec(x.decision_id,'reject');td.append(b1,b2)}tr.append(td);dc.append(tr)}}
setTimeout(tick,800)}catch(e){document.querySelector('#s').textContent='Lỗi '+e}}boot().catch(e=>{document.querySelector('#s').textContent='Lỗi xác thực: '+e});</script>"""

    @app.get("/scene/{rel:path}")
    async def dynamic_scene(rel: str):
        base = ctx["scene"].resolve()
        target = (base / rel).resolve()
        if not target.is_relative_to(base) or not target.is_file():
            raise HTTPException(404, "SCENE_ASSET_NOT_FOUND")
        return FileResponse(target)

    for prefix, p in server.roots(ROOT, scene).items():
        if prefix.rstrip("/") == "/scene":
            continue
        app.mount(prefix.rstrip("/"), StaticFiles(directory=p, html=True), name=prefix.strip("/"))
    return app


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--setup", type=Path, required=True)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--scene", type=Path)
    source.add_argument("--map", choices=registry.MAPS)
    p.add_argument("--runtime", type=Path, required=True)
    p.add_argument("--port", type=int, default=8773)
    p.add_argument("--active-file", type=Path)
    p.add_argument("--profile", help="Admitted native demand profile or event arm")
    p.add_argument(
        "--optimizer-mode",
        choices=["DISABLED", "OBSERVE", "MANUAL", "AUTOMATIC"],
        default="OBSERVE",
    )
    p.add_argument("--read-only", action="store_true", help="Auto-bootstrap browsers as OBSERVER instead of OPERATOR")
    a = p.parse_args()
    graph = None
    if a.map:
        print("Native S1", a.map, a.profile or "probes only", flush=True)
        a.scene, graph = resolve_probe(a.setup.resolve(), a.map, a.runtime, a.profile)
    admin = secrets.token_urlsafe(24)
    operator = secrets.token_urlsafe(24)
    observer = secrets.token_urlsafe(24)
    # C8 security fix: ticketless localhost bootstrap is strictly OBSERVER (read-only).
    # Launcher-issued single-use tickets grant OPERATOR (+ session.lifecycle for urban).
    auto_role = "OBSERVER"
    requested_launch_role = "OBSERVER" if a.read_only else "OPERATOR"
    print(f"Urban: http://127.0.0.1:{a.port}/urban", flush=True)
    print(f"Preview (Live 3D): http://127.0.0.1:{a.port}/", flush=True)
    print(f"Command Center: http://127.0.0.1:{a.port}/command", flush=True)
    print(f"Observation: http://127.0.0.1:{a.port}/native-observation", flush=True)
    print(
        f"Security: ticketless bootstrap={auto_role} (read-only); launcher ticket role={requested_launch_role}",
        flush=True,
    )
    import uvicorn

    def shutdown():
        instance.should_exit = True

    active = a.active_file
    app = make_app(
        a.setup,
        a.scene,
        a.runtime,
        admin,
        observer,
        operator=operator,
        graph=graph,
        shutdown=shutdown,
        optimizer_mode=a.optimizer_mode,
        auto_browser_role=auto_role,
        active_file=active,
    )
    instance = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=a.port, access_log=False))
    if active:
        if active.resolve().is_relative_to(ROOT):
            p.error("Active file must be outside Git workspace")
        with active.open("x", encoding="utf-8") as stream:
            json.dump(
                dict(
                    pid=os.getpid(),
                    port=a.port,
                    token=admin,
                    out=str(a.runtime),
                    map=a.map,
                    profile=a.profile,
                    auto_role=auto_role,
                    launch_role=requested_launch_role,
                ),
                stream,
            )
    try:
        instance.run()
        if not instance.started:
            raise RuntimeError("Native server did not start")
    finally:
        if active:
            active.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
