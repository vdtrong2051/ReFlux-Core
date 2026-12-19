"""Run-scoped CSGT field tasks & incident reports (OC-06E.3).

Strictly distinguishes human field reports (`provenance="FIELD_REPORT"`) from authoritative
SUMO ground truth and sensor observations. Does NOT replace EventManager or TrafficOptimizerEngine.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import time
from typing import Any
import uuid

TASK_LIFECYCLE = ("ASSIGNED", "ACKNOWLEDGED", "IN_PROGRESS", "COMPLETED", "CANCELLED")
TASK_TRANSITIONS: dict[str, frozenset[str]] = {
    "ASSIGNED": frozenset({"ACKNOWLEDGED", "IN_PROGRESS", "CANCELLED"}),
    "ACKNOWLEDGED": frozenset({"IN_PROGRESS", "COMPLETED", "CANCELLED"}),
    "IN_PROGRESS": frozenset({"COMPLETED", "CANCELLED"}),
    "COMPLETED": frozenset(),
    "CANCELLED": frozenset(),
}
VALID_SEVERITIES = frozenset({"LOW", "MEDIUM", "HIGH", "CRITICAL"})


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
    kind: str
    location: str
    description: str
    severity: str
    status: str  # SUBMITTED | CONFIRMED | DISMISSED
    submitted_by: str
    submitted_sim_s: float
    submitted_wall_ms: int
    confirmed_by: str | None = None
    confirmed_sim_s: float | None = None
    lon: float | None = None
    lat: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_id": self.report_id,
            "run_id": self.run_id,
            "map_revision": self.map_revision,
            "kind": self.kind,
            "location": self.location,
            "description": self.description,
            "severity": self.severity,
            "status": self.status,
            "submitted_by": self.submitted_by,
            "submitted_sim_s": round(self.submitted_sim_s, 3),
            "submitted_wall_ms": self.submitted_wall_ms,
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
        self._tasks: dict[str, FieldTask] = {}
        self._task_order: deque[str] = deque(maxlen=max_items)
        self._reports: dict[str, FieldReport] = {}
        self._report_order: deque[str] = deque(maxlen=max_items)
        self._audit: deque[dict[str, Any]] = deque(maxlen=max_items)

    def bind_run(self, run_id: str | None, map_revision: str | None = None) -> None:
        if run_id != self.run_id or map_revision != self.map_revision:
            self.run_id = run_id
            self.map_revision = map_revision
            self._tasks.clear()
            self._task_order.clear()
            self._reports.clear()
            self._report_order.clear()
            self._audit.clear()

    def _log(self, sim_s: float, actor: str, action: str, target: str, status: str, detail: dict[str, Any] | None = None) -> None:
        self._audit.append({
            "source": "field_ops",
            "category": "field",
            "severity": "INFO" if status not in ("CANCELLED", "DISMISSED") else "WARN",
            "id": f"fld-{uuid.uuid4().hex[:8]}",
            "run_id": self.run_id,
            "at_s": round(sim_s, 3),
            "wall_ms": int(time.time() * 1000),
            "actor": actor,
            "action": action,
            "target": target,
            "status": status,
            "detail": detail or {},
        })

    def _check_area(self, item_scope: str, actor_area: str | None, *, is_admin: bool) -> None:
        if is_admin or not actor_area or actor_area == "*":
            return
        norm_actor = actor_area.strip().lower()
        norm_item = (item_scope or "").strip().lower()
        if not norm_item or (norm_item != norm_actor and not norm_item.startswith(norm_actor + ":")):
            raise PermissionError(f"CROSS_AREA_FORBIDDEN:{actor_area}!={item_scope}")

    def create_task(
        self,
        payload: dict[str, Any],
        *,
        actor: str,
        sim_s: float,
        actor_area: str | None = None,
        is_admin: bool = False,
    ) -> dict[str, Any]:
        title = str(payload.get("title") or "").strip()[:120]
        if not title:
            raise ValueError("TASK_TITLE_REQUIRED")
        prio = str(payload.get("priority") or "MEDIUM").upper()
        if prio not in VALID_SEVERITIES:
            prio = "MEDIUM"
        scope = str(payload.get("scope") or actor_area or "m01").strip()[:80]
        self._check_area(scope, actor_area, is_admin=is_admin)
        tid = str(payload.get("task_id") or f"tsk-{uuid.uuid4().hex[:8]}")[:64]
        if tid in self._tasks:
            raise ValueError("DUPLICATE_TASK_ID")
        exp_raw = payload.get("expires_at_s")
        exp_s: float | None = None
        if exp_raw is not None:
            exp_s = float(exp_raw)
            if exp_s < sim_s:
                raise ValueError("TASK_ALREADY_EXPIRED")
        # Non-admin actors cannot forge assignment to another area; default assignee is authenticated actor.
        assigned_to = str(payload.get("assigned_to") or actor).strip()[:80] if is_admin else actor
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
            created_by=actor,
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
        self._log(sim_s, actor, "FIELD_TASK_CREATED", tid, "ASSIGNED", {"title": title, "scope": scope, "target": task.target})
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
    ) -> dict[str, Any]:
        task = self._tasks.get(task_id)
        if task is None:
            raise KeyError("UNKNOWN_TASK")
        self._check_area(task.scope, actor_area, is_admin=is_admin)
        if not is_admin and task.assigned_to and task.assigned_to != actor:
            raise PermissionError(f"TASK_NOT_ASSIGNED_TO_ACTOR:{actor}")
        if task.expires_at_s is not None and sim_s > task.expires_at_s:
            raise ValueError(f"TASK_EXPIRED:{sim_s:.1f}>{task.expires_at_s:.1f}")
        st = str(new_status or "").upper()
        if st not in TASK_TRANSITIONS.get(task.status, frozenset()):
            raise ValueError(f"INVALID_TASK_TRANSITION:{task.status}->{st}")
        task.status = st
        task.updated_sim_s = sim_s
        if note:
            task.note = str(note)[:300]
        self._log(sim_s, actor, "FIELD_TASK_STATUS", task_id, st, {"note": task.note})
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
        loc = str(payload.get("location") or "").strip()[:120]
        desc = str(payload.get("description") or "").strip()[:400]
        if not loc or not desc:
            raise ValueError("REPORT_LOCATION_AND_DESCRIPTION_REQUIRED")
        scope = str(payload.get("scope") or actor_area or "m01").strip()[:80]
        self._check_area(scope, actor_area, is_admin=is_admin)
        sev = str(payload.get("severity") or "MEDIUM").upper()
        if sev not in VALID_SEVERITIES:
            sev = "MEDIUM"
        lon = payload.get("lon")
        lat = payload.get("lat")
        if lon is not None and (not isinstance(lon, (int, float)) or not (-180.0 <= float(lon) <= 180.0)):
            raise ValueError("INVALID_LON")
        if lat is not None and (not isinstance(lat, (int, float)) or not (-90.0 <= float(lat) <= 90.0)):
            raise ValueError("INVALID_LAT")
        rid = f"frp-{uuid.uuid4().hex[:8]}"
        rep = FieldReport(
            report_id=rid,
            run_id=self.run_id,
            map_revision=self.map_revision,
            kind=str(payload.get("kind") or "INCIDENT").upper()[:40],
            location=loc,
            description=desc,
            severity=sev,
            status="SUBMITTED",
            submitted_by=actor,
            submitted_sim_s=sim_s,
            submitted_wall_ms=int(time.time() * 1000),
            lon=float(lon) if isinstance(lon, (int, float)) else None,
            lat=float(lat) if isinstance(lat, (int, float)) else None,
        )
        if len(self._report_order) >= self._max:
            old = self._report_order.popleft()
            self._reports.pop(old, None)
        self._reports[rid] = rep
        self._report_order.append(rid)
        self._log(sim_s, actor, "FIELD_REPORT_SUBMITTED", rid, "SUBMITTED", {"kind": rep.kind, "location": loc, "scope": scope, "severity": sev})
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
    ) -> dict[str, Any]:
        rep = self._reports.get(report_id)
        if rep is None:
            raise KeyError("UNKNOWN_REPORT")
        target = "CONFIRMED" if str(action).upper() != "DISMISS" else "DISMISSED"
        if rep.status != "SUBMITTED":
            raise ValueError(f"REPORT_ALREADY_{rep.status}")
        if not is_admin and actor_area and actor_area != "*" and rep.submitted_by != actor:
            raise PermissionError("CROSS_AREA_FORBIDDEN")
        rep.status = target
        rep.confirmed_by = actor
        rep.confirmed_sim_s = sim_s
        self._log(sim_s, actor, "FIELD_REPORT_CONFIRMED" if target == "CONFIRMED" else "FIELD_REPORT_DISMISSED", report_id, target)
        return rep.to_dict()

    def tasks_list(self) -> list[dict[str, Any]]:
        return [self._tasks[k].to_dict() for k in reversed(self._task_order) if k in self._tasks]

    def reports_list(self) -> list[dict[str, Any]]:
        return [self._reports[k].to_dict() for k in reversed(self._report_order) if k in self._reports]

    def audit_list(self, limit: int = 100) -> list[dict[str, Any]]:
        items = list(self._audit)
        return list(reversed(items[-max(1, min(256, limit)):]))

    def summary(self) -> dict[str, Any]:
        tasks = list(self._tasks.values())
        reports = list(self._reports.values())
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
