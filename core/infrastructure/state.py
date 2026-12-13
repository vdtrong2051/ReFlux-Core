"""Pure device readback contract; config is never a readback or control grant.
No external transport, runtime loop, physical device, or permission mutation in B1.
"""

from dataclasses import dataclass, replace
from .catalog import need, UAV, SENSORS


@dataclass(frozen=True)
class DeviceHealth:
    device_id: str
    link_state: str = "UNKNOWN"
    hardware_state: str = "UNKNOWN"
    observation_state: str = "UNKNOWN"
    last_seen_wall_ms: int | None = None
    last_sample_sim_ms: int | None = None
    seq: int = -1
    reason: str = "NO_READBACK"

    def update(self, *, seq, wall_ms, link, hardware, sample_ms=None):
        need(type(seq) is int and seq > self.seq, "old/duplicate readback")
        need(
            type(wall_ms) is int
            and wall_ms >= 0
            and (self.last_seen_wall_ms is None or wall_ms >= self.last_seen_wall_ms),
            "wall clock regression",
        )
        need(
            link in ("ONLINE", "DEGRADED", "OFFLINE", "UNKNOWN")
            and hardware in ("OK", "FAULT", "UNKNOWN"),
            "invalid health",
        )
        need(
            sample_ms is None
            or (
                type(sample_ms) is int
                and sample_ms >= 0
                and (self.last_sample_sim_ms is None or sample_ms > self.last_sample_sim_ms)
                and link in ("ONLINE", "DEGRADED")
                and hardware == "OK"
            ),
            "invalid/old observation",
        )
        # Only a fresh sample after recovery makes observation current.
        if sample_ms is not None:
            obs = "OBSERVED"
        elif link in ("OFFLINE", "UNKNOWN") or hardware != "OK":
            obs = "UNKNOWN"
        elif self.link_state in ("OFFLINE", "UNKNOWN") or self.hardware_state != "OK":
            obs = "STALE" if self.last_sample_sim_ms is not None else "UNKNOWN"
        else:
            # Heartbeats do not erase a valid sample or refresh its timestamp.
            # Sim-time freshness threshold belongs to C.
            obs = self.observation_state
        return replace(
            self,
            seq=seq,
            last_seen_wall_ms=wall_ms,
            link_state=link,
            hardware_state=hardware,
            observation_state=obs,
            last_sample_sim_ms=self.last_sample_sim_ms if sample_ms is None else sample_ms,
            reason="READBACK" if sample_ms is not None else "NO_NEW_SAMPLE",
        )

    def active_capabilities(self, device):
        need(device["device_id"] == self.device_id, "health device mismatch")
        # B1 declares nominal capability only. Neither health nor registry grants authority.
        return ()


@dataclass(frozen=True)
class VmsState:
    desired_version: int = 0
    desired_message: str = ""
    observed_version: int | None = None
    observed_message: str | None = None
    ack_status: str = "UNKNOWN"

    def request(self, message):
        need(
            isinstance(message, str)
            and len(message) <= 120
            and all(c.isprintable() for c in message),
            "invalid VMS message",
        )
        return replace(
            self,
            desired_version=self.desired_version + 1,
            desired_message=message,
            ack_status="PENDING",
        )

    def readback(self, version, message):
        need(
            type(version) is int
            and 0 <= version <= self.desired_version
            and (self.observed_version is None or version >= self.observed_version),
            "invalid VMS version",
        )
        need(
            isinstance(message, str)
            and len(message) <= 120
            and all(c.isprintable() for c in message),
            "invalid VMS readback",
        )
        if version == self.observed_version:
            need(message == self.observed_message, "conflicting VMS readback")
        return replace(
            self,
            observed_version=version,
            observed_message=message,
            ack_status="CONFIRMED"
            if version == self.desired_version and message == self.desired_message
            else "MISMATCH"
            if version == self.desired_version
            else "PENDING",
        )

    def disconnected(self):
        return replace(self, ack_status="UNKNOWN")
