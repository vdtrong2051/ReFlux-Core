"""Pure sensor worker. Only the sensor side receives truth; emitted observations contain aggregates.
No native calls, no transport, no control grants. Consume immutable truth frames in a worker.
"""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from random import Random
from threading import Lock
from core.infrastructure.catalog import canonical, digest, need
from .coverage import EPS, merge

MAX_VEHICLES = 10000
MAX_PACKET = 8 * 1024 * 1024


@dataclass(frozen=True)
class TruthVehicle:
    id: str
    lane_id: str
    front: tuple
    speed: float
    length: float

    def __post_init__(self):
        need(
            isinstance(self.id, str)
            and self.id
            and isinstance(self.lane_id, str)
            and self.lane_id
            and isinstance(self.front, tuple)
            and len(self.front) == 3
            and all(isfinite(v) for v in self.front)
            and isfinite(self.speed)
            and self.speed >= 0
            and isfinite(self.length)
            and self.length > 0,
            "invalid truth vehicle",
        )

    @classmethod
    def from_native(cls, v):
        return cls(v.vehicle_id, v.lane_id, tuple(v.position_sumo), v.speed_mps, v.length_m)


@dataclass(frozen=True)
class TruthFrame:
    tick: int
    vehicles: tuple

    def __post_init__(self):
        need(
            type(self.tick) is int
            and self.tick >= 0
            and isinstance(self.vehicles, tuple)
            and len(self.vehicles) <= MAX_VEHICLES
            and all(isinstance(v, TruthVehicle) for v in self.vehicles),
            "invalid truth frame",
        )


class LatestMailbox:
    """One immutable frame slot; no blocking wait or processing on publisher.
    Lock protects constant-time exchange only. Consumer must run outside owner thread.
    Skipped ticks explicitly invalidate crossing windows in SensorEngine.
    """

    def __init__(self):
        self._lock = Lock()
        self._slot = None
        self.dropped = 0

    def publish(self, frame):
        need(isinstance(frame, TruthFrame), "expected immutable frame")
        with self._lock:
            if self._slot is not None:
                self.dropped += 1
            self._slot = frame

    def take(self):
        with self._lock:
            f = self._slot
            self._slot = None
            return f


@dataclass(frozen=True)
class Profile:
    seed: int = 101
    detection_probability: float = 1.0
    speed_sigma_mps: float = 0.0
    drop_probability: float = 0.0
    delay_ms: int = 0

    def __post_init__(self):
        need(
            type(self.seed) is int
            and 0 <= self.seed <= 2147483647
            and 0 <= self.detection_probability <= 1
            and 0 <= self.drop_probability <= 1
            and 0 <= self.speed_sigma_mps <= 10
            and type(self.delay_ms) is int
            and 0 <= self.delay_ms <= 1000,
            "invalid profile",
        )

    def rng(self, *key):
        return Random(
            int.from_bytes(sha256(canonical([self.seed, *key]).encode()).digest()[:16], "big")
        )


def queue_metric(rows, start, end):
    """Longest visible stopped chain; not necessarily stopline-connected.
    rows: (front station, vehicle length, stopped duration ms, speed).
    Returns length of clipped span of longest chain with gaps <=10m, plus spatial occupancy.
    """
    footprints = []
    slow = []
    for s, length, duration, speed in rows:
        a, b = max(start, s - length), min(end, s)
        if b - a <= EPS:
            continue
        footprints.append((a, b))
        if speed <= 0.1 and duration >= 1000:
            slow.append((a, b))
    occupied = sum(b - a for a, b in merge(footprints))
    chain = []
    for a, b in sorted(slow):
        if chain and a - chain[-1][1] <= 10:
            chain[-1] = (chain[-1][0], max(chain[-1][1], b))
        else:
            chain.append((a, b))
    return max((b - a for a, b in chain), default=0.0), min(1.0, occupied / (end - start))


