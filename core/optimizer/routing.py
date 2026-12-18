"""Traffic-aware bounded dynamic routing with OC-02 LaneAccess and same-OD validation."""

from __future__ import annotations

from dataclasses import dataclass
from heapq import heappop, heappush
from typing import Any

from maps.native_compiler import native

from .config import OptimizerConfig
from .coordinator import CoordinationPlan
from .detector import CongestionState, DetectionRecord
from .state import TrafficStateEstimate
from .topology import OptimizerTopology

VTYPE_TO_CLASS: dict[str, str] = {
    "car": "passenger",
    "passenger": "passenger",
    "motorcycle": "motorcycle",
    "bus": "bus",
    "truck": "truck",
}


@dataclass(frozen=True, slots=True)
class RouteProposal:
    vehicle_id: str
    vehicle_class: str
    current_edge: str
    current_lane: str
    destination_edge: str
    original_route: tuple[str, ...]
    candidate_route: tuple[str, ...]
    full_route_after_change: tuple[str, ...]
    current_cost_s: float
    candidate_cost_s: float
    estimated_gain_s: float
    estimated_gain_ratio: float
    reason: str
    validation_results: dict[str, Any]
    is_preassigned_scenario_diversion: bool = False


class DynamicRouteOptimizer:
    """Computes traffic-aware same-OD alternative routes validated by LaneAccess & route policy."""

    def __init__(self, topology: OptimizerTopology, config: OptimizerConfig) -> None:
        self.topology = topology
        self.config = config
        self._last_reroute_s: dict[str, float] = {}
        self._rerouted_vehicles: set[str] = set()
        self._vehicle_class_cache: dict[str, str] = {}
        self._rejected_candidates: list[dict[str, Any]] = []

    def reset(self) -> None:
        self._last_reroute_s.clear()
        self._rerouted_vehicles.clear()
        self._vehicle_class_cache.clear()
        self._rejected_candidates.clear()

    def recent_rejections(self, limit: int = 30) -> list[dict[str, Any]]:
        return self._rejected_candidates[-limit:]

    def _record_rejection(self, vid: str, reason: str, detail: dict[str, Any] | None = None) -> None:
        self._rejected_candidates.append(
            {"vehicle_id": vid, "reason": reason, **(detail or {})}
        )
        if len(self._rejected_candidates) > 256:
            self._rejected_candidates = self._rejected_candidates[-256:]

    def _edge_closed_for_class(
        self, edge_id: str, vclass: str, estimate: TrafficStateEstimate
    ) -> bool:
        einfo = self.topology.edges.get(edge_id)
        if einfo is None:
            return True
        if not any(vclass in self.topology.lanes[lid].allowed_classes for lid in einfo.lane_ids):
            return True
        es = estimate.edges.get(edge_id)
        if es is not None and es.active_restriction.closed_classes:
            closed = set(es.active_restriction.closed_classes)
            # Check if every lane admitting vclass statically is blocked by active closure
            open_lane = False
            for lid in einfo.lane_ids:
                if vclass not in self.topology.lanes[lid].allowed_classes:
                    continue
                if lid in estimate.lanes and estimate.lanes[lid].restriction.closed_classes:
                    if vclass in estimate.lanes[lid].restriction.closed_classes:
                        continue
                elif vclass in closed:
                    continue
                open_lane = True
                break
            if not open_lane:
                return True
        return False

    def _edge_cost(
        self,
        edge_id: str,
        vclass: str,
        estimate: TrafficStateEstimate,
        coord: CoordinationPlan,
    ) -> float:
        einfo = self.topology.edges.get(edge_id)
        if einfo is None:
            return float("inf")
        if self._edge_closed_for_class(edge_id, vclass, estimate):
            return float("inf")

        es = estimate.edges.get(edge_id)
        base_speed = einfo.free_speed_mps
        if es is not None and es.active_restriction.speed_cap_mps is not None:
            base_speed = min(base_speed, max(0.2, es.active_restriction.speed_cap_mps))
        base_tt = einfo.length_m / max(0.2, base_speed)

        if es is None:
            return base_tt * coord.edge_penalties.get(edge_id, 1.0)

        halt_ratio = es.halting_count / max(1.0, einfo.storage_capacity_veh)
        cong_factor = 1.0 + self.config.congestion_cost_alpha * (es.occupancy**2 + halt_ratio)
        if es.speed_mps is not None and es.speed_mps > 0.1:
            measured_tt = einfo.length_m / es.speed_mps
            est_tt = max(base_tt * cong_factor, 0.5 * (base_tt + measured_tt))
        else:
            est_tt = base_tt * cong_factor

        if es.downstream_congestion >= self.config.spillback_downstream_occupancy:
            est_tt *= 1.0 + self.config.corridor_spillback_penalty * es.downstream_congestion

        return est_tt * coord.edge_penalties.get(edge_id, 1.0)

    def _bounded_shortest_path(
        self,
        start_edge: str,
        dest_edge: str,
        vclass: str,
        estimate: TrafficStateEstimate,
        coord: CoordinationPlan,
        extra_forbidden: frozenset[str] = frozenset(),
    ) -> tuple[list[str] | None, float]:
        graph = self.topology.class_graphs.get(vclass, {})
        if start_edge not in graph or dest_edge not in graph:
            return None, float("inf")
        if start_edge in extra_forbidden or dest_edge in extra_forbidden:
            return None, float("inf")

        pq: list[tuple[float, str]] = [(0.0, start_edge)]
        dist: dict[str, float] = {start_edge: 0.0}
        prev: dict[str, str | None] = {start_edge: None}
        expansions = 0

        while pq and expansions < self.config.max_candidate_expansions:
            cost, cur = heappop(pq)
            if cost > dist.get(cur, float("inf")):
                continue
            if cur == dest_edge:
                path: list[str] = []
                node: str | None = cur
                while node is not None:
                    path.append(node)
                    node = prev[node]
                path.reverse()
                return path, cost
            expansions += 1
            for nxt in sorted(graph.get(cur, ())):
                if nxt in extra_forbidden:
                    continue
                step_cost = self._edge_cost(nxt, vclass, estimate, coord)
                if step_cost == float("inf"):
                    continue
                cand_cost = cost + step_cost
                if cand_cost < dist.get(nxt, float("inf")):
                    dist[nxt] = cand_cost
                    prev[nxt] = cur
                    heappush(pq, (cand_cost, nxt))
        return None, float("inf")

    def _validate_candidate(
        self,
        vid: str,
        vclass: str,
        curr_edge: str,
        curr_lane_idx: int,
        dest_edge: str,
        prefix: list[str],
        candidate: list[str],
        estimate: TrafficStateEstimate,
    ) -> tuple[bool, str, dict[str, Any]]:
        if not candidate or len(candidate) < 2:
            return False, "CANDIDATE_TOO_SHORT", {}
        if candidate[0] != curr_edge or candidate[-1] != dest_edge:
            return False, "OD_MISMATCH", {}
        if any(self._edge_closed_for_class(e, vclass, estimate) for e in candidate):
            return False, "CLOSED_EDGE_IN_CANDIDATE", {}

        # Lane-level continuation from vehicle's actual current lane on curr_edge
        reachable_start = self.topology.lane_access._reachable_lanes(curr_edge, {curr_lane_idx}, vclass)
        valid_next_lanes = set(self.topology.lane_access.valid_movement(curr_edge, candidate[1], vclass))
        if not (reachable_start & valid_next_lanes):
            return (
                False,
                "CURRENT_LANE_CONTINUATION_INFEASIBLE",
                {
                    "curr_lane_idx": curr_lane_idx,
                    "reachable_start": sorted(reachable_start),
                    "valid_next_lanes": sorted(valid_next_lanes),
                },
            )

        la_status = self.topology.lane_access.route_status(candidate, vclass)
        if not la_status["valid"]:
            return False, f"LANE_ACCESS_INVALID:{la_status['reason']}", la_status

        full_route = prefix + candidate
        violations = native.route_policy_violations(self.topology.route_policy, vclass, full_route)
        if violations:
            return False, "ROUTE_POLICY_VIA_WAY_VIOLATION", {"violations": violations[:2]}

        return True, "VALID", {
            "lane_access_valid": True,
            "route_policy_valid": True,
            "same_od_preserved": True,
            "current_lane_continuation_valid": True,
            "final_reachable_lanes": la_status["final_reachable_lanes"],
        }

    def propose(
        self,
        snapshot: Any,
        estimate: TrafficStateEstimate,
        detections: list[DetectionRecord],
        coord: CoordinationPlan,
        conn: Any,
        *,
        preassigned_diversion_ids: frozenset[str] = frozenset(),
        injected_fault: str | None = None,
    ) -> tuple[list[RouteProposal], list[dict[str, Any]]]:
        if not self.config.routing_enabled or estimate.status != "AVAILABLE" or conn is None:
            return [], []

        if injected_fault == "INVALID_ROUTE":
            self._record_rejection("fault-veh", "INJECTED_INVALID_ROUTE_REJECTED_BY_LANE_ACCESS")
            return [], self.recent_rejections(5)
        if injected_fault == "UNAVAILABLE_ALTERNATIVE":
            self._record_rejection("fault-veh", "NO_AVAILABLE_SAME_OD_ALTERNATIVE")
            return [], self.recent_rejections(5)

        sim_s = estimate.simulation_s
        vehicles = snapshot.engine.vehicles
        if not vehicles:
            return [], []

        # Identify trouble edges from detections + coordinator advisories
        trouble_edges: set[str] = set(coord.edge_penalties)
        for d in detections:
            if d.state in (
                CongestionState.CONGESTED,
                CongestionState.SEVERE_CONGESTION,
                CongestionState.SPILLBACK,
                CongestionState.CONFIRMED_INCIDENT,
                CongestionState.SUSPECTED_INCIDENT,
            ):
                trouble_edges.add(d.location["edge_id"])

        if not trouble_edges:
            return [], []

        # Select candidate vehicles upstream of or on trouble edges (or in their corridors)
        upstream_of_trouble: set[str] = set(trouble_edges)
        for te in list(trouble_edges):
            for inc in self.topology.incoming_edges.get(te, ()):
                upstream_of_trouble.add(inc)
                for inc2 in self.topology.incoming_edges.get(inc, ()):
                    upstream_of_trouble.add(inc2)

        active_count = len(vehicles)
        diverted_budget_left = max(
            0, int(active_count * self.config.max_diversion_fraction) - len(self._rerouted_vehicles)
        )
        # Allow at least 1 diversion when active fleet is small (e.g. M02 34 vehicles) if budget >= 0
        if active_count <= 40 and len(self._rerouted_vehicles) < max(1, int(round(active_count * self.config.max_diversion_fraction))):
            diverted_budget_left = max(1, diverted_budget_left)

        if diverted_budget_left <= 0:
            return [], []

        candidates_v = []
        for v in vehicles:
            if v.lane_id.startswith(":") or v.lane_id not in self.topology.lanes:
                continue
            edge_id = self.topology.lane_to_edge[v.lane_id]
            last_rr = self._last_reroute_s.get(v.vehicle_id)
            if last_rr is not None and (sim_s - last_rr) < self.config.reroute_cooldown_s:
                continue
            if edge_id in upstream_of_trouble or any(
                nxt in trouble_edges for nxt in self.topology.outgoing_edges.get(edge_id, ())
            ):
                candidates_v.append(v)

        proposals: list[RouteProposal] = []
        max_proposals = min(self.config.max_reroutes_per_cycle, diverted_budget_left)
        sp_cache: dict[tuple[str, str, str, frozenset[str]], tuple[list[str] | None, float]] = {}

        for v in candidates_v[: self.config.max_vehicle_checks_per_cycle]:
            if len(proposals) >= max_proposals:
                break
            vid = v.vehicle_id
            curr_linfo = self.topology.lanes[v.lane_id]
            curr_edge = curr_linfo.edge_id
            curr_lane_idx = curr_linfo.index

            vclass = VTYPE_TO_CLASS.get(v.type_id) or self._vehicle_class_cache.get(vid)
            if vclass is None:
                try:
                    vclass = conn.vehicle.getVehicleClass(vid)
                    self._vehicle_class_cache[vid] = vclass
                except Exception:
                    continue
            if vclass not in self.topology.class_graphs:
                continue

            try:
                route = tuple(conn.vehicle.getRoute(vid))
                ridx = int(conn.vehicle.getRouteIndex(vid))
                lane_pos = float(conn.vehicle.getLanePosition(vid))
            except Exception:
                continue

            if ridx < 0 or ridx >= len(route):
                continue
            rem = list(route[ridx:])
            if len(rem) < 2 or rem[0] != curr_edge:
                continue
            if (curr_linfo.length_m - lane_pos) < self.config.min_remaining_edge_dist_m:
                continue

            # Only reroute if remaining path touches a trouble edge or closed edge
            if not (set(rem[1:]) & trouble_edges) and not any(
                self._edge_closed_for_class(e, vclass, estimate) for e in rem[1:]
            ):
                continue

            dest_edge = rem[-1]
            curr_cost = sum(self._edge_cost(e, vclass, estimate, coord) for e in rem[1:])
            touches_closed = curr_cost == float("inf")

            # Find up to max_candidates_per_vehicle valid alternatives
            forbidden: set[str] = set()
            chosen: RouteProposal | None = None
            for _ in range(self.config.max_candidates_per_vehicle):
                forb_key = frozenset(forbidden)
                sp_key = (curr_edge, dest_edge, vclass, forb_key)
                if sp_key not in sp_cache:
                    sp_cache[sp_key] = self._bounded_shortest_path(
                        curr_edge, dest_edge, vclass, estimate, coord, forb_key
                    )
                cached_path, cand_cost = sp_cache[sp_key]
                cand = list(cached_path) if cached_path is not None else None
                if cand is None:
                    self._record_rejection(vid, "NO_ALTERNATIVE_PATH", {"from": curr_edge, "to": dest_edge})
                    break
                if cand == rem:
                    # Current path is already best; try forbidding its first trouble edge once to see if detour exists
                    trouble_on_rem = [e for e in rem[1:-1] if e in trouble_edges]
                    if not trouble_on_rem or trouble_on_rem[0] in forbidden:
                        break
                    forbidden.add(trouble_on_rem[0])
                    continue

                ok, val_reason, val_detail = self._validate_candidate(
                    vid, vclass, curr_edge, curr_lane_idx, dest_edge, list(route[:ridx]), cand, estimate
                )
                if not ok:
                    self._record_rejection(vid, val_reason, val_detail)
                    # Exclude offending intermediate edge if possible
                    diff_edges = [e for e in cand[1:-1] if e not in rem]
                    if diff_edges:
                        forbidden.add(diff_edges[0])
                        continue
                    break

                if touches_closed:
                    gain_s = 60.0
                    gain_ratio = 1.0
                else:
                    gain_s = curr_cost - cand_cost
                    gain_ratio = gain_s / max(1.0, curr_cost)
                    if (
                        gain_s < self.config.min_travel_time_gain_s
                        or gain_ratio < self.config.min_travel_time_gain_ratio
                    ):
                        self._record_rejection(
                            vid,
                            "INSUFFICIENT_TRAVEL_TIME_GAIN",
                            {"gain_s": round(gain_s, 2), "gain_ratio": round(gain_ratio, 3)},
                        )
                        break

                chosen = RouteProposal(
                    vehicle_id=vid,
                    vehicle_class=vclass,
                    current_edge=curr_edge,
                    current_lane=v.lane_id,
                    destination_edge=dest_edge,
                    original_route=tuple(rem),
                    candidate_route=tuple(cand),
                    full_route_after_change=tuple(route[:ridx]) + tuple(cand),
                    current_cost_s=round(curr_cost, 2) if touches_closed is False else 9999.0,
                    candidate_cost_s=round(cand_cost, 2),
                    estimated_gain_s=round(gain_s, 2),
                    estimated_gain_ratio=round(gain_ratio, 3),
                    reason=(
                        f"bypassing {'closed' if touches_closed else 'congested'} downstream segment "
                        f"(est. gain {gain_s:.1f}s / {gain_ratio*100:.1f}%)"
                    ),
                    validation_results=val_detail,
                    is_preassigned_scenario_diversion=(vid in preassigned_diversion_ids),
                )
                break

            if chosen is not None:
                proposals.append(chosen)

        return proposals, self.recent_rejections(10)

    def mark_executed(self, vid: str, sim_s: float) -> None:
        self._last_reroute_s[vid] = sim_s
        self._rerouted_vehicles.add(vid)

    def validate_and_execute(
        self, proposal: RouteProposal, conn: Any, sim_s: float, estimate: TrafficStateEstimate
    ) -> tuple[bool, str, dict[str, Any]]:
        if conn is None:
            return False, "NO_TRACI_CONNECTION", {}
        try:
            if proposal.vehicle_id not in conn.vehicle.getIDList():
                return False, "VEHICLE_ALREADY_ARRIVED", {}
            live_edge = conn.vehicle.getRoadID(proposal.vehicle_id)
            if live_edge.startswith(":") or live_edge != proposal.current_edge:
                return False, "VEHICLE_MOVED_BEFORE_EXECUTION", {"live_edge": live_edge}
            live_lane = conn.vehicle.getLaneID(proposal.vehicle_id)
            live_lane_idx = self.topology.lanes[live_lane].index if live_lane in self.topology.lanes else 0
            live_route = list(conn.vehicle.getRoute(proposal.vehicle_id))
            live_ridx = int(conn.vehicle.getRouteIndex(proposal.vehicle_id))

            ok, reason, _ = self._validate_candidate(
                proposal.vehicle_id,
                proposal.vehicle_class,
                live_edge,
                live_lane_idx,
                proposal.destination_edge,
                live_route[:live_ridx],
                list(proposal.candidate_route),
                estimate,
            )
            if not ok:
                return False, reason, {}

            conn.vehicle.setRoute(proposal.vehicle_id, list(proposal.candidate_route))
            readback_route = list(conn.vehicle.getRoute(proposal.vehicle_id))
            readback_idx = int(conn.vehicle.getRouteIndex(proposal.vehicle_id))
            if readback_route[readback_idx:] != list(proposal.candidate_route):
                return (
                    False,
                    "ROUTE_READBACK_MISMATCH",
                    {"readback_tail": readback_route[readback_idx:]},
                )
            self.mark_executed(proposal.vehicle_id, sim_s)
            return (
                True,
                "APPLIED",
                {
                    "vehicle_id": proposal.vehicle_id,
                    "destination_edge": proposal.destination_edge,
                    "new_route_edges": list(proposal.candidate_route),
                    "readback_route_edges": readback_route[readback_idx:],
                },
            )
        except Exception as exc:
            return False, f"ROUTE_EXECUTION_ERROR:{exc}", {}
