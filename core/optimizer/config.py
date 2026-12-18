"""Configuration and operational modes for the ReFlux S1 traffic optimizer."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any


class OptimizerMode(str, Enum):
    DISABLED = "DISABLED"
    OBSERVE = "OBSERVE"
    MANUAL = "MANUAL"
    AUTOMATIC = "AUTOMATIC"


@dataclass(frozen=True, slots=True)
class OptimizerConfig:
    """Bounded, deterministic configuration for state estimation, detection, and control."""

    mode: OptimizerMode = OptimizerMode.OBSERVE

    # Authoritative simulation clock intervals (seconds)
    observation_interval_s: float = 2.0
    local_decision_interval_s: float = 5.0
    supervisory_interval_s: float = 30.0
    max_observation_age_s: float = 6.0
    decision_ttl_s: float = 15.0
    compute_timeout_ms: float = 250.0

    # Detection thresholds, persistence windows, and hysteresis
    speed_ratio_developing: float = 0.70
    speed_ratio_congested: float = 0.45
    speed_ratio_severe: float = 0.25
    occupancy_developing: float = 0.25
    occupancy_congested: float = 0.50
    occupancy_severe: float = 0.75
    spillback_downstream_occupancy: float = 0.70
    halting_threshold: int = 3
    entry_persistence_samples: int = 2
    exit_persistence_samples: int = 2
    clear_speed_ratio: float = 0.75
    clear_occupancy: float = 0.20
    suspected_incident_speed_ratio: float = 0.20
    suspected_incident_flow_drop: float = 0.60

    # Adaptive signal control (safe green-duration adaptation)
    signal_enabled: bool = True
    min_green_s: float = 8.0
    max_green_s: float = 60.0
    green_extension_step_s: float = 5.0
    early_terminate_margin_s: float = 1.0
    signal_cooldown_s: float = 10.0
    max_starvation_s: float = 90.0
    pressure_switch_margin: float = 1.5
    downstream_block_occupancy: float = 0.75

    # Dynamic routing (same-OD, LaneAccess and policy compliant)
    routing_enabled: bool = True
    max_candidate_expansions: int = 2500
    max_candidates_per_vehicle: int = 3
    min_travel_time_gain_ratio: float = 0.10
    min_travel_time_gain_s: float = 5.0
    reroute_cooldown_s: float = 30.0
    max_reroutes_per_cycle: int = 12
    max_diversion_fraction: float = 0.35
    congestion_cost_alpha: float = 2.0
    min_remaining_edge_dist_m: float = 12.0
    max_vehicle_checks_per_cycle: int = 48

    # Corridor coordination & multi-term objective weights
    corridor_coordination_enabled: bool = True
    corridor_spillback_penalty: float = 2.0
    w_wait: float = 0.45
    w_queue: float = 0.30
    w_spillback: float = 0.20
    w_action: float = 0.05

    def __post_init__(self) -> None:
        if isinstance(self.mode, str):
            object.__setattr__(self, "mode", OptimizerMode(self.mode))
        if self.observation_interval_s <= 0:
            raise ValueError("observation_interval_s must be positive")
        if self.local_decision_interval_s < self.observation_interval_s:
            raise ValueError("local_decision_interval_s must be >= observation_interval_s")
        if self.supervisory_interval_s < self.local_decision_interval_s:
            raise ValueError("supervisory_interval_s must be >= local_decision_interval_s")
        if self.max_observation_age_s < self.observation_interval_s:
            raise ValueError("max_observation_age_s must be >= observation_interval_s")
        if self.min_green_s <= 0 or self.max_green_s < self.min_green_s:
            raise ValueError("invalid green bounds")
        if self.entry_persistence_samples < 1 or self.exit_persistence_samples < 1:
            raise ValueError("persistence samples must be >= 1")
        if not (0.0 <= self.max_diversion_fraction <= 1.0):
            raise ValueError("max_diversion_fraction must be in [0, 1]")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["mode"] = self.mode.value
        return data

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> OptimizerConfig:
        raw = dict(payload)
        if "mode" in raw:
            raw["mode"] = OptimizerMode(raw["mode"])
        return cls(**raw)
