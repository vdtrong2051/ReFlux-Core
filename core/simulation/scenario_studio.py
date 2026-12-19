"""User-defined Scenario Studio overlay store and validation (OC-06D).

Design:
* Original built-in scenario packages are strictly immutable and read-only.
* User-defined scenario overlays are stored outside Git under `<setup>/Data/Scenarios/`.
* Every scenario carries a deterministic SHA-256 `config_hash` for reproducibility.
* Object references (lanes, edges, junctions, devices) are validated against the target map.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
import re
from typing import Any
import uuid

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

EVENT_CAPABILITY_MATRIX: dict[str, dict[str, Any]] = {
    "construction": {
        "label_vi": "Thi công đường",
        "support": "SUPPORTED",
        "mechanism": "TraCI lane class closure / speed cap + overlapping ledger + readback",
        "requires_targets": True,
        "target_kinds": ["lane", "edge"],
    },
    "traffic_incident": {
        "label_vi": "Sự cố giao thông",
        "support": "SUPPORTED",
        "mechanism": "TraCI speed cap / temporary capacity reduction + readback",
        "requires_targets": True,
        "target_kinds": ["lane", "edge"],
    },
    "flooding": {
        "label_vi": "Ngập nước cục bộ",
        "support": "SUPPORTED",
        "mechanism": "TraCI configurable speed cap across affected lanes/edges + readback",
        "requires_targets": True,
        "target_kinds": ["lane", "edge"],
    },
    "special_event": {
        "label_vi": "Sự kiện đặc biệt",
        "support": "SUPPORTED",
        "mechanism": "TraCI lane/edge restriction + optional VMS diversion advisory",
        "requires_targets": True,
        "target_kinds": ["lane", "edge"],
    },
    "camera_failure": {
        "label_vi": "Sự cố camera",
        "support": "SUPPORTED",
        "mechanism": "Marks target camera OFFLINE inside InfrastructureRuntime + restore",
        "requires_targets": True,
        "target_kinds": ["device"],
    },
    "communication_failure": {
        "label_vi": "Mất kết nối truyền thông",
        "support": "SUPPORTED",
        "mechanism": "Triggers IOC/coordination offline fallback inside DistributedMissionCoordinator + restore",
        "requires_targets": False,
        "target_kinds": ["device", "station"],
    },
    "signal_failure": {
        "label_vi": "Sự cố đèn tín hiệu",
        "support": "SUPPORTED",
        "mechanism": "Triggers safe fallback on target signal / optimizer scope + restore",
        "requires_targets": False,
        "target_kinds": ["tls", "device"],
    },
    "emergency_vehicle": {
        "label_vi": "Xe ưu tiên khẩn cấp",
        "support": "PARTIAL",
        "mechanism": "Configuration, validation & safe TLS green-extension priority request via FixedSignalExecutor (full preemption planned in a later phase)",
        "requires_targets": True,
        "target_kinds": ["tls", "lane", "edge"],
    },
    "adverse_weather": {
        "label_vi": "Thời tiết bất lợi",
        "support": "PARTIAL",
        "mechanism": "Configuration, validation & explicit simulated UAV/device operational constraint flag (SIMULATED_ASSUMPTION_NOT_MEASURED; full weather dynamics planned in a later phase)",
        "requires_targets": False,
        "target_kinds": ["zone", "station", "uav"],
    },
}


def compute_config_hash(doc: dict[str, Any]) -> str:
    canonical = {
        "map_key": doc.get("map_key"),
        "native_revision": doc.get("native_revision"),
        "profile": doc.get("profile"),
        "seed": doc.get("seed"),
        "optimizer_mode": doc.get("optimizer_mode"),
        "coordination_mode": doc.get("coordination_mode"),
        "duration_s": doc.get("duration_s"),
        "events": doc.get("events", []),
    }
    raw = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class ScenarioStudioStore:
    """Stores immutable built-in catalog references plus user-defined scenario overlays outside Git."""

    def __init__(self, store_dir: Path) -> None:
        self.store_dir = Path(store_dir)
        self.store_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, scenario_id: str) -> Path:
        if not ID_RE.match(scenario_id):
            raise ValueError(f"INVALID_SCENARIO_ID:{scenario_id}")
        p = (self.store_dir / f"{scenario_id}.json").resolve()
        if not p.is_relative_to(self.store_dir.resolve()):
            raise ValueError("INVALID_SCENARIO_PATH")
        return p

    def list_user_scenarios(self, map_key: str | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in sorted(self.store_dir.glob("*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                if map_key and d.get("map_key") != map_key:
                    continue
                out.append(d)
            except Exception:
                continue
        out.sort(key=lambda r: str(r.get("updated_at_utc", "")), reverse=True)
        return out

    def get(self, scenario_id: str) -> dict[str, Any]:
        p = self._path(scenario_id)
        if not p.is_file():
            raise KeyError(f"SCENARIO_NOT_FOUND:{scenario_id}")
        return json.loads(p.read_text(encoding="utf-8"))

    def validate_overlay(
        self,
        payload: dict[str, Any],
        *,
        catalog_maps: dict[str, Any],
        valid_lanes: set[str] | None = None,
        valid_edges: set[str] | None = None,
        valid_devices: set[str] | None = None,
        valid_junctions: set[str] | None = None,
        valid_tls: set[str] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("INVALID_SCENARIO_PAYLOAD")
        map_key = str(payload.get("map_key", "")).strip().lower()
        if map_key not in catalog_maps:
            raise ValueError(f"UNKNOWN_MAP:{map_key}")
        cmap = catalog_maps[map_key]
        if payload.get("native_revision") and payload["native_revision"] != cmap["native_revision"]:
            raise ValueError(f"MAP_REVISION_MISMATCH:{payload['native_revision']}")

        profile = payload.get("profile")
        if profile is not None:
            profile = str(profile).strip() or None
        allowed_profiles = {p["id"] for p in cmap.get("profiles", [])}
        if profile is not None and allowed_profiles and profile not in allowed_profiles:
            raise ValueError(f"INCOMPATIBLE_PROFILE:{map_key}:{profile}")

        opt_mode = str(payload.get("optimizer_mode", "OBSERVE")).upper()
        if opt_mode not in ("DISABLED", "OBSERVE", "MANUAL", "AUTOMATIC"):
            raise ValueError(f"INVALID_OPTIMIZER_MODE:{opt_mode}")

        coord_mode = str(payload.get("coordination_mode", "ENABLED")).upper()
        if coord_mode not in ("DISABLED", "ENABLED", "LOCAL_ONLY"):
            raise ValueError(f"INVALID_COORDINATION_MODE:{coord_mode}")

        duration_s = payload.get("duration_s")
        if duration_s is not None:
            duration_s = float(duration_s)
            if not (10.0 <= duration_s <= 7200.0):
                raise ValueError("INVALID_DURATION_BOUNDS")

        raw_events = payload.get("events") or []
        if not isinstance(raw_events, list):
            raise ValueError("EVENTS_MUST_BE_LIST")
        norm_events: list[dict[str, Any]] = []
        for idx, ev in enumerate(raw_events):
            if not isinstance(ev, dict):
                raise ValueError(f"INVALID_EVENT_ITEM:{idx}")
            cat = str(ev.get("category", "")).strip().lower()
            if cat not in EVENT_CAPABILITY_MATRIX:
                raise ValueError(f"UNKNOWN_EVENT_CATEGORY:{cat}")
            cap = EVENT_CAPABILITY_MATRIX[cat]
            targets = [str(t).strip() for t in (ev.get("targets") or []) if str(t).strip()]
            if cap["requires_targets"] and not targets:
                raise ValueError(f"EVENT_TARGETS_REQUIRED:{cat}")
            for t in targets:
                if valid_lanes is not None and valid_edges is not None and cat in ("construction", "traffic_incident", "flooding", "special_event"):
                    if t not in valid_lanes and t not in valid_edges:
                        raise ValueError(f"UNKNOWN_TARGET_OBJECT:{t}")
                if valid_devices is not None and cat == "camera_failure" and t not in valid_devices:
                    raise ValueError(f"UNKNOWN_DEVICE_TARGET:{t}")
                if cat == "emergency_vehicle" and valid_tls is not None and valid_lanes is not None and valid_edges is not None:
                    if t not in valid_tls and t not in valid_lanes and t not in valid_edges:
                        raise ValueError(f"UNKNOWN_EMERGENCY_TARGET:{t}")
                if cat == "signal_failure" and valid_tls is not None and valid_devices is not None:
                    if t not in valid_tls and t not in valid_devices:
                        raise ValueError(f"UNKNOWN_SIGNAL_TARGET:{t}")
            activate_s = float(ev.get("activate_s", 0.0))
            restore_s = ev.get("restore_s")
            if activate_s < 0:
                raise ValueError("INVALID_ACTIVATE_TIME")
            if restore_s is not None:
                restore_s = float(restore_s)
                if restore_s <= activate_s:
                    raise ValueError("RESTORE_BEFORE_ACTIVATE")
            speed_mps = ev.get("speed_mps")
            if speed_mps is not None:
                speed_mps = float(speed_mps)
                if not (0.1 <= speed_mps <= 33.33):
                    raise ValueError("INVALID_SPEED_CAP")
            extra_params: dict[str, Any] = {}
            if cat == "emergency_vehicle":
                vclasses = [str(c) for c in (ev.get("vehicle_classes") or ["emergency"]) if str(c).strip()]
                pmode = str(ev.get("priority_mode") or "GREEN_EXTENSION").upper()
                if pmode not in ("GREEN_EXTENSION", "REQUEST_ONLY"):
                    raise ValueError(f"INVALID_PRIORITY_MODE:{pmode}")
                extra_params = {"vehicle_classes": vclasses, "priority_mode": pmode}
            elif cat == "adverse_weather":
                wind = ev.get("wind_limit_mps")
                vis = ev.get("visibility_m")
                if wind is not None and not (0.0 <= float(wind) <= 45.0):
                    raise ValueError("INVALID_WIND_LIMIT")
                if vis is not None and not (5.0 <= float(vis) <= 20000.0):
                    raise ValueError("INVALID_VISIBILITY")
                extra_params = {
                    "wind_limit_mps": float(wind) if wind is not None else 12.0,
                    "visibility_m": float(vis) if vis is not None else 500.0,
                    "uav_grounded": bool(ev.get("uav_grounded", False)),
                }
            norm_events.append({
                "event_id": str(ev.get("event_id") or f"ev-{idx + 1}"),
                "name": str(ev.get("name") or cap["label_vi"]).strip()[:120],
                "category": cat,
                "targets": targets,
                "activate_s": activate_s,
                "restore_s": restore_s,
                "immediate": bool(ev.get("immediate", False)),
                "severity": str(ev.get("severity", "MEDIUM")).upper(),
                "speed_mps": speed_mps,
                "closed_classes": list(ev.get("closed_classes") or []),
                "note": str(ev.get("note", ""))[:300],
                **extra_params,
            })

        name = str(payload.get("name") or f"Kịch bản {map_key.upper()}").strip()[:120]
        if not name:
            raise ValueError("SCENARIO_NAME_REQUIRED")
        seed = int(payload.get("seed", 101))
        if not (0 <= seed <= 2147483647):
            raise ValueError("INVALID_SEED")

        doc = {
            "schema_version": 1,
            "scenario_id": str(payload.get("scenario_id") or f"usr-{map_key}-{uuid.uuid4().hex[:8]}"),
            "source": "USER",
            "name": name,
            "description": str(payload.get("description", "")).strip()[:400],
            "map_key": map_key,
            "native_revision": cmap["native_revision"],
            "profile": profile,
            "seed": seed,
            "optimizer_mode": opt_mode,
            "coordination_mode": coord_mode,
            "duration_s": duration_s,
            "events": norm_events,
        }
        doc["config_hash"] = compute_config_hash(doc)
        return doc

    def save(self, validated_doc: dict[str, Any]) -> dict[str, Any]:
        sid = validated_doc["scenario_id"]
        if validated_doc.get("source") == "BUILTIN":
            raise PermissionError("BUILTIN_SCENARIO_IMMUTABLE")
        p = self._path(sid)
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        existing = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
        out = {
            **validated_doc,
            "source": "USER",
            "created_at_utc": existing.get("created_at_utc", now) if existing else now,
            "updated_at_utc": now,
        }
        out["config_hash"] = compute_config_hash(out)
        p.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        return out

    def duplicate(self, scenario_id: str, new_name: str | None = None) -> dict[str, Any]:
        if scenario_id.startswith("builtin:"):
            raise PermissionError("BUILTIN_SCENARIO_IMMUTABLE")
        src = self.get(scenario_id)
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        new_id = f"usr-{src['map_key']}-{uuid.uuid4().hex[:8]}"
        dup = {
            **src,
            "scenario_id": new_id,
            "source": "USER",
            "name": (new_name or f"{src['name']} (Bản sao)")[:120],
            "created_at_utc": now,
            "updated_at_utc": now,
        }
        dup["config_hash"] = compute_config_hash(dup)
        self._path(new_id).write_text(json.dumps(dup, indent=2, ensure_ascii=False), encoding="utf-8")
        return dup

    def rename(self, scenario_id: str, new_name: str) -> dict[str, Any]:
        if scenario_id.startswith("builtin:"):
            raise PermissionError("BUILTIN_SCENARIO_IMMUTABLE")
        doc = self.get(scenario_id)
        if doc.get("source") == "BUILTIN":
            raise PermissionError("BUILTIN_SCENARIO_IMMUTABLE")
        nm = new_name.strip()[:120]
        if not nm:
            raise ValueError("SCENARIO_NAME_REQUIRED")
        doc["name"] = nm
        doc["updated_at_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
        self._path(scenario_id).write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
        return doc

    def delete(self, scenario_id: str) -> dict[str, Any]:
        if scenario_id.startswith("builtin:"):
            raise PermissionError("BUILTIN_SCENARIO_IMMUTABLE")
        p = self._path(scenario_id)
        if not p.is_file():
            raise KeyError(f"SCENARIO_NOT_FOUND:{scenario_id}")
        p.unlink()
        return {"status": "DELETED", "scenario_id": scenario_id}


SUPPORTED_OVERLAY_DEVICE_TYPES = frozenset({
    "FIXED_CAMERA",
    "TRAFFIC_SENSOR",
    "VARIABLE_MESSAGE_SIGN",
    "DIRECTIONAL_BOARD",
})


class OverlayDeviceStore:
    """Separate simulated infrastructure overlay store (never mutates protected maps/catalogs)."""

    def __init__(self, store_dir: Path) -> None:
        self.store_dir = Path(store_dir)
        self.store_dir.mkdir(parents=True, exist_ok=True)

    def _file(self, map_key: str) -> Path:
        mk = map_key.strip().lower()
        if mk not in ("m01", "m02", "m03", "m04"):
            raise ValueError(f"UNKNOWN_MAP:{mk}")
        return self.store_dir / f"{mk}_overlays.json"

    def list_devices(self, map_key: str) -> list[dict[str, Any]]:
        p = self._file(map_key)
        if not p.is_file():
            return []
        try:
            return list(json.loads(p.read_text(encoding="utf-8")).get("devices", []))
        except Exception:
            return []

    def add_device(self, map_key: str, native_revision: str, payload: dict[str, Any]) -> dict[str, Any]:
        dtype = str(payload.get("device_type", "")).strip().upper()
        if dtype not in SUPPORTED_OVERLAY_DEVICE_TYPES:
            raise ValueError(f"UNSUPPORTED_OVERLAY_DEVICE_TYPE:{dtype}")
        target_id = str(payload.get("target_id", "")).strip()
        if not target_id:
            raise ValueError("OVERLAY_TARGET_REQUIRED")
        geo = payload.get("geo")
        if not (isinstance(geo, (list, tuple)) and len(geo) >= 2):
            raise ValueError("OVERLAY_GEO_REQUIRED")
        rec = {
            "overlay_id": str(payload.get("overlay_id") or f"ovl-{map_key}-{uuid.uuid4().hex[:6]}"),
            "map_key": map_key.lower(),
            "native_revision": native_revision,
            "device_type": dtype,
            "label": str(payload.get("label") or f"{dtype} ({target_id})").strip()[:100],
            "target_id": target_id,
            "geo": [float(geo[0]), float(geo[1]), float(geo[2]) if len(geo) > 2 else 0.0],
            "provenance": "SIMULATED_OVERLAY_CONFIG_ONLY",
            "runtime_instantiated": False,
            "created_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        items = self.list_devices(map_key)
        items.append(rec)
        self._file(map_key).write_text(json.dumps({"schema_version": 1, "map_key": map_key, "devices": items}, indent=2, ensure_ascii=False), encoding="utf-8")
        return rec

    def delete_device(self, map_key: str, overlay_id: str) -> dict[str, Any]:
        items = self.list_devices(map_key)
        kept = [x for x in items if x.get("overlay_id") != overlay_id]
        if len(kept) == len(items):
            raise KeyError(f"OVERLAY_NOT_FOUND:{overlay_id}")
        self._file(map_key).write_text(json.dumps({"schema_version": 1, "map_key": map_key, "devices": kept}, indent=2, ensure_ascii=False), encoding="utf-8")
        return {"status": "DELETED", "overlay_id": overlay_id}
