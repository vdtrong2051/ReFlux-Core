"""Sensor, Signal Actuator, VMS/Directional Board, and Authority contracts for OC-05."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
import math
from typing import Any

from .catalog import need
from .registry import DeviceRecord, DeviceType, FIXED_DEVICE_TYPES
from .state import VmsState
from .uav import UavUnit


class ObservationClass(str, Enum):
    SUMO_GROUND_TRUTH = "SUMO_GROUND_TRUTH"
    SENSOR_OBSERVATION = "SENSOR_OBSERVATION"
    FIXED_SENSOR_OBSERVATION = "FIXED_SENSOR_OBSERVATION"
    UAV_SENSOR_OBSERVATION = "UAV_SENSOR_OBSERVATION"
    ESTIMATED_OBSERVATION = "ESTIMATED_OBSERVATION"
    UNAVAILABLE_OBSERVATION = "UNAVAILABLE_OBSERVATION"


@dataclass(frozen=True, slots=True)
class CameraSensorContract:
    """Explicit sensor envelope separating raw truth from FOV-bounded observations."""

    device_id: str
    device_type: DeviceType  # FIXED_CAMERA | UAV_CAMERA | TRAFFIC_SENSOR
    position_xyz_m: tuple[float, float, float]
    orientation_deg: tuple[float, float, float]
    fov_h_deg: float
    range_m: float
    sampling_interval_ms: int
    latency_ms: int = 100
    max_age_s: float = 5.0
    connectivity_state: str = "ONLINE"
    owner_uav_id: str | None = None

    def resolve_pose(
        self, uav_lookup: dict[str, UavUnit] | None = None
    ) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        if self.device_type == DeviceType.UAV_CAMERA:
            need(
                uav_lookup is not None and self.owner_uav_id in uav_lookup,
                f"UAV_CAMERA {self.device_id} requires active UAV owner {self.owner_uav_id}",
            )
            uav = uav_lookup[self.owner_uav_id]  # type: ignore[index]
            return uav.position_xyz_m, (uav.heading_deg, self.orientation_deg[1], 0.0)
        return self.position_xyz_m, self.orientation_deg

    def in_fov(
        self,
        point_xyz: tuple[float, float, float],
        *,
        uav_lookup: dict[str, UavUnit] | None = None,
    ) -> bool:
        """Bounded visibility check; cameras never get omniscient full-network access."""
        if self.connectivity_state in ("OFFLINE", "UNKNOWN"):
            return False
        pos, orient = self.resolve_pose(uav_lookup)
        dx = point_xyz[0] - pos[0]
        dy = point_xyz[1] - pos[1]
        dist_xy = math.hypot(dx, dy)
        if dist_xy > self.range_m:
            return False
        if self.fov_h_deg >= 360.0 or dist_xy < 1e-6:
            return True
        bearing_deg = math.degrees(math.atan2(dx, dy)) % 360.0
        diff = abs((bearing_deg - orient[0] + 180.0) % 360.0 - 180.0)
        return diff <= self.fov_h_deg / 2.0

    def validate_observation(
        self, packet: dict[str, Any], now_sim_ms: int
    ) -> tuple[ObservationClass, dict[str, Any]]:
        raw_cls = packet.get("observation_class")
        need(
            raw_cls != ObservationClass.SUMO_GROUND_TRUTH.value,
            "camera sensor contract prohibits exposing raw SUMO_GROUND_TRUTH",
        )
        if self.connectivity_state in ("OFFLINE", "UNKNOWN") or packet.get("unavailable"):
            return ObservationClass.UNAVAILABLE_OBSERVATION, {
                "device_id": self.device_id,
                "status": "UNAVAILABLE",
                "reason": "SENSOR_OFFLINE_OR_MISSING",
                "speed_mps": None,
                "count": None,
            }
        sample_ms = packet.get("sample_sim_ms")
        if sample_ms is None or (now_sim_ms - sample_ms) / 1000.0 > self.max_age_s:
            return ObservationClass.UNAVAILABLE_OBSERVATION, {
                "device_id": self.device_id,
                "status": "STALE",
                "reason": "OBSERVATION_AGE_EXCEEDED",
                "speed_mps": None,
                "count": None,
            }
        keep = {
            ObservationClass.ESTIMATED_OBSERVATION.value,
            ObservationClass.FIXED_SENSOR_OBSERVATION.value,
            ObservationClass.UAV_SENSOR_OBSERVATION.value,
        }
        obs_cls = ObservationClass(raw_cls) if raw_cls in keep else ObservationClass.SENSOR_OBSERVATION
        return obs_cls, dict(packet, freshness_s=round((now_sim_ms - sample_ms) / 1000.0, 3))

    @classmethod
    def from_device(cls, rec: DeviceRecord) -> CameraSensorContract:
        need(
            rec.device_type in (DeviceType.FIXED_CAMERA, DeviceType.UAV_CAMERA, DeviceType.TRAFFIC_SENSOR),
            f"not a camera/sensor device: {rec.device_type}",
        )
        cap = rec.observation_capability or {}
        return cls(
            device_id=rec.device_id,
            device_type=rec.device_type,
            position_xyz_m=rec.position_xyz_m,
            orientation_deg=rec.orientation_deg,
            fov_h_deg=float(cap.get("fov_h_deg", 90.0)),
            range_m=float(cap.get("range_m", 75.0)),
            sampling_interval_ms=int(cap.get("sample_period_ms", 1000)),
            connectivity_state=rec.connectivity_state,
            owner_uav_id=cap.get("owner_uav_id") or rec.metadata.get("owner_uav_id"),
        )


@dataclass(frozen=True, slots=True)
class SignalActuatorContract:
    """Contract distinguishing native SUMO fixed TLS from temporary/virtual signal resources."""

    device_id: str
    is_temporary: bool
    authority_owner: str
    native_tls_id: str | None = None
    creates_synthetic_sumo_tls: bool = False
    safety_envelope: str = "core.safety.executor.safe_successor"

    def __post_init__(self) -> None:
        need(not self.creates_synthetic_sumo_tls, "cannot invent synthetic SUMO TLS on accepted maps")
        if not self.is_temporary:
            need(bool(self.native_tls_id), "fixed signal must bind an existing native_tls_id")
        else:
            need(self.native_tls_id is None, "temporary signal must not hijack fixed native_tls_id")

    def authorize_action(self, actor: str, action_type: str) -> dict[str, Any]:
        need(actor in (self.authority_owner, "IOC", "OPTIMIZER_AUTO"), f"unauthorized signal actor {actor}")
        allowed = (
            {"SIGNAL_EXTEND_GREEN", "SIGNAL_EARLY_SWITCH"}
            if not self.is_temporary
            else {"TEMPORARY_HOLD", "TEMPORARY_RELEASE", "TEMPORARY_CAUTION"}
        )
        need(action_type in allowed, f"unsupported signal action {action_type}")
        return {
            "device_id": self.device_id,
            "native_tls_id": self.native_tls_id,
            "is_temporary": self.is_temporary,
            "action_type": action_type,
            "safety_envelope": self.safety_envelope,
            "authorized": True,
        }

    @classmethod
    def from_device(cls, rec: DeviceRecord) -> SignalActuatorContract:
        need(
            rec.device_type in (DeviceType.FIXED_TRAFFIC_SIGNAL, DeviceType.TEMPORARY_TRAFFIC_SIGNAL)
            or (rec.device_type == DeviceType.MEMBER_UAV and rec.metadata.get("uav_role") == "SIGNAL"),
            f"not a signal actuator device: {rec.device_type}",
        )
        is_temp = rec.device_type != DeviceType.FIXED_TRAFFIC_SIGNAL
        return cls(
            device_id=rec.device_id,
            is_temporary=is_temp,
            authority_owner=rec.authority_owner,
            native_tls_id=rec.native_tls_id,
        )


@dataclass(frozen=True, slots=True)
class AdvisorySignContract:
    """Advisory VMS/DMS and directional board contract (never forces full-fleet rerouting)."""

    device_id: str
    device_type: DeviceType  # VARIABLE_MESSAGE_SIGN | DIRECTIONAL_BOARD | GUIDE_UAV
    display_text: str = ""
    direction_hint: str = "STRAIGHT"
    recommended_corridor: str = ""
    related_event_id: str | None = None
    valid_until_sim_s: float | None = None
    execution_state: str = "IDLE"  # IDLE | PENDING | ACTIVE | EXPIRED
    compliance_rate_rho: float = 0.35
    routing_mode: str = "ADVISORY_ONLY"
    vms_state: VmsState = field(default_factory=VmsState)

    def __post_init__(self) -> None:
        need(self.routing_mode == "ADVISORY_ONLY", "VMS/directional board cannot force rerouting")
        need(0.0 <= self.compliance_rate_rho <= 1.0, "compliance_rate_rho must be in [0, 1]")

    def publish_advisory(
        self,
        *,
        display_text: str,
        direction_hint: str,
        recommended_corridor: str,
        related_event_id: str | None,
        valid_until_sim_s: float,
        now_sim_s: float,
        compliance_rate_rho: float | None = None,
    ) -> AdvisorySignContract:
        need(valid_until_sim_s > now_sim_s, "advisory valid_until_sim_s must be in the future")
        rho = self.compliance_rate_rho if compliance_rate_rho is None else compliance_rate_rho
        need(0.0 <= rho <= 1.0, "compliance_rate_rho must be in [0, 1]")
        new_vms = self.vms_state.request(display_text)
        return replace(
            self,
            display_text=display_text,
            direction_hint=direction_hint,
            recommended_corridor=recommended_corridor,
            related_event_id=related_event_id,
            valid_until_sim_s=valid_until_sim_s,
            execution_state="PENDING",
            compliance_rate_rho=rho,
            vms_state=new_vms,
        )

    def confirm_readback(self, version: int, message: str) -> AdvisorySignContract:
        updated = self.vms_state.readback(version, message)
        return replace(
            self,
            vms_state=updated,
            execution_state="ACTIVE" if updated.ack_status == "CONFIRMED" else "PENDING",
        )


class DeviceAuthorityPolicy:
    """Hierarchical IOC/Station/CommandUAV authority permitting direct fixed-device links."""

    @staticmethod
    def can_command(actor_type: str, target: DeviceRecord) -> bool:
        if actor_type == "IOC":
            return True
        if actor_type == "GUARD_STATION":
            # Fixed devices connect directly to Guard Station without traversing Command UAV
            return (
                target.device_type in FIXED_DEVICE_TYPES
                or target.device_type in (DeviceType.COMMAND_UAV, DeviceType.MEMBER_UAV)
            )
        if actor_type == "COMMAND_UAV":
            return target.device_type in (DeviceType.MEMBER_UAV, DeviceType.UAV_CAMERA)
        return False
