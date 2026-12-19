"""End-to-end optimizer decision lifecycle, mode governance, and safety fallback."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import time
from typing import Any

from .config import OptimizerConfig, OptimizerMode
from .coordinator import CoordinationPlan, CorridorCoordinator
from .detector import CongestionDetector, CongestionState, DetectionRecord
from .routing import DynamicRouteOptimizer, RouteProposal
from .signal_control import AdaptiveSignalOptimizer, SignalProposal
from .state import TrafficStateEstimate, TrafficStateEstimator
from .topology import OptimizerTopology

LIFECYCLE_STAGES = (
    "Observe",
    "Estimate",
    "Detect",
    "Optimize",
    "Validate",
    "Propose",
    "Approve",
    "Execute",
    "Monitor",
    "Recover",
    "Evaluate",
)


@dataclass
class DecisionRecord:
    decision_id: str
    run_id: str | None
    tick: int
    simulation_s: float
    target: str
    target_type: str  # TLS | VEHICLE
    action_type: str  # SIGNAL_EXTEND_GREEN | SIGNAL_EARLY_SWITCH | DYNAMIC_REROUTE
    reason: str
    proposed_change: dict[str, Any]
    estimated_benefit: dict[str, Any]
    validation_results: dict[str, Any]
    approval_state: str  # PROPOSED | APPROVED | AUTO_APPROVED | REJECTED | EXPIRED
    approved_by: str | None
    expires_at_s: float
    execution_result: str  # NOT_EXECUTED | EXECUTED | FAILED | REJECTED
    readback: dict[str, Any] | None = None
    monitor_outcome: dict[str, Any] | None = None
    lifecycle_stages: list[str] = field(default_factory=list)
    _payload: Any = field(default=None, repr=False, compare=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "run_id": self.run_id,
            "tick": self.tick,
            "simulation_s": round(self.simulation_s, 3),
            "target": self.target,
            "target_type": self.target_type,
            "action_type": self.action_type,
            "reason": self.reason,
            "proposed_change": dict(self.proposed_change),
            "estimated_benefit": dict(self.estimated_benefit),
            "validation_results": dict(self.validation_results),
            "approval_state": self.approval_state,
            "approved_by": self.approved_by,
            "expires_at_s": round(self.expires_at_s, 3),
            "execution_result": self.execution_result,
            "readback": dict(self.readback) if self.readback is not None else None,
            "monitor_outcome": dict(self.monitor_outcome)
            if self.monitor_outcome is not None
            else None,
            "lifecycle_stages": list(self.lifecycle_stages),
        }


@dataclass(frozen=True, slots=True)
class FallbackEvent:
    fallback_id: str
    reason: str
    timestamp_s: float
    affected_scope: str
    recovery_result: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "fallback_id": self.fallback_id,
            "reason": self.reason,
            "timestamp_s": round(self.timestamp_s, 3),
            "affected_scope": self.affected_scope,
            "recovery_result": self.recovery_result,
        }


class TrafficOptimizerEngine:
    """Single-owner run-scoped optimizer executing on the kernel owner thread."""

    def __init__(
        self,
        topology: OptimizerTopology,
        config: OptimizerConfig | None = None,
        *,
        preassigned_diversion_ids: frozenset[str] = frozenset(),
    ) -> None:
        self.topology = topology
        self.config = config or OptimizerConfig()
        self.mode: OptimizerMode = self.config.mode
        self.preassigned_diversion_ids = preassigned_diversion_ids

        self.estimator = TrafficStateEstimator(topology, self.config)
        self.detector = CongestionDetector(topology, self.config)
        self.coordinator = CorridorCoordinator(topology, self.config)
        self.signal_opt = AdaptiveSignalOptimizer(topology, self.config)
        self.route_opt = DynamicRouteOptimizer(topology, self.config)

        self._run_id: str | None = None
        self._last_decision_s: float | None = None
        self._decision_seq: int = 0
        self._fallback_seq: int = 0
        self._decisions: dict[str, DecisionRecord] = {}
        self._decision_order: list[str] = []
        self._fallback_events: list[FallbackEvent] = []
        self._fallback_active: bool = False
        self._fallback_reason: str | None = None
        self._injected_fault: str | None = None
        self._compute_latencies_ms: list[float] = []
        self._rejected_proposals: list[dict[str, Any]] = []
        self._counters: dict[str, int] = {
            "proposals": 0,
            "approvals": 0,
            "rejections": 0,
            "expired": 0,
            "executed": 0,
            "failed": 0,
            "signal_adjustments": 0,
            "dynamic_reroutes": 0,
            "fallback_events": 0,
        }

    def bind_run(self, run_id: str | None) -> None:
        self._run_id = run_id
        self._last_decision_s = None
        self._decision_seq = 0
        self._fallback_seq = 0
        self._decisions.clear()
        self._decision_order.clear()
        self._fallback_events.clear()
        self._fallback_active = False
        self._fallback_reason = None
        self._injected_fault = None
        self._compute_latencies_ms.clear()
        self._rejected_proposals.clear()
        for k in self._counters:
            self._counters[k] = 0
        self.estimator.reset()
        self.detector.reset()
        self.coordinator.reset()
        self.signal_opt.reset()
        self.route_opt.reset()

    def inject_fault(self, fault_kind: str | None) -> None:
        """Deterministic test hook for failure injection (OC04-F)."""
        self._injected_fault = fault_kind

    def set_mode(self, mode: OptimizerMode | str, actor: str = "operator") -> dict[str, Any]:
        new_mode = OptimizerMode(mode) if isinstance(mode, str) else mode
        self.mode = new_mode
        if new_mode == OptimizerMode.DISABLED:
            # Do not execute pending proposals when disabled
            for did in self._decision_order:
                rec = self._decisions[did]
                if rec.approval_state == "PROPOSED":
                    rec.approval_state = "EXPIRED"
                    rec.execution_result = "REJECTED"
        return self.status()

    def _trigger_fallback(self, reason: str, sim_s: float, scope: str = "OPTIMIZER_CONTROL") -> None:
        self._fallback_seq += 1
        self._fallback_active = True
        self._fallback_reason = reason
        self._counters["fallback_events"] += 1
        ev = FallbackEvent(
            fallback_id=f"fb-{self._fallback_seq:04d}",
            reason=reason,
            timestamp_s=sim_s,
            affected_scope=scope,
            recovery_result="NATIVE_FIXED_TIME_AND_EVENT_RESTRICTIONS_PRESERVED",
        )
        self._fallback_events.append(ev)
        if len(self._fallback_events) > 128:
            self._fallback_events = self._fallback_events[-128:]

    def _clear_fallback(self, sim_s: float) -> None:
        if not self._fallback_active:
            return
        self._fallback_active = False
        prev = self._fallback_reason
        self._fallback_reason = None
        if self._fallback_events:
            last = self._fallback_events[-1]
            self._fallback_events[-1] = FallbackEvent(
                fallback_id=last.fallback_id,
                reason=last.reason,
                timestamp_s=last.timestamp_s,
                affected_scope=last.affected_scope,
                recovery_result=f"RECOVERED_AT_{sim_s:.1f}S (was {prev})",
            )

    def _expire_stale_proposals(self, sim_s: float) -> None:
        for did in self._decision_order:
            rec = self._decisions[did]
            if rec.approval_state in ("PROPOSED", "APPROVED") and rec.execution_result == "NOT_EXECUTED":
                if sim_s > rec.expires_at_s:
                    rec.approval_state = "EXPIRED"
                    rec.execution_result = "REJECTED"
                    self._counters["expired"] += 1

    def _has_active_conflict(self, target: str, sim_s: float) -> bool:
        for did in reversed(self._decision_order[-64:]):
            rec = self._decisions[did]
            if rec.target != target:
                continue
            if rec.approval_state == "PROPOSED" and sim_s <= rec.expires_at_s:
                return True
        return False

    def _next_decision_id(self) -> str:
        self._decision_seq += 1
        return f"dec-{self._decision_seq:06d}"

    def _monitor_executed(self, estimate: TrafficStateEstimate) -> None:
        """Evaluate previously executed decisions against subsequent traffic observations."""
        if estimate.status != "AVAILABLE":
            return
        for did in reversed(self._decision_order[-64:]):
            rec = self._decisions[did]
            if rec.execution_result != "EXECUTED" or rec.monitor_outcome is not None:
                continue
            if estimate.simulation_s < rec.simulation_s + self.config.observation_interval_s:
                continue
            if rec.target_type == "TLS" and rec.target in estimate.junctions:
                j = estimate.junctions[rec.target]
                rec.monitor_outcome = {
                    "evaluated_at_s": round(estimate.simulation_s, 3),
                    "observed_phase": j.phase_index,
                    "incoming_halting": j.incoming_halting,
                    "downstream_max_occupancy": round(j.downstream_max_occupancy, 3),
                }
            elif rec.target_type == "VEHICLE":
                edge = rec.proposed_change.get("from_edge")
                es = estimate.edges.get(edge) if edge else None
                rec.monitor_outcome = {
                    "evaluated_at_s": round(estimate.simulation_s, 3),
                    "origin_edge_occupancy": round(es.occupancy, 3) if es else None,
                    "origin_edge_halting": es.halting_count if es else None,
                }
            if "Monitor" not in rec.lifecycle_stages:
                rec.lifecycle_stages.extend(["Monitor", "Evaluate"])

    def _execute_record(
        self, rec: DecisionRecord, conn: Any, sim_s: float, estimate: TrafficStateEstimate | None
    ) -> bool:
        if sim_s > rec.expires_at_s:
            rec.approval_state = "EXPIRED"
            rec.execution_result = "REJECTED"
            self._counters["expired"] += 1
            return False

        if self._injected_fault == "EXECUTION_FAILURE":
            rec.execution_result = "FAILED"
            self._counters["failed"] += 1
            self._trigger_fallback("INJECTED_EXECUTION_FAILURE", sim_s, scope=rec.target)
            return False

        if isinstance(rec._payload, SignalProposal):
            ok, code, readback = self.signal_opt.validate_and_execute(rec._payload, conn, sim_s)
            rec.readback = {"code": code, **readback}
            if ok:
                rec.execution_result = "EXECUTED"
                rec.lifecycle_stages.append("Execute")
                self._counters["executed"] += 1
                self._counters["signal_adjustments"] += 1
                return True
            rec.execution_result = "FAILED"
            self._counters["failed"] += 1
            if "ERROR" in code or "MISMATCH" in code:
                self._trigger_fallback(code, sim_s, scope=f"TLS:{rec.target}")
            return False

        if isinstance(rec._payload, RouteProposal):
            if estimate is None:
                rec.execution_result = "FAILED"
                self._counters["failed"] += 1
                return False
            ok, code, readback = self.route_opt.validate_and_execute(
                rec._payload, conn, sim_s, estimate
            )
            rec.readback = {"code": code, **readback}
            if ok:
                rec.execution_result = "EXECUTED"
                rec.lifecycle_stages.append("Execute")
                self._counters["executed"] += 1
                self._counters["dynamic_reroutes"] += 1
                return True
            rec.execution_result = "FAILED"
            self._counters["failed"] += 1
            if "ERROR" in code or "MISMATCH" in code:
                self._trigger_fallback(code, sim_s, scope=f"VEHICLE:{rec.target}")
            return False

        rec.execution_result = "FAILED"
        self._counters["failed"] += 1
        return False

    def step(
        self, session: dict[str, Any], snapshot: Any, engine: Any = None
    ) -> dict[str, Any]:
        """Advance optimizer lifecycle synchronously on the simulation owner thread."""
        t0 = time.perf_counter()
        sim_s = session["simulation_ms"] / 1000.0
        tick = session["tick"]
        if self._run_id != session.get("run_id"):
            self.bind_run(session.get("run_id"))

        if self.mode == OptimizerMode.DISABLED:
            return self.status()

        fault = self._injected_fault
        if fault == "OPTIMIZER_EXCEPTION":
            self._injected_fault = None
            self._trigger_fallback("INJECTED_OPTIMIZER_EXCEPTION", sim_s)
            return self.status()

        try:
            estimate, sampled = self.estimator.update(
                session, snapshot, engine, injected_fault=fault
            )
            if fault in ("MISSING_OBSERVATION", "STALE_OBSERVATION"):
                self._injected_fault = None

            if estimate.status != "AVAILABLE" or not estimate.is_fresh:
                self._trigger_fallback(
                    estimate.unavailable_reason or f"OBSERVATION_{estimate.status}",
                    sim_s,
                )
                return self.status()

            # Observation is healthy & fresh: clear recoverable observation/transient fallback
            if self._fallback_active and fault is None:
                self._clear_fallback(sim_s)

            if not sampled:
                self._expire_stale_proposals(sim_s)
                return self.status()

            detections = self.detector.update(estimate)
            coord = self.coordinator.update(estimate, detections)
            self._expire_stale_proposals(sim_s)
            self._monitor_executed(estimate)

            if fault == "COMPUTATION_TIMEOUT":
                self._injected_fault = None
                self._trigger_fallback("COMPUTATION_TIMEOUT_EXCEEDED", sim_s)
                return self.status()

            due_local = (
                self._last_decision_s is None
                or (sim_s - self._last_decision_s) >= self.config.local_decision_interval_s - 1e-6
            )
            if not due_local:
                return self.status()
            self._last_decision_s = sim_s

            conn = getattr(engine, "conn", None) if engine is not None else None
            sig_props, sig_rej = self.signal_opt.propose(
                estimate, coord, conn, injected_fault=fault
            )
            rte_props, rte_rej = self.route_opt.propose(
                snapshot,
                estimate,
                detections,
                coord,
                conn,
                preassigned_diversion_ids=self.preassigned_diversion_ids,
                injected_fault=fault,
            )
            if fault in ("INVALID_SIGNAL_ACTION", "INVALID_ROUTE", "UNAVAILABLE_ALTERNATIVE"):
                self._injected_fault = None
            if sig_rej or rte_rej:
                self._rejected_proposals.extend(sig_rej + rte_rej)
                self._rejected_proposals = self._rejected_proposals[-128:]

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if elapsed_ms > self.config.compute_timeout_ms:
                self._compute_latencies_ms.append(elapsed_ms)
                self._trigger_fallback(
                    f"COMPUTATION_TIMEOUT ({elapsed_ms:.1f}ms > {self.config.compute_timeout_ms:.1f}ms)",
                    sim_s,
                )
                return self.status()

            for sp in sig_props:
                if self._has_active_conflict(sp.tls_id, sim_s):
                    continue
                did = self._next_decision_id()
                rec = DecisionRecord(
                    decision_id=did,
                    run_id=self._run_id,
                    tick=tick,
                    simulation_s=sim_s,
                    target=sp.tls_id,
                    target_type="TLS",
                    action_type=sp.action_type,
                    reason=sp.reason,
                    proposed_change={
                        "program_id": sp.program_id,
                        "phase_index": sp.phase_index,
                        "next_green_phase": sp.next_green_phase,
                        "clearance_phases": list(sp.clearance_phases),
                        "current_remaining_s": sp.current_remaining_s,
                        "proposed_remaining_s": sp.proposed_remaining_s,
                        "proposed_total_green_s": sp.proposed_total_green_s,
                    },
                    estimated_benefit=sp.estimated_benefit,
                    validation_results=sp.validation_results,
                    approval_state="AUTO_APPROVED"
                    if self.mode == OptimizerMode.AUTOMATIC
                    else "PROPOSED",
                    approved_by="optimizer_auto" if self.mode == OptimizerMode.AUTOMATIC else None,
                    expires_at_s=sim_s + self.config.decision_ttl_s,
                    execution_result="NOT_EXECUTED",
                    lifecycle_stages=["Observe", "Estimate", "Detect", "Optimize", "Validate", "Propose"],
                    _payload=sp,
                )
                self._register_decision(rec)
                if self.mode == OptimizerMode.AUTOMATIC and not self._fallback_active:
                    rec.lifecycle_stages.append("Approve")
                    self._counters["approvals"] += 1
                    self._execute_record(rec, conn, sim_s, estimate)

            for rp in rte_props:
                if self._has_active_conflict(rp.vehicle_id, sim_s):
                    continue
                did = self._next_decision_id()
                rec = DecisionRecord(
                    decision_id=did,
                    run_id=self._run_id,
                    tick=tick,
                    simulation_s=sim_s,
                    target=rp.vehicle_id,
                    target_type="VEHICLE",
                    action_type="DYNAMIC_REROUTE",
                    reason=rp.reason,
                    proposed_change={
                        "vehicle_class": rp.vehicle_class,
                        "from_edge": rp.current_edge,
                        "destination_edge": rp.destination_edge,
                        "original_route": list(rp.original_route),
                        "candidate_route": list(rp.candidate_route),
                        "is_preassigned_scenario_diversion": rp.is_preassigned_scenario_diversion,
                    },
                    estimated_benefit={
                        "estimated_gain_s": rp.estimated_gain_s,
                        "estimated_gain_ratio": rp.estimated_gain_ratio,
                        "current_cost_s": rp.current_cost_s,
                        "candidate_cost_s": rp.candidate_cost_s,
                    },
                    validation_results=rp.validation_results,
                    approval_state="AUTO_APPROVED"
                    if self.mode == OptimizerMode.AUTOMATIC
                    else "PROPOSED",
                    approved_by="optimizer_auto" if self.mode == OptimizerMode.AUTOMATIC else None,
                    expires_at_s=sim_s + self.config.decision_ttl_s,
                    execution_result="NOT_EXECUTED",
                    lifecycle_stages=["Observe", "Estimate", "Detect", "Optimize", "Validate", "Propose"],
                    _payload=rp,
                )
                self._register_decision(rec)
                if self.mode == OptimizerMode.AUTOMATIC and not self._fallback_active:
                    rec.lifecycle_stages.append("Approve")
                    self._counters["approvals"] += 1
                    self._execute_record(rec, conn, sim_s, estimate)

            if fault == "EXECUTION_FAILURE":
                self._injected_fault = None

        except Exception as exc:
            self._trigger_fallback(f"OPTIMIZER_EXCEPTION:{type(exc).__name__}:{exc}", sim_s)
        finally:
            self._compute_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            if len(self._compute_latencies_ms) > 2048:
                self._compute_latencies_ms = self._compute_latencies_ms[-2048:]

        return self.status()

    def _register_decision(self, rec: DecisionRecord) -> None:
        self._decisions[rec.decision_id] = rec
        self._decision_order.append(rec.decision_id)
        self._counters["proposals"] += 1
        if len(self._decision_order) > 1000:
            drop_id = self._decision_order.pop(0)
            self._decisions.pop(drop_id, None)

    def approve_decision(
        self,
        decision_id: str,
        actor: str,
        *,
        simulation_s: float | None = None,
        conn: Any = None,
    ) -> dict[str, Any]:
        rec = self._decisions.get(decision_id)
        if rec is None:
            raise KeyError("UNKNOWN_DECISION")
        if self.mode == OptimizerMode.OBSERVE:
            raise ValueError("OBSERVE_MODE_READ_ONLY")
        if self.mode == OptimizerMode.DISABLED:
            raise ValueError("OPTIMIZER_DISABLED")
        if rec.execution_result == "EXECUTED" or rec.approval_state in ("APPROVED", "AUTO_APPROVED"):
            raise ValueError("DUPLICATE_OR_ALREADY_APPROVED")
        if rec.approval_state == "REJECTED":
            raise ValueError("DECISION_ALREADY_REJECTED")
        est = self.estimator.latest()
        now_s = simulation_s if simulation_s is not None else (est.simulation_s if est else rec.simulation_s)
        if now_s > rec.expires_at_s or rec.approval_state == "EXPIRED":
            if rec.approval_state != "EXPIRED":
                self._counters["expired"] += 1
            rec.approval_state = "EXPIRED"
            rec.execution_result = "REJECTED"
            raise ValueError("DECISION_EXPIRED")

        rec.approval_state = "APPROVED"
        rec.approved_by = actor
        rec.lifecycle_stages.append("Approve")
        self._counters["approvals"] += 1

        if conn is not None:
            self._execute_record(rec, conn, now_s, est)
        return rec.to_dict()

    def reject_decision(self, decision_id: str, actor: str, reason: str = "operator_rejected") -> dict[str, Any]:
        rec = self._decisions.get(decision_id)
        if rec is None:
            raise KeyError("UNKNOWN_DECISION")
        if rec.execution_result == "EXECUTED":
            raise ValueError("DECISION_ALREADY_EXECUTED")
        if rec.approval_state == "REJECTED":
            raise ValueError("DECISION_ALREADY_REJECTED")
        rec.approval_state = "REJECTED"
        rec.approved_by = actor
        rec.execution_result = "REJECTED"
        rec.readback = {"code": "REJECTED_BY_OPERATOR", "reason": reason}
        self._counters["rejections"] += 1
        return rec.to_dict()

    def decisions(
        self, *, approval_state: str | None = None, offset: int = 0, limit: int = 100
    ) -> dict[str, Any]:
        rows = [self._decisions[did] for did in reversed(self._decision_order) if did in self._decisions]
        if approval_state:
            rows = [r for r in rows if r.approval_state == approval_state]
        return {
            "total": len(rows),
            "offset": offset,
            "limit": limit,
            "items": [r.to_dict() for r in rows[offset : offset + limit]],
        }

    def all_decisions(self) -> list[dict[str, Any]]:
        return [self._decisions[did].to_dict() for did in self._decision_order if did in self._decisions]

    def status(self) -> dict[str, Any]:
        est = self.estimator.latest()
        dets = self.detector.active_detections()
        coord = self.coordinator.latest()
        lat = self._compute_latencies_ms
        return {
            "mode": self.mode.value,
            "run_id": self._run_id,
            "fallback_active": self._fallback_active,
            "fallback_reason": self._fallback_reason,
            "fallback_events": [f.to_dict() for f in self._fallback_events[-10:]],
            "counters": dict(self._counters),
            "preassigned_scenario_diversions": len(self.preassigned_diversion_ids),
            "latency_ms": {
                "samples": len(lat),
                "mean": round(sum(lat) / len(lat), 3) if lat else 0.0,
                "max": round(max(lat), 3) if lat else 0.0,
            },
            "traffic_state": est.to_summary()
            if est is not None
            else {"status": "UNAVAILABLE", "reason": "NOT_SAMPLED_YET"},
            "detections": [d.to_dict() for d in dets[:25]],
            "coordination_directives": [d.to_dict() for d in coord.directives],
            "pending_proposals": [
                self._decisions[did].to_dict()
                for did in reversed(self._decision_order)
                if did in self._decisions and self._decisions[did].approval_state == "PROPOSED"
            ][:20],
            "recent_executed": [
                self._decisions[did].to_dict()
                for did in reversed(self._decision_order)
                if did in self._decisions and self._decisions[did].execution_result == "EXECUTED"
            ][:20],
            "rejected_candidates": list(self._rejected_proposals[-15:]),
        }
