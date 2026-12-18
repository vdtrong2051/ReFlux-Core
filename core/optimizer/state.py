"""Native SUMO traffic state estimation at lane, edge, junction, and corridor levels."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import math
from typing import Any

from .config import OptimizerConfig
from .topology import OptimizerTopology

HALTING_SPEED_MPS = 0.1
HALTE_HEADWAY_M = 2.5

MEASUREMENT_DEFINITIONS: dict[str, dict[str, str]] = {
    "vehicle_count": {
        "unit": "veh",
        "provenance": "MEASURED",
        "definition": "Active vehicles currently located on the lane/edge from native subscription.",
    },
    "speed_mps": {
        "unit": "m/s",
        "provenance": "MEASURED",
        "definition": "Arithmetic mean instantaneous speed of active vehicles; null when vehicle_count == 0.",
    },
    "speed_ratio": {
        "unit": "ratio_0_1",
        "provenance": "ESTIMATED",
        "definition": "Measured mean speed divided by lane/edge free-flow speed; null when speed_mps is null.",
    },
    "flow_veh_per_h": {
        "unit": "veh/h",
        "provenance": "ESTIMATED",
        "definition": "New vehicle IDs entering the lane/edge over observation interval dt_s scaled to hourly rate; null before second sample.",
    },
    "occupancy": {
        "unit": "ratio_0_1",
        "provenance": "ESTIMATED",
        "definition": "Clamped spatial occupancy sum(vehicle_length_m) / lane_length_m.",
    },
    "halting_count": {
        "unit": "veh",
        "provenance": "MEASURED",
        "definition": "Count of active vehicles with speed_mps < 0.1 m/s.",
    },
    "queue_m": {
        "unit": "m",
        "provenance": "ESTIMATED",
        "definition": "Clamped stopped-vehicle queue length sum(vehicle_length_m + 2.5m) for halting vehicles.",
    },
    "downstream_congestion": {
        "unit": "ratio_0_1",
        "provenance": "ESTIMATED",
        "definition": "Maximum spatial occupancy across direct outgoing edges.",
    },
    "data_freshness": {
        "unit": "s",
        "provenance": "MEASURED",
        "definition": "Elapsed authoritative simulation seconds since the latest valid observation sample.",
    },
}


@dataclass(frozen=True, slots=True)
class LaneRestrictionState:
    speed_cap_mps: float | None = None
    closed_classes: tuple[str, ...] = ()
    source: str = "NONE"


@dataclass(frozen=True, slots=True)
class LaneTrafficState:
    lane_id: str
    edge_id: str
    vehicle_count: int | None
    speed_mps: float | None
    flow_veh_per_h: float | None
    occupancy: float | None
    halting_count: int | None
    queue_m: float | None
    restriction: LaneRestrictionState
    provenance: str


@dataclass(frozen=True, slots=True)
class EdgeTrafficState:
    edge_id: str
    corridor_id: str
    vehicle_count: int
    speed_mps: float | None
    speed_ratio: float | None
    flow_veh_per_h: float | None
    occupancy: float
    halting_count: int
    queue_m: float
    downstream_congestion: float
    active_restriction: LaneRestrictionState
    lane_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class JunctionTrafficState:
    tls_id: str
    corridor_id: str
    program_id: str
    phase_index: int
    state: str
    spent_s: float | None
    next_switch_s: float | None
    remaining_s: float | None
    phase_count: int | None
    incoming_vehicles: int
    incoming_halting: int
    downstream_max_occupancy: float
    movement_pressures: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CorridorTrafficState:
    corridor_id: str
    vehicle_count: int
    halting_count: int
    mean_speed_ratio: float | None
    max_occupancy: float
    total_queue_m: float
    active_incidents: int
    spillback_edges: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TrafficStateEstimate:
    status: str  # AVAILABLE | STALE | UNAVAILABLE
    simulation_s: float
    sample_tick: int
    age_s: float
    is_fresh: bool
    unavailable_reason: str | None
    active_vehicle_count: int
    unavailable_vehicle_count: int
    lanes: dict[str, LaneTrafficState]
    edges: dict[str, EdgeTrafficState]
    junctions: dict[str, JunctionTrafficState]
    corridors: dict[str, CorridorTrafficState]
    scheduled_event_phase: str | None
    scheduled_event_case: str | None
    scheduled_event_lanes: tuple[str, ...]
    measurement_definitions: dict[str, dict[str, str]] = field(
        default_factory=lambda: MEASUREMENT_DEFINITIONS
    )

    def to_summary(self) -> dict[str, Any]:
        """Truth-free aggregate summary safe for observation/operator views."""
        top_edges = sorted(
            self.edges.values(),
            key=lambda e: (-e.halting_count, -e.occupancy, e.edge_id),
        )[:10]
        return {
            "status": self.status,
            "simulation_s": round(self.simulation_s, 3),
            "sample_tick": self.sample_tick,
            "age_s": round(self.age_s, 3),
            "is_fresh": self.is_fresh,
            "unavailable_reason": self.unavailable_reason,
            "active_vehicle_count": self.active_vehicle_count,
            "unavailable_vehicle_count": self.unavailable_vehicle_count,
            "monitored_active_edges": len(self.edges),
            "junction_count": len(self.junctions),
            "corridor_count": len(self.corridors),
            "scheduled_event": {
                "case": self.scheduled_event_case,
                "phase": self.scheduled_event_phase,
                "lanes": list(self.scheduled_event_lanes),
            },
            "hot_edges": [
                {
                    "edge_id": e.edge_id,
                    "corridor_id": e.corridor_id,
                    "vehicle_count": e.vehicle_count,
                    "speed_mps": round(e.speed_mps, 2) if e.speed_mps is not None else None,
                    "speed_ratio": round(e.speed_ratio, 3) if e.speed_ratio is not None else None,
                    "occupancy": round(e.occupancy, 3),
                    "halting_count": e.halting_count,
                    "queue_m": round(e.queue_m, 2),
                    "downstream_congestion": round(e.downstream_congestion, 3),
                }
                for e in top_edges
            ],
            "corridors": [
                {
                    "corridor_id": c.corridor_id,
                    "vehicle_count": c.vehicle_count,
                    "halting_count": c.halting_count,
                    "mean_speed_ratio": round(c.mean_speed_ratio, 3)
                    if c.mean_speed_ratio is not None
                    else None,
                    "max_occupancy": round(c.max_occupancy, 3),
                    "total_queue_m": round(c.total_queue_m, 2),
                    "active_incidents": c.active_incidents,
                    "spillback_edges": list(c.spillback_edges),
                }
                for c in self.corridors.values()
            ],
        }


class TrafficStateEstimator:
    """Aggregates native SUMO vehicle, signal, and event state on a configurable cadence."""

    def __init__(self, topology: OptimizerTopology, config: OptimizerConfig) -> None:
        self.topology = topology
        self.config = config
        self._last_sample_s: float | None = None
        self._last_sample_tick: int = -1
        self._prev_lane_vehicles: dict[str, set[str]] = {}
        self._tls_programs_cache: dict[str, dict[str, Any]] = {}
        self._latest: TrafficStateEstimate | None = None

    def reset(self) -> None:
        self._last_sample_s = None
        self._last_sample_tick = -1
        self._prev_lane_vehicles.clear()
        self._tls_programs_cache.clear()
        self._latest = None

    def latest(self) -> TrafficStateEstimate | None:
        return self._latest

    def should_sample(self, simulation_s: float, tick: int) -> bool:
        if tick < self._last_sample_tick:
            return True
        if self._last_sample_s is None:
            return True
        return (simulation_s - self._last_sample_s) >= self.config.observation_interval_s - 1e-6

    def mark_unavailable(
        self, simulation_s: float, tick: int, reason: str, *, stale: bool = False
    ) -> TrafficStateEstimate:
        age = 0.0 if self._last_sample_s is None else max(0.0, simulation_s - self._last_sample_s)
        status = "STALE" if stale else "UNAVAILABLE"
        est = TrafficStateEstimate(
            status=status,
            simulation_s=simulation_s,
            sample_tick=tick,
            age_s=age,
            is_fresh=False,
            unavailable_reason=reason,
            active_vehicle_count=0,
            unavailable_vehicle_count=0,
            lanes={},
            edges={},
            junctions={},
            corridors={},
            scheduled_event_phase=None,
            scheduled_event_case=None,
            scheduled_event_lanes=(),
        )
        self._latest = est
        return est

    def update(
        self,
        session: dict[str, Any],
        snapshot: Any,
        engine: Any = None,
        *,
        force: bool = False,
        injected_fault: str | None = None,
    ) -> tuple[TrafficStateEstimate, bool]:
        """Return (latest_estimate, sampled_this_call). Avoids full-network scans on off-cadence ticks."""
        sim_s = session["simulation_ms"] / 1000.0
        tick = session["tick"]

        if injected_fault == "MISSING_OBSERVATION":
            return self.mark_unavailable(sim_s, tick, "INJECTED_MISSING_OBSERVATION", stale=False), True
        if injected_fault == "STALE_OBSERVATION":
            age = self.config.max_observation_age_s + 1.0
            est = self.mark_unavailable(sim_s, tick, "INJECTED_STALE_OBSERVATION", stale=True)
            est = TrafficStateEstimate(
                status="STALE",
                simulation_s=est.simulation_s,
                sample_tick=est.sample_tick,
                age_s=age,
                is_fresh=False,
                unavailable_reason="INJECTED_STALE_OBSERVATION",
                active_vehicle_count=0,
                unavailable_vehicle_count=0,
                lanes={},
                edges={},
                junctions={},
                corridors={},
                scheduled_event_phase=None,
                scheduled_event_case=None,
                scheduled_event_lanes=(),
            )
            self._latest = est
            return est, True

        if snapshot is None or getattr(snapshot, "engine", None) is None:
            return self.mark_unavailable(sim_s, tick, "NO_ENGINE_SNAPSHOT"), True

        if not force and not self.should_sample(sim_s, tick):
            if self._latest is not None:
                age = max(0.0, sim_s - self._latest.simulation_s)
                is_fresh = age <= self.config.max_observation_age_s
                refreshed = TrafficStateEstimate(
                    status=self._latest.status if is_fresh else "STALE",
                    simulation_s=self._latest.simulation_s,
                    sample_tick=self._latest.sample_tick,
                    age_s=age,
                    is_fresh=is_fresh,
                    unavailable_reason=self._latest.unavailable_reason
                    if is_fresh
                    else "OBSERVATION_AGE_EXCEEDED",
                    active_vehicle_count=self._latest.active_vehicle_count,
                    unavailable_vehicle_count=self._latest.unavailable_vehicle_count,
                    lanes=self._latest.lanes,
                    edges=self._latest.edges,
                    junctions=self._latest.junctions,
                    corridors=self._latest.corridors,
                    scheduled_event_phase=self._latest.scheduled_event_phase,
                    scheduled_event_case=self._latest.scheduled_event_case,
                    scheduled_event_lanes=self._latest.scheduled_event_lanes,
                )
                self._latest = refreshed
                return refreshed, False

        eng_state = snapshot.engine
        if tick < self._last_sample_tick:
            self._prev_lane_vehicles.clear()

        dt_s = None if self._last_sample_s is None else sim_s - self._last_sample_s
        if dt_s is not None and dt_s <= 0:
            dt_s = None

        # If all expected vehicles are unavailable from TraCI, report UNAVAILABLE explicitly.
        if eng_state.unavailable and not eng_state.vehicles and eng_state.min_expected > 0:
            self._prev_lane_vehicles.clear()
            return self.mark_unavailable(sim_s, tick, "VEHICLE_SUBSCRIPTION_UNAVAILABLE"), True

        # Active scheduled scenario restrictions (read from EventEngine/ScheduledClosure if present)
        ev = getattr(engine, "event_engine", None) if engine is not None else None
        ev_phase = getattr(ev, "phase", None)
        ev_case = None
        ev_lanes: tuple[str, ...] = ()
        lane_restrictions: dict[str, LaneRestrictionState] = {}
        if ev is not None and getattr(ev, "arm", "event") == "event":
            plan = getattr(ev, "plan", {}) or {}
            ev_case = plan.get("case")
            if ev_phase == "ACTIVE":
                if "actions" in plan:
                    ev_lanes = tuple(a["lane_id"] for a in plan["actions"])
                    for act in plan["actions"]:
                        lid = act["lane_id"]
                        if act["kind"] == "speed_cap":
                            lane_restrictions[lid] = LaneRestrictionState(
                                speed_cap_mps=float(act["speed_mps"]),
                                closed_classes=(),
                                source="SCHEDULED_SCENARIO_EVENT",
                            )
                        elif act["kind"] == "class_close":
                            lane_restrictions[lid] = LaneRestrictionState(
                                speed_cap_mps=None,
                                closed_classes=tuple(act.get("classes", ())),
                                source="SCHEDULED_SCENARIO_EVENT",
                            )
                elif "lane_id" in plan:
                    lid = plan["lane_id"]
                    ev_lanes = (lid,)
                    lane_restrictions[lid] = LaneRestrictionState(
                        speed_cap_mps=None,
                        closed_classes=tuple(plan.get("classes", ())),
                        source="SCHEDULED_SCENARIO_EVENT",
                    )

        # Group active vehicles by lane in O(V) without scanning empty network lanes
        by_lane: dict[str, list[Any]] = defaultdict(list)
        for v in eng_state.vehicles:
            if v.lane_id in self.topology.lanes:
                by_lane[v.lane_id].append(v)

        relevant_lanes = (
            set(by_lane) | set(self._prev_lane_vehicles) | set(lane_restrictions)
        ) & set(self.topology.lanes)

        lane_states: dict[str, LaneTrafficState] = {}
        next_prev: dict[str, set[str]] = {}
        by_edge_lanes: dict[str, list[LaneTrafficState]] = defaultdict(list)

        for lid in sorted(relevant_lanes):
            linfo = self.topology.lanes[lid]
            vs = by_lane.get(lid, [])
            curr_ids = {v.vehicle_id for v in vs}
            if curr_ids:
                next_prev[lid] = curr_ids
            count = len(vs)
            if vs:
                mean_speed: float | None = sum(v.speed_mps for v in vs) / count
                halting = sum(1 for v in vs if v.speed_mps < HALTING_SPEED_MPS)
                occ = min(1.0, sum(v.length_m for v in vs) / linfo.length_m)
                queue_m = min(
                    linfo.length_m,
                    sum(v.length_m + HALTE_HEADWAY_M for v in vs if v.speed_mps < HALTING_SPEED_MPS),
                )
            else:
                mean_speed = None
                halting = 0
                occ = 0.0
                queue_m = 0.0

            if dt_s is not None:
                entries = len(curr_ids - self._prev_lane_vehicles.get(lid, set()))
                flow: float | None = entries * 3600.0 / dt_s
            else:
                flow = None

            restr = lane_restrictions.get(lid, LaneRestrictionState())
            ls = LaneTrafficState(
                lane_id=lid,
                edge_id=linfo.edge_id,
                vehicle_count=count,
                speed_mps=mean_speed,
                flow_veh_per_h=flow,
                occupancy=occ,
                halting_count=halting,
                queue_m=queue_m,
                restriction=restr,
                provenance="MEASURED" if count > 0 else "ESTIMATED",
            )
            lane_states[lid] = ls
            by_edge_lanes[linfo.edge_id].append(ls)

        # Ensure edges with restricted or TLS-adjacent lanes appear when relevant
        active_edge_ids = set(by_edge_lanes)
        for tl in self.topology.tls_links:
            active_edge_ids.update(self.topology.tls_incoming_edges.get(tl, ()))
            active_edge_ids.update(self.topology.tls_outgoing_edges.get(tl, ()))

        prelim_edge_occ: dict[str, float] = {}
        edge_raw_rows: dict[str, dict[str, Any]] = {}
        for eid in sorted(active_edge_ids):
            einfo = self.topology.edges.get(eid)
            if einfo is None:
                continue
            ls_list = by_edge_lanes.get(eid, [])
            veh_count = sum(x.vehicle_count or 0 for x in ls_list)
            halting_sum = sum(x.halting_count or 0 for x in ls_list)
            weighted_speed_num = sum(
                (x.speed_mps or 0.0) * (x.vehicle_count or 0)
                for x in ls_list
                if x.speed_mps is not None and x.vehicle_count
            )
            edge_speed = weighted_speed_num / veh_count if veh_count > 0 else None
            eff_free = einfo.free_speed_mps
            speed_cap = None
            closed_cls: set[str] = set()
            src = "NONE"
            for lid in einfo.lane_ids:
                r = lane_restrictions.get(lid)
                if r and r.source != "NONE":
                    src = r.source
                    if r.speed_cap_mps is not None:
                        speed_cap = (
                            r.speed_cap_mps if speed_cap is None else min(speed_cap, r.speed_cap_mps)
                        )
                    closed_cls.update(r.closed_classes)
            speed_ratio = (edge_speed / eff_free) if edge_speed is not None else None
            lane_occs = [
                x.occupancy for x in ls_list if x.occupancy is not None
            ]
            # Average occupancy across all lanes on edge (unmentioned lanes have 0 vehicles)
            edge_occ = sum(lane_occs) / max(1, len(einfo.lane_ids))
            edge_queue = max((x.queue_m or 0.0 for x in ls_list), default=0.0)
            flows = [x.flow_veh_per_h for x in ls_list if x.flow_veh_per_h is not None]
            edge_flow = sum(flows) if flows else None
            prelim_edge_occ[eid] = edge_occ
            edge_raw_rows[eid] = {
                "einfo": einfo,
                "veh_count": veh_count,
                "edge_speed": edge_speed,
                "speed_ratio": speed_ratio,
                "edge_flow": edge_flow,
                "edge_occ": edge_occ,
                "halting_sum": halting_sum,
                "edge_queue": edge_queue,
                "restr": LaneRestrictionState(
                    speed_cap_mps=speed_cap,
                    closed_classes=tuple(sorted(closed_cls)),
                    source=src,
                ),
            }

        edge_states: dict[str, EdgeTrafficState] = {}
        for eid, row in edge_raw_rows.items():
            down_occ = max(
                (prelim_edge_occ.get(nxt, 0.0) for nxt in self.topology.outgoing_edges.get(eid, ())),
                default=0.0,
            )
            edge_states[eid] = EdgeTrafficState(
                edge_id=eid,
                corridor_id=self.topology.edge_to_corridor.get(eid, "corridor-001"),
                vehicle_count=row["veh_count"],
                speed_mps=row["edge_speed"],
                speed_ratio=row["speed_ratio"],
                flow_veh_per_h=row["edge_flow"],
                occupancy=row["edge_occ"],
                halting_count=row["halting_sum"],
                queue_m=row["edge_queue"],
                downstream_congestion=down_occ,
                active_restriction=row["restr"],
                lane_ids=row["einfo"].lane_ids,
            )

        # Junction state for TLS nodes (targeted TraCI timing lookup only for TLS)
        conn = getattr(engine, "conn", None) if engine is not None else None
        junction_states: dict[str, JunctionTrafficState] = {}
        for sig in eng_state.signals:
            tid = sig.signal_id
            spent_s: float | None = None
            next_switch_s: float | None = None
            remaining_s: float | None = None
            phase_count: int | None = None
            if conn is not None:
                try:
                    tl_api = conn.trafficlight
                    if tid not in self._tls_programs_cache:
                        self._tls_programs_cache[tid] = {
                            p.programID: p for p in tl_api.getAllProgramLogics(tid)
                        }
                    logic = self._tls_programs_cache[tid].get(sig.program_id)
                    if logic is not None:
                        phase_count = len(logic.phases)
                    spent_s = float(tl_api.getSpentDuration(tid))
                    next_switch_s = float(tl_api.getNextSwitch(tid))
                    if math.isfinite(next_switch_s):
                        remaining_s = max(0.0, next_switch_s - sim_s)
                except Exception:
                    spent_s = None
                    next_switch_s = None
                    remaining_s = None

            inc_edges = self.topology.tls_incoming_edges.get(tid, ())
            out_edges = self.topology.tls_outgoing_edges.get(tid, ())
            inc_veh = sum(edge_states[e].vehicle_count for e in inc_edges if e in edge_states)
            inc_halt = sum(edge_states[e].halting_count for e in inc_edges if e in edge_states)
            down_max = max(
                (edge_states[e].occupancy for e in out_edges if e in edge_states),
                default=0.0,
            )
            pressures: dict[str, float] = {}
            seen_pairs: set[tuple[str, str]] = set()
            for link in self.topology.tls_links.get(tid, ()):
                pair = (link.from_edge, link.to_edge)
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                fe_state = edge_states.get(link.from_edge)
                te_state = edge_states.get(link.to_edge)
                up_q = (fe_state.halting_count + 0.5 * fe_state.vehicle_count) if fe_state else 0.0
                down_q = (te_state.halting_count + 2.0 * te_state.occupancy) if te_state else 0.0
                pressures[f"{link.from_edge}->{link.to_edge}"] = round(max(0.0, up_q - 0.5 * down_q), 3)

            junction_states[tid] = JunctionTrafficState(
                tls_id=tid,
                corridor_id=self.topology.tls_to_corridor.get(tid, "corridor-001"),
                program_id=sig.program_id,
                phase_index=sig.phase_index,
                state=sig.state,
                spent_s=spent_s,
                next_switch_s=next_switch_s,
                remaining_s=remaining_s,
                phase_count=phase_count,
                incoming_vehicles=inc_veh,
                incoming_halting=inc_halt,
                downstream_max_occupancy=down_max,
                movement_pressures=pressures,
            )

        # Corridor summaries
        corr_edges: dict[str, list[EdgeTrafficState]] = defaultdict(list)
        for es in edge_states.values():
            corr_edges[es.corridor_id].append(es)
        corridor_states: dict[str, CorridorTrafficState] = {}
        for cid in sorted(self.topology.corridors):
            es_list = corr_edges.get(cid, [])
            ratios = [e.speed_ratio for e in es_list if e.speed_ratio is not None]
            spillbacks = tuple(
                e.edge_id
                for e in es_list
                if e.downstream_congestion >= self.config.spillback_downstream_occupancy
                and e.halting_count >= self.config.halting_threshold
            )
            incidents = sum(1 for e in es_list if e.active_restriction.source != "NONE")
            corridor_states[cid] = CorridorTrafficState(
                corridor_id=cid,
                vehicle_count=sum(e.vehicle_count for e in es_list),
                halting_count=sum(e.halting_count for e in es_list),
                mean_speed_ratio=(sum(ratios) / len(ratios)) if ratios else None,
                max_occupancy=max((e.occupancy for e in es_list), default=0.0),
                total_queue_m=sum(e.queue_m for e in es_list),
                active_incidents=incidents,
                spillback_edges=spillbacks,
            )

        self._prev_lane_vehicles = next_prev
        self._last_sample_s = sim_s
        self._last_sample_tick = tick

        est = TrafficStateEstimate(
            status="AVAILABLE",
            simulation_s=sim_s,
            sample_tick=tick,
            age_s=0.0,
            is_fresh=True,
            unavailable_reason=None,
            active_vehicle_count=len(eng_state.vehicles),
            unavailable_vehicle_count=len(eng_state.unavailable),
            lanes=lane_states,
            edges=edge_states,
            junctions=junction_states,
            corridors=corridor_states,
            scheduled_event_phase=ev_phase,
            scheduled_event_case=ev_case,
            scheduled_event_lanes=ev_lanes,
        )
        self._latest = est
        return est, True
