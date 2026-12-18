"""Supervisory corridor coordination across adjacent junctions and road clusters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .config import OptimizerConfig
from .detector import CongestionState, DetectionRecord
from .state import TrafficStateEstimate
from .topology import OptimizerTopology


@dataclass(frozen=True, slots=True)
class CorridorDirective:
    corridor_id: str
    directive_type: str  # NORMAL | PRIORITIZE_DISCHARGE | THROTTLE_FEEDER | DIVERSION_ADVISORY
    reason: str
    target_corridors: tuple[str, ...]
    throttled_edges: tuple[str, ...]
    prioritized_tls: tuple[str, ...]
    advisory_edges: tuple[str, ...]
    timestamp_s: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "corridor_id": self.corridor_id,
            "directive_type": self.directive_type,
            "reason": self.reason,
            "target_corridors": list(self.target_corridors),
            "throttled_edges": list(self.throttled_edges),
            "prioritized_tls": list(self.prioritized_tls),
            "advisory_edges": list(self.advisory_edges),
            "timestamp_s": round(self.timestamp_s, 3),
        }


@dataclass(frozen=True, slots=True)
class CoordinationPlan:
    timestamp_s: float
    directives: tuple[CorridorDirective, ...]
    edge_penalties: dict[str, float]
    tls_throttle_edges: dict[str, frozenset[str]]
    tls_priority_edges: dict[str, frozenset[str]]


class CorridorCoordinator:
    """Supervisory coordinator operating on top of local adaptive control."""

    def __init__(self, topology: OptimizerTopology, config: OptimizerConfig) -> None:
        self.topology = topology
        self.config = config
        self._last_run_s: float | None = None
        self._latest: CoordinationPlan = CoordinationPlan(
            timestamp_s=0.0,
            directives=(),
            edge_penalties={},
            tls_throttle_edges={},
            tls_priority_edges={},
        )

    def reset(self) -> None:
        self._last_run_s = None
        self._latest = CoordinationPlan(
            timestamp_s=0.0,
            directives=(),
            edge_penalties={},
            tls_throttle_edges={},
            tls_priority_edges={},
        )

    def latest(self) -> CoordinationPlan:
        return self._latest

    def update(
        self,
        estimate: TrafficStateEstimate,
        detections: list[DetectionRecord],
        *,
        force: bool = False,
    ) -> CoordinationPlan:
        if not self.config.corridor_coordination_enabled or estimate.status != "AVAILABLE":
            return self._latest

        sim_s = estimate.simulation_s
        has_urgent = any(
            d.state
            in (
                CongestionState.SPILLBACK,
                CongestionState.CONFIRMED_INCIDENT,
                CongestionState.SEVERE_CONGESTION,
            )
            for d in detections
        )
        due = (
            self._last_run_s is None
            or (sim_s - self._last_run_s) >= self.config.supervisory_interval_s - 1e-6
        )
        if not force and not due and not has_urgent:
            return self._latest

        det_by_edge = {d.location["edge_id"]: d for d in detections}
        directives: list[CorridorDirective] = []
        edge_penalties: dict[str, float] = {}
        tls_throttle: dict[str, set[str]] = {tl: set() for tl in self.topology.tls_links}
        tls_priority: dict[str, set[str]] = {tl: set() for tl in self.topology.tls_links}

        for cid, cinfo in sorted(self.topology.corridors.items()):
            cstate = estimate.corridors.get(cid)
            if cstate is None:
                continue

            severe_edges: list[str] = []
            spillback_edges = list(cstate.spillback_edges)
            incident_edges: list[str] = []

            for eid in cinfo.edge_ids:
                det = det_by_edge.get(eid)
                if det is None:
                    continue
                if det.state in (CongestionState.CONFIRMED_INCIDENT, CongestionState.SUSPECTED_INCIDENT):
                    incident_edges.append(eid)
                    edge_penalties[eid] = max(
                        edge_penalties.get(eid, 1.0), 1.0 + self.config.corridor_spillback_penalty * 1.5
                    )
                elif det.state in (CongestionState.SPILLBACK, CongestionState.SEVERE_CONGESTION):
                    severe_edges.append(eid)
                    edge_penalties[eid] = max(
                        edge_penalties.get(eid, 1.0), 1.0 + self.config.corridor_spillback_penalty
                    )

            # Identify upstream feeder edges into congested/incident edges so adjacent TLS throttle inflow
            throttled: set[str] = set()
            for bad_edge in (*incident_edges, *spillback_edges, *severe_edges):
                for inc in self.topology.incoming_edges.get(bad_edge, ()):
                    throttled.add(inc)
                    edge_penalties[inc] = max(edge_penalties.get(inc, 1.0), 1.35)

            for tl in self.topology.tls_links:
                tl_in = set(self.topology.tls_incoming_edges.get(tl, ()))
                tl_out = set(self.topology.tls_outgoing_edges.get(tl, ()))
                # If a TLS feeds directly into a congested/incident edge, throttle movements toward it
                bad_set = set(incident_edges) | set(spillback_edges) | set(severe_edges)
                if tl_out & bad_set:
                    for link in self.topology.tls_links[tl]:
                        if link.to_edge in bad_set:
                            tls_throttle[tl].add(link.from_edge)
                # If a TLS drains a congested/spillback edge whose downstream is clear, prioritize it
                if tl_in & bad_set:
                    for e in tl_in & bad_set:
                        tls_priority[tl].add(e)

            if incident_edges or spillback_edges or cstate.max_occupancy >= self.config.downstream_block_occupancy:
                dtype = "THROTTLE_FEEDER" if throttled else "DIVERSION_ADVISORY"
                if cinfo.tls_ids and not throttled:
                    dtype = "PRIORITIZE_DISCHARGE"
                reason = (
                    f"corridor {cid}: incidents={len(incident_edges)}, "
                    f"spillback={len(spillback_edges)}, severe={len(severe_edges)}, "
                    f"max_occ={cstate.max_occupancy:.2f}"
                )
                directives.append(
                    CorridorDirective(
                        corridor_id=cid,
                        directive_type=dtype,
                        reason=reason,
                        target_corridors=cinfo.adjacent_corridors,
                        throttled_edges=tuple(sorted(throttled)),
                        prioritized_tls=cinfo.tls_ids,
                        advisory_edges=tuple(sorted(set(incident_edges) | set(spillback_edges) | set(severe_edges))),
                        timestamp_s=sim_s,
                    )
                )

        self._last_run_s = sim_s
        self._latest = CoordinationPlan(
            timestamp_s=sim_s,
            directives=tuple(directives),
            edge_penalties=edge_penalties,
            tls_throttle_edges={k: frozenset(v) for k, v in tls_throttle.items() if v},
            tls_priority_edges={k: frozenset(v) for k, v in tls_priority.items() if v},
        )
        return self._latest
