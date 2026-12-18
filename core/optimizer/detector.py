"""Deterministic congestion and incident detection with persistence and hysteresis."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .config import OptimizerConfig
from .state import EdgeTrafficState, TrafficStateEstimate
from .topology import OptimizerTopology


class CongestionState(str, Enum):
    NORMAL = "NORMAL"
    DEVELOPING_CONGESTION = "DEVELOPING_CONGESTION"
    CONGESTED = "CONGESTED"
    SEVERE_CONGESTION = "SEVERE_CONGESTION"
    SPILLBACK = "SPILLBACK"
    CONFIRMED_INCIDENT = "CONFIRMED_INCIDENT"
    SUSPECTED_INCIDENT = "SUSPECTED_INCIDENT"
    RECOVERY = "RECOVERY"


class DetectionSource(str, Enum):
    NONE = "NONE"
    SCHEDULED_SCENARIO_EVENT = "SCHEDULED_SCENARIO_EVENT"
    INDEPENDENT_OBSERVATION = "INDEPENDENT_OBSERVATION"


SEVERITY_RANK: dict[CongestionState, int] = {
    CongestionState.NORMAL: 0,
    CongestionState.RECOVERY: 1,
    CongestionState.DEVELOPING_CONGESTION: 2,
    CongestionState.CONGESTED: 3,
    CongestionState.SEVERE_CONGESTION: 4,
    CongestionState.SPILLBACK: 5,
    CongestionState.SUSPECTED_INCIDENT: 6,
    CongestionState.CONFIRMED_INCIDENT: 7,
}


@dataclass(frozen=True, slots=True)
class DetectionRecord:
    detection_id: str
    location: dict[str, Any]
    timestamp_s: float
    state: CongestionState
    severity: int
    source: DetectionSource
    persistence_count: int
    supporting_measurements: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "detection_id": self.detection_id,
            "location": dict(self.location),
            "timestamp_s": round(self.timestamp_s, 3),
            "state": self.state.value,
            "severity": self.severity,
            "source": self.source.value,
            "persistence_count": self.persistence_count,
            "supporting_measurements": dict(self.supporting_measurements),
        }


@dataclass
class _EdgeTrack:
    state: CongestionState = CongestionState.NORMAL
    source: DetectionSource = DetectionSource.NONE
    candidate_state: CongestionState = CongestionState.NORMAL
    entry_streak: int = 0
    clear_streak: int = 0
    prev_queue_m: float = 0.0
    prev_flow: float | None = None
    had_confirmed_incident: bool = False
    detection_seq: int = 0


class CongestionDetector:
    """Deterministic per-edge congestion/incident state machine."""

    def __init__(self, topology: OptimizerTopology, config: OptimizerConfig) -> None:
        self.topology = topology
        self.config = config
        self._tracks: dict[str, _EdgeTrack] = {}
        self._active: dict[str, DetectionRecord] = {}
        self._history: list[DetectionRecord] = []

    def reset(self) -> None:
        self._tracks.clear()
        self._active.clear()
        self._history.clear()

    def active_detections(self) -> list[DetectionRecord]:
        return sorted(
            self._active.values(),
            key=lambda d: (-d.severity, d.location["edge_id"]),
        )

    def recent_history(self, limit: int = 50) -> list[DetectionRecord]:
        return self._history[-limit:]

    def _raw_classify(
        self, edge: EdgeTrafficState, track: _EdgeTrack
    ) -> tuple[CongestionState, DetectionSource, dict[str, Any]]:
        c = self.config
        queue_growth = edge.queue_m - track.prev_queue_m
        flow_drop_ratio = 0.0
        if track.prev_flow is not None and track.prev_flow > 50.0 and edge.flow_veh_per_h is not None:
            flow_drop_ratio = max(0.0, (track.prev_flow - edge.flow_veh_per_h) / track.prev_flow)

        evidence = {
            "vehicle_count": edge.vehicle_count,
            "speed_mps": round(edge.speed_mps, 3) if edge.speed_mps is not None else None,
            "speed_ratio": round(edge.speed_ratio, 3) if edge.speed_ratio is not None else None,
            "occupancy": round(edge.occupancy, 3),
            "halting_count": edge.halting_count,
            "queue_m": round(edge.queue_m, 2),
            "queue_growth_m": round(queue_growth, 2),
            "flow_veh_per_h": round(edge.flow_veh_per_h, 1)
            if edge.flow_veh_per_h is not None
            else None,
            "flow_drop_ratio": round(flow_drop_ratio, 3),
            "downstream_congestion": round(edge.downstream_congestion, 3),
            "speed_cap_mps": edge.active_restriction.speed_cap_mps,
            "closed_classes": list(edge.active_restriction.closed_classes),
        }

        if edge.active_restriction.source == "SCHEDULED_SCENARIO_EVENT":
            return (
                CongestionState.CONFIRMED_INCIDENT,
                DetectionSource.SCHEDULED_SCENARIO_EVENT,
                evidence,
            )

        if edge.vehicle_count == 0:
            return CongestionState.NORMAL, DetectionSource.NONE, evidence

        sr = edge.speed_ratio if edge.speed_ratio is not None else 1.0
        occ = edge.occupancy
        halt = edge.halting_count
        down_occ = edge.downstream_congestion

        # Spillback: upstream congested/halting caused by saturated downstream edge
        if (
            down_occ >= c.spillback_downstream_occupancy
            and (halt >= c.halting_threshold or occ >= c.occupancy_congested or sr <= c.speed_ratio_congested)
        ):
            return (
                CongestionState.SPILLBACK,
                DetectionSource.INDEPENDENT_OBSERVATION,
                evidence,
            )

        # Suspected independent incident: severe local slowdown + halting/occupancy + flow drop or queue growth,
        # without downstream saturation explaining it.
        if (
            sr <= c.suspected_incident_speed_ratio
            and down_occ < c.spillback_downstream_occupancy
            and (
                halt >= c.halting_threshold
                or occ >= c.occupancy_congested
                or flow_drop_ratio >= c.suspected_incident_flow_drop
            )
            and (queue_growth > 0 or flow_drop_ratio >= c.suspected_incident_flow_drop or halt >= c.halting_threshold + 1)
        ):
            return (
                CongestionState.SUSPECTED_INCIDENT,
                DetectionSource.INDEPENDENT_OBSERVATION,
                evidence,
            )

        if sr <= c.speed_ratio_severe or occ >= c.occupancy_severe:
            return (
                CongestionState.SEVERE_CONGESTION,
                DetectionSource.INDEPENDENT_OBSERVATION,
                evidence,
            )

        if sr <= c.speed_ratio_congested or occ >= c.occupancy_congested or halt >= c.halting_threshold:
            return (
                CongestionState.CONGESTED,
                DetectionSource.INDEPENDENT_OBSERVATION,
                evidence,
            )

        if sr <= c.speed_ratio_developing or occ >= c.occupancy_developing or (halt >= 1 and queue_growth > 5.0):
            return (
                CongestionState.DEVELOPING_CONGESTION,
                DetectionSource.INDEPENDENT_OBSERVATION,
                evidence,
            )

        return CongestionState.NORMAL, DetectionSource.NONE, evidence

    def _meets_clear_hysteresis(self, edge: EdgeTrafficState) -> bool:
        if edge.active_restriction.source == "SCHEDULED_SCENARIO_EVENT":
            return False
        if edge.vehicle_count == 0:
            return True
        sr = edge.speed_ratio if edge.speed_ratio is not None else 1.0
        return (
            sr >= self.config.clear_speed_ratio
            and edge.occupancy <= self.config.clear_occupancy
            and edge.halting_count == 0
            and edge.downstream_congestion < self.config.spillback_downstream_occupancy
        )

    def update(self, estimate: TrafficStateEstimate) -> list[DetectionRecord]:
        if estimate.status != "AVAILABLE":
            return self.active_detections()

        sim_s = estimate.simulation_s
        next_active: dict[str, DetectionRecord] = {}
        seen_edges = set(estimate.edges) | set(self._tracks)

        for eid in sorted(seen_edges):
            edge = estimate.edges.get(eid)
            track = self._tracks.setdefault(eid, _EdgeTrack())
            if edge is None:
                # Edge is no longer active/occupied; decay toward RECOVERY -> NORMAL
                if track.state != CongestionState.NORMAL:
                    track.clear_streak += 1
                    if track.state != CongestionState.RECOVERY:
                        track.state = CongestionState.RECOVERY
                    elif track.clear_streak >= self.config.exit_persistence_samples:
                        track.state = CongestionState.NORMAL
                        track.source = DetectionSource.NONE
                        track.clear_streak = 0
                        track.entry_streak = 0
                        track.had_confirmed_incident = False
                continue

            raw_state, raw_source, evidence = self._raw_classify(edge, track)

            # Confirmed scheduled scenario event takes effect immediately (authoritative)
            if raw_state == CongestionState.CONFIRMED_INCIDENT:
                if track.state != CongestionState.CONFIRMED_INCIDENT:
                    track.detection_seq += 1
                track.state = CongestionState.CONFIRMED_INCIDENT
                track.source = DetectionSource.SCHEDULED_SCENARIO_EVENT
                track.had_confirmed_incident = True
                track.entry_streak = max(1, track.entry_streak + 1)
                track.clear_streak = 0
            elif track.state == CongestionState.CONFIRMED_INCIDENT:
                # Scheduled event restored: transition to RECOVERY or independent congestion if queues remain
                track.had_confirmed_incident = False
                if raw_state in (
                    CongestionState.SPILLBACK,
                    CongestionState.SEVERE_CONGESTION,
                    CongestionState.CONGESTED,
                    CongestionState.DEVELOPING_CONGESTION,
                ):
                    track.state = raw_state
                    track.source = DetectionSource.INDEPENDENT_OBSERVATION
                    track.entry_streak = 1
                    track.clear_streak = 0
                else:
                    track.state = CongestionState.RECOVERY
                    track.source = DetectionSource.INDEPENDENT_OBSERVATION
                    track.clear_streak = 1
                    track.entry_streak = 0
            else:
                if raw_state != CongestionState.NORMAL:
                    track.clear_streak = 0
                    if raw_state == track.candidate_state:
                        track.entry_streak += 1
                    else:
                        track.candidate_state = raw_state
                        track.entry_streak = 1

                    # Escalate or enter non-normal state after persistence window
                    if track.entry_streak >= self.config.entry_persistence_samples:
                        if track.state in (CongestionState.NORMAL, CongestionState.RECOVERY):
                            track.detection_seq += 1
                        if (
                            SEVERITY_RANK[raw_state] >= SEVERITY_RANK[track.state]
                            or track.state == CongestionState.RECOVERY
                        ):
                            track.state = raw_state
                            track.source = raw_source
                else:
                    track.entry_streak = 0
                    track.candidate_state = CongestionState.NORMAL
                    if track.state != CongestionState.NORMAL:
                        if self._meets_clear_hysteresis(edge):
                            track.clear_streak += 1
                            if track.state != CongestionState.RECOVERY:
                                track.state = CongestionState.RECOVERY
                                track.source = DetectionSource.INDEPENDENT_OBSERVATION
                            elif track.clear_streak >= self.config.exit_persistence_samples:
                                track.state = CongestionState.NORMAL
                                track.source = DetectionSource.NONE
                                track.clear_streak = 0
                        else:
                            # Hysteresis: remain in RECOVERY/current state while speed/occupancy haven't cleared
                            track.clear_streak = 0

            track.prev_queue_m = edge.queue_m
            if edge.flow_veh_per_h is not None:
                track.prev_flow = edge.flow_veh_per_h

            if track.state != CongestionState.NORMAL:
                rec = DetectionRecord(
                    detection_id=f"det-{eid}-{track.detection_seq:04d}",
                    location={
                        "edge_id": eid,
                        "lane_ids": list(edge.lane_ids),
                        "corridor_id": edge.corridor_id,
                    },
                    timestamp_s=sim_s,
                    state=track.state,
                    severity=SEVERITY_RANK[track.state],
                    source=track.source,
                    persistence_count=max(track.entry_streak, track.clear_streak, 1),
                    supporting_measurements=evidence,
                )
                next_active[eid] = rec
                if eid not in self._active or self._active[eid].state != rec.state:
                    self._history.append(rec)
                    if len(self._history) > 512:
                        self._history = self._history[-512:]

        self._active = next_active
        return self.active_detections()
