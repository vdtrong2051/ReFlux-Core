"""GD2 map-bound configured infrastructure and OC-05A unified device/UAV foundation."""

from .assets import AssetRef, AssetRegistry
from .contracts import (
    AdvisorySignContract,
    CameraSensorContract,
    DeviceAuthorityPolicy,
    ObservationClass,
    SignalActuatorContract,
)
from .registry import DeviceRecord, DeviceType, InfrastructureRegistry
from .runtime import InfrastructureRuntime
from .uav import GuardStation, StationResourceManager, UavSpecs, UavState, UavUnit

__all__ = [
    "AdvisorySignContract",
    "AssetRef",
    "AssetRegistry",
    "CameraSensorContract",
    "DeviceAuthorityPolicy",
    "DeviceRecord",
    "DeviceType",
    "GuardStation",
    "InfrastructureRegistry",
    "InfrastructureRuntime",
    "ObservationClass",
    "SignalActuatorContract",
    "StationResourceManager",
    "UavSpecs",
    "UavState",
    "UavUnit",
]
