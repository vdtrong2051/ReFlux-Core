"""UAV kinematic/energy state machine and GuardStation resource management.

OC-05A provided the 11-state machine and a single-rate energy model. OC-05B extends the *same*
state machine with behavior (no second machine): per-phase energy, return-reserve checks,
waypoints/loiter, distance and progress, communication-loss and low-battery fallbacks, mission
cancellation, recovery and dock capacity. All motion/energy use SI units on the single
authoritative ``simulation_ms`` clock. Parameters are configured simulation assumptions
(``SIMULATED_ASSUMPTION_NOT_MEASURED``); no aerodynamics, PX4, ArduPilot or ROS2.
"""

from __future__ import annotations

from collections import defaultdict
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

AIRBORNE = frozenset({UavState.TAKEOFF, UavState.TRANSIT, UavState.ON_MISSION, UavState.RETURNING, UavState.LANDING})
OUTBOUND = frozenset({UavState.TAKEOFF, UavState.TRANSIT, UavState.ON_MISSION})
GROUND_STATES = frozenset({UavState.IDLE, UavState.READY, UavState.ASSIGNED, UavState.CHARGING, UavState.UNAVAILABLE})
CAPABILITIES = {
    "COMMAND": ("COMMAND", "RELAY", "OBSERVE"),
    "SCOUT": ("OBSERVE",),
    "GUIDE": ("ADVISE",),
    "SIGNAL": ("SIGNAL",),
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
    takeoff_drain_pct_per_min: float = 7.0
    landing_drain_pct_per_min: float = 4.5
    idle_drain_pct_per_min: float = 0.0
    return_drain_pct_per_min: float | None = None
    min_mission_hold_s: float = 30.0
    return_reserve_margin_pct: float = 5.0
    critical_battery_pct: float = 8.0
    comm_loss_timeout_s: float = 10.0
    dock_wait_timeout_s: float = 60.0
    min_altitude_agl_m: float = 10.0
    max_altitude_agl_m: float = 120.0
    provenance: str = "SIMULATED_ASSUMPTION_NOT_MEASURED"

    @property
    def return_rate(self) -> float:
        return self.flight_drain_pct_per_min if self.return_drain_pct_per_min is None else self.return_drain_pct_per_min

    def takeoff_pct(self, agl_m: float) -> float:
        return self.takeoff_drain_pct_per_min * (agl_m / self.vertical_speed_mps) / 60.0

    def landing_pct(self, agl_m: float) -> float:
        return self.landing_drain_pct_per_min * (agl_m / self.vertical_speed_mps) / 60.0

    def transit_pct(self, dist_m: float) -> float:
        return self.flight_drain_pct_per_min * (dist_m / self.cruise_speed_mps) / 60.0

    def return_pct(self, dist_m: float) -> float:
        return self.return_rate * (dist_m / self.cruise_speed_mps) / 60.0

    def hover_pct(self, seconds: float) -> float:
        return self.hover_drain_pct_per_min * seconds / 60.0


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
    # --- OC-05B behavioral state
    waypoints: list[tuple[float, float, float]] = field(default_factory=list)
    wp_index: int = 0
    loiter_s: float | None = None
    loiter_elapsed_s: float = 0.0
    outbound_total_m: float = 0.0
    outbound_done_m: float = 0.0
    distance_traveled_m: float = 0.0
    velocity_xyz_mps: tuple[float, float, float] = (0.0, 0.0, 0.0)
    mission_outcome: str | None = None
    link_down_s: float = 0.0
    holding_for_dock: bool = False
    dock_wait_s: float = 0.0
    forced_landing: bool = False
    hibernated: bool = False
    energy_by_phase_pct: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    mission_history: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    dock_service: Any = None

    # ------------------------------------------------------------------ helpers
    def _log(self, kind: str, **detail: Any) -> None:
        self.events.append({"sim_ms": self.last_sim_ms, "kind": kind, **detail})
        if len(self.events) > 64:
            del self.events[: len(self.events) - 64]

    @property
    def agl_m(self) -> float:
        return max(0.0, self.position_xyz_m[2] - self.home_xyz_m[2])

    def _at_home_on_ground(self) -> bool:
        x, y, z = self.position_xyz_m
        return z <= self.home_xyz_m[2] + 0.2 and math.hypot(x - self.home_xyz_m[0], y - self.home_xyz_m[1]) <= 1.0

    def _dist_home(self) -> float:
        return math.hypot(self.position_xyz_m[0] - self.home_xyz_m[0], self.position_xyz_m[1] - self.home_xyz_m[1])

    def energy_to_land_pct(self) -> float:
        """Energy needed to return to the home station, land, plus reserve margin (model estimate)."""
        s = self.specs
        return s.return_pct(self._dist_home()) + s.landing_pct(self.agl_m) + s.return_reserve_margin_pct

    def mission_energy_required_pct(
        self,
        target_xyz_m: tuple[float, float, float],
        waypoints: tuple[tuple[float, float, float], ...] = (),
        loiter_s: float | None = None,
    ) -> dict[str, float]:
        s = self.specs
        hx, hy, _ = self.home_xyz_m
        pts = [(hx, hy), *[(w[0], w[1]) for w in waypoints], (target_xyz_m[0], target_xyz_m[1])]
        out_d = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))
        ret_d = math.hypot(target_xyz_m[0] - hx, target_xyz_m[1] - hy)
        hold = s.min_mission_hold_s if loiter_s is None else loiter_s
        parts = {
            "takeoff": s.takeoff_pct(s.cruise_altitude_m),
            "transit": s.transit_pct(out_d),
            "hover": s.hover_pct(hold),
            "return": s.return_pct(ret_d),
            "landing": s.landing_pct(s.cruise_altitude_m),
            "reserve_margin": s.return_reserve_margin_pct,
        }
        parts["total"] = sum(parts.values())
        parts["outbound_m"] = out_d
        return parts

    def can_accept(self, target_xyz_m, waypoints=(), loiter_s=None) -> tuple[bool, str, dict[str, float]]:
        if self.state != UavState.READY:
            return False, f"NOT_READY:{self.state.value}", {}
        if self.connectivity_state not in ("ONLINE", "DEGRADED"):
            return False, "UAV_OFFLINE", {}
        req = self.mission_energy_required_pct(target_xyz_m, tuple(waypoints), loiter_s)
        if self.battery_pct < self.specs.min_dispatch_battery_pct:
            return False, "BELOW_DISPATCH_MINIMUM", req
        if self.battery_pct < req["total"]:
            return False, "INSUFFICIENT_ENERGY_FOR_ROUND_TRIP", req
        return True, "OK", req

    # ------------------------------------------------------------------ state machine
    def transition(self, new_state: UavState, *, mission_id: str | None = None) -> None:
        if new_state == self.state:
            return
        need(
            new_state in ALLOWED_UAV_TRANSITIONS[self.state],
            f"invalid UAV transition {self.state.value} -> {new_state.value} for {self.uav_id}",
        )
        if new_state == UavState.CHARGING:
            need(self._at_home_on_ground(), f"UAV {self.uav_id} cannot charge unless landed at its station")
        old = self.state
        self.state = new_state
        if new_state == UavState.ASSIGNED:
            need(bool(mission_id), "mission_id required when assigning UAV")
            self.mission_id = mission_id
        elif new_state in (UavState.IDLE, UavState.READY, UavState.CHARGING):
            if self.mission_id is not None:
                self.mission_history.append(
                    {"mission_id": self.mission_id, "outcome": self.mission_outcome or "COMPLETED",
                     "end_state": new_state.value, "sim_ms": self.last_sim_ms,
                     "distance_traveled_m": round(self.distance_traveled_m, 1)}
                )
                del self.mission_history[:-32]
            self.mission_id = None
            self.target_xyz_m = None
            self.waypoints = []
            self.speed_mps = 0.0
            self.velocity_xyz_mps = (0.0, 0.0, 0.0)
            self.holding_for_dock = False
            self.dock_wait_s = 0.0
            if new_state == UavState.READY:
                self.mission_outcome = None
        self._log("STATE", from_state=old.value, to_state=new_state.value)

    def assign_mission(
        self,
        mission_id: str,
        target_xyz_m: tuple[float, float, float],
        *,
        waypoints: tuple[tuple[float, float, float], ...] = (),
        loiter_s: float | None = None,
    ) -> None:
        need(self.state == UavState.READY, f"UAV {self.uav_id} not READY (state={self.state.value})")
        need(
            self.battery_pct >= self.specs.min_dispatch_battery_pct,
            f"UAV {self.uav_id} battery {self.battery_pct:.1f}% below dispatch minimum",
        )
        need(self.connectivity_state in ("ONLINE", "DEGRADED"), "UAV offline")
        ok, why, req = self.can_accept(target_xyz_m, waypoints, loiter_s)
        need(ok, f"UAV {self.uav_id} cannot accept mission: {why} (required {req.get('total', 0):.1f}%, battery {self.battery_pct:.1f}%)")
        self.target_xyz_m = tuple(float(v) for v in target_xyz_m)  # type: ignore[assignment]
        self.waypoints = [tuple(float(v) for v in w) for w in waypoints] + [self.target_xyz_m]  # type: ignore[misc]
        self.wp_index = 0
        self.loiter_s = loiter_s
        self.loiter_elapsed_s = 0.0
        self.outbound_total_m = req["outbound_m"]
        self.outbound_done_m = 0.0
        self.mission_outcome = None
        self.transition(UavState.ASSIGNED, mission_id=mission_id)
        self._log("MISSION_ASSIGNED", mission_id=mission_id, required_pct=round(req["total"], 2))

    def begin_takeoff(self) -> None:
        need(self.state == UavState.ASSIGNED, "takeoff requires ASSIGNED")
        self.transition(UavState.TAKEOFF)

    def _abort(self, outcome: str) -> None:
        """Bounded fallback: return to the managing station (or land if still on takeoff)."""
        if self.state == UavState.TAKEOFF:
            self.mission_outcome = outcome
            self.transition(UavState.LANDING)
        elif self.state in (UavState.TRANSIT, UavState.ON_MISSION):
            self.mission_outcome = outcome
            self.transition(UavState.RETURNING)
        else:
            return
        self._log("FALLBACK", outcome=outcome, battery_pct=round(self.battery_pct, 2))

    def cancel_mission(self, reason: str = "CANCELLED") -> None:
        if self.state == UavState.ASSIGNED:
            self.mission_outcome = reason
            self.transition(UavState.READY)
        elif self.state in OUTBOUND:
            self._abort(reason)
        else:
            raise ValueError(f"cannot cancel mission in state {self.state.value}")
        self._log("MISSION_CANCELLED", reason=reason)

    def set_connectivity(self, state: str) -> None:
        need(state in ("ONLINE", "DEGRADED", "OFFLINE", "UNKNOWN"), "invalid connectivity state")
        if state != self.connectivity_state:
            self._log("LINK", from_state=self.connectivity_state, to_state=state)
        self.connectivity_state = state

    def mark_unavailable(self, reason: str = "UNAVAILABLE") -> None:
        need(self.state in GROUND_STATES, f"UAV {self.uav_id} airborne; recall before marking unavailable")
        self.mission_outcome = reason
        self.transition(UavState.UNAVAILABLE)

    def inject_fault(self, reason: str = "FAULT") -> None:
        self.mission_outcome = reason
        self.transition(UavState.FAULT)
        self._log("FAULT", reason=reason, agl_m=round(self.agl_m, 2))

    def recover(self) -> None:
        """Bounded recovery: grounded FAULT/UNAVAILABLE units return to IDLE/READY."""
        need(self.state in (UavState.FAULT, UavState.UNAVAILABLE), f"nothing to recover in {self.state.value}")
        need(self.agl_m <= 0.2, "cannot recover while airborne")
        self.forced_landing = False
        self.link_down_s = 0.0
        if self.state == UavState.FAULT:
            self.transition(UavState.IDLE)
        elif self.battery_pct >= self.specs.min_dispatch_battery_pct:
            self.transition(UavState.READY)
        else:
            self.transition(UavState.IDLE)
        self._log("RECOVERED", to_state=self.state.value)

    # ------------------------------------------------------------------ motion & energy
    def _drain(self, phase: str, rate_pct_per_min: float, dt_s: float) -> bool:
        amount = min(self.battery_pct, rate_pct_per_min * dt_s / 60.0)
        self.battery_pct = max(0.0, min(100.0, self.battery_pct - amount))
        self.energy_by_phase_pct[phase] += amount
        if self.battery_pct <= 0.0 and self.state in AIRBORNE:
            self.forced_landing = True
            self.mission_outcome = "BATTERY_DEPLETED"
            self.transition(UavState.FAULT)
            self._log("FAULT", reason="BATTERY_DEPLETED")
            return True
        return False

    def _fly_xy(self, tx: float, ty: float, dt_s: float) -> bool:
        x, y, z = self.position_xyz_m
        dx, dy = tx - x, ty - y
        dist = math.hypot(dx, dy)
        if dist <= 0.5:
            self.speed_mps = 0.0
            return True
        step = min(dist, self.specs.cruise_speed_mps * dt_s)
        ux, uy = dx / dist, dy / dist
        self.position_xyz_m = (x + ux * step, y + uy * step, z)
        self.heading_deg = round(math.degrees(math.atan2(dx, dy)) % 360.0, 2)
        self.speed_mps = step / dt_s
        self.velocity_xyz_mps = (ux * step / dt_s, uy * step / dt_s, self.velocity_xyz_mps[2])
        self.distance_traveled_m += step
        if self.state in OUTBOUND:
            self.outbound_done_m += step
        return dist - step <= 0.5

    def _vertical_to(self, goal_z: float, dt_s: float, rate: float | None = None) -> bool:
        x, y, z = self.position_xyz_m
        rate = self.specs.vertical_speed_mps if rate is None else rate
        dz = max(-rate * dt_s, min(rate * dt_s, goal_z - z))
        self.position_xyz_m = (x, y, z + dz)
        self.velocity_xyz_mps = (self.velocity_xyz_mps[0], self.velocity_xyz_mps[1], dz / dt_s)
        self.distance_traveled_m += abs(dz)
        return abs(goal_z - (z + dz)) <= 0.05

    def _goal_z(self, wp: tuple[float, float, float]) -> float:
        hz = self.home_xyz_m[2]
        return max(hz + self.specs.min_altitude_agl_m, min(hz + self.specs.max_altitude_agl_m, max(wp[2], hz + self.specs.cruise_altitude_m)))

    def _watch_link(self, dt_s: float) -> None:
        if self.state in (UavState.TAKEOFF, UavState.TRANSIT, UavState.ON_MISSION) and self.connectivity_state in ("OFFLINE", "UNKNOWN"):
            self.link_down_s += dt_s
            if self.link_down_s >= self.specs.comm_loss_timeout_s:
                self._abort("COMM_LOSS_RETURN")
        elif self.connectivity_state in ("ONLINE", "DEGRADED"):
            self.link_down_s = 0.0

    @property
    def mission_progress(self) -> float:
        if self.mission_id is None:
            return 0.0
        if self.state in (UavState.ON_MISSION, UavState.RETURNING, UavState.LANDING):
            return 1.0
        if self.outbound_total_m <= 0:
            return 0.0
        return round(min(1.0, self.outbound_done_m / self.outbound_total_m), 4)

    def step(self, simulation_ms: int) -> None:
        need(type(simulation_ms) is int and simulation_ms >= 0, "invalid simulation_ms")
        if self.last_sim_ms is None:
            self.last_sim_ms = simulation_ms
            return
        need(simulation_ms >= self.last_sim_ms, "UAV clock regression")
        dt = (simulation_ms - self.last_sim_ms) / 1000.0
        self.last_sim_ms = simulation_ms
        if dt <= 0.0:
            return
        s = self.specs
        self.velocity_xyz_mps = (0.0, 0.0, 0.0)
        self._watch_link(dt)
        st = self.state

        if st == UavState.CHARGING:
            gain = min(100.0 - self.battery_pct, s.charge_rate_pct_per_min * dt / 60.0)
            self.battery_pct = min(100.0, self.battery_pct + gain)
            self.energy_by_phase_pct["CHARGING_GAINED"] += gain
            self.speed_mps = 0.0
            if self.battery_pct >= 99.9:
                self.battery_pct = 100.0
                self.transition(UavState.READY)
            return

        if st in (UavState.IDLE, UavState.READY, UavState.ASSIGNED, UavState.UNAVAILABLE):
            self.speed_mps = 0.0
            if s.idle_drain_pct_per_min > 0:
                self._drain("IDLE", s.idle_drain_pct_per_min, dt)
            return

        if st == UavState.FAULT:
            self.speed_mps = 0.0
            if self.agl_m > 0.05:  # emergency descent in place (no re-fly, no teleport)
                self.forced_landing = True
                self._vertical_to(self.home_xyz_m[2], dt, rate=1.5 * s.vertical_speed_mps)
            return

        if st == UavState.TAKEOFF:
            if self._drain("TAKEOFF", s.takeoff_drain_pct_per_min, dt):
                return
            reached = self._vertical_to(self.home_xyz_m[2] + s.cruise_altitude_m, dt)
            self.speed_mps = abs(self.velocity_xyz_mps[2])
            if reached:
                self.position_xyz_m = (*self.position_xyz_m[:2], self.home_xyz_m[2] + s.cruise_altitude_m)
                self.transition(UavState.TRANSIT)
            return

        if st in (UavState.TRANSIT, UavState.ON_MISSION):
            hover = st == UavState.ON_MISSION
            if self._drain("HOVER" if hover else "TRANSIT", s.hover_drain_pct_per_min if hover else s.flight_drain_pct_per_min, dt):
                return
            if self.battery_pct <= max(s.low_battery_return_pct, self.energy_to_land_pct()):
                self._abort("LOW_BATTERY_RETURN")
                return
            wp = self.waypoints[self.wp_index] if self.waypoints else (self.target_xyz_m or (*self.home_xyz_m[:2], self.home_xyz_m[2] + s.cruise_altitude_m))
            self._vertical_to(self._goal_z(wp), dt)
            if hover:
                self.speed_mps = 0.0
                self.loiter_elapsed_s += dt
                if self.loiter_s is not None and self.loiter_elapsed_s >= self.loiter_s:
                    self.mission_outcome = "COMPLETED"
                    self.transition(UavState.RETURNING)
                    self._log("MISSION_COMPLETE", loiter_s=round(self.loiter_elapsed_s, 1))
                return
            arrived = self._fly_xy(wp[0], wp[1], dt)
            if arrived:
                if self.wp_index < len(self.waypoints) - 1:
                    self.wp_index += 1
                else:
                    self.speed_mps = 0.0
                    self.transition(UavState.ON_MISSION)
            return

        if st == UavState.RETURNING:
            hx, hy, _ = self.home_xyz_m
            if self._dist_home() > 0.5:
                if self._drain("RETURN", s.return_rate, dt):
                    return
                self._fly_xy(hx, hy, dt)
                return
            # arrived above station: need a dock bay (or continue standalone)
            granted = True if self.dock_service is None else self.dock_service.request_dock(self)
            if granted:
                self.holding_for_dock = False
                self.speed_mps = 0.0
                self.transition(UavState.LANDING)
                return
            self.holding_for_dock = True
            self.speed_mps = 0.0
            self.dock_wait_s += dt
            if self._drain("HOVER", s.hover_drain_pct_per_min, dt):
                return
            if self.dock_wait_s >= s.dock_wait_timeout_s:
                alt = self.dock_service.alternative_station(self)
                if alt is not None:
                    self.dock_service.rehome(self, alt)
                    self.dock_wait_s = 0.0
                    self.holding_for_dock = False
                    self._log("DOCK_DIVERT", to_station=alt.station_id)
                    return
            if self.battery_pct <= s.critical_battery_pct:
                self.dock_service.cancel_dock_request(self)
                self.forced_landing = True
                self.mission_outcome = (self.mission_outcome or "COMPLETED") + "+APRON_LANDING"
                self.holding_for_dock = False
                self._log("APRON_LANDING", battery_pct=round(self.battery_pct, 2))
                self.transition(UavState.LANDING)
            return

        if st == UavState.LANDING:
            if self._drain("LANDING", s.landing_drain_pct_per_min, dt):
                return
            hz = self.home_xyz_m[2]
            reached = self._vertical_to(hz, dt)
            self.speed_mps = abs(self.velocity_xyz_mps[2])
            if reached or self.position_xyz_m[2] <= hz + 0.1:
                self.position_xyz_m = (self.home_xyz_m[0], self.home_xyz_m[1], hz) if self._dist_home() <= 1.0 else (*self.position_xyz_m[:2], hz)
                self.speed_mps = 0.0
                docked = self.dock_service is None or self.dock_service.has_claim(self)
                if docked:
                    self.transition(UavState.CHARGING if self.battery_pct < 95.0 else UavState.READY)
                else:
                    self.transition(UavState.IDLE)

    def to_dict(self) -> dict[str, Any]:
        role_caps = list(CAPABILITIES.get(self.role, ("OBSERVE",)))
        return {
            "uav_id": self.uav_id,
            "role": self.role,
            "capabilities": role_caps,
            "station_id": self.station_id,
            "state": self.state.value,
            "position_xyz_m": [round(v, 3) for v in self.position_xyz_m],
            "altitude_agl_m": round(self.agl_m, 3),
            "heading_deg": self.heading_deg,
            "speed_mps": round(self.speed_mps, 3),
            "velocity_xyz_mps": [round(v, 3) for v in self.velocity_xyz_mps],
            "battery_pct": round(self.battery_pct, 3),
            "energy_by_phase_pct": {k: round(v, 4) for k, v in sorted(self.energy_by_phase_pct.items())},
            "distance_traveled_m": round(self.distance_traveled_m, 2),
            "mission_id": self.mission_id,
            "mission_progress": self.mission_progress,
            "mission_outcome": self.mission_outcome,
            "waypoint_index": self.wp_index,
            "waypoint_count": len(self.waypoints),
            "loiter_elapsed_s": round(self.loiter_elapsed_s, 2),
            "holding_for_dock": self.holding_for_dock,
            "forced_landing": self.forced_landing,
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
    dock_claims: set[str] = field(default_factory=set)
    dock_queue: list[str] = field(default_factory=list)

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
            "dock_occupied": len(self.dock_claims),
            "dock_free": max(0, self.dock_bays - len(self.dock_claims)),
            "dock_waiting": len(self.dock_queue),
            "uav_count": len(uavs),
            "ready_uav_count": len(self.ready_uavs(uav_map)),
            "active_missions": dict(self.active_missions),
            "deployment_capable": any(
                u.state == UavState.READY and u.battery_pct >= u.specs.min_dispatch_battery_pct for u in uavs
            ),
            "uav_states": {u.uav_id: u.state.value for u in uavs},
        }


