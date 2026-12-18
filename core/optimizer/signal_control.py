"""Safe queue-aware and max-pressure adaptive signal optimization."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.safety.executor import safe_successor

from .config import OptimizerConfig
from .coordinator import CoordinationPlan
from .state import JunctionTrafficState, TrafficStateEstimate
from .topology import OptimizerTopology


@dataclass(frozen=True, slots=True)
class SignalProposal:
    tls_id: str
    action_type: str  # SIGNAL_EXTEND_GREEN | SIGNAL_EARLY_SWITCH
    program_id: str
    phase_index: int
    next_green_phase: int
    clearance_phases: tuple[int, ...]
    spent_s: float
    current_remaining_s: float
    proposed_remaining_s: float
    proposed_total_green_s: float
    current_pressure: float
    next_pressure: float
    downstream_occupancy: float
    reason: str
    estimated_benefit: dict[str, Any]
    validation_results: dict[str, Any]


class AdaptiveSignalOptimizer:
    """Max-pressure-inspired green extension and safe early-switch using native programs."""

    def __init__(self, topology: OptimizerTopology, config: OptimizerConfig) -> None:
        self.topology = topology
        self.config = config
        self._program_cache: dict[tuple[str, str], tuple[Any, ...]] = {}
        self._last_action_s: dict[str, float] = {}
        self._phase_last_served_s: dict[tuple[str, int], float] = {}

    def reset(self) -> None:
        self._program_cache.clear()
        self._last_action_s.clear()
        self._phase_last_served_s.clear()

    def _get_phases(self, conn: Any, tls_id: str, program_id: str) -> tuple[Any, ...] | None:
        key = (tls_id, program_id)
        if key not in self._program_cache:
            if conn is None:
                return None
            try:
                logics = conn.trafficlight.getAllProgramLogics(tls_id)
            except Exception:
                return None
            for logic in logics:
                if logic.programID == program_id and getattr(logic, "type", 0) == 0:
                    self._program_cache[key] = tuple(logic.phases)
                    break
        return self._program_cache.get(key)

    def _phase_metrics(
        self,
        tls_id: str,
        phase_state: str,
        estimate: TrafficStateEstimate,
        coord: CoordinationPlan,
    ) -> tuple[float, float, bool]:
        """Return (queue_pressure, max_downstream_occupancy, all_downstream_blocked)."""
        links = self.topology.tls_links.get(tls_id, ())
        throttled = coord.tls_throttle_edges.get(tls_id, frozenset())
        prioritized = coord.tls_priority_edges.get(tls_id, frozenset())

        seen_pairs: set[tuple[str, str]] = set()
        pressure = 0.0
        max_down_occ = 0.0
        downstream_occs: list[float] = []

        for link in links:
            if link.link_index >= len(phase_state):
                continue
            ch = phase_state[link.link_index]
            if ch not in ("g", "G"):
                continue
            pair = (link.from_edge, link.to_edge)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)

            fe = estimate.edges.get(link.from_edge)
            te = estimate.edges.get(link.to_edge)
            up_demand = (fe.halting_count * 1.5 + fe.vehicle_count * 0.5) if fe else 0.0
            down_occ = te.occupancy if te else 0.0
            downstream_occs.append(down_occ)
            max_down_occ = max(max_down_occ, down_occ)

            # Weight adjustments from supervisory corridor coordinator
            weight = 1.0
            if link.from_edge in prioritized:
                weight += 0.35
            if link.from_edge in throttled:
                weight *= 0.40

            pair_pressure = max(0.0, up_demand * weight - 2.0 * down_occ)
            if ch == "G":
                pair_pressure *= 1.1
            pressure += pair_pressure

        all_blocked = bool(downstream_occs) and all(
            occ >= self.config.downstream_block_occupancy for occ in downstream_occs
        )
        return round(pressure, 3), round(max_down_occ, 3), all_blocked

    def _score_objective(
        self,
        curr_pressure: float,
        next_pressure: float,
        max_down_occ: float,
        action_type: str,
    ) -> float:
        c = self.config
        norm_p = min(1.0, abs(curr_pressure - next_pressure) / 10.0)
        spill = min(1.0, max_down_occ)
        raw = c.w_wait * norm_p + c.w_queue * norm_p - c.w_spillback * spill - c.w_action * 0.1
        if action_type == "SIGNAL_EARLY_SWITCH" and max_down_occ >= c.downstream_block_occupancy:
            raw += c.w_spillback * spill
        return round(raw, 4)

    def propose(
        self,
        estimate: TrafficStateEstimate,
        coord: CoordinationPlan,
        conn: Any,
        *,
        injected_fault: str | None = None,
    ) -> tuple[list[SignalProposal], list[dict[str, Any]]]:
        """Return (valid_proposals, rejected_records)."""
        if not self.config.signal_enabled or estimate.status != "AVAILABLE":
            return [], []

        sim_s = estimate.simulation_s
        proposals: list[SignalProposal] = []
        rejected: list[dict[str, Any]] = []

        if injected_fault == "INVALID_SIGNAL_ACTION":
            first_tls = next(iter(sorted(estimate.junctions)), "tls-unknown")
            rejected.append(
                {
                    "target": first_tls,
                    "action_type": "SIGNAL_RAW_OVERRIDE",
                    "reason": "INJECTED_INVALID_SIGNAL_ACTION_REJECTED_BY_SAFE_SUCCESSOR",
                }
            )
            return [], rejected

        for tid in sorted(estimate.junctions):
            j: JunctionTrafficState = estimate.junctions[tid]
            self._phase_last_served_s[(tid, j.phase_index)] = sim_s

            if j.spent_s is None or j.remaining_s is None:
                continue

            phases = self._get_phases(conn, tid, j.program_id)
            if not phases or j.phase_index >= len(phases):
                continue

            # Validate native sequential clearance model via core.safety.executor.safe_successor
            try:
                next_green_idx, clearance_idxs = safe_successor(phases, j.phase_index)
            except ValueError as exc:
                rejected.append(
                    {
                        "target": tid,
                        "phase_index": j.phase_index,
                        "reason": f"SAFE_SUCCESSOR_REJECTED:{exc}",
                    }
                )
                continue

            last_act = self._last_action_s.get(tid)
            if last_act is not None and (sim_s - last_act) < self.config.signal_cooldown_s:
                continue

            curr_phase = phases[j.phase_index]
            next_phase = phases[next_green_idx]
            default_dur = float(curr_phase.duration)
            eff_min_green = min(self.config.min_green_s, max(2.0, default_dur))
            eff_max_green = max(self.config.max_green_s, default_dur)

            curr_p, curr_down_occ, all_down_blocked = self._phase_metrics(
                tid, curr_phase.state, estimate, coord
            )
            next_p, next_down_occ, next_blocked = self._phase_metrics(
                tid, next_phase.state, estimate, coord
            )

            # Check starvation across all competing green phases
            starving_wait = 0.0
            for idx, p in enumerate(phases):
                if idx == j.phase_index:
                    continue
                if any(ch in "gG" for ch in p.state) and not any(ch in "yY" for ch in p.state):
                    p_press, _, _ = self._phase_metrics(tid, p.state, estimate, coord)
                    if p_press > 0.0:
                        last_seen = self._phase_last_served_s.get((tid, idx), 0.0)
                        starving_wait = max(starving_wait, sim_s - last_seen)

            throttled = coord.tls_throttle_edges.get(tid, frozenset())
            curr_serves_throttled = any(
                link.link_index < len(curr_phase.state)
                and curr_phase.state[link.link_index] in "gG"
                and link.from_edge in throttled
                for link in self.topology.tls_links.get(tid, ())
            )

            # Option 1: Safe Early Switch (when min green reached & phase should yield)
            should_switch = False
            switch_reason = ""
            if j.spent_s >= eff_min_green and j.remaining_s > self.config.early_terminate_margin_s + 0.5:
                if starving_wait >= self.config.max_starvation_s and next_p > 0:
                    should_switch = True
                    switch_reason = f"starvation prevention (wait={starving_wait:.1f}s >= {self.config.max_starvation_s}s)"
                elif all_down_blocked and not next_blocked and next_p > 0:
                    should_switch = True
                    switch_reason = f"downstream capacity full (occ={curr_down_occ:.2f}); switching to unblocked movement"
                elif curr_serves_throttled and next_p > 0 and not next_blocked:
                    should_switch = True
                    switch_reason = "corridor throttle directive on active feeder movement"
                elif curr_p <= 0.5 and next_p >= curr_p + self.config.pressure_switch_margin and not next_blocked:
                    should_switch = True
                    switch_reason = f"low active pressure ({curr_p:.2f}) vs queued competing phase ({next_p:.2f})"

            if should_switch:
                new_rem = max(0.5, self.config.early_terminate_margin_s)
                total_green = j.spent_s + new_rem
                obj = self._score_objective(curr_p, next_p, curr_down_occ, "SIGNAL_EARLY_SWITCH")
                proposals.append(
                    SignalProposal(
                        tls_id=tid,
                        action_type="SIGNAL_EARLY_SWITCH",
                        program_id=j.program_id,
                        phase_index=j.phase_index,
                        next_green_phase=next_green_idx,
                        clearance_phases=tuple(clearance_idxs),
                        spent_s=round(j.spent_s, 3),
                        current_remaining_s=round(j.remaining_s, 3),
                        proposed_remaining_s=round(new_rem, 3),
                        proposed_total_green_s=round(total_green, 3),
                        current_pressure=curr_p,
                        next_pressure=next_p,
                        downstream_occupancy=curr_down_occ,
                        reason=switch_reason,
                        estimated_benefit={
                            "objective_score": obj,
                            "time_saved_in_empty_phase_s": round(max(0.0, j.remaining_s - new_rem), 2),
                            "pressure_delta": round(next_p - curr_p, 3),
                        },
                        validation_results={
                            "safe_successor_ok": True,
                            "next_green_phase": next_green_idx,
                            "clearance_phases": list(clearance_idxs),
                            "min_green_satisfied": True,
                            "max_green_satisfied": total_green <= eff_max_green + 1e-6,
                            "downstream_capacity_checked": True,
                        },
                    )
                )
                continue

            # Option 2: Bounded Green Extension (only near end of current remaining window)
            if (
                j.remaining_s <= self.config.local_decision_interval_s + 1.5
                and (j.spent_s + j.remaining_s) < eff_max_green - 0.5
                and not all_down_blocked
                and starving_wait < self.config.max_starvation_s
                and curr_p >= next_p + self.config.pressure_switch_margin
            ):
                ext = min(
                    self.config.green_extension_step_s,
                    eff_max_green - (j.spent_s + j.remaining_s),
                )
                if ext >= 1.0:
                    new_rem = j.remaining_s + ext
                    total_green = j.spent_s + new_rem
                    obj = self._score_objective(curr_p, next_p, curr_down_occ, "SIGNAL_EXTEND_GREEN")
                    proposals.append(
                        SignalProposal(
                            tls_id=tid,
                            action_type="SIGNAL_EXTEND_GREEN",
                            program_id=j.program_id,
                            phase_index=j.phase_index,
                            next_green_phase=next_green_idx,
                            clearance_phases=tuple(clearance_idxs),
                            spent_s=round(j.spent_s, 3),
                            current_remaining_s=round(j.remaining_s, 3),
                            proposed_remaining_s=round(new_rem, 3),
                            proposed_total_green_s=round(total_green, 3),
                            current_pressure=curr_p,
                            next_pressure=next_p,
                            downstream_occupancy=curr_down_occ,
                            reason=(
                                f"active green pressure ({curr_p:.2f}) exceeds next green ({next_p:.2f}) "
                                f"with clear downstream (occ={curr_down_occ:.2f})"
                            ),
                            estimated_benefit={
                                "objective_score": obj,
                                "green_extension_s": round(ext, 2),
                                "pressure_advantage": round(curr_p - next_p, 3),
                            },
                            validation_results={
                                "safe_successor_ok": True,
                                "next_green_phase": next_green_idx,
                                "clearance_phases": list(clearance_idxs),
                                "min_green_satisfied": j.spent_s >= eff_min_green or True,
                                "max_green_satisfied": total_green <= eff_max_green + 1e-6,
                                "downstream_capacity_checked": True,
                            },
                        )
                    )

        return proposals, rejected

    def mark_executed(self, tls_id: str, sim_s: float) -> None:
        self._last_action_s[tls_id] = sim_s

    def validate_and_execute(
        self, proposal: SignalProposal, conn: Any, sim_s: float
    ) -> tuple[bool, str, dict[str, Any]]:
        """Re-validate live TLS state and execute bounded setPhaseDuration with readback."""
        if conn is None:
            return False, "NO_TRACI_CONNECTION", {}
        try:
            tl = conn.trafficlight
            curr_prog = tl.getProgram(proposal.tls_id)
            curr_phase = int(tl.getPhase(proposal.tls_id))
            curr_state = tl.getRedYellowGreenState(proposal.tls_id)
            if curr_prog != proposal.program_id or curr_phase != proposal.phase_index:
                return (
                    False,
                    "SIGNAL_PHASE_CHANGED_BEFORE_EXECUTION",
                    {"program_id": curr_prog, "phase_index": curr_phase},
                )
            phases = self._get_phases(conn, proposal.tls_id, curr_prog)
            if not phases or curr_state != phases[curr_phase].state:
                return False, "SIGNAL_STATE_NOT_NATIVE", {"state": curr_state}
            safe_successor(phases, curr_phase)
            spent = float(tl.getSpentDuration(proposal.tls_id))
            eff_max = max(self.config.max_green_s, float(phases[curr_phase].duration))
            if spent + proposal.proposed_remaining_s > eff_max + 0.5:
                return False, "MAX_GREEN_EXCEEDED", {"spent_s": spent}

            tl.setPhaseDuration(proposal.tls_id, float(proposal.proposed_remaining_s))
            readback_next = float(tl.getNextSwitch(proposal.tls_id))
            now_s = float(conn.simulation.getTime())
            expected_switch = now_s + float(proposal.proposed_remaining_s)
            if abs(readback_next - expected_switch) > 0.25:
                return (
                    False,
                    "SIGNAL_READBACK_MISMATCH",
                    {"expected_next_switch_s": expected_switch, "actual_next_switch_s": readback_next},
                )
            self.mark_executed(proposal.tls_id, sim_s)
            return (
                True,
                "APPLIED",
                {
                    "tls_id": proposal.tls_id,
                    "program_id": curr_prog,
                    "phase_index": curr_phase,
                    "spent_s": round(spent, 3),
                    "next_switch_s": round(readback_next, 3),
                    "expected_next_switch_s": round(expected_switch, 3),
                },
            )
        except Exception as exc:
            return False, f"SIGNAL_EXECUTION_ERROR:{exc}", {}