class SensorEngine:
    def __init__(self, *, index, cameras, coverage, identity, profile=Profile(), step_ms=100):
        need(step_ms == 100, "B2 requires 100ms ticks")
        self.index = index
        self.cameras = {c.device_id: c for c in cameras}
        self.coverage = coverage
        self.identity = dict(identity)
        self.profile = profile
        self.step_ms = step_ms
        need(
            set(identity)
            == {
                "map_id",
                "map_revision",
                "map_hash",
                "geometry_hash",
                "config_hash",
                "session_id",
                "run_id",
            }
            and all(isinstance(v, str) and v for v in identity.values()),
            "identity fields",
        )
        need(set(coverage) == set(self.cameras), "coverage/camera mismatch")
        self.targets = defaultdict(list)
        self.lines = {}
        self.seq = {c: 0 for c in self.cameras}
        self.profile_hash = digest(
            dict(
                profile=profile.__dict__,
                cameras=[c.__dict__ for c in sorted(cameras, key=lambda c: c.device_id)],
                coverage=coverage,
            )
        )
        self.last = -1
        self.prev = {}
        self.stopped = {}
        self.cross = defaultdict(int)
        self.bad_until = {c: 0 for c in self.cameras}
        self.pending = []
        self.stats = dict(frames=0, gaps=0, packets=0, dropped=0, delivered=0, max_pending=0)
        for cid, rows in coverage.items():
            for lid, spans in rows.items():
                need(lid in index.lanes, "invalid coverage lane")
                length = index.lanes[lid].geometry.stations()[-1]
                for j, (a, b) in enumerate(spans):
                    need(0 <= a < b <= length + EPS, "coverage bounds")
                    key = (cid, lid, j)
                    self.targets[lid].append((key, a, b))
                    line = (a + b) / 2
                    self.lines[key] = line if b - a >= 6 and 3 <= line <= length - 3 else None

    def _rng(self, *key):
        return self.profile.rng(self.identity["map_id"], self.identity["run_id"], *key)

    def ingest(self, frame, *, wall_ms=None):
        tick = frame.tick
        need(tick > self.last, "old/duplicate truth tick")
        ms = tick * self.step_ms
        need(wall_ms is None or type(wall_ms) is int and wall_ms >= 0, "wall time")
        if tick != self.last + 1:
            self.stats["gaps"] += tick - self.last - 1
            self.prev = {}
            self.stopped = {}
            self.cross.clear()
            for cid, c in self.cameras.items():
                self.bad_until[cid] = ((ms + c.period_ms - 1) // c.period_ms) * c.period_ms
        current = {}
        next_stopped = {}
        visible = defaultdict(list)
        seen = set()
        for v in frame.vehicles:
            # Discard unobserved lanes before inspecting their position or ID.
            targets = self.targets.get(v.lane_id)
            if not targets:
                continue
            need(v.id not in seen, "duplicate covered vehicle")
            seen.add(v.id)
            s = self.index.project(v.lane_id, v.front)
            # Restrict temporal memory to visible front or footprint and line crossing.
            relevant = [(k, a, b) for k, a, b in targets if a - EPS <= s <= b + EPS]
            if not relevant:
                continue
            current[v.id] = (v.lane_id, s)
            prev = self.prev.get(v.id)
            for key, a, b in relevant:
                cid, lid, j = key
                line = self.lines[key]
                stopkey = (key, v.id)
                old = self.stopped.get(stopkey)
                duration = (old + self.step_ms if old is not None else 0) if v.speed <= 0.1 else 0
                if v.speed <= 0.1:
                    next_stopped[stopkey] = duration
                if (
                    line is not None
                    and prev
                    and prev[0] == lid
                    and a - EPS <= prev[1] < line <= s
                    and prev[1] < s
                ):
                    if (
                        self._rng(cid, lid, j, tick, v.id, "cross").random()
                        < self.profile.detection_probability
                    ):
                        self.cross[key] += 1
                if ms > 0 and ms % self.cameras[cid].period_ms == 0:
                    rng = self._rng(cid, lid, j, tick, v.id, "sample")
                    if rng.random() < self.profile.detection_probability:
                        speed = max(0.0, v.speed + rng.gauss(0, self.profile.speed_sigma_mps))
                        visible[key].append((s, v.length, duration, speed))
        self.prev = current
        self.stopped = next_stopped
        self.last = tick
        self.stats["frames"] += 1
        for cid, c in sorted(self.cameras.items()):
            if not ms or ms % c.period_ms:
                continue
            seq = self.seq[cid]
            self.seq[cid] += 1
            measure = []
            bad = ms <= self.bad_until[cid]
            imperfect = self.profile.detection_probability < 1 or self.profile.speed_sigma_mps > 0
            for lid, spans in sorted(self.coverage[cid].items()):
                length = self.index.lanes[lid].geometry.stations()[-1]
                for j, (a, b) in enumerate(spans):
                    k = (cid, lid, j)
                    rows = visible.get(k, ())
                    q, occ = queue_metric(rows, a, b)
                    line = self.lines[k]
                    count = self.cross.pop(k, 0)
                    cross = None if bad or line is None else count
                    # A missed detection is possible even for count=0; it is an estimate, not a true empty lane.
                    quality = "PARTIAL" if bad else "ESTIMATED" if imperfect else "OBSERVED"
                    measure.append(
                        dict(
                            lane_id=lid,
                            start_m=a,
                            end_m=b,
                            crossing_line_m=line,
                            count_visible=len(rows),
                            sample_n=len(rows),
                            density_veh_per_km=1000 * len(rows) / (b - a),
                            crossing_count=cross,
                            flow_vph=None if cross is None else 3600000 * cross / c.period_ms,
                            mean_speed_mps=sum(r[3] for r in rows) / len(rows) if rows else None,
                            queue_visible_m=q,
                            queue_censored=(a > EPS or b < length - EPS or bad or imperfect),
                            occupancy_fraction=occ,
                            coverage_fraction=(b - a) / length,
                            quality=quality,
                            quality_reason="FRAME_GAP_CROSSING_UNKNOWN"
                            if bad
                            else "MODELED_DETECTION_NOISE"
                            if imperfect
                            else "IDEAL_VISIBLE_SEGMENT",
                            confidence_score=None,
                        )
                    )
            packet = dict(
                schema_version=1,
                kind="sensor_observation",
                source="P_SIM",
                **self.identity,
                profile_hash=self.profile_hash,
                device_id=cid,
                station_id=c.station_id,
                seq=seq,
                sample_tick=tick,
                window_start_sim_ms=ms - c.period_ms,
                window_end_sim_ms=ms,
                produced_wall_ms=wall_ms,
                measurements=measure,
            )
            self.stats["packets"] += 1
            if self._rng(cid, seq, "drop").random() < self.profile.drop_probability:
                self.stats["dropped"] += 1
                continue
            need(len(canonical(packet).encode("utf-8")) <= MAX_PACKET, "observation payload limit")
            self.pending.append((ms + self.profile.delay_ms, packet))
        self.stats["max_pending"] = max(self.stats["max_pending"], len(self.pending))
        need(len(self.pending) <= 2 * len(self.cameras), "pending bound")
        ready = [p for t, p in self.pending if t <= ms]
        self.pending = [(t, p) for t, p in self.pending if t > ms]
        self.stats["delivered"] += len(ready)
        return ready
