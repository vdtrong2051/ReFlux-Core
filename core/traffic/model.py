"""Immutable traffic snapshots. Positions are SUMO front-bumper metric XYZ."""

from dataclasses import dataclass, asdict
from typing import Protocol
from shared.foundation.session import SessionContext


@dataclass(frozen=True, slots=True)
class VehicleState:
    vehicle_id: str
    position_sumo: tuple[float, float, float]
    heading_deg: float
    speed_mps: float
    lane_id: str
    type_id: str
    length_m: float


@dataclass(frozen=True, slots=True)
class SignalState:
    signal_id: str
    program_id: str
    phase_index: int
    state: str


@dataclass(frozen=True, slots=True)
class EngineState:
    simulation_ms: int
    vehicles: tuple[VehicleState, ...]
    signals: tuple[SignalState, ...]
    departed: tuple[str, ...] = ()
    arrived: tuple[str, ...] = ()
    unavailable: tuple[str, ...] = ()
    min_expected: int = 0


@dataclass(frozen=True, slots=True)
class Snapshot:
    session: SessionContext
    engine: EngineState

    def to_dict(self):
        return {
            "schema_version": 1,
            "source": "SUMO",
            "run_id": self.session.run_id,
            "map_id": self.session.map_id,
            "map_revision": self.session.map_revision,
            "tick": self.session.tick,
            "step_ms": self.session.step_ms,
            **asdict(self.engine),
        }


class TrafficEngine(Protocol):
    def open(self) -> EngineState: ...
    def step(self) -> EngineState: ...
    def close(self) -> None: ...
