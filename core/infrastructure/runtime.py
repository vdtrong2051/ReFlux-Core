"""Run-scoped infrastructure runtime synchronized to the single authoritative simulation clock."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .actuators import AdvisoryBoardManager, DeviceCommandBus, FixedSignalExecutor
from .assets import AssetRegistry
from .catalog import need
from .contracts import AdvisorySignContract, CameraSensorContract, SignalActuatorContract
from .coordination import (
    ClusterStationBinder,
    CoordinationConfig,
    DistributedMissionCoordinator,
)
from .registry import DeviceType, InfrastructureRegistry
from .uav import StationResourceManager, UavSpecs


def _aligned_period(raw_ms: int, step_ms: int) -> int:
    if raw_ms <= step_ms:
        return step_ms
    return max(step_ms, (raw_ms // step_ms) * step_ms)


def build_sensor_specs(
    registry: InfrastructureRegistry,
    *,
    step_ms: int = 500,
    lane_shapes: dict[str, list[tuple[float, float, float]]] | None = None,
) -> list[Any]:
    from core.perception.native_observation import SensorSpec

    shapes = lane_shapes or {}
    specs: list[SensorSpec] = []
    for d in registry.all_devices():
        cap = d.observation_capability or {}
        period = _aligned_period(int(cap.get("sample_period_ms", 1000)), step_ms)
        if d.device_type == DeviceType.FIXED_CAMERA:
            anchor = d.metadata.get("anchor")
            hz = (d.position_xyz_m[2] - float(anchor.get("height_m", 0.0))) if isinstance(anchor, dict) else 0.0
            specs.append(
                SensorSpec(
                    device_id=d.device_id,
                    kind="FIXED_CAMERA",
                    station_id=d.parent_station_id,
                    position=d.position_xyz_m,
                    heading_deg=d.orientation_deg[0] % 360.0,
                    pitch_deg=d.orientation_deg[1],
                    fov_h_deg=max(1.0, min(180.0, float(cap.get("fov_h_deg", 90.0)))),
                    range_m=max(1.0, min(1000.0, float(cap.get("range_m", 75.0)))),
                    ground_z=hz,
                    sample_period_ms=period,
                    latency_ms=int(cap.get("latency_ms", 0)),
                    max_age_ms=int(cap.get("max_age_ms", 5000)),
                    native_ref={"lane_id": anchor["lane_id"]} if isinstance(anchor, dict) and anchor.get("lane_id") else None,
                    provenance=d.provenance,
                    coverage_ref=list(d.lane_segment_refs),
                )
            )
        elif d.device_type == DeviceType.UAV_CAMERA:
            owner = cap.get("owner_uav_id") or d.metadata.get("owner_uav_id")
            if not owner:
                continue
            specs.append(
                SensorSpec(
                    device_id=d.device_id,
                    kind="UAV_CAMERA",
                    station_id=d.parent_station_id,
                    position=d.position_xyz_m,
                    heading_deg=d.orientation_deg[0] % 360.0,
                    pitch_deg=d.orientation_deg[1],
                    fov_h_deg=max(1.0, min(180.0, float(cap.get("fov_h_deg", 90.0)))),
                    range_m=max(1.0, min(1000.0, float(cap.get("range_m", 120.0)))),
                    sample_period_ms=period,
                    latency_ms=int(cap.get("latency_ms", 0)),
                    max_age_ms=int(cap.get("max_age_ms", 5000)),
                    owner_uav_id=owner,
                    provenance=d.provenance,
                )
            )
        elif d.device_type == DeviceType.TRAFFIC_SENSOR:
            lids = tuple(sorted({ref["lane_id"] for ref in d.lane_segment_refs if ref.get("lane_id")}))
            seg = None
            if len(d.lane_segment_refs) == 1:
                r = d.lane_segment_refs[0]
                if r.get("lane_id") in shapes and float(r.get("end_m", 0.0)) > float(r.get("start_m", 0.0)):
                    seg = (r["lane_id"], float(r["start_m"]), float(r["end_m"]))
            kind = str(cap.get("sensor_kind") or ("VIRTUAL_DETECTOR" if seg is not None else "LANE"))
            if kind == "VIRTUAL_DETECTOR" and seg is None:
                kind = "LANE"
            if not lids and seg is None:
                continue
            nref = dict(cap.get("native_ref") or {}) or ({"lane_id": lids[0]} if lids else None)
            specs.append(
                SensorSpec(
                    device_id=d.device_id,
                    kind=kind,
                    station_id=d.parent_station_id,
                    lane_ids=lids,
                    native_ref=nref,
                    segment=seg,
                    sample_period_ms=period,
                    latency_ms=int(cap.get("latency_ms", 0)),
                    max_age_ms=int(cap.get("max_age_ms", 5000)),
                    provenance=d.provenance,
                )
            )
    return specs


class InfrastructureRuntime:
    """Owns unified device registry, GuardStations, UAVs, sensors, actuators, and telemetry per run."""

    def __init__(
        self,
        registry: InfrastructureRegistry,
        *,
        step_ms: int = 500,
        topology: Any = None,
        cluster_topology: Any = None,
        lane_shapes: dict[str, list[tuple[float, float, float]]] | None = None,
        service_links: list[dict[str, Any]] | None = None,
        uav_specs: UavSpecs | None = None,
        coordination_config: CoordinationConfig | None = None,
    ) -> None:
        self.registry = registry
        self.step_ms = step_ms
        self.topology = topology
        self.cluster_topology = cluster_topology
        self.lane_shapes = lane_shapes or {}
        self.service_links = service_links
        self.uav_specs = uav_specs
        self.coordination_config = coordination_config
        self.station_manager = StationResourceManager(registry, specs=uav_specs)
        self.sensors: dict[str, CameraSensorContract] = {}
        self.signals: dict[str, SignalActuatorContract] = {}
        self.advisories: dict[str, AdvisorySignContract] = {}
        from core.perception.native_observation import LaneCoverageIndex, NativeObservationEngine

        self.obs_engine = NativeObservationEngine(
            build_sensor_specs(registry, step_ms=step_ms, lane_shapes=self.lane_shapes),
            step_ms=step_ms,
            lane_shapes=self.lane_shapes,
        )
        self.coverage_index = LaneCoverageIndex(self.lane_shapes) if self.lane_shapes else None
        self.signal_exec = FixedSignalExecutor(registry, topology=topology)
        self.board_mgr = AdvisoryBoardManager(registry, topology=topology)
        self.command_bus = DeviceCommandBus(registry, self.signal_exec, self.board_mgr)
        self.cluster_binder = ClusterStationBinder(
            registry,
            topology=topology,
            cluster_topology=cluster_topology,
            lane_shapes=self.lane_shapes,
            service_links=service_links,
        )
        self.coordinator = DistributedMissionCoordinator(
            registry,
            self.station_manager,
            self.cluster_binder,
            config=coordination_config,
            signal_exec=self.signal_exec,
            board_mgr=self.board_mgr,
            command_bus=self.command_bus,
        )
        self.run_id: str | None = None
        self.last_tick: int = -1
        self.last_sim_ms: int = 0
        self._init_contracts()

    def _init_contracts(self) -> None:
        for d in self.registry.all_devices():
            if d.device_type in (DeviceType.FIXED_CAMERA, DeviceType.UAV_CAMERA, DeviceType.TRAFFIC_SENSOR):
                self.sensors[d.device_id] = CameraSensorContract.from_device(d)
            elif d.device_type in (DeviceType.FIXED_TRAFFIC_SIGNAL, DeviceType.TEMPORARY_TRAFFIC_SIGNAL):
                self.signals[d.device_id] = SignalActuatorContract.from_device(d)
            elif d.device_type in (DeviceType.VARIABLE_MESSAGE_SIGN, DeviceType.DIRECTIONAL_BOARD):
                self.advisories[d.device_id] = AdvisorySignContract(
                    device_id=d.device_id,
                    device_type=d.device_type,
                )

    def bind_run(
        self,
        run_id: str | None,
        simulation_ms: int = 0,
        *,
        seed: int = 101,
        optimizer: Any = None,
    ) -> None:
        self.run_id = run_id
        self.last_tick = -1
        self.last_sim_ms = simulation_ms
        self.station_manager = StationResourceManager(self.registry, specs=self.uav_specs)
        self.obs_engine.bind_run(run_id)
        self.signal_exec = FixedSignalExecutor(self.registry, topology=self.topology, optimizer=optimizer)
        self.board_mgr = AdvisoryBoardManager(self.registry, topology=self.topology, optimizer=optimizer, seed=seed)
        self.command_bus = DeviceCommandBus(self.registry, self.signal_exec, self.board_mgr)
        self.coordinator = DistributedMissionCoordinator(
            self.registry,
            self.station_manager,
            self.cluster_binder,
            config=self.coordination_config,
            signal_exec=self.signal_exec,
            board_mgr=self.board_mgr,
            command_bus=self.command_bus,
        )
        self.coordinator.bind_run(run_id, simulation_ms)

    def attach_optimizer(self, optimizer: Any) -> None:
        if optimizer is not None:
            self.signal_exec.set_signal_opt(optimizer)
            self.board_mgr.set_route_opt(optimizer)

    def step_observe(
        self,
        session: dict[str, Any],
        snapshot: Any = None,
        engine: Any = None,
        optimizer: Any = None,
    ) -> None:
        """Phase 1 of closed tick: UAV kinematics/energy, fixed/UAV sensing & advisory panel execution."""
        tick = session["tick"]
        sim_ms = session["simulation_ms"]
        if self.run_id != session.get("run_id"):
            self.bind_run(
                session.get("run_id"),
                sim_ms,
                seed=int(session.get("seed", 101)),
                optimizer=optimizer,
            )
        self.attach_optimizer(optimizer)
        if tick < self.last_tick or sim_ms < self.last_sim_ms:
            raise ValueError("infrastructure clock regression")
        self.last_tick = tick
        self.last_sim_ms = sim_ms

        self.station_manager.step_all(sim_ms)
        vehicles = getattr(getattr(snapshot, "engine", None), "vehicles", ()) or ()
        self.obs_engine.update(sim_ms, vehicles, self.station_manager.uavs)
        for did, pkt in self.obs_engine.latest.items():
            rec = self.registry.get(did)
            if rec is not None and did in self.obs_engine.specs:
                rec.timestamp_sim_ms = pkt["sample_sim_ms"]
                rec.freshness_s = round((sim_ms - pkt["sample_sim_ms"]) / 1000.0, 3)

        conn = getattr(engine, "conn", None) if engine is not None else None
        est = getattr(getattr(optimizer, "estimator", None), "_latest", None) if optimizer is not None else None
        self.board_mgr.step(sim_ms, vehicles, conn, estimate=est)

    def step_coordinate(
        self,
        session: dict[str, Any],
        *,
        optimizer: Any = None,
        engine: Any = None,
        coordination_mode: str | None = None,
    ) -> dict[str, Any]:
        """Phase 2 of closed tick: consume fresh detections & coverage gaps at same simulation_ms."""
        sim_ms = session["simulation_ms"]
        dets = optimizer.detector.active_detections() if optimizer is not None and hasattr(optimizer, "detector") else ()
        conn = getattr(engine, "conn", None) if engine is not None else None
        return self.coordinator.step(
            sim_ms,
            detections=dets,
            obs_engine=self.obs_engine,
            optimizer=optimizer,
            conn=conn,
            coordination_mode=coordination_mode,
        )

    def step(
        self,
        session: dict[str, Any],
        snapshot: Any = None,
        engine: Any = None,
        optimizer: Any = None,
        *,
        coordination_mode: str | None = None,
    ) -> dict[str, Any]:
        self.step_observe(session, snapshot, engine=engine, optimizer=optimizer)
        self.step_coordinate(session, optimizer=optimizer, engine=engine, coordination_mode=coordination_mode)
        return self.summary()

    # ------------------------------------------------------------------ operations
    def dispatch_mission(
        self,
        station_id: str,
        role: str,
        mission_id: str,
        target_xyz_m: tuple[float, float, float],
        *,
        waypoints: tuple[tuple[float, float, float], ...] = (),
        loiter_s: float | None = None,
        auto_start: bool = True,
    ) -> dict[str, Any]:
        uav = self.station_manager.dispatch_uav(
            station_id, role, mission_id, target_xyz_m, waypoints=waypoints, loiter_s=loiter_s
        )
        if auto_start:
            self.station_manager.start_mission(mission_id)
        return uav.to_dict()

    def submit_command(
        self,
        *,
        device_id: str,
        actor: str,
        actor_type: str,
        action_type: str,
        payload: dict[str, Any],
        conn: Any = None,
        ttl_ms: int = 15_000,
    ) -> dict[str, Any]:
        cmd = self.command_bus.submit(
            device_id=device_id,
            actor=actor,
            actor_type=actor_type,
            action_type=action_type,
            payload=payload,
            sim_ms=self.last_sim_ms,
            ttl_ms=ttl_ms,
            conn=conn,
        )
        return cmd.to_dict()

    def set_sensor_fault(self, device_id: str, fault: str | None) -> None:
        self.obs_engine.set_fault(device_id, fault)
        rec = self.registry.get(device_id)
        if rec is not None:
            rec.connectivity_state = "OFFLINE" if fault in ("OFFLINE", "LINK_LOST") else "ONLINE"

    def set_uav_connectivity(self, uav_id: str, state: str) -> dict[str, Any]:
        u = self.station_manager.set_uav_connectivity(uav_id, state)
        return u.to_dict()

    # ------------------------------------------------------------------ views
    def observations_page(
        self,
        *,
        device_id: str | None = None,
        kind: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        need(offset >= 0 and 1 <= limit <= 200, "invalid observation pagination")
        from core.perception.native_observation import validate_packet

        if device_id is not None:
            pkt = validate_packet(self.obs_engine.read(device_id, self.last_sim_ms))
            rows = [pkt]
        else:
            rows = [validate_packet(p) for p in self.obs_engine.read_all(self.last_sim_ms)]
            if kind is not None:
                rows = [r for r in rows if self.obs_engine.specs[r["device_id"]].kind == kind]
        return {
            "schema_version": 1,
            "simulation_ms": self.last_sim_ms,
            "total": len(rows),
            "offset": offset,
            "limit": limit,
            "stats": dict(self.obs_engine.stats),
            "items": rows[offset : offset + limit],
        }

    def telemetry(self) -> dict[str, Any]:
        from core.perception.native_observation import validate_packet

        obs = [validate_packet(p) for p in self.obs_engine.read_all(self.last_sim_ms)]
        avail = sum(1 for p in obs if p["status"] == "AVAILABLE")
        return {
            "schema_version": 1,
            "run_id": self.run_id,
            "tick": self.last_tick,
            "simulation_ms": self.last_sim_ms,
            "assets": self.registry.asset_registry.summary(),
            "stations": self.stations_list(),
            "uavs": self.uavs_list(),
            "observations_summary": {
                "sensor_count": len(obs),
                "available": avail,
                "unavailable": len(obs) - avail,
                "stats": dict(self.obs_engine.stats),
            },
            "signal_states": dict(self.signal_exec.signal_states),
            "temporary_leases": dict(self.signal_exec.active_leases),
            "vms_messages": {k: v.to_dict() for k, v in sorted(self.board_mgr.messages.items())},
            "recent_vms_vehicle_events": self.board_mgr.vehicle_events[-20:],
            "coordination": self.coordinator.status(),
        }

    def coordination_status(self) -> dict[str, Any]:
        return self.coordinator.status()

    def coordination_request(self, request_id: str) -> dict[str, Any]:
        return self.coordinator.get_request(request_id)

    def coordination_request_by_mission(self, mission_id: str) -> dict[str, Any]:
        return self.coordinator.get_request_by_mission(mission_id)

    def commands_page(self, limit: int = 100) -> dict[str, Any]:
        items = self.command_bus.log(limit=limit)
        return {"total": len(self.command_bus.commands), "items": items}

    def summary(self) -> dict[str, Any]:
        coord_st = self.coordinator.status()
        return {
            "schema_version": 1,
            "run_id": self.run_id,
            "tick": self.last_tick,
            "simulation_ms": self.last_sim_ms,
            "registry": self.registry.summary(),
            "stations": self.station_manager.summary(),
            "contracts": {
                "sensors": len(self.sensors),
                "signals": len(self.signals),
                "advisories": len(self.advisories),
            },
            "observations": {
                "registered_specs": len(self.obs_engine.specs),
                "latest_count": len(self.obs_engine.latest),
                "stats": dict(self.obs_engine.stats),
            },
            "actuators": {
                "commands_total": len(self.command_bus.commands),
                "active_vms": sum(1 for m in self.board_mgr.messages.values() if m.active),
                "temporary_leases": len(self.signal_exec.active_leases),
            },
            "coordination": {
                "optimizer_mode": coord_st["optimizer_mode"],
                "ioc_available": coord_st["ioc_available"],
                "active_missions_count": coord_st["active_missions_count"],
                "request_counts": coord_st["request_counts"],
                "cluster_station_mappings": coord_st["cluster_station_mappings"],
            },
        }

    def devices_page(
        self,
        *,
        device_type: str | None = None,
        station_id: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        rows = self.registry.all_devices()
        if device_type:
            dt = DeviceType(device_type)
            rows = [d for d in rows if d.device_type == dt]
        if station_id:
            rows = [d for d in rows if d.parent_station_id == station_id]
        return {
            "total": len(rows),
            "offset": offset,
            "limit": limit,
            "items": [d.to_dict() for d in rows[offset : offset + limit]],
        }

    def uavs_list(self) -> list[dict[str, Any]]:
        return [self.station_manager.uavs[k].to_dict() for k in sorted(self.station_manager.uavs)]

    def stations_list(self) -> list[dict[str, Any]]:
        return [
            self.station_manager.stations[k].status(self.station_manager.uavs)
            for k in sorted(self.station_manager.stations)
        ]

    @classmethod
    def from_runtime_doc(
        cls,
        doc: dict[str, Any],
        *,
        asset_registry: AssetRegistry | None = None,
        topology: Any = None,
        cluster_topology: Any = None,
        lane_shapes: dict[str, list[tuple[float, float, float]]] | None = None,
        uav_specs: UavSpecs | None = None,
        coordination_config: CoordinationConfig | None = None,
    ) -> InfrastructureRuntime:
        catalog = doc.get("infrastructure")
        if not catalog:
            raise ValueError("runtime document lacks remapped infrastructure catalog")
        reg = InfrastructureRegistry.from_catalog_data(
            catalog,
            map_key=doc["map_key"],
            map_revision=doc["revision"],
            network_path=doc.get("network_path"),
            config_ref=doc.get("remap_manifest_path") or "runtime/infrastructure.json",
            asset_registry=asset_registry,
        )
        return cls(
            reg,
            step_ms=int(doc.get("step_ms", 500)),
            topology=topology,
            cluster_topology=cluster_topology,
            lane_shapes=lane_shapes,
            service_links=catalog.get("service_links"),
            uav_specs=uav_specs,
            coordination_config=coordination_config,
        )
