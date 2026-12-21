"""Run-scoped Operational Event Manager on the single authoritative simulation clock (OC-06D).

Lifecycle: DRAFT -> SCHEDULED -> ACTIVE -> RESTORING -> RESTORED (plus CANCELLED, REJECTED, FAILED).
Overlapping restrictions on the same lane are tracked via an active restriction ledger so
restoring Event A never removes Event B's still-active closure or speed cap.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any
import uuid

from .scenario_studio import EVENT_CAPABILITY_MATRIX

VALID_STATES = (
    "DRAFT",
    "SCHEDULED",
    "ACTIVE",
    "RESTORING",
    "RESTORED",
    "CANCELLED",
    "REJECTED",
    "FAILED",
)


@dataclass
class ManagedEvent:
    event_id: str
    run_id: str | None
    name: str
    category: str
    targets: list[str]
    activate_s: float
    restore_s: float | None
    immediate: bool = False
    severity: str = "MEDIUM"
    speed_mps: float | None = None
    closed_classes: list[str] = field(default_factory=list)
    note: str = ""
    extra_params: dict[str, Any] = field(default_factory=dict)
    status: str = "DRAFT"
    support_level: str = "SUPPORTED"
    reason: str = ""
    readback: dict[str, Any] = field(default_factory=dict)
    created_sim_s: float = 0.0
    activated_sim_s: float | None = None
    restored_sim_s: float | None = None
    actor: str = "operator"

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "run_id": self.run_id,
            "name": self.name,
            "category": self.category,
            "targets": list(self.targets),
            "activate_s": self.activate_s,
            "restore_s": self.restore_s,
            "immediate": self.immediate,
            "severity": self.severity,
            "speed_mps": self.speed_mps,
            "closed_classes": list(self.closed_classes),
            "note": self.note,
            "extra_params": dict(self.extra_params),
            "status": self.status,
            "support_level": self.support_level,
            "reason": self.reason,
            "readback": dict(self.readback),
            "created_sim_s": self.created_sim_s,
            "activated_sim_s": self.activated_sim_s,
            "restored_sim_s": self.restored_sim_s,
            "actor": self.actor,
        }


class OperationalEventManager:
    """Executes scheduled & immediate events directly through TraCI & existing runtime objects."""

    def __init__(self) -> None:
        self.run_id: str | None = None
        self.events: dict[str, ManagedEvent] = {}
        self.audit: list[dict[str, Any]] = []
        # Baseline original lane state captured BEFORE the first active event touches a lane
        self._lane_baseline: dict[str, dict[str, Any]] = {}
        # Active restriction contributors per lane_id: {event_id: {"speed_mps": ..., "closed_classes": set}}
        self._lane_active: dict[str, dict[str, dict[str, Any]]] = {}
        # Original device states saved before failure injection
        self._device_baseline: dict[str, tuple[str, str]] = {}
        # Weather operational constraint marker (explicitly simulated assumption)
        self.weather_constraints: dict[str, dict[str, Any]] = {}

    def bind_run(self, run_id: str | None) -> None:
        self.run_id = run_id
        self.events.clear()
        self.audit.clear()
        self._lane_baseline.clear()
        self._lane_active.clear()
        self._device_baseline.clear()
        self.weather_constraints.clear()

    def _record_audit(
        self,
        ev: ManagedEvent,
        action: str,
        sim_s: float,
        detail: str = "",
        *,
        previous_state: str | None = None,
        execution_result: str | None = None,
        failure_reason: str | None = None,
    ) -> None:
        self.audit.append({
            "run_id": self.run_id,
            "event_id": ev.event_id,
            "name": ev.name,
            "category": ev.category,
            "targets": list(ev.targets),
            "action": action,
            "previous_state": previous_state,
            "status": ev.status,
            "execution_result": execution_result or ev.status,
            "readback": dict(ev.readback),
            "failure_reason": failure_reason or (ev.reason if ev.status == "FAILED" else ""),
            "sim_s": round(float(sim_s), 2),
            "actor": ev.actor,
            "detail": detail,
        })
        if len(self.audit) > 500:
            self.audit = self.audit[-500:]

    def _resolve_lanes(self, targets: list[str], conn: Any) -> list[str]:
        if conn is None:
            return list(targets)
        all_lanes = set(conn.lane.getIDList())
        resolved: list[str] = []
        for t in targets:
            if t in all_lanes:
                resolved.append(t)
            else:
                # Edge ID -> expand to all lanes of that edge
                matched = sorted(lid for lid in all_lanes if lid.rsplit("_", 1)[0] == t)
                if not matched:
                    raise ValueError(f"UNKNOWN_TRACI_TARGET:{t}")
                resolved.extend(matched)
        return sorted(set(resolved))

    def _recompute_lane(self, lane_id: str, conn: Any) -> dict[str, Any]:
        """Re-apply combined active restrictions on `lane_id` (or restore baseline if none remain)."""
        base = self._lane_baseline.get(lane_id)
        if base is None:
            return {}
        active_map = self._lane_active.get(lane_id, {})
        lane = conn.lane

        # Combined speed cap = minimum of active caps (else original max speed)
        caps = [float(r["speed_mps"]) for r in active_map.values() if r.get("speed_mps") is not None]
        target_speed = min(caps) if caps else float(base["max_speed"])
        lane.setMaxSpeed(lane_id, target_speed)

        # Combined closed classes = union of active closures
        closed_union: set[str] = set()
        for r in active_map.values():
            closed_union.update(r.get("closed_classes") or set())

        orig_allowed = set(base["allowed"])
        orig_denied = set(base["disallowed"])
        if not closed_union:
            if orig_allowed:
                lane.setAllowed(lane_id, sorted(orig_allowed))
            else:
                lane.setDisallowed(lane_id, sorted(orig_denied))
        elif orig_allowed:
            kept = sorted(orig_allowed - closed_union)
            if kept:
                lane.setAllowed(lane_id, kept)
            else:
                lane.setDisallowed(lane_id, sorted(orig_denied | closed_union))
        else:
            lane.setDisallowed(lane_id, sorted(orig_denied | closed_union))

        rb_speed = round(float(lane.getMaxSpeed(lane_id)), 3)
        rb_allowed = sorted(lane.getAllowed(lane_id))
        rb_disallowed = sorted(lane.getDisallowed(lane_id))
        if abs(rb_speed - target_speed) > 0.05:
            raise RuntimeError(f"SPEED_READBACK_MISMATCH:{lane_id}:{rb_speed}!={target_speed}")
        if not active_map:
            self._lane_baseline.pop(lane_id, None)
            self._lane_active.pop(lane_id, None)
        return {
            "lane_id": lane_id,
            "max_speed_mps": rb_speed,
            "allowed": rb_allowed,
            "disallowed": rb_disallowed,
            "remaining_active_events": sorted(active_map.keys()),
        }

    def submit(
        self,
        payload: dict[str, Any],
        *,
        sim_s: float,
        actor: str = "operator",
        engine: Any = None,
        infrastructure: Any = None,
        optimizer: Any = None,
    ) -> dict[str, Any]:
        cat = str(payload.get("category", "")).strip().lower()
        if cat not in EVENT_CAPABILITY_MATRIX:
            raise ValueError(f"UNKNOWN_EVENT_CATEGORY:{cat}")
        cap = EVENT_CAPABILITY_MATRIX[cat]
        targets = [str(t).strip() for t in (payload.get("targets") or []) if str(t).strip()]
        if cap["requires_targets"] and not targets:
            raise ValueError(f"EVENT_TARGETS_REQUIRED:{cat}")

        immediate = bool(payload.get("immediate", False))
        activate_s = float(sim_s if immediate else payload.get("activate_s", sim_s))
        restore_s = payload.get("restore_s")
        if restore_s is not None:
            restore_s = float(restore_s)
            if restore_s <= activate_s:
                raise ValueError("RESTORE_BEFORE_ACTIVATE")

        speed_mps = payload.get("speed_mps")
        if speed_mps is not None:
            speed_mps = float(speed_mps)
            if not (0.1 <= speed_mps <= 33.33):
                raise ValueError("INVALID_SPEED_CAP")

        extra_params: dict[str, Any] = {}
        if cat == "emergency_vehicle":
            extra_params = {
                "vehicle_classes": [str(c) for c in (payload.get("vehicle_classes") or ["emergency"]) if str(c).strip()],
                "priority_mode": str(payload.get("priority_mode") or "GREEN_EXTENSION").upper(),
            }
        elif cat == "adverse_weather":
            extra_params = {
                "wind_limit_mps": float(payload.get("wind_limit_mps", 12.0)),
                "visibility_m": float(payload.get("visibility_m", 500.0)),
                "uav_grounded": bool(payload.get("uav_grounded", False)),
            }

        eid = str(payload.get("event_id") or f"evt-{uuid.uuid4().hex[:8]}")
        ev = ManagedEvent(
            event_id=eid,
            run_id=self.run_id,
            name=str(payload.get("name") or cap["label_vi"]).strip()[:120],
            category=cat,
            targets=targets,
            activate_s=activate_s,
            restore_s=restore_s,
            immediate=immediate,
            severity=str(payload.get("severity", "MEDIUM")).upper(),
            speed_mps=speed_mps,
            closed_classes=[str(c) for c in (payload.get("closed_classes") or [])],
            note=str(payload.get("note", ""))[:300],
            extra_params=extra_params,
            status="SCHEDULED",
            support_level=cap["support"],
            created_sim_s=float(sim_s),
            actor=actor,
        )
        self.events[eid] = ev
        self._record_audit(ev, "SCHEDULED", sim_s, f"targets={targets}", previous_state="DRAFT")

        if immediate or activate_s <= sim_s:
            self._activate(ev, sim_s=sim_s, engine=engine, infrastructure=infrastructure, optimizer=optimizer)
        return ev.to_dict()

    def _activate(
        self,
        ev: ManagedEvent,
        *,
        sim_s: float,
        engine: Any = None,
        infrastructure: Any = None,
        optimizer: Any = None,
    ) -> None:
        conn = getattr(engine, "conn", None) if engine is not None else None
        try:
            if ev.category in ("construction", "traffic_incident", "flooding", "special_event"):
                if conn is None:
                    raise RuntimeError("NO_TRACI_CONNECTION")
                lanes = self._resolve_lanes(ev.targets, conn)
                readbacks = []
                for lid in lanes:
                    if lid not in self._lane_baseline:
                        self._lane_baseline[lid] = {
                            "max_speed": float(conn.lane.getMaxSpeed(lid)),
                            "allowed": tuple(conn.lane.getAllowed(lid)),
                            "disallowed": tuple(conn.lane.getDisallowed(lid)),
                        }
                    default_cap = ev.speed_mps
                    if default_cap is None and ev.category in ("traffic_incident", "flooding"):
                        default_cap = 3.0 if ev.category == "traffic_incident" else 1.5
                    self._lane_active.setdefault(lid, {})[ev.event_id] = {
                        "speed_mps": default_cap,
                        "closed_classes": set(ev.closed_classes),
                    }
                    readbacks.append(self._recompute_lane(lid, conn))
                ev.status = "ACTIVE"
                ev.activated_sim_s = float(sim_s)
                ev.readback = {"lanes": readbacks}
                self._record_audit(ev, "ACTIVATED", sim_s, f"{len(lanes)} lanes restricted")
            elif ev.category == "camera_failure":
                if infrastructure is None:
                    raise RuntimeError("NO_INFRASTRUCTURE_RUNTIME")
                updated = []
                for did in ev.targets:
                    rec = infrastructure.registry.get(did)
                    if rec is None:
                        raise ValueError(f"UNKNOWN_DEVICE:{did}")
                    if did not in self._device_baseline:
                        self._device_baseline[did] = (str(rec.connectivity_state), rec.health)
                    if hasattr(infrastructure, "obs_engine") and did in infrastructure.obs_engine.specs:
                        infrastructure.set_sensor_fault(did, "OFFLINE")
                    else:
                        rec.connectivity_state = "OFFLINE"
                    rec.health = replace(
                        rec.health,
                        link_state="OFFLINE",
                        hardware_state="FAULT",
                        observation_state="UNAVAILABLE",
                        reason=f"EVENT:{ev.event_id}",
                    )
                    updated.append(did)
                ev.status = "ACTIVE"
                ev.activated_sim_s = float(sim_s)
                ev.readback = {"offline_devices": updated}
                self._record_audit(ev, "ACTIVATED", sim_s, f"offline={updated}")
            elif ev.category == "communication_failure":
                if infrastructure is not None and getattr(infrastructure, "coordinator", None) is not None:
                    infrastructure.coordinator.set_ioc_available(False, int(sim_s * 1000), reason=ev.event_id)
                ev.status = "ACTIVE"
                ev.activated_sim_s = float(sim_s)
                ev.readback = {"ioc_available": False, "fallback": "LOCAL_AUTONOMOUS"}
                self._record_audit(ev, "ACTIVATED", sim_s, "IOC communication failure injected")
            elif ev.category == "signal_failure":
                if optimizer is not None and hasattr(optimizer, "_trigger_fallback"):
                    optimizer._trigger_fallback("SIMULATED_SIGNAL_FAILURE", float(sim_s), scope="SIGNAL_CONTROL")
                ev.status = "ACTIVE"
                ev.activated_sim_s = float(sim_s)
                ev.readback = {"signal_fallback": "SAFE_DEFAULT_FIXED_TIME"}
                self._record_audit(ev, "ACTIVATED", sim_s, "Signal safe fallback activated")
            elif ev.category == "emergency_vehicle":
                if infrastructure is None or conn is None:
                    raise RuntimeError("NO_SIGNAL_EXECUTOR_OR_TRACI")
                tls_target = ev.targets[0]
                all_tls = set(conn.trafficlight.getIDList())
                all_lanes = set(conn.lane.getIDList())
                all_edges = {lid.rsplit("_", 1)[0] for lid in all_lanes}
                if tls_target not in all_tls and tls_target not in all_lanes and tls_target not in all_edges:
                    raise ValueError(f"UNKNOWN_EMERGENCY_TARGET:{tls_target}")
                ev.status = "ACTIVE"
                ev.activated_sim_s = float(sim_s)
                ev.readback = {
                    "priority_request": tls_target,
                    "target_kind": "tls" if tls_target in all_tls else ("lane" if tls_target in all_lanes else "edge"),
                    "vehicle_classes": ev.extra_params.get("vehicle_classes", ["emergency"]),
                    "priority_mode": ev.extra_params.get("priority_mode", "GREEN_EXTENSION"),
                    "support_level": "PARTIAL",
                    "note": "Yêu cầu ưu tiên hợp lệ qua cơ chế an toàn đèn tín hiệu; cơ chế chiếm quyền pha hoàn chỉnh đang được hoàn thiện.",
                }
                self._record_audit(ev, "ACTIVATED", sim_s, f"emergency priority request {tls_target}", previous_state="SCHEDULED")
            elif ev.category == "adverse_weather":
                constraint = {
                    "severity": ev.severity,
                    "targets": list(ev.targets),
                    "wind_limit_mps": ev.extra_params.get("wind_limit_mps", 12.0),
                    "visibility_m": ev.extra_params.get("visibility_m", 500.0),
                    "uav_grounded": bool(ev.extra_params.get("uav_grounded", False)),
                    "note": "SIMULATED_ASSUMPTION_NOT_MEASURED",
                }
                self.weather_constraints[ev.event_id] = constraint
                ev.status = "ACTIVE"
                ev.activated_sim_s = float(sim_s)
                ev.readback = {
                    "weather_constraint": constraint,
                    "provenance": "SIMULATED_ASSUMPTION_NOT_MEASURED",
                    "support_level": "PARTIAL",
                }
                self._record_audit(ev, "ACTIVATED", sim_s, f"weather={ev.severity}", previous_state="SCHEDULED")
        except Exception as exc:
            ev.status = "FAILED"
            ev.reason = str(exc)
            self._record_audit(ev, "FAILED", sim_s, str(exc))

    def restore(
        self,
        event_id: str,
        *,
        sim_s: float,
        engine: Any = None,
        infrastructure: Any = None,
        optimizer: Any = None,
    ) -> dict[str, Any]:
        ev = self.events.get(event_id)
        if ev is None:
            raise KeyError(f"EVENT_NOT_FOUND:{event_id}")
        if ev.status == "SCHEDULED":
            ev.status = "CANCELLED"
            ev.restored_sim_s = float(sim_s)
            self._record_audit(ev, "CANCELLED", sim_s, "cancelled before activation")
            return ev.to_dict()
        if ev.status != "ACTIVE":
            raise ValueError(f"EVENT_NOT_RESTORABLE:{ev.status}")

        ev.status = "RESTORING"
        conn = getattr(engine, "conn", None) if engine is not None else None
        try:
            if ev.category in ("construction", "traffic_incident", "flooding", "special_event"):
                if conn is None:
                    raise RuntimeError("NO_TRACI_CONNECTION")
                readbacks = []
                for lid in list(self._lane_active.keys()):
                    if ev.event_id in self._lane_active[lid]:
                        self._lane_active[lid].pop(ev.event_id, None)
                        readbacks.append(self._recompute_lane(lid, conn))
                ev.readback = {"restored_lanes": readbacks}
            elif ev.category == "camera_failure" and infrastructure is not None:
                for did in ev.targets:
                    rec = infrastructure.registry.get(did)
                    if rec is not None:
                        if hasattr(infrastructure, "obs_engine") and did in infrastructure.obs_engine.specs:
                            infrastructure.set_sensor_fault(did, None)
                        prev = self._device_baseline.pop(did, None)
                        if prev is not None:
                            rec.connectivity_state, rec.health = prev
                        else:
                            rec.connectivity_state = "ONLINE"
                ev.readback = {"restored_devices": list(ev.targets)}
            elif ev.category == "communication_failure":
                if infrastructure is not None and getattr(infrastructure, "coordinator", None) is not None:
                    infrastructure.coordinator.set_ioc_available(True, int(sim_s * 1000), reason=f"restore:{ev.event_id}")
                ev.readback = {"ioc_available": True}
            elif ev.category == "signal_failure":
                if optimizer is not None and hasattr(optimizer, "_clear_fallback"):
                    optimizer._clear_fallback(float(sim_s))
                ev.readback = {"signal_fallback": "CLEARED"}
            elif ev.category == "adverse_weather":
                self.weather_constraints.pop(ev.event_id, None)
                ev.readback = {"weather_constraint": "CLEARED"}
            ev.status = "RESTORED"
            ev.restored_sim_s = float(sim_s)
            self._record_audit(ev, "RESTORED", sim_s, "restored cleanly")
        except Exception as exc:
            ev.status = "FAILED"
            ev.reason = str(exc)
            self._record_audit(ev, "RESTORE_FAILED", sim_s, str(exc))
        return ev.to_dict()

    def step(self, sim_s: float, *, engine: Any = None, infrastructure: Any = None, optimizer: Any = None) -> None:
        for ev in list(self.events.values()):
            if ev.status == "SCHEDULED" and sim_s >= ev.activate_s:
                self._activate(ev, sim_s=sim_s, engine=engine, infrastructure=infrastructure, optimizer=optimizer)
            elif ev.status == "ACTIVE" and ev.restore_s is not None and sim_s >= ev.restore_s:
                self.restore(ev.event_id, sim_s=sim_s, engine=engine, infrastructure=infrastructure, optimizer=optimizer)

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "run_id": self.run_id,
            "active_count": sum(1 for e in self.events.values() if e.status == "ACTIVE"),
            "scheduled_count": sum(1 for e in self.events.values() if e.status == "SCHEDULED"),
            "events": [e.to_dict() for e in self.events.values()],
            "weather_constraints": dict(self.weather_constraints),
            "audit": list(self.audit[-100:]),
        }
