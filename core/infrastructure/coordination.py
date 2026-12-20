"""Deterministic hierarchical distributed resource coordination (OC-05C).

Connects existing congestion/incident detections, fixed & UAV sensor observations,
cluster-to-station mappings, GuardStations, UAV fleet, signals and VMS through
a single authoritative simulation clock (``simulation_ms``).

Hierarchy & constraints:
* ``IOC -> GuardStation -> COMMAND_UAV -> MEMBER_UAV`` decision/command authority
  without duplicating device records.
* Fixed devices remain directly linked to ``GuardStation`` (no forced hop through ``COMMAND_UAV``).
* Never equates ``station_id`` with ``cluster_id``.
* Never replaces ``TrafficStateEstimator`` SUMO inputs with camera aggregates; every
  mission and coordination action records its explicit input provenance.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import math
from typing import Any

from core.optimizer.detector import CongestionState

from .catalog import need
from .registry import DeviceRecord, DeviceType, InfrastructureRegistry
from .uav import GuardStation, StationResourceManager, UavState, UavUnit

ACTIONABLE_CONGESTION = frozenset(
    {
        CongestionState.CONGESTED.value,
        CongestionState.SEVERE_CONGESTION.value,
        CongestionState.SPILLBACK.value,
        CongestionState.SUSPECTED_INCIDENT.value,
        CongestionState.CONFIRMED_INCIDENT.value,
    }
)

PRIORITY_BY_STATE: dict[str, int] = {
    CongestionState.CONFIRMED_INCIDENT.value: 100,
    CongestionState.SUSPECTED_INCIDENT.value: 90,
    CongestionState.SPILLBACK.value: 80,
    CongestionState.SEVERE_CONGESTION.value: 70,
    CongestionState.CONGESTED.value: 50,
}


@dataclass(frozen=True, slots=True)
class CoordinationConfig:
    """Uses OC-04 optimizer cadences (2s obs, 5s local, 30s supervisory) on simulation clock."""

    local_decision_interval_s: float = 5.0
    supervisory_interval_s: float = 30.0
    mission_dedup_cooldown_s: float = 20.0
    scale_cooldown_s: float = 15.0
    scale_up_persistence: int = 2
    scale_down_persistence: int = 3
    min_active_scouts_per_station: int = 1
    max_active_scouts_per_station: int = 2
    uav_loiter_s: float = 10.0

    def __post_init__(self) -> None:
        need(self.local_decision_interval_s > 0, "local_decision_interval_s must be positive")
        need(
            self.supervisory_interval_s >= self.local_decision_interval_s,
            "supervisory_interval_s must be >= local_decision_interval_s",
        )
        need(self.scale_up_persistence >= 1 and self.scale_down_persistence >= 1, "persistence >= 1")


@dataclass
class MissionRequest:
    request_id: str
    request_key: str
    kind: str  # FILL_CAMERA_GAP | OBSERVE_CONGESTION
    priority: int
    cluster_id: str
    responsible_station_id: str | None
    target_edge_id: str | None
    target_device_id: str | None
    target_xyz_m: tuple[float, float, float]
    required_role: str
    input_provenance: str  # SENSOR_OBSERVATION_GAP | SUMO_GROUND_TRUTH_DETECTION
    created_sim_ms: int
    status: str = "PENDING"  # PENDING | PROPOSED | DISPATCHED | SKIPPED_COVERED | OBSERVE_ONLY | UNAVAILABLE | COMPLETED | REJECTED
    assigned_uav_id: str | None = None
    assigned_station_id: str | None = None
    mission_id: str | None = None
    reason: str = ""
    uav_feedback: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "request_key": self.request_key,
            "kind": self.kind,
            "priority": self.priority,
            "cluster_id": self.cluster_id,
            "responsible_station_id": self.responsible_station_id,
            "target_edge_id": self.target_edge_id,
            "target_device_id": self.target_device_id,
            "target_xyz_m": [round(float(v), 2) for v in self.target_xyz_m],
            "required_role": self.required_role,
            "input_provenance": self.input_provenance,
            "created_sim_ms": self.created_sim_ms,
            "status": self.status,
            "assigned_uav_id": self.assigned_uav_id,
            "assigned_station_id": self.assigned_station_id,
            "mission_id": self.mission_id,
            "reason": self.reason,
            "uav_feedback": self.uav_feedback,
        }


class ClusterStationBinder:
    """Explicit cluster_id <-> station_id service binder reusing ClusterTopology / catalog / topology.

    Maintains separate cluster and station namespaces; never equates ``station_id == cluster_id``.
    """

    def __init__(
        self,
        registry: InfrastructureRegistry,
        *,
        topology: Any = None,
        cluster_topology: Any = None,
        lane_shapes: dict[str, list[tuple[float, float, float]]] | None = None,
        service_links: list[dict[str, Any]] | None = None,
    ) -> None:
        self.registry = registry
        self.topology = topology
        self.cluster_topology = cluster_topology
        self.lane_shapes = lane_shapes or {}
        self.stations: dict[str, DeviceRecord] = {
            d.device_id: d for d in registry.by_type(DeviceType.GUARD_STATION)
        }
        self.cluster_to_stations: dict[str, list[str]] = defaultdict(list)
        self.edge_to_cluster: dict[str, str] = {}
        self.edge_to_point: dict[str, tuple[float, float, float]] = {}
        self.relation_rows: list[dict[str, Any]] = []
        self._build(service_links or ())

    def _build(self, service_links: Any) -> None:
        # 1. Explicit ClusterTopology station_mapping (GD2-B2 / OC-05 cluster partition)
        seen_pairs: set[tuple[str, str]] = set()
        if self.cluster_topology is not None:
            for lid, cid in getattr(self.cluster_topology, "membership", {}).items():
                eid = (
                    self.topology.lane_to_edge.get(lid, lid.rsplit("_", 1)[0])
                    if self.topology is not None
                    else lid.rsplit("_", 1)[0]
                )
                self.edge_to_cluster.setdefault(eid, cid)
            for row in getattr(self.cluster_topology, "station_mapping", []):
                sid = row["station_id"]
                cid = row["cluster_id"]
                need(sid != cid, f"cluster_id and station_id must remain distinct: {sid}")
                if sid in self.stations and (cid, sid) not in seen_pairs:
                    seen_pairs.add((cid, sid))
                    self.cluster_to_stations[cid].append(sid)
                    self.relation_rows.append(
                        {
                            "cluster_id": cid,
                            "station_id": sid,
                            "service_lane_count": int(row.get("service_lane_count", 0)),
                            "source": "CLUSTER_TOPOLOGY_STATION_MAPPING",
                        }
                    )

        # 2. OptimizerTopology corridors -> cluster IDs + geometry points
        if self.topology is not None:
            for eid, cid in getattr(self.topology, "edge_to_corridor", {}).items():
                self.edge_to_cluster.setdefault(eid, cid)

        # 3. Lane shapes -> approximate edge midpoints
        for lid, pts in self.lane_shapes.items():
            if not pts:
                continue
            eid = (
                self.topology.lane_to_edge.get(lid, lid.rsplit("_", 1)[0])
                if self.topology is not None
                else lid.rsplit("_", 1)[0]
            )
            if eid not in self.edge_to_point:
                mid = pts[len(pts) // 2]
                self.edge_to_point[eid] = (float(mid[0]), float(mid[1]), float(mid[2]))

        # 4. Catalog service_links & device lane_segment_refs
        counts: dict[tuple[str, str], int] = defaultdict(int)
        for sl in service_links:
            rid = sl.get("resource_id")
            lid = (sl.get("target") or {}).get("lane_id")
            if not rid or not lid:
                continue
            dev = self.registry.get(rid)
            sid = dev.parent_station_id if dev is not None else None
            if not sid or sid not in self.stations:
                continue
            eid = (
                self.topology.lane_to_edge.get(lid, lid.rsplit("_", 1)[0])
                if self.topology is not None
                else lid.rsplit("_", 1)[0]
            )
            cid = self.edge_to_cluster.get(eid)
            if cid:
                counts[(cid, sid)] += 1

        for dev in self.registry.all_devices():
            sid = dev.parent_station_id
            if not sid or sid not in self.stations:
                continue
            for ref in dev.lane_segment_refs:
                lid = ref.get("lane_id")
                if not lid:
                    continue
                eid = (
                    self.topology.lane_to_edge.get(lid, lid.rsplit("_", 1)[0])
                    if self.topology is not None
                    else lid.rsplit("_", 1)[0]
                )
                cid = self.edge_to_cluster.get(eid)
                if cid:
                    counts[(cid, sid)] += 1

        for (cid, sid), cnt in sorted(counts.items(), key=lambda x: (-x[1], x[0])):
            if (cid, sid) not in seen_pairs and sid != cid:
                seen_pairs.add((cid, sid))
                self.cluster_to_stations[cid].append(sid)
                self.relation_rows.append(
                    {
                        "cluster_id": cid,
                        "station_id": sid,
                        "service_lane_count": cnt,
                        "source": "CATALOG_SERVICE_LINKS",
                    }
                )

        # 5. Deterministic nearest-station fallback for every corridor/cluster lacking explicit links
        all_cids = sorted(set(self.edge_to_cluster.values()))
        if self.stations:
            corridor_pts: dict[str, tuple[float, float, float]] = {}
            for eid, cid in self.edge_to_cluster.items():
                if cid not in corridor_pts and eid in self.edge_to_point:
                    corridor_pts[cid] = self.edge_to_point[eid]
            for cid in all_cids:
                if self.cluster_to_stations.get(cid):
                    continue
                pt = corridor_pts.get(cid)
                ordered = sorted(
                    self.stations,
                    key=lambda sid: (
                        math.hypot(
                            self.stations[sid].position_xyz_m[0] - pt[0],
                            self.stations[sid].position_xyz_m[1] - pt[1],
                        )
                        if pt is not None
                        else 0.0,
                        sid,
                    ),
                )
                if ordered:
                    sid = ordered[0]
                    self.cluster_to_stations[cid].append(sid)
                    self.relation_rows.append(
                        {
                            "cluster_id": cid,
                            "station_id": sid,
                            "service_lane_count": 0,
                            "source": "SPATIAL_STATION_FALLBACK",
                        }
                    )

    def cluster_for_edge(self, edge_id: str | None) -> str:
        if edge_id and edge_id in self.edge_to_cluster:
            return self.edge_to_cluster[edge_id]
        if edge_id:
            return f"edge-cluster:{edge_id}"
        return "cluster-unassigned"

    def point_for_edge(self, edge_id: str | None) -> tuple[float, float, float] | None:
        if not edge_id:
            return None
        if edge_id in self.edge_to_point:
            return self.edge_to_point[edge_id]
        # Fall back to TLS / sensor bound on same edge or adjacent edges in topology
        if self.topology is not None and edge_id in self.topology.edges:
            einfo = self.topology.edges[edge_id]
            for d in self.registry.all_devices():
                if any(r.get("lane_id") in einfo.lane_ids for r in d.lane_segment_refs):
                    return d.position_xyz_m
        return None

    def ordered_stations(
        self,
        cluster_id: str,
        target_xyz: tuple[float, float, float] | None = None,
    ) -> list[str]:
        primary = [s for s in self.cluster_to_stations.get(cluster_id, ()) if s in self.stations]
        others = [s for s in sorted(self.stations) if s not in primary]
        if target_xyz is not None:
            others.sort(
                key=lambda s: (
                    math.hypot(
                        self.stations[s].position_xyz_m[0] - target_xyz[0],
                        self.stations[s].position_xyz_m[1] - target_xyz[1],
                    ),
                    s,
                )
            )
        return primary + others


class DistributedMissionCoordinator:
    """Run-scoped hierarchical coordinator synchronizing detections, coverage gaps, UAVs & actuators."""

    def __init__(
        self,
        registry: InfrastructureRegistry,
        station_manager: StationResourceManager,
        binder: ClusterStationBinder,
        *,
        config: CoordinationConfig | None = None,
        signal_exec: Any = None,
        board_mgr: Any = None,
        command_bus: Any = None,
    ) -> None:
        self.registry = registry
        self.station_manager = station_manager
        self.binder = binder
        self.config = config or CoordinationConfig()
        self.signal_exec = signal_exec
        self.board_mgr = board_mgr
        self.command_bus = command_bus

        self.run_id: str | None = None
        self.ioc_available: bool = True
        self.station_available: dict[str, bool] = {sid: True for sid in station_manager.stations}
        self._station_command_mode: dict[str, str] = {}

        # Elasticity & cadence state (all tracked in simulation_ms)
        self._last_local_ms: int | None = None
        self._last_supervisory_ms: int | None = None
        self._active_cap: dict[str, int] = {
            sid: self.config.min_active_scouts_per_station for sid in station_manager.stations
        }
        self._high_streak: dict[str, int] = {sid: 0 for sid in station_manager.stations}
        self._low_streak: dict[str, int] = {sid: 0 for sid in station_manager.stations}
        self._last_scale_ms: dict[str, int] = {}

        # Requests & history
        self._seq = 0
        self._requests: dict[str, MissionRequest] = {}
        self._request_order: list[str] = []
        self._active_by_key: dict[str, str] = {}  # request_key -> request_id
        self._last_done_ms_by_key: dict[str, int] = {}
        self._manual_proposals: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.last_step_ms: int = 0
        self.last_optimizer_mode: str = "AUTOMATIC"

    def bind_run(self, run_id: str | None, sim_ms: int = 0) -> None:
        self.run_id = run_id
        self.ioc_available = True
        self.station_available = {sid: True for sid in self.station_manager.stations}
        self._station_command_mode.clear()
        self._last_local_ms = None
        self._last_supervisory_ms = None
        self._active_cap = {
            sid: self.config.min_active_scouts_per_station for sid in self.station_manager.stations
        }
        self._high_streak = {sid: 0 for sid in self.station_manager.stations}
        self._low_streak = {sid: 0 for sid in self.station_manager.stations}
        self._last_scale_ms.clear()
        self._seq = 0
        self._requests.clear()
        self._request_order.clear()
        self._active_by_key.clear()
        self._last_done_ms_by_key.clear()
        self._manual_proposals.clear()
        self.events.clear()
        self.last_step_ms = sim_ms
        self._apply_initial_hibernation()

    def _apply_initial_hibernation(self) -> None:
        """Keep at least min_active_scouts READY per station and hibernate excess SCOUTs to IDLE."""
        for sid, st in sorted(self.station_manager.stations.items()):
            cap = self._active_cap.get(sid, self.config.min_active_scouts_per_station)
            scouts = [
                self.station_manager.uavs[uid]
                for uid in st.uav_ids
                if uid in self.station_manager.uavs and self.station_manager.uavs[uid].role == "SCOUT"
            ]
            active_seen = 0
            for u in scouts:
                if u.state == UavState.READY:
                    if active_seen < cap:
                        u.hibernated = False
                        active_seen += 1
                    else:
                        u.hibernated = True
                        u.transition(UavState.IDLE)

    def _log(self, sim_ms: int, kind: str, **detail: Any) -> None:
        self.events.append({"sim_ms": sim_ms, "kind": kind, **detail})
        if len(self.events) > 256:
            del self.events[: len(self.events) - 256]

    # ------------------------------------------------------------------ C3 failure hooks
    def set_ioc_available(self, available: bool, sim_ms: int | None = None, reason: str = "") -> None:
        ms = self.last_step_ms if sim_ms is None else sim_ms
        if available != self.ioc_available:
            self.ioc_available = available
            self._log(
                ms,
                "IOC_AVAILABLE" if available else "IOC_UNAVAILABLE",
                mode="SUPERVISORY_ACTIVE" if available else "LOCAL_AUTONOMOUS_FALLBACK",
                reason=reason,
            )

    def set_station_available(
        self, station_id: str, available: bool, sim_ms: int | None = None, reason: str = ""
    ) -> None:
        need(station_id in self.station_manager.stations, f"unknown station {station_id}")
        ms = self.last_step_ms if sim_ms is None else sim_ms
        if self.station_available.get(station_id) != available:
            self.station_available[station_id] = available
            rec = self.registry.get(station_id)
            if rec is not None:
                rec.connectivity_state = "ONLINE" if available else "OFFLINE"
            self._log(
                ms,
                "STATION_RESTORED" if available else "STATION_UNAVAILABLE",
                station_id=station_id,
                reason=reason,
            )

    def _refresh_command_hierarchy(self, sim_ms: int) -> None:
        """IOC -> GuardStation -> COMMAND_UAV -> MEMBER_UAV without creating duplicate records."""
        for sid, st in sorted(self.station_manager.stations.items()):
            cmd_uavs = [
                self.station_manager.uavs[uid]
                for uid in st.uav_ids
                if uid in self.station_manager.uavs and self.station_manager.uavs[uid].role == "COMMAND"
            ]
            healthy_cmd = any(
                u.connectivity_state in ("ONLINE", "DEGRADED") and u.state not in (UavState.FAULT, UavState.UNAVAILABLE)
                for u in cmd_uavs
            )
            if not self.station_available.get(sid, True):
                mode = "STATION_UNAVAILABLE"
            elif not self.ioc_available:
                mode = "LOCAL_AUTONOMOUS_NO_IOC" if healthy_cmd else "LOCAL_DIRECT_STATION_NO_IOC"
            elif healthy_cmd or not cmd_uavs:
                mode = "NOMINAL_HIERARCHY"
            else:
                mode = "DEGRADED_DIRECT_STATION_SUPERVISION"
            prev = self._station_command_mode.get(sid)
            if prev is not None and prev != mode:
                self._log(sim_ms, "HIERARCHY_MODE_CHANGE", station_id=sid, from_mode=prev, to_mode=mode)
            self._station_command_mode[sid] = mode

    # ------------------------------------------------------------------ C1 coverage & allocation
    def _is_covered_by_healthy_fixed_camera(
        self, point: tuple[float, float, float], obs_engine: Any, sim_ms: int
    ) -> bool:
        if obs_engine is None:
            return False
        from core.perception.native_observation import Footprint

        for cid, spec in obs_engine.specs.items():
            if spec.kind != "FIXED_CAMERA":
                continue
            if cid in obs_engine.faults:
                continue
            pkt = obs_engine.read(cid, sim_ms)
            # Only treat fixed camera as covering the target if it is not faulted/stale
            if pkt.get("reason") in ("SENSOR_OFFLINE", "STALE_DATA"):
                continue
            fp = Footprint(
                "SECTOR",
                spec.position[0],
                spec.position[1],
                spec.range_m,
                spec.heading_deg,
                spec.fov_h_deg,
                spec.ground_z,
            )
            if fp.contains(point[0], point[1], point[2]):
                return True
        return False

    def _collect_actionable_conditions(
        self,
        sim_ms: int,
        detections: list[Any],
        obs_engine: Any,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        # 1. Sensor-derived camera gaps (offline or stale fixed camera not covered by a neighbor camera)
        if obs_engine is not None:
            for cid in sorted(obs_engine.specs):
                spec = obs_engine.specs[cid]
                if spec.kind != "FIXED_CAMERA":
                    continue
                pkt = obs_engine.read(cid, sim_ms)
                if pkt.get("reason") not in ("SENSOR_OFFLINE", "STALE_DATA"):
                    continue
                pt = (spec.position[0], spec.position[1], spec.ground_z or 0.0)
                if self._is_covered_by_healthy_fixed_camera(pt, obs_engine, sim_ms):
                    continue
                edge_id = (spec.native_ref or {}).get("lane_id", "")
                if not edge_id:
                    rec = self.registry.get(cid)
                    if rec is not None and rec.lane_segment_refs:
                        edge_id = str(rec.lane_segment_refs[0].get("lane_id", ""))
                edge_id = edge_id.rsplit("_", 1)[0] if edge_id else None
                cid_cl = self.binder.cluster_for_edge(edge_id)
                out.append(
                    {
                        "request_key": f"FILL_CAMERA_GAP:{cid_cl}:{cid}",
                        "kind": "FILL_CAMERA_GAP",
                        "priority": 85,
                        "cluster_id": cid_cl,
                        "target_edge_id": edge_id,
                        "target_device_id": cid,
                        "target_xyz_m": pt,
                        "required_role": "SCOUT",
                        "input_provenance": "SENSOR_OBSERVATION_GAP",
                    }
                )

        # 2. Optimizer SUMO-truth detections (explicitly labeled)
        for det in detections:
            st_val = det.state.value if hasattr(det.state, "value") else str(det.state)
            if st_val not in ACTIONABLE_CONGESTION:
                continue
            eid = det.location.get("edge_id")
            if not eid:
                continue
            pt = self.binder.point_for_edge(eid)
            if pt is None:
                continue
            cid_cl = self.binder.cluster_for_edge(eid)
            out.append(
                {
                    "request_key": f"OBSERVE_CONGESTION:{cid_cl}:{eid}",
                    "kind": "OBSERVE_CONGESTION",
                    "priority": PRIORITY_BY_STATE.get(st_val, 50),
                    "cluster_id": cid_cl,
                    "target_edge_id": eid,
                    "target_device_id": None,
                    "target_xyz_m": pt,
                    "required_role": "SCOUT",
                    "input_provenance": "SUMO_GROUND_TRUTH_DETECTION",
                }
            )
        out.sort(key=lambda r: (-r["priority"], r["request_key"]))
        return out

    def _select_uav(
        self,
        cluster_id: str,
        target_xyz: tuple[float, float, float],
        role: str,
        *,
        allow_cross_station: bool = True,
    ) -> tuple[UavUnit | None, str | None, str]:
        """Deterministic UAV selection by station feasibility, capability, workload, ETA & reserve."""
        stations_ordered = self.binder.ordered_stations(cluster_id, target_xyz)
        if not stations_ordered:
            return None, None, "NO_STATION_CONFIGURED"

        best: tuple[tuple[Any, ...], UavUnit, str] | None = None
        reasons: list[str] = []
        for idx, sid in enumerate(stations_ordered):
            if idx > 0 and not allow_cross_station:
                break
            if not self.station_available.get(sid, True):
                reasons.append(f"{sid}:STATION_UNAVAILABLE")
                continue
            st = self.station_manager.stations.get(sid)
            if st is None:
                continue
            # Also check if we can wake up a standby IDLE unit within active_cap
            cap = self._active_cap.get(sid, self.config.max_active_scouts_per_station)
            active_now = sum(
                1
                for uid in st.uav_ids
                if uid in self.station_manager.uavs
                and self.station_manager.uavs[uid].role == role
                and self.station_manager.uavs[uid].state != UavState.IDLE
            )
            for uid in sorted(st.uav_ids):
                u = self.station_manager.uavs.get(uid)
                if u is None or u.role != role:
                    continue
                if u.state == UavState.IDLE and active_now < cap and u.battery_pct >= u.specs.min_dispatch_battery_pct:
                    u.hibernated = False
                    u.transition(UavState.READY)
                    active_now += 1
                ok, why, req = u.can_accept(target_xyz, loiter_s=self.config.uav_loiter_s)
                if not ok:
                    reasons.append(f"{uid}:{why}")
                    continue
                dist = math.hypot(u.position_xyz_m[0] - target_xyz[0], u.position_xyz_m[1] - target_xyz[1])
                eta_s = dist / max(1.0, u.specs.cruise_speed_mps) + (u.specs.cruise_altitude_m / u.specs.vertical_speed_mps)
                reserve_left = u.battery_pct - req["total"]
                workload = len(u.mission_history)
                score = (idx, workload, round(eta_s, 3), round(-reserve_left, 3), u.uav_id)
                if best is None or score < best[0]:
                    best = (score, u, sid)
        if best is None:
            return None, None, ";".join(reasons[:3]) or "NO_ELIGIBLE_UAV"
        return best[1], best[2], "OK"

    # ------------------------------------------------------------------ C2 elasticity
    def _update_elasticity(self, sim_ms: int, pending_by_station: dict[str, int]) -> None:
        cooldown_ms = int(self.config.scale_cooldown_s * 1000)
        for sid, st in sorted(self.station_manager.stations.items()):
            if not self.station_available.get(sid, True):
                continue
            demand = len(st.active_missions) + pending_by_station.get(sid, 0)
            cap = self._active_cap.get(sid, self.config.min_active_scouts_per_station)
            if demand > cap:
                self._high_streak[sid] += 1
                self._low_streak[sid] = 0
            elif len(st.active_missions) == 0 and pending_by_station.get(sid, 0) == 0:
                self._low_streak[sid] += 1
                self._high_streak[sid] = 0
            else:
                self._high_streak[sid] = 0
                self._low_streak[sid] = 0

            last_sc = self._last_scale_ms.get(sid)
            if last_sc is not None and (sim_ms - last_sc) < cooldown_ms:
                continue

            if self._high_streak[sid] >= self.config.scale_up_persistence and cap < self.config.max_active_scouts_per_station:
                self._active_cap[sid] = cap + 1
                self._last_scale_ms[sid] = sim_ms
                self._high_streak[sid] = 0
                # Wake one IDLE SCOUT if present
                for uid in sorted(st.uav_ids):
                    u = self.station_manager.uavs.get(uid)
                    if u and u.role == "SCOUT" and u.state == UavState.IDLE and u.battery_pct >= u.specs.min_dispatch_battery_pct:
                        u.hibernated = False
                        u.transition(UavState.READY)
                        break
                self._log(sim_ms, "SCALE_UP", station_id=sid, new_cap=self._active_cap[sid])

            elif self._low_streak[sid] >= self.config.scale_down_persistence and cap > self.config.min_active_scouts_per_station:
                self._active_cap[sid] = cap - 1
                self._last_scale_ms[sid] = sim_ms
                self._low_streak[sid] = 0
                # Hibernate excess READY SCOUT to IDLE
                ready_scouts = [
                    self.station_manager.uavs[uid]
                    for uid in sorted(st.uav_ids)
                    if uid in self.station_manager.uavs
                    and self.station_manager.uavs[uid].role == "SCOUT"
                    and self.station_manager.uavs[uid].state == UavState.READY
                ]
                if len(ready_scouts) > self._active_cap[sid]:
                    ready_scouts[-1].hibernated = True
                    ready_scouts[-1].transition(UavState.IDLE)
                self._log(sim_ms, "SCALE_DOWN_HIBERNATE", station_id=sid, new_cap=self._active_cap[sid])

    # ------------------------------------------------------------------ lifecycle & step
    def _reconcile_active_missions(self, sim_ms: int, obs_engine: Any) -> None:
        """Close completed requests and attach live UAV camera feedback at tick boundary."""
        for key, rid in list(self._active_by_key.items()):
            req = self._requests[rid]
            if req.status != "DISPATCHED" or not req.mission_id or not req.assigned_uav_id:
                self._active_by_key.pop(key, None)
                continue
            uav = self.station_manager.uavs.get(req.assigned_uav_id)
            if uav is not None and uav.camera_id and obs_engine is not None and uav.state == UavState.ON_MISSION:
                pkt = obs_engine.read(uav.camera_id, sim_ms)
                if req.uav_feedback is None and pkt.get("status") == "AVAILABLE":
                    m = pkt["measurement"]
                    req.uav_feedback = {
                        "sim_ms": pkt["sample_sim_ms"],
                        "observation_class": pkt["observation_class"],
                        "vehicle_count": m["vehicle_count"],
                        "mean_speed_mps": m["mean_speed_mps"],
                        "queue_estimate_m": m["queue_estimate_m"],
                    }
            # Still owned by station?
            still_active = any(
                req.mission_id in st.active_missions for st in self.station_manager.stations.values()
            )
            if not still_active:
                req.status = "COMPLETED"
                self._last_done_ms_by_key[key] = sim_ms
                self._active_by_key.pop(key, None)
                self._log(sim_ms, "MISSION_REQUEST_COMPLETED", request_id=rid, mission_id=req.mission_id, has_feedback=req.uav_feedback is not None)

    def _run_supervisory(self, sim_ms: int) -> None:
        """30s supervisory tier: cross-station atomic handover when a station goes UNAVAILABLE or overloaded."""
        if not self.ioc_available:
            return
        for sid, st in sorted(self.station_manager.stations.items()):
            if self.station_available.get(sid, True) or not st.active_missions:
                continue
            # Find healthy alternative station for atomic handover
            for mid, uid in list(st.active_missions.items()):
                u = self.station_manager.uavs.get(uid)
                alt = next(
                    (
                        other_id
                        for other_id in sorted(self.station_manager.stations)
                        if other_id != sid and self.station_available.get(other_id, True)
                    ),
                    None,
                )
                if alt is None or u is None:
                    continue
                res = self.station_manager.handover_mission(mid, sid, alt)
                if self.station_available[alt]:
                    dst = self.station_manager.stations[alt]
                    u.home_xyz_m = dst.position_xyz_m
                for req in self._requests.values():
                    if req.mission_id == mid:
                        req.assigned_station_id = alt
                self._log(sim_ms, "SUPERVISORY_HANDOVER", **res)

    def approve_proposal(self, request_id: str, actor: str = "ioc") -> dict[str, Any]:
        """Execute a MANUAL-mode queued mission proposal via IOC/operator approval."""
        req = self._requests.get(request_id)
        need(req is not None, f"unknown request {request_id}")
        need(req.status == "PROPOSED", f"request {request_id} not PROPOSED (status={req.status})")
        uav, sid, reason = self._select_uav(
            req.cluster_id, req.target_xyz_m, req.required_role, allow_cross_station=self.ioc_available
        )
        if uav is None or sid is None:
            req.status = "UNAVAILABLE"
            req.reason = reason
            return req.to_dict()
        mid = f"mis-{req.request_id}"
        self.station_manager.dispatch_uav(
            sid,
            req.required_role,
            mid,
            req.target_xyz_m,
            loiter_s=self.config.uav_loiter_s,
            preferred_uav_id=uav.uav_id,
        )
        self.station_manager.start_mission(mid)
        req.status = "DISPATCHED"
        req.assigned_uav_id = uav.uav_id
        req.assigned_station_id = sid
        req.mission_id = mid
        req.reason = f"APPROVED_BY:{actor}"
        self._active_by_key[req.request_key] = req.request_id
        self._manual_proposals.pop(req.request_id, None)
        return req.to_dict()

    def step(
        self,
        sim_ms: int,
        *,
        detections: list[Any] = (),
        obs_engine: Any = None,
        optimizer: Any = None,
        conn: Any = None,
        coordination_mode: str | None = None,
    ) -> dict[str, Any]:
        need(type(sim_ms) is int and sim_ms >= self.last_step_ms, "coordination clock regression")
        self.last_step_ms = sim_ms
        opt_mode = (
            coordination_mode
            or (optimizer.mode.value if optimizer is not None and hasattr(optimizer, "mode") else "AUTOMATIC")
        )
        self.last_optimizer_mode = opt_mode

        self._refresh_command_hierarchy(sim_ms)
        self._reconcile_active_missions(sim_ms, obs_engine)

        if opt_mode == "DISABLED":
            return self.status()

        # Supervisory cadence (30s)
        sup_ms = int(self.config.supervisory_interval_s * 1000)
        if self._last_supervisory_ms is None or (sim_ms - self._last_supervisory_ms) >= sup_ms:
            self._last_supervisory_ms = sim_ms
            self._run_supervisory(sim_ms)

        # Local decision cadence (5s)
        loc_ms = int(self.config.local_decision_interval_s * 1000)
        if self._last_local_ms is not None and (sim_ms - self._last_local_ms) < loc_ms:
            return self.status()
        self._last_local_ms = sim_ms

        conds = self._collect_actionable_conditions(sim_ms, list(detections), obs_engine)
        dedup_ms = int(self.config.mission_dedup_cooldown_s * 1000)
        unserved_counts: dict[str, int] = defaultdict(int)
        active_target_edges: set[str] = {
            self._requests[rid].target_edge_id
            for rid in self._active_by_key.values()
            if rid in self._requests and self._requests[rid].target_edge_id
        }

        for cond in conds:
            key = cond["request_key"]
            if key in self._active_by_key:
                continue
            edge_id = cond.get("target_edge_id")
            if edge_id and edge_id in active_target_edges:
                continue
            last_done = self._last_done_ms_by_key.get(key)
            if last_done is not None and (sim_ms - last_done) < dedup_ms:
                continue

            stations = self.binder.ordered_stations(cond["cluster_id"], cond["target_xyz_m"])
            primary_sid = stations[0] if stations else None
            covered = (
                cond["kind"] == "OBSERVE_CONGESTION"
                and self._is_covered_by_healthy_fixed_camera(cond["target_xyz_m"], obs_engine, sim_ms)
            )
            self._seq += 1
            rid = f"creq-{self._seq:05d}"
            req = MissionRequest(
                request_id=rid,
                request_key=key,
                kind=cond["kind"],
                priority=cond["priority"],
                cluster_id=cond["cluster_id"],
                responsible_station_id=primary_sid,
                target_edge_id=cond["target_edge_id"],
                target_device_id=cond["target_device_id"],
                target_xyz_m=cond["target_xyz_m"],
                required_role=cond["required_role"],
                input_provenance=cond["input_provenance"],
                created_sim_ms=sim_ms,
            )

            if covered:
                req.status = "SKIPPED_COVERED"
                req.reason = "FIXED_CAMERA_COVERAGE_SUFFICIENT"
                self._register_req(req)
                continue

            if opt_mode == "OBSERVE":
                req.status = "OBSERVE_ONLY"
                req.reason = "OPTIMIZER_MODE_OBSERVE_NO_DISPATCH"
                self._register_req(req)
                continue

            if opt_mode == "MANUAL":
                if primary_sid:
                    unserved_counts[primary_sid] += 1
                req.status = "PROPOSED"
                req.reason = "AWAITING_OPERATOR_APPROVAL"
                self._manual_proposals[rid] = req.to_dict()
                self._register_req(req)
                continue

            # AUTOMATIC allocation (cross-station backup allowed only if IOC available or primary station offline)
            allow_cross = self.ioc_available or (primary_sid is not None and not self.station_available.get(primary_sid, True))
            uav, chosen_sid, alloc_reason = self._select_uav(
                cond["cluster_id"],
                cond["target_xyz_m"],
                cond["required_role"],
                allow_cross_station=allow_cross,
            )
            if uav is None or chosen_sid is None:
                if primary_sid:
                    unserved_counts[primary_sid] += 1
                req.status = "UNAVAILABLE"
                req.reason = alloc_reason
                self._register_req(req)
                self._log(sim_ms, "ALLOCATION_UNAVAILABLE", request_id=rid, cluster_id=cond["cluster_id"], reason=alloc_reason)
                continue

            mid = f"mis-{rid}"
            self.station_manager.dispatch_uav(
                chosen_sid,
                cond["required_role"],
                mid,
                cond["target_xyz_m"],
                loiter_s=self.config.uav_loiter_s,
                preferred_uav_id=uav.uav_id,
            )
            self.station_manager.start_mission(mid)
            req.status = "DISPATCHED"
            req.assigned_uav_id = uav.uav_id
            req.assigned_station_id = chosen_sid
            req.mission_id = mid
            req.reason = "CROSS_STATION_SUPPORT" if chosen_sid != primary_sid else "LOCAL_STATION_DISPATCH"
            self._active_by_key[key] = rid
            if req.target_edge_id:
                active_target_edges.add(req.target_edge_id)
            self._register_req(req)
            self._log(
                sim_ms,
                "MISSION_DISPATCHED",
                request_id=rid,
                mission_id=mid,
                uav_id=uav.uav_id,
                station_id=chosen_sid,
                cluster_id=cond["cluster_id"],
                provenance=cond["input_provenance"],
            )

        self._update_elasticity(sim_ms, unserved_counts)
        return self.status()

    def _register_req(self, req: MissionRequest) -> None:
        self._requests[req.request_id] = req
        self._request_order.append(req.request_id)
        if len(self._request_order) > 512:
            old = self._request_order.pop(0)
            self._requests.pop(old, None)

    def get_request(self, request_id: str) -> dict[str, Any]:
        """Retrieve one retained request regardless of recent_requests window."""
        req = self._requests.get(request_id)
        if req is None:
            raise KeyError(f"COORDINATION_REQUEST_NOT_FOUND:{request_id}")
        return req.to_dict()

    def get_request_by_mission(self, mission_id: str) -> dict[str, Any]:
        """Retrieve the request associated with an exact mission_id."""
        for request_id in reversed(self._request_order):
            req = self._requests.get(request_id)
            if req is not None and req.mission_id == mission_id:
                return req.to_dict()
        raise KeyError(f"COORDINATION_MISSION_NOT_FOUND:{mission_id}")

    def status(self) -> dict[str, Any]:
        counts: dict[str, int] = defaultdict(int)
        for r in self._requests.values():
            counts[r.status] += 1
        return {
            "schema_version": 1,
            "run_id": self.run_id,
            "simulation_ms": self.last_step_ms,
            "optimizer_mode": self.last_optimizer_mode,
            "ioc_available": self.ioc_available,
            "station_available": dict(self.station_available),
            "station_command_modes": dict(self._station_command_mode),
            "active_fleet_caps": dict(self._active_cap),
            "cluster_station_mappings": len(self.binder.relation_rows),
            "active_missions_count": len(self._active_by_key),
            "pending_manual_proposals": list(self._manual_proposals.values()),
            "request_counts": dict(sorted(counts.items())),
            "retained_request_count": len(self._requests),
            "recent_requests": [self._requests[k].to_dict() for k in reversed(self._request_order[-15:]) if k in self._requests],
            "recent_events": list(self.events[-20:]),
        }
