"""Run-scoped infrastructure runtime synchronized to the single authoritative simulation clock."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .assets import AssetRegistry
from .contracts import AdvisorySignContract, CameraSensorContract, SignalActuatorContract
from .registry import DeviceType, InfrastructureRegistry
from .uav import StationResourceManager


class InfrastructureRuntime:
    """Owns unified device registry, GuardStations, UAVs, and sensor/actuator contracts per run."""

    def __init__(self, registry: InfrastructureRegistry) -> None:
        self.registry = registry
        self.station_manager = StationResourceManager(registry)
        self.sensors: dict[str, CameraSensorContract] = {}
        self.signals: dict[str, SignalActuatorContract] = {}
        self.advisories: dict[str, AdvisorySignContract] = {}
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

    def bind_run(self, run_id: str | None, simulation_ms: int = 0) -> None:
        self.run_id = run_id
        self.last_tick = -1
        self.last_sim_ms = simulation_ms
        self.station_manager = StationResourceManager(self.registry)

    def step(self, session: dict[str, Any], snapshot: Any = None) -> dict[str, Any]:
        tick = session["tick"]
        sim_ms = session["simulation_ms"]
        if self.run_id != session.get("run_id"):
            self.bind_run(session.get("run_id"), sim_ms)
        if tick < self.last_tick or sim_ms < self.last_sim_ms:
            raise ValueError("infrastructure clock regression")
        self.last_tick = tick
        self.last_sim_ms = sim_ms
        self.station_manager.step_all(sim_ms)
        return self.summary()

    def summary(self) -> dict[str, Any]:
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
        return cls(reg)
