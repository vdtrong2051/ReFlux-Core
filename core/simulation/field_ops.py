"""Run-scoped CSGT field tasks & incident reports (OC-06E.3 / OC-AUD-A).

Strictly distinguishes human field reports (`provenance="FIELD_REPORT"`) from authoritative
SUMO ground truth and sensor observations. Does NOT replace EventManager or TrafficOptimizerEngine.

Security properties (OC-AUD-A):
- Fail-closed scope normalization and authorization (`normalize_scope`, `scope_matches`).
- Distinguishes map-level scope (`m01`), intra-map operational area (`m01:corridor-001`),
  task ownership (`assigned_to`), and explicit supervisor capability (`is_supervisor`).
- Persists validated `scope` on every `FieldReport` (immutable after creation).
- Never defaults missing scope to `"m01"` and never trusts client-supplied actor identity.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import re
import time
from typing import Any
import uuid

KNOWN_MAPS = frozenset({"m01", "m02", "m03", "m04"})
_SCOPE_RE = re.compile(r"^(m0[1-4])(?::([a-z0-9][a-z0-9_.-]{0,63}))?$")

TASK_LIFECYCLE = ("ASSIGNED", "ACKNOWLEDGED", "IN_PROGRESS", "COMPLETED", "CANCELLED")
TASK_TRANSITIONS: dict[str, frozenset[str]] = {
    "ASSIGNED": frozenset({"ACKNOWLEDGED", "IN_PROGRESS", "CANCELLED"}),
    "ACKNOWLEDGED": frozenset({"IN_PROGRESS", "COMPLETED", "CANCELLED"}),
    "IN_PROGRESS": frozenset({"COMPLETED", "CANCELLED"}),
    "COMPLETED": frozenset(),
    "CANCELLED": frozenset(),
}
VALID_SEVERITIES = frozenset({"LOW", "MEDIUM", "HIGH", "CRITICAL"})
VALID_CONFIRM_ACTIONS = frozenset({"CONFIRM", "DISMISS"})


def normalize_scope(raw: str | None) -> str:
    """Validate and normalize a map or intra-map operational scope (e.g. `m01` or `m01:corridor-001`)."""
    if raw is None or not isinstance(raw, str):
        raise ValueError("INVALID_FIELD_SCOPE:MISSING")
    norm = raw.strip().lower()
    if not norm or norm == "*":
        raise ValueError(f"INVALID_FIELD_SCOPE:{raw!r}")
    if not _SCOPE_RE.match(norm):
        raise ValueError(f"INVALID_FIELD_SCOPE:{raw!r}")
    return norm


def scope_map_key(scope: str) -> str:
    return scope.split(":", 1)[0]


def scope_matches(actor_scope: str | None, item_scope: str | None, *, is_admin: bool = False) -> bool:
    """Fail-closed scope check supporting map-level and hierarchical intra-map areas."""
    if is_admin:
        return True
    if not actor_scope or not item_scope:
        return False
    try:
        norm_actor = normalize_scope(actor_scope)
        norm_item = normalize_scope(item_scope)
    except ValueError:
        return False
    return norm_item == norm_actor or norm_item.startswith(norm_actor + ":")


def _is_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


@dataclass
class FieldTask:
    task_id: str
    run_id: str | None
    map_revision: str | None
    title: str
    scope: str
    target: str
    assigned_to: str
    priority: str
    status: str
    created_by: str
    created_sim_s: float
    created_wall_ms: int
    updated_sim_s: float
    expires_at_s: float | None = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "run_id": self.run_id,
            "map_revision": self.map_revision,
            "title": self.title,
            "scope": self.scope,
            "target": self.target,
            "assigned_to": self.assigned_to,
            "priority": self.priority,
            "status": self.status,
            "created_by": self.created_by,
            "created_sim_s": round(self.created_sim_s, 3),
            "created_wall_ms": self.created_wall_ms,
            "updated_sim_s": round(self.updated_sim_s, 3),
            "expires_at_s": round(self.expires_at_s, 3) if self.expires_at_s is not None else None,
            "note": self.note,
            "provenance": "FIELD_TASK",
        }


@dataclass
class FieldReport:
    report_id: str
    run_id: str | None
    map_revision: str | None
    scope: str
    kind: str
    location: str
    description: str
    severity: str
    status: str  # SUBMITTED | CONFIRMED | DISMISSED
    submitted_by: str
    submitted_sim_s: float
    submitted_wall_ms: int
    updated_sim_s: float
    confirmed_by: str | None = None
    confirmed_sim_s: float | None = None
    lon: float | None = None
    lat: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_id": self.report_id,
            "run_id": self.run_id,
            "map_revision": self.map_revision,
            "scope": self.scope,
            "kind": self.kind,
            "location": self.location,
            "description": self.description,
            "severity": self.severity,
            "status": self.status,
            "submitted_by": self.submitted_by,
            "submitted_sim_s": round(self.submitted_sim_s, 3),
            "submitted_wall_ms": self.submitted_wall_ms,
            "updated_sim_s": round(self.updated_sim_s, 3),
            "confirmed_by": self.confirmed_by,
            "confirmed_sim_s": round(self.confirmed_sim_s, 3) if self.confirmed_sim_s is not None else None,
            "lon": self.lon,
            "lat": self.lat,
            "provenance": "FIELD_REPORT",
        }


class FieldOpsStore:
    """Bounded in-memory store bound strictly to the active run identity."""

    def __init__(self, max_items: int = 256) -> None:
        self._max = max_items
        self.run_id: str | None = None
        self.map_revision: str | None = None
        self.active_map_key: str | None = None
        self._tasks: dict[str, FieldTask] = {}
        self._task_order: deque[str] = deque(maxlen=max_items)
        self._reports: dict[str, FieldReport] = {}
        self._report_order: deque[str] = deque(maxlen=max_items)
        self._audit: deque[dict[str, Any]] = deque(maxlen=max_items)

    def bind_run(
        self,
        run_id: str | None,
        map_revision: str | None = None,
        *,
        map_key: str | None = None,
    ) -> None:
        norm_map = str(map_key).strip().lower() if map_key else None
        if norm_map and norm_map not in KNOWN_MAPS:
            norm_map = None
        if run_id != self.run_id or map_revision != self.map_revision:
            self.run_id = run_id
            self.map_revision = map_revision
            self.active_map_key = norm_map
            self._tasks.clear()
            self._task_order.clear()
            self._reports.clear()
            self._report_order.clear()
            self._audit.clear()
        elif norm_map is not None:
            self.active_map_key = norm_map

    def _log(
        self,
        sim_s: float,
        actor: str,
        action: str,
        target: str,
        status: str,
        *,
        scope: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self._audit.append({
            "source": "field_ops",
            "category": "field",
            "severity": "INFO" if status not in ("CANCELLED", "DISMISSED") else "WARN",
            "id": f"fld-{uuid.uuid4().hex[:8]}",
            "run_id": self.run_id,
            "at_s": round(sim_s, 3),
            "wall_ms": int(time.time() * 1000),
            "actor": actor,
            "scope": scope,
            "action": action,
            "target": target,
            "status": status,
            "detail": detail or {},
        })

    def _require_actor(self, actor: str | None) -> str:
        norm = str(actor or "").strip()
        if not norm:
            raise PermissionError("ACTOR_REQUIRED")
        return norm

    def _check_area(self, item_scope: str, actor_area: str | None, *, is_admin: bool) -> None:
        if is_admin:
            return
        if not actor_area or not str(actor_area).strip():
            raise PermissionError("MISSING_AREA_SCOPE")
        try:
            norm_actor = normalize_scope(actor_area)
        except ValueError as exc:
            raise PermissionError(f"INVALID_AREA_SCOPE:{actor_area}") from exc
        if not scope_matches(norm_actor, item_scope, is_admin=False):
            raise PermissionError(f"CROSS_AREA_FORBIDDEN:{norm_actor}!={item_scope}")

    def _resolve_write_scope(
        self,
        requested_scope: Any,
        actor_area: str | None,
        *,
        is_admin: bool,
    ) -> str:
        if requested_scope is not None and str(requested_scope).strip() != "":
            scope = normalize_scope(str(requested_scope))
        elif is_admin:
            if self.active_map_key:
                scope = normalize_scope(self.active_map_key)
            else:
                raise ValueError("FIELD_SCOPE_REQUIRED")
        else:
            if not actor_area or not str(actor_area).strip():
                raise PermissionError("MISSING_AREA_SCOPE")
            try:
                scope = normalize_scope(actor_area)
            except ValueError as exc:
                raise PermissionError(f"INVALID_AREA_SCOPE:{actor_area}") from exc

        self._check_area(scope, actor_area, is_admin=is_admin)
        if self.active_map_key and scope_map_key(scope) != self.active_map_key:
            raise PermissionError(f"CROSS_MAP_FORBIDDEN:{scope}!={self.active_map_key}")
        return scope

    def _can_read_task(
        self,
        task: FieldTask,
        *,
        actor: str | None,
        actor_area: str | None,
        is_admin: bool,
        is_supervisor: bool,
    ) -> bool:
        if is_admin:
            return True
        if not actor or not scope_matches(actor_area, task.scope, is_admin=False):
            return False
        if is_supervisor:
            return True
        return task.assigned_to == actor

    def _can_read_report(
        self,
        rep: FieldReport,
        *,
        actor: str | None,
        actor_area: str | None,
        is_admin: bool,
        is_supervisor: bool,
    ) -> bool:
        if is_admin:
            return True
        if not actor or not scope_matches(actor_area, rep.scope, is_admin=False):
            return False
        if is_supervisor:
            return True
        return rep.submitted_by == actor

    def create_task(
        self,
        payload: dict[str, Any],
        *,
        actor: str,
        sim_s: float,
        actor_area: str | None = None,
        is_admin: bool = False,
        is_supervisor: bool = False,
    ) -> dict[str, Any]:
        auth_actor = self._require_actor(actor)
        if not isinstance(payload, dict):
            raise ValueError("INVALID_PAYLOAD")
        title = str(payload.get("title") or "").strip()[:120]
        if not title:
            raise ValueError("TASK_TITLE_REQUIRED")
        prio = str(payload.get("priority") or "MEDIUM").upper()
        if prio not in VALID_SEVERITIES:
            prio = "MEDIUM"
        scope = self._resolve_write_scope(payload.get("scope"), actor_area, is_admin=is_admin)
        tid = str(payload.get("task_id") or f"tsk-{uuid.uuid4().hex[:8]}")[:64]
        if tid in self._tasks:
            raise ValueError("DUPLICATE_TASK_ID")
        exp_raw = payload.get("expires_at_s")
        exp_s: float | None = None
        if exp_raw is not None:
            if not _is_finite_number(exp_raw):
                raise ValueError("INVALID_EXPIRES_AT_S")
            exp_s = float(exp_raw)
            if exp_s < sim_s:
                raise ValueError("TASK_ALREADY_EXPIRED")
        # Only ADMIN or explicit same-area supervisor may assign to another officer.
        if is_admin or is_supervisor:
            assigned_to = str(payload.get("assigned_to") or auth_actor).strip()[:80] or auth_actor
        else:
            assigned_to = auth_actor
        now_ms = int(time.time() * 1000)
        task = FieldTask(
            task_id=tid,
            run_id=self.run_id,
            map_revision=self.map_revision,
            title=title,
            scope=scope,
            target=str(payload.get("target") or "—").strip()[:120],
            assigned_to=assigned_to,
            priority=prio,
            status="ASSIGNED",
            created_by=auth_actor,
            created_sim_s=sim_s,
            created_wall_ms=now_ms,
            updated_sim_s=sim_s,
            expires_at_s=exp_s,
            note=str(payload.get("note") or "")[:300],
        )
        if len(self._task_order) >= self._max:
            old = self._task_order.popleft()
            self._tasks.pop(old, None)
        self._tasks[tid] = task
        self._task_order.append(tid)
        self._log(
            sim_s,
            auth_actor,
            "FIELD_TASK_CREATED",
            tid,
            "ASSIGNED",
            scope=scope,
            detail={"title": title, "scope": scope, "target": task.target, "assigned_to": assigned_to},
        )
        return task.to_dict()

    def update_task_status(
        self,
        task_id: str,
        new_status: str,
        *,
        actor: str,
        sim_s: float,
        note: str = "",
        actor_area: str | None = None,
        is_admin: bool = False,
        is_supervisor: bool = False,
    ) -> dict[str, Any]:
        auth_actor = self._require_actor(actor)
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError("UNKNOWN_TASK")
        self._check_area(task.scope, actor_area, is_admin=is_admin)
        if not is_admin and not is_supervisor and task.assigned_to != auth_actor:
            raise PermissionError(f"TASK_NOT_ASSIGNED_TO_ACTOR:{auth_actor}")
        if task.expires_at_s is not None and sim_s > task.expires_at_s:
            raise ValueError(f"TASK_EXPIRED:{sim_s:.1f}>{task.expires_at_s:.1f}")
        st = str(new_status or "").upper()
        if st not in TASK_TRANSITIONS.get(task.status, frozenset()):
            raise ValueError(f"INVALID_TASK_TRANSITION:{task.status}->{st}")
        task.status = st
        task.updated_sim_s = sim_s
        if note:
            task.note = str(note)[:300]
        self._log(sim_s, auth_actor, "FIELD_TASK_STATUS", task_id, st, scope=task.scope, detail={"note": task.note})
        return task.to_dict()

    def submit_report(
        self,
        payload: dict[str, Any],
        *,
        actor: str,
        sim_s: float,
        actor_area: str | None = None,
        is_admin: bool = False,
    ) -> dict[str, Any]:
        auth_actor = self._require_actor(actor)
        if not isinstance(payload, dict):
            raise ValueError("INVALID_PAYLOAD")
        loc = str(payload.get("location") or "").strip()[:120]
        desc = str(payload.get("description") or "").strip()[:400]
        if not loc or not desc:
            raise ValueError("REPORT_LOCATION_AND_DESCRIPTION_REQUIRED")
        scope = self._resolve_write_scope(payload.get("scope"), actor_area, is_admin=is_admin)
        sev = str(payload.get("severity") or "MEDIUM").upper()
        if sev not in VALID_SEVERITIES:
            sev = "MEDIUM"
        lon = payload.get("lon")
        lat = payload.get("lat")
        if lon is not None and (not _is_finite_number(lon) or not (-180.0 <= float(lon) <= 180.0)):
            raise ValueError("INVALID_LON")
        if lat is not None and (not _is_finite_number(lat) or not (-90.0 <= float(lat) <= 90.0)):
            raise ValueError("INVALID_LAT")
        rid = f"frp-{uuid.uuid4().hex[:8]}"
        rep = FieldReport(
            report_id=rid,
            run_id=self.run_id,
            map_revision=self.map_revision,
            scope=scope,
            kind=str(payload.get("kind") or "INCIDENT").upper()[:40],
            location=loc,
            description=desc,
            severity=sev,
            status="SUBMITTED",
            submitted_by=auth_actor,
            submitted_sim_s=sim_s,
            submitted_wall_ms=int(time.time() * 1000),
            updated_sim_s=sim_s,
            lon=float(lon) if lon is not None else None,
            lat=float(lat) if lat is not None else None,
        )
        if len(self._report_order) >= self._max:
            old = self._report_order.popleft()
            self._reports.pop(old, None)
        self._reports[rid] = rep
        self._report_order.append(rid)
        self._log(
            sim_s,
            auth_actor,
            "FIELD_REPORT_SUBMITTED",
            rid,
            "SUBMITTED",
            scope=scope,
            detail={"kind": rep.kind, "location": loc, "scope": scope, "severity": sev},
        )
        return rep.to_dict()

    def confirm_report(
        self,
        report_id: str,
        action: str,
        *,
        actor: str,
        sim_s: float,
        actor_area: str | None = None,
        is_admin: bool = False,
        is_supervisor: bool = False,
    ) -> dict[str, Any]:
        auth_actor = self._require_actor(actor)
        rep = self._reports.get(report_id)
        if rep is None:
            raise KeyError("UNKNOWN_REPORT")
        self._check_area(rep.scope, actor_area, is_admin=is_admin)
        if not is_admin and not is_supervisor:
            raise PermissionError("SUPERVISOR_REQUIRED")
        norm_action = str(action or "").strip().upper()
        if norm_action not in VALID_CONFIRM_ACTIONS:
            raise ValueError(f"INVALID_REPORT_ACTION:{action}")
        target = "CONFIRMED" if norm_action == "CONFIRM" else "DISMISSED"
        if rep.status != "SUBMITTED":
            raise ValueError(f"REPORT_ALREADY_{rep.status}")
        rep.status = target
        rep.confirmed_by = auth_actor
        rep.confirmed_sim_s = sim_s
        rep.updated_sim_s = sim_s
        self._log(
            sim_s,
            auth_actor,
            "FIELD_REPORT_CONFIRMED" if target == "CONFIRMED" else "FIELD_REPORT_DISMISSED",
            report_id,
            target,
            scope=rep.scope,
        )
        return rep.to_dict()

    def get_task(
        self,
        task_id: str,
        *,
        actor: str | None = None,
        actor_area: str | None = None,
        is_admin: bool = False,
        is_supervisor: bool = False,
    ) -> dict[str, Any]:
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError("UNKNOWN_TASK")
        if not self._can_read_task(task, actor=actor, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor):
            raise PermissionError("CROSS_AREA_OR_OWNER_FORBIDDEN")
        return task.to_dict()

    def get_report(
        self,
        report_id: str,
        *,
        actor: str | None = None,
        actor_area: str | None = None,
        is_admin: bool = False,
        is_supervisor: bool = False,
    ) -> dict[str, Any]:
        rep = self._reports.get(report_id)
        if rep is None:
            raise KeyError("UNKNOWN_REPORT")
        if not self._can_read_report(rep, actor=actor, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor):
            raise PermissionError("CROSS_AREA_OR_OWNER_FORBIDDEN")
        return rep.to_dict()

    def tasks_list(
        self,
        *,
        actor: str | None = None,
        actor_area: str | None = None,
        is_admin: bool = False,
        is_supervisor: bool = False,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for k in reversed(self._task_order):
            t = self._tasks.get(k)
            if t is not None and self._can_read_task(
                t, actor=actor, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor
            ):
                out.append(t.to_dict())
        return out

    def reports_list(
        self,
        *,
        actor: str | None = None,
        actor_area: str | None = None,
        is_admin: bool = False,
        is_supervisor: bool = False,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for k in reversed(self._report_order):
            r = self._reports.get(k)
            if r is not None and self._can_read_report(
                r, actor=actor, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor
            ):
                out.append(r.to_dict())
        return out

    def audit_list(
        self,
        limit: int = 100,
        *,
        actor: str | None = None,
        actor_area: str | None = None,
        is_admin: bool = False,
        is_supervisor: bool = False,
    ) -> list[dict[str, Any]]:
        cap = max(1, min(256, limit))
        out: list[dict[str, Any]] = []
        for item in reversed(self._audit):
            if not is_admin:
                if not actor or not scope_matches(actor_area, item.get("scope"), is_admin=False):
                    continue
                if not is_supervisor and item.get("actor") != actor:
                    continue
            out.append(item)
            if len(out) >= cap:
                break
        return out

    def summary(
        self,
        *,
        actor: str | None = None,
        actor_area: str | None = None,
        is_admin: bool = False,
        is_supervisor: bool = False,
    ) -> dict[str, Any]:
        tasks = [
            t for t in self._tasks.values()
            if self._can_read_task(t, actor=actor, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor)
        ]
        reports = [
            r for r in self._reports.values()
            if self._can_read_report(r, actor=actor, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor)
        ]
        return {
            "run_id": self.run_id,
            "map_revision": self.map_revision,
            "tasks_total": len(tasks),
            "tasks_active": sum(1 for t in tasks if t.status in ("ASSIGNED", "ACKNOWLEDGED", "IN_PROGRESS")),
            "tasks_completed": sum(1 for t in tasks if t.status == "COMPLETED"),
            "reports_total": len(reports),
            "reports_submitted": sum(1 for r in reports if r.status == "SUBMITTED"),
            "reports_confirmed": sum(1 for r in reports if r.status == "CONFIRMED"),
        }