class StationResourceManager:
    """Coordinates GuardStations, UAV fleets, docks, and atomic mission handover without dual ownership."""

    def __init__(self, registry: InfrastructureRegistry, specs: UavSpecs | None = None) -> None:
        self.registry = registry
        self.default_specs = specs
        self.uavs: dict[str, UavUnit] = {}
        self.stations: dict[str, GuardStation] = {}
        self.mission_log: list[dict[str, Any]] = []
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
            dock_recs = [d for d in self.registry.by_station(st_rec.device_id) if d.device_type == DeviceType.UAV_DOCK]
            docks = tuple(d.device_id for d in dock_recs)
            bays = sum(int((d.execution_capability or {}).get("dock_bays", d.metadata.get("dock_bays", 0)) or 0) for d in dock_recs) or 4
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
                    specs=self.default_specs or UavSpecs(),
                    dock_service=self,
                )
                self.uavs[unit.uav_id] = unit
                uav_ids.append(unit.uav_id)
            self.stations[st_rec.device_id] = GuardStation(
                station_id=st_rec.device_id,
                position_xyz_m=st_rec.position_xyz_m,
                managed_device_ids=managed,
                dock_ids=docks,
                uav_ids=uav_ids,
                dock_bays=bays,
            )

    # ------------------------------------------------------------------ dock service (used by UavUnit)
    def has_claim(self, uav: UavUnit) -> bool:
        st = self.stations.get(uav.station_id)
        return st is not None and uav.uav_id in st.dock_claims

    def request_dock(self, uav: UavUnit) -> bool:
        st = self.stations[uav.station_id]
        if uav.uav_id in st.dock_claims:
            return True
        if uav.uav_id not in st.dock_queue:
            st.dock_queue.append(uav.uav_id)
        if len(st.dock_claims) < st.dock_bays and st.dock_queue[0] == uav.uav_id:
            st.dock_queue.pop(0)
            st.dock_claims.add(uav.uav_id)
            return True
        return False

    def cancel_dock_request(self, uav: UavUnit) -> None:
        st = self.stations.get(uav.station_id)
        if st is not None:
            st.dock_queue = [u for u in st.dock_queue if u != uav.uav_id]

    def alternative_station(self, uav: UavUnit) -> GuardStation | None:
        best = None
        for st in self.stations.values():
            if st.station_id == uav.station_id:
                continue
            if len(st.dock_claims) + len(st.dock_queue) >= st.dock_bays:
                continue
            d = math.hypot(st.position_xyz_m[0] - uav.position_xyz_m[0], st.position_xyz_m[1] - uav.position_xyz_m[1])
            need_pct = uav.specs.return_pct(d) + uav.specs.landing_pct(uav.agl_m) + uav.specs.return_reserve_margin_pct
            if uav.battery_pct < need_pct:
                continue
            if best is None or (d, st.station_id) < best[0]:
                best = ((d, st.station_id), st)
        return None if best is None else best[1]

    def rehome(self, uav: UavUnit, new_station: GuardStation) -> None:
        old = self.stations[uav.station_id]
        self.cancel_dock_request(uav)
        old.uav_ids = [u for u in old.uav_ids if u != uav.uav_id]
        if uav.mission_id and old.active_missions.get(uav.mission_id) == uav.uav_id:
            old.active_missions.pop(uav.mission_id)
            new_station.active_missions[uav.mission_id] = uav.uav_id
        new_station.uav_ids.append(uav.uav_id)
        uav.station_id = new_station.station_id
        uav.home_xyz_m = new_station.position_xyz_m

    # ------------------------------------------------------------------ commands
    def dispatch_uav(
        self,
        station_id: str,
        role: str,
        mission_id: str,
        target_xyz_m: tuple[float, float, float],
        *,
        waypoints: tuple[tuple[float, float, float], ...] = (),
        loiter_s: float | None = None,
        preferred_uav_id: str | None = None,
    ) -> UavUnit:
        st = self.stations.get(station_id)
        need(st is not None, f"unknown station {station_id}")
        need(mission_id not in st.active_missions, f"duplicate mission {mission_id} on {station_id}")
        candidates = st.ready_uavs(self.uavs, role=role)
        need(bool(candidates), f"no READY UAV with role={role} at {station_id}")
        feasible = [u for u in candidates if u.can_accept(target_xyz_m, waypoints, loiter_s)[0]]
        need(bool(feasible), f"no UAV with role={role} at {station_id} has energy for the mission round trip")
        chosen = next((u for u in feasible if u.uav_id == preferred_uav_id), None) if preferred_uav_id else None
        if chosen is None:
            chosen = max(feasible, key=lambda u: (u.battery_pct, u.uav_id))
        chosen.assign_mission(mission_id, target_xyz_m, waypoints=waypoints, loiter_s=loiter_s)
        st.active_missions[mission_id] = chosen.uav_id
        return chosen

    def start_mission(self, mission_id: str) -> UavUnit:
        for st in self.stations.values():
            if mission_id in st.active_missions:
                u = self.uavs[st.active_missions[mission_id]]
                u.begin_takeoff()
                return u
        raise ValueError(f"unknown mission {mission_id}")

    def cancel_mission(self, mission_id: str, reason: str = "CANCELLED") -> UavUnit:
        for st in self.stations.values():
            if mission_id in st.active_missions:
                u = self.uavs[st.active_missions[mission_id]]
                u.cancel_mission(reason)
                return u
        raise ValueError(f"unknown mission {mission_id}")

    def set_uav_connectivity(self, uav_id: str, state: str) -> UavUnit:
        need(uav_id in self.uavs, f"unknown UAV {uav_id}")
        u = self.uavs[uav_id]
        u.set_connectivity(state)
        return u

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

    # ------------------------------------------------------------------ clock step
    def step_all(self, simulation_ms: int) -> None:
        for uav in self.uavs.values():
            uav.step(simulation_ms)
            # Synchronize UAV_CAMERA device pose in registry from UAV owner (single source of pose)
            if uav.camera_id:
                cam_rec = self.registry.get(uav.camera_id)
                if cam_rec is not None:
                    cam_rec.position_xyz_m = uav.position_xyz_m
                    cam_rec.orientation_deg = (uav.heading_deg, 45.0, 0.0)
                    cam_rec.timestamp_sim_ms = simulation_ms
                    cam_rec.operational_state = uav.state.value
                    cam_rec.connectivity_state = uav.connectivity_state
        self._post_step(simulation_ms)

    def _post_step(self, simulation_ms: int) -> None:
        for st in self.stations.values():
            for uid in sorted(st.dock_claims):
                u = self.uavs[uid]
                if u.station_id != st.station_id or u.state not in (UavState.RETURNING, UavState.LANDING, UavState.CHARGING):
                    st.dock_claims.discard(uid)
            for mid, uid in list(st.active_missions.items()):
                u = self.uavs[uid]
                if u.mission_id != mid:
                    hist = next((h for h in reversed(u.mission_history) if h["mission_id"] == mid), None)
                    st.active_missions.pop(mid)
                    self.mission_log.append(
                        {"mission_id": mid, "uav_id": uid, "station_id": st.station_id, "sim_ms": simulation_ms,
                         "outcome": hist["outcome"] if hist else (u.mission_outcome or "ENDED"),
                         "battery_pct": round(u.battery_pct, 2),
                         "distance_traveled_m": round(u.distance_traveled_m, 1)}
                    )
                    del self.mission_log[:-128]
            # grounded units that need charging claim a bay in FIFO order
            for uid in sorted(st.uav_ids):
                u = self.uavs[uid]
                if u.station_id != st.station_id:
                    continue
                if u.state in (UavState.IDLE, UavState.READY) and u._at_home_on_ground():
                    if u.battery_pct < u.specs.min_dispatch_battery_pct:
                        if self.request_dock(u):
                            u.transition(UavState.CHARGING)
                    elif u.state == UavState.IDLE and not u.hibernated:
                        u.transition(UavState.READY)
            st.dock_queue = [
                uid for uid in st.dock_queue
                if uid in self.uavs and self.uavs[uid].station_id == st.station_id and (
                    (self.uavs[uid].state == UavState.RETURNING and self.uavs[uid].holding_for_dock)
                    or self.uavs[uid].state in (UavState.IDLE, UavState.READY)
                )
            ]

    def summary(self) -> dict[str, Any]:
        by_state: dict[str, int] = {}
        for u in self.uavs.values():
            by_state[u.state.value] = by_state.get(u.state.value, 0) + 1
        return {
            "station_count": len(self.stations),
            "uav_count": len(self.uavs),
            "uav_states": by_state,
            "active_missions": sum(len(s.active_missions) for s in self.stations.values()),
            "dock_occupied": sum(len(s.dock_claims) for s in self.stations.values()),
            "dock_waiting": sum(len(s.dock_queue) for s in self.stations.values()),
        }
