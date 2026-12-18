"""UAV kinematic/energy state machine and GuardStation resource management foundation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math
from typing import Any

from .catalog import need
from .registry import DeviceRecord, DeviceType, InfrastructureRegistry


class UavState(str, Enum):
    IDLE = "IDLE"
    READY = "READY"
    ASSIGNED = "ASSIGNED"
    TAKEOFF = "TAKEOFF"
    TRANSIT = "TRANSIT"
    ON_MISSION = "ON_MISSION"
    RETURNING = "RETURNING"
    LANDING = "LANDING"
    CHARGING = "CHARGING"
    UNAVAILABLE = "UNAVAILABLE"
    FAULT = "FAULT"


ALLOWED_UAV_TRANSITIONS: dict[UavState, frozenset[UavState]] = {
    UavState.IDLE: frozenset({UavState.READY, UavState.CHARGING, UavState.UNAVAILABLE, UavState.FAULT}),
    UavState.READY: frozenset({UavState.ASSIGNED, UavState.CHARGING, UavState.IDLE, UavState.UNAVAILABLE, UavState.FAULT}),
    UavState.ASSIGNED: frozenset({UavState.TAKEOFF, UavState.READY, UavState.UNAVAILABLE, UavState.FAULT}),
    UavState.TAKEOFF: frozenset({UavState.TRANSIT, UavState.ON_MISSION, UavState.LANDING, UavState.FAULT, UavState.UNAVAILABLE}),
    UavState.TRANSIT: frozenset({UavState.ON_MISSION, UavState.RETURNING, UavState.FAULT, UavState.UNAVAILABLE}),
    UavState.ON_MISSION: frozenset({UavState.RETURNING, UavState.TRANSIT, UavState.FAULT, UavState.UNAVAILABLE}),
    UavState.RETURNING: frozenset({UavState.LANDING, UavState.FAULT, UavState.UNAVAILABLE}),
    UavState.LANDING: frozenset({UavState.CHARGING, UavState.READY, UavState.IDLE, UavState.FAULT}),
    UavState.CHARGING: frozenset({UavState.READY, UavState.IDLE, UavState.UNAVAILABLE, UavState.FAULT}),
    UavState.UNAVAILABLE: frozenset({UavState.READY, UavState.IDLE, UavState.CHARGING, UavState.FAULT}),
    UavState.FAULT: frozenset({UavState.IDLE, UavState.CHARGING, UavState.UNAVAILABLE}),
}


@dataclass(frozen=True, slots=True)
class UavSpecs:
    """Configured simulation parameters; explicitly NOT measured field telemetry."""

    cruise_speed_mps: float = 14.0
    vertical_speed_mps: float = 4.0
    cruise_altitude_m: float = 45.0
    hover_drain_pct_per_min: float = 4.0
    flight_drain_pct_per_min: float = 5.5
    charge_rate_pct_per_min: float = 6.0
    low_battery_return_pct: float = 20.0
    min_dispatch_battery_pct: float = 35.0
    provenance: str = "SIMULATED_ASSUMPTION_NOT_MEASURED"


@dataclass
class UavUnit:
    """Digital Twin kinematic & energy model for one UAV driven by authoritative simulation_ms."""

    uav_id: str
    role: str  # COMMAND | SCOUT | GUIDE | SIGNAL
    station_id: str
    home_xyz_m: tuple[float, float, float]
    position_xyz_m: tuple[float, float, float]
    heading_deg: float = 0.0
    speed_mps: float = 0.0
    battery_pct: float = 100.0
    state: UavState = UavState.READY
    mission_id: str | None = None
    connectivity_state: str = "ONLINE"
    observation_capable: bool = True
    target_xyz_m: tuple[float, float, float] | None = None
    camera_id: str | None = None
    last_sim_ms: int | None = None
    specs: UavSpecs = field(default_factory=UavSpecs)

    def transition(self, new_state: UavState, *, mission_id: str | None = None) -> None:
        if new_state == self.state:
            return
        need(
            new_state in ALLOWED_UAV_TRANSITIONS[self.state],
            f"invalid UAV transition {self.state.value} -> {new_state.value} for {self.uav_id}",
        )
        self.state = new_state
        if new_state == UavState.ASSIGNED:
            need(bool(mission_id), "mission_id required when assigning UAV")
            self.mission_id = mission_id
        elif new_state in (UavState.IDLE, UavState.READY, UavState.CHARGING):
            self.mission_id = None
            self.target_xyz_m = None
            self.speed_mps = 0.0

    def assign_mission(self, mission_id: str, target_xyz_m: tuple[float, float, float]) -> None:
        need(self.state == UavState.READY, f"UAV {self.uav_id} not READY (state={self.state.value})")
        need(
            self.battery_pct >= self.specs.min_dispatch_battery_pct,
            f"UAV {self.uav_id} battery {self.battery_pct:.1f}% below dispatch minimum",
        )
        need(self.connectivity_state in ("ONLINE", "DEGRADED"), "UAV offline")
        self.target_xyz_m = tuple(float(v) for v in target_xyz_m)  # type: ignore[assignment]
        self.transition(UavState.ASSIGNED, mission_id=mission_id)

    def step(self, simulation_ms: int) -> None:
        need(type(simulation_ms) is int and simulation_ms >= 0, "invalid simulation_ms")
        if self.last_sim_ms is None:
            self.last_sim_ms = simulation_ms
            return
        need(simulation_ms >= self.last_sim_ms, "UAV clock regression")
        dt_s = (simulation_ms - self.last_sim_ms) / 1000.0
        self.last_sim_ms = simulation_ms
        if dt_s <= 0.0:
            return

        x, y, z = self.position_xyz_m
        hx, hy, hz = self.home_xyz_m

        if self.state == UavState.CHARGING:
            self.battery_pct = min(100.0, self.battery_pct + self.specs.charge_rate_pct_per_min * (dt_s / 60.0))
            self.speed_mps = 0.0
            if self.battery_pct >= 99.9:
                self.battery_pct = 100.0
                self.transition(UavState.READY)
            return

        if self.state in (UavState.IDLE, UavState.READY, UavState.ASSIGNED, UavState.UNAVAILABLE, UavState.FAULT):
            self.speed_mps = 0.0
            return

        # Flight energy consumption
        drain_rate = (
            self.specs.hover_drain_pct_per_min
            if self.state == UavState.ON_MISSION
            else self.specs.flight_drain_pct_per_min
        )
        self.battery_pct = max(0.0, self.battery_pct - drain_rate * (dt_s / 60.0))
        if self.battery_pct <= 0.0:
            self.transition(UavState.FAULT)
            return

        if self.state == UavState.TAKEOFF:
            target_z = hz + self.specs.cruise_altitude_m
            dz = min(self.specs.vertical_speed_mps * dt_s, max(0.0, target_z - z))
            self.position_xyz_m = (x, y, z + dz)
            self.speed_mps = self.specs.vertical_speed_mps if dz > 0 else 0.0
            if self.position_xyz_m[2] >= target_z - 0.1:
                self.position_xyz_m = (x, y, target_z)
                self.transition(UavState.TRANSIT)

        elif self.state == UavState.TRANSIT:
            if self.battery_pct <= self.specs.low_battery_return_pct:
                self.transition(UavState.RETURNING)
                return
            tx, ty, tz = self.target_xyz_m or (hx, hy, hz + self.specs.cruise_altitude_m)
            dx, dy = tx - x, ty - y
            dist = math.hypot(dx, dy)
            if dist <= 0.5:
                self.position_xyz_m = (tx, ty, max(tz, hz + self.specs.cruise_altitude_m))
                self.speed_mps = 0.0
                self.transition(UavState.ON_MISSION)
            else:
                step_d = min(dist, self.specs.cruise_speed_mps * dt_s)
                self.position_xyz_m = (x + dx / dist * step_d, y + dy / dist * step_d, z)
                self.heading_deg = round(math.degrees(math.atan2(dx, dy)) % 360.0, 2)
                self.speed_mps = self.specs.cruise_speed_mps
                if dist - step_d <= 0.5:
                    self.transition(UavState.ON_MISSION)

        elif self.state == UavState.ON_MISSION:
            self.speed_mps = 0.0
            if self.battery_pct <= self.specs.low_battery_return_pct:
                self.transition(UavState.RETURNING)

        elif self.state == UavState.RETURNING:
            dx, dy = hx - x, hy - y
            dist = math.hypot(dx, dy)
            if dist <= 0.5:
                self.position_xyz_m = (hx, hy, z)
                self.speed_mps = 0.0
                self.transition(UavState.LANDING)
            else:
                step_d = min(dist, self.specs.cruise_speed_mps * dt_s)
                self.position_xyz_m = (x + dx / dist * step_d, y + dy / dist * step_d, z)
                self.heading_deg = round(math.degrees(math.atan2(dx, dy)) % 360.0, 2)
                self.speed_mps = self.specs.cruise_speed_mps
                if dist - step_d <= 0.5:
                    self.transition(UavState.LANDING)

        elif self.state == UavState.LANDING:
            dz = min(self.specs.vertical_speed_mps * dt_s, max(0.0, z - hz))
            self.position_xyz_m = (hx, hy, z - dz)
            self.speed_mps = self.specs.vertical_speed_mps if dz > 0 else 0.0
            if self.position_xyz_m[2] <= hz + 0.1:
                self.position_xyz_m = (hx, hy, hz)
                self.speed_mps = 0.0
                self.transition(UavState.CHARGING if self.battery_pct < 95.0 else UavState.READY)

    def to_dict(self) -> dict[str, Any]:
        return {
            "uav_id": self.uav_id,
            "role": self.role,
            "station_id": self.station_id,
            "state": self.state.value,
            "position_xyz_m": [round(v, 3) for v in self.position_xyz_m],
            "altitude_agl_m": round(max(0.0, self.position_xyz_m[2] - self.home_xyz_m[2]), 3),
            "heading_deg": self.heading_deg,
            "speed_mps": round(self.speed_mps, 3),
            "battery_pct": round(self.battery_pct, 2),
            "mission_id": self.mission_id,
            "connectivity_state": self.connectivity_state,
            "observation_capable": self.observation_capable,
            "camera_id": self.camera_id,
            "last_sim_ms": self.last_sim_ms,
            "specs_provenance": self.specs.provenance,
        }


@dataclass
class GuardStation:
    """Roadside/cluster Guard Station managing local fixed devices, docks, and UAV resources."""

    station_id: str
    position_xyz_m: tuple[float, float, float]
    managed_device_ids: tuple[str, ...]
    dock_ids: tuple[str, ...]
    uav_ids: list[str] = field(default_factory=list)
    active_missions: dict[str, str] = field(default_factory=dict)  # mission_id -> uav_id
    dock_bays: int = 4

    def ready_uavs(self, uav_map: dict[str, UavUnit], role: str | None = None) -> list[UavUnit]:
        out = []
        for uid in self.uav_ids:
            u = uav_map[uid]
            if u.state == UavState.READY and u.battery_pct >= u.specs.min_dispatch_battery_pct:
                if role is None or u.role == role:
                    out.append(u)
        return out

    def status(self, uav_map: dict[str, UavUnit]) -> dict[str, Any]:
        uavs = [uav_map[uid] for uid in self.uav_ids if uid in uav_map]
        return {
            "station_id": self.station_id,
            "position_xyz_m": list(self.position_xyz_m),
            "managed_devices_count": len(self.managed_device_ids),
            "dock_ids": list(self.dock_ids),
            "dock_bays": self.dock_bays,
            "uav_count": len(uavs),
            "ready_uav_count": len(self.ready_uavs(uav_map)),
            "active_missions": dict(self.active_missions),
            "deployment_capable": any(
                u.state == UavState.READY and u.battery_pct >= u.specs.min_dispatch_battery_pct
                for u in uavs
            ),
        }


class StationResourceManager:
    """Coordinates GuardStations, UAV fleets, and atomic mission handover without dual ownership."""

    def __init__(self, registry: InfrastructureRegistry) -> None:
        self.registry = registry
        self.uavs: dict[str, UavUnit] = {}
        self.stations: dict[str, GuardStation] = {}
        self._build_from_registry()

    def _build_from_registry(self) -> None:
        cameras_by_uav: dict[str, str] = {}
        for cam in self.registry.by_type(DeviceType.UAV_CAMERA):
            owner = cam.metadata.get("owner_uav_id")
            if owner:
                cameras_by_uav[owner] = cam.device_id

        for st_rec in self.registry.by_type(DeviceType.GUARD_STATION):
            managed = tuple(
                d.device_id
                for d in self.registry.by_station(st_rec.device_id)
                if d.device_id != st_rec.device_id
            )
            docks = tuple(
                d.device_id
                for d in self.registry.by_station(st_rec.device_id)
                if d.device_type == DeviceType.UAV_DOCK
            )
            uav_recs = [
                d
                for d in self.registry.by_station(st_rec.device_id)
                if d.device_type in (DeviceType.COMMAND_UAV, DeviceType.MEMBER_UAV)
            ]
            uav_ids = []
            for rec in uav_recs:
                role = rec.metadata.get("uav_role", "SCOUT")
                unit = UavUnit(
                    uav_id=rec.device_id,
                    role=role,
                    station_id=st_rec.device_id,
                    home_xyz_m=rec.position_xyz_m,
                    position_xyz_m=rec.position_xyz_m,
                    heading_deg=rec.orientation_deg[0],
                    camera_id=cameras_by_uav.get(rec.device_id),
                    observation_capable=(role in ("COMMAND", "SCOUT") or rec.device_id in cameras_by_uav),
                )
                self.uavs[unit.uav_id] = unit
                uav_ids.append(unit.uav_id)
            self.stations[st_rec.device_id] = GuardStation(
                station_id=st_rec.device_id,
                position_xyz_m=st_rec.position_xyz_m,
                managed_device_ids=managed,
                dock_ids=docks,
                uav_ids=uav_ids,
            )

    def dispatch_uav(
        self, station_id: str, role: str, mission_id: str, target_xyz_m: tuple[float, float, float]
    ) -> UavUnit:
        st = self.stations.get(station_id)
        need(st is not None, f"unknown station {station_id}")
        need(mission_id not in st.active_missions, f"duplicate mission {mission_id} on {station_id}")
        candidates = st.ready_uavs(self.uavs, role=role)
        need(bool(candidates), f"no READY UAV with role={role} at {station_id}")
        chosen = max(candidates, key=lambda u: (u.battery_pct, u.uav_id))
        chosen.assign_mission(mission_id, target_xyz_m)
        st.active_missions[mission_id] = chosen.uav_id
        return chosen

    def handover_mission(
        self, mission_id: str, from_station_id: str, to_station_id: str
    ) -> dict[str, Any]:
        """Atomic mission transfer: old station releases ownership before new station accepts."""
        src = self.stations.get(from_station_id)
        dst = self.stations.get(to_station_id)
        need(src is not None and dst is not None, "unknown station for handover")
        need(mission_id in src.active_missions, f"mission {mission_id} not owned by {from_station_id}")
        uid = src.active_missions.pop(mission_id)
        uav = self.uavs[uid]
        src.uav_ids = [x for x in src.uav_ids if x != uid]
        dst.uav_ids.append(uid)
        uav.station_id = to_station_id
        dst.active_missions[mission_id] = uid
        return {"mission_id": mission_id, "uav_id": uid, "from": from_station_id, "to": to_station_id}

    def step_all(self, simulation_ms: int) -> None:
        for uav in self.uavs.values():
            uav.step(simulation_ms)
            # Synchronize UAV_CAMERA device pose in registry from UAV owner
            if uav.camera_id:
                cam_rec = self.registry.get(uav.camera_id)
                if cam_rec is not None:
                    cam_rec.position_xyz_m = uav.position_xyz_m
                    cam_rec.orientation_deg = (uav.heading_deg, 45.0, 0.0)
                    cam_rec.timestamp_sim_ms = simulation_ms
                    cam_rec.operational_state = uav.state.value
                    cam_rec.connectivity_state = uav.connectivity_state

    def summary(self) -> dict[str, Any]:
        by_state = {}
        for u in self.uavs.values():
            by_state[u.state.value] = by_state.get(u.state.value, 0) + 1
        return {
            "station_count": len(self.stations),
            "uav_count": len(self.uavs),
            "uav_states": by_state,
            "active_missions": sum(len(s.active_missions) for s in self.stations.values()),
        }
