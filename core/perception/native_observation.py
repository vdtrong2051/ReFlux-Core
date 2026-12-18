"""Native SUMO sensor observation for fixed cameras, UAV cameras and traffic sensors (OC-05B).

Design constraints (see OC-05B IMPLEMENTATION_PLAN):
* Runs on the single kernel clock (``simulation_ms``); no second clock/thread/connection.
* SUMO vehicle state is private input. Packets carry aggregates only (no vehicle IDs).
* One vehicle grid is built per *due* sample tick, never per sensor and never when no sensor is due.
* Offline / link-lost / stale / not-airborne sensors produce ``UNAVAILABLE_OBSERVATION``;
  an available sensor that sees nothing reports a measured count of 0 (not ``None``).
* Geometry is horizontal lane-centre FoV/range (fixed sector) or nadir disc (UAV). There is no
  optical, occlusion or video model; this is declared in every packet via ``model``.
Reuses ``core.perception.engine.Profile`` (seeded detection noise) and ``coverage.merge``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import Enum
from math import atan2, cos, degrees, hypot, radians, sin, tan
from typing import Any

from .coverage import merge
from .engine import Profile


def need(ok: bool, msg: str) -> None:
    if not ok:
        raise ValueError(msg)


class ObservationClass(str, Enum):
    SUMO_GROUND_TRUTH = "SUMO_GROUND_TRUTH"
    FIXED_SENSOR_OBSERVATION = "FIXED_SENSOR_OBSERVATION"
    UAV_SENSOR_OBSERVATION = "UAV_SENSOR_OBSERVATION"
    UNAVAILABLE_OBSERVATION = "UNAVAILABLE_OBSERVATION"

CLASS_BY_TYPE = {"car": "passenger", "passenger": "passenger", "motorcycle": "motorcycle", "bus": "bus", "truck": "truck"}
TRAFFIC_KINDS = frozenset({"LANE", "EDGE", "JUNCTION", "VIRTUAL_DETECTOR"})
CAMERA_KINDS = frozenset({"FIXED_CAMERA", "UAV_CAMERA"})
AIRBORNE_STATES = frozenset({"TAKEOFF", "TRANSIT", "ON_MISSION", "RETURNING", "LANDING"})
MODEL = "HORIZONTAL_FOOTPRINT_NO_OCCLUSION_NO_OPTICS"
HALTING_SPEED_MPS = 0.1
MIN_GAP_M = 2.5
OBS_FIELDS_FORBIDDEN = ("vehicle_id", "vehicle_ids", "ids", "positions")


def bearing_deg(dx: float, dy: float) -> float:
    """SUMO convention: clockwise from north."""
    return degrees(atan2(dx, dy)) % 360.0


@dataclass(frozen=True, slots=True)
class Footprint:
    shape: str  # SECTOR | DISC | NONE
    x: float = 0.0
    y: float = 0.0
    radius_m: float = 0.0
    heading_deg: float = 0.0
    fov_h_deg: float = 360.0
    ground_z: float | None = None
    grade_band_m: float = 2.5

    def contains(self, px: float, py: float, pz: float | None = None) -> bool:
        if self.shape == "NONE":
            return False
        dx, dy = px - self.x, py - self.y
        if dx * dx + dy * dy > self.radius_m * self.radius_m:
            return False
        if self.ground_z is not None and pz is not None and abs(pz - self.ground_z) > self.grade_band_m:
            return False
        if self.shape == "SECTOR" and hypot(dx, dy) > 1e-6:
            diff = abs((bearing_deg(dx, dy) - self.heading_deg + 180.0) % 360.0 - 180.0)
            return diff <= self.fov_h_deg / 2.0
        return True

    def bbox(self) -> tuple[float, float, float, float]:
        r = self.radius_m
        return (self.x - r, self.y - r, self.x + r, self.y + r)

    def to_dict(self) -> dict[str, Any]:
        return {
            "shape": self.shape,
            "center_xy_m": [round(self.x, 3), round(self.y, 3)],
            "radius_m": round(self.radius_m, 3),
            "heading_deg": round(self.heading_deg, 2),
            "fov_h_deg": self.fov_h_deg,
        }


NO_FOOTPRINT = Footprint("NONE")


@dataclass
class SensorSpec:
    device_id: str
    kind: str  # FIXED_CAMERA | UAV_CAMERA | LANE | EDGE | JUNCTION | VIRTUAL_DETECTOR
    station_id: str | None = None
    position: tuple[float, float, float] = (0.0, 0.0, 0.0)
    heading_deg: float = 0.0
    pitch_deg: float = 0.0
    fov_h_deg: float = 90.0
    range_m: float = 75.0
    ground_z: float | None = None
    sample_period_ms: int = 1000
    latency_ms: int = 0
    max_age_ms: int = 5000
    owner_uav_id: str | None = None
    lane_ids: tuple[str, ...] = ()
    native_ref: dict[str, str] | None = None  # {"lane_id"|"edge_id"|"junction_id": ...}
    segment: tuple[str, float, float] | None = None  # (lane_id, start_m, end_m)
    provenance: str = "MODELED_GD2_NOT_SURVEYED"
    coverage_ref: Any = None

    def __post_init__(self) -> None:
        need(self.kind in CAMERA_KINDS | TRAFFIC_KINDS, f"unknown sensor kind {self.kind}")
        need(self.sample_period_ms > 0 and self.latency_ms >= 0 and self.max_age_ms > 0, "sensor timing")
        if self.kind == "UAV_CAMERA":
            need(bool(self.owner_uav_id), "UAV_CAMERA requires owner_uav_id")
        if self.kind in TRAFFIC_KINDS:
            need(bool(self.lane_ids) or self.segment is not None, "traffic sensor needs native lanes")


def junction_lane_map(net: dict[str, Any]) -> dict[str, tuple[str, ...]]:
    """Incoming lanes per native junction (edge ``to`` node) from the parsed native network."""
    out: dict[str, list[str]] = defaultdict(list)
    for edge_id, el in net["normal"].items():
        node = el.get("to")
        for lane in el.findall("lane"):
            out[node].append(lane.get("id"))
    return {k: tuple(sorted(v)) for k, v in out.items()}


def edge_lane_map(net: dict[str, Any]) -> dict[str, tuple[str, ...]]:
    return {eid: tuple(sorted(l.get("id") for l in el.findall("lane"))) for eid, el in net["normal"].items()}


class VehicleGrid:
    """Uniform grid over private SUMO vehicle states; built once per due sample tick."""

    def __init__(self, vehicles, cell_m: float = 50.0) -> None:
        self.cell = cell_m
        self.cells: dict[tuple[int, int], list[Any]] = defaultdict(list)
        self.by_lane: dict[str, list[Any]] = defaultdict(list)
        for v in vehicles:
            x, y, _ = v.position_sumo
            self.cells[int(x // cell_m), int(y // cell_m)].append(v)
            self.by_lane[v.lane_id].append(v)
        self.count = len(vehicles)

    def candidates(self, fp: Footprint) -> list[Any]:
        if fp.shape == "NONE":
            return []
        x0, y0, x1, y1 = fp.bbox()
        out: list[Any] = []
        for ix in range(int(x0 // self.cell), int(x1 // self.cell) + 1):
            for iy in range(int(y0 // self.cell), int(y1 // self.cell) + 1):
                out.extend(self.cells.get((ix, iy), ()))
        return out


def project_station(shape: list[tuple[float, float, float]], p: tuple[float, float, float]) -> float:
    best = None
    acc = 0.0
    for a, b in zip(shape, shape[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        seg = hypot(dx, dy)
        den = seg * seg
        u = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / den)) if den else 0.0
        d2 = (p[0] - (a[0] + u * dx)) ** 2 + (p[1] - (a[1] + u * dy)) ** 2
        cand = (d2, acc + u * seg)
        if best is None or cand < best:
            best = cand
        acc += seg
    return best[1] if best else 0.0


class NativeObservationEngine:
    def __init__(
        self,
        specs: list[SensorSpec],
        *,
        step_ms: int,
        profile: Profile | None = None,
        lane_shapes: dict[str, list[tuple[float, float, float]]] | None = None,
        grid_cell_m: float = 50.0,
    ) -> None:
        need(step_ms > 0, "step_ms")
        self.step_ms = step_ms
        self.profile = profile or Profile()
        self.lane_shapes = lane_shapes or {}
        self.grid_cell_m = grid_cell_m
        self.specs: dict[str, SensorSpec] = {}
        for s in specs:
            need(s.device_id not in self.specs, f"duplicate sensor {s.device_id}")
            need(s.sample_period_ms % step_ms == 0, f"{s.device_id} period not multiple of step_ms")
            if s.segment is not None:
                need(s.segment[0] in self.lane_shapes, f"{s.device_id} virtual detector lane shape missing")
            self.specs[s.device_id] = s
        self.run_id: str | None = None
        self.faults: dict[str, str] = {}
        self.latest: dict[str, dict[str, Any]] = {}
        self.pending: list[tuple[int, dict[str, Any]]] = []
        self._prev: dict[str, frozenset[str] | None] = {}
        self._seq: dict[str, int] = defaultdict(int)
        self.stats = {"update_calls": 0, "idle_ticks": 0, "grid_builds": 0, "vehicle_scan_cost": 0, "samples": 0,
                      "unavailable": 0, "dropped_link_lost": 0, "max_sensor_candidates": 0}

    # ------------------------------------------------------------------ control
    def bind_run(self, run_id: str | None) -> None:
        self.run_id = run_id
        self.latest.clear()
        self.pending.clear()
        self._prev.clear()
        self._seq.clear()
        self.faults.clear()
        for k in self.stats:
            self.stats[k] = 0

    def set_fault(self, device_id: str, fault: str | None) -> None:
        need(device_id in self.specs, f"unknown sensor {device_id}")
        need(fault in (None, "OFFLINE", "LINK_LOST"), "fault must be None, OFFLINE or LINK_LOST")
        if fault is None:
            self.faults.pop(device_id, None)
        else:
            self.faults[device_id] = fault
        self._prev[device_id] = None  # flow baseline invalid across an outage

    # ------------------------------------------------------------------ sampling
    def update(self, sim_ms: int, vehicles, uav_lookup: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        self.stats["update_calls"] += 1
        due = [s for s in self.specs.values() if sim_ms > 0 and sim_ms % s.sample_period_ms == 0]
        if due:
            need_grid = any(s.kind in CAMERA_KINDS for s in due) or any(s.kind in TRAFFIC_KINDS for s in due)
            grid = VehicleGrid(vehicles, self.grid_cell_m) if need_grid else None
            if grid is not None:
                self.stats["grid_builds"] += 1
                self.stats["vehicle_scan_cost"] += grid.count
            for s in sorted(due, key=lambda x: x.device_id):
                packet = self._sample(s, sim_ms, grid, uav_lookup or {})
                self.stats["samples"] += 1
                if packet["status"] == "UNAVAILABLE":
                    self.stats["unavailable"] += 1
                if self.faults.get(s.device_id) == "LINK_LOST":
                    self.stats["dropped_link_lost"] += 1
                    continue
                self.pending.append((sim_ms + s.latency_ms, packet))
        else:
            self.stats["idle_ticks"] += 1
        delivered = [p for t, p in self.pending if t <= sim_ms]
        self.pending = [(t, p) for t, p in self.pending if t > sim_ms]
        for p in sorted(delivered, key=lambda q: (q["sample_sim_ms"], q["device_id"])):
            self.latest[p["device_id"]] = p
        return delivered

    def _base(self, s: SensorSpec, sim_ms: int) -> dict[str, Any]:
        self._seq[s.device_id] += 1
        return {
            "schema_version": 1,
            "kind": "device_observation",
            "device_id": s.device_id,
            "device_kind": s.kind,
            "station_id": s.station_id,
            "run_id": self.run_id,
            "seq": self._seq[s.device_id],
            "sample_sim_ms": sim_ms,
            "window_start_sim_ms": sim_ms - s.sample_period_ms,
            "window_end_sim_ms": sim_ms,
            "available_sim_ms": sim_ms + s.latency_ms,
            "latency_ms": s.latency_ms,
            "native_ref": s.native_ref,
            "provenance": s.provenance,
            "model": MODEL,
        }

    def _unavailable(self, s: SensorSpec, sim_ms: int, reason: str, status_cov: str, fp: Footprint = NO_FOOTPRINT) -> dict[str, Any]:
        p = self._base(s, sim_ms)
        p.update(
            observation_class=ObservationClass.UNAVAILABLE_OBSERVATION.value,
            status="UNAVAILABLE",
            reason=reason,
            coverage_status=status_cov,
            footprint=fp.to_dict(),
            measurement=None,
            field_quality=None,
        )
        self._prev[s.device_id] = None
        return p

    def _footprint(self, s: SensorSpec, uav_lookup: dict[str, Any]) -> tuple[Footprint | None, str | None, str | None]:
        """Return (footprint, unavailable_reason, coverage_status)."""
        if s.kind == "FIXED_CAMERA":
            gz = s.ground_z if s.ground_z is not None else None
            return Footprint("SECTOR", s.position[0], s.position[1], s.range_m, s.heading_deg, s.fov_h_deg, gz), None, None
        if s.kind == "UAV_CAMERA":
            u = uav_lookup.get(s.owner_uav_id)
            if u is None:
                return None, "UAV_OWNER_UNKNOWN", "NOT_COVERING"
            state = u.state.value if hasattr(u.state, "value") else str(u.state)
            if state not in AIRBORNE_STATES:
                return None, "UAV_NOT_AIRBORNE", "NOT_COVERING"
            if u.connectivity_state not in ("ONLINE", "DEGRADED"):
                return None, "UAV_LINK_DOWN", "NOT_COVERING"
            agl = u.position_xyz_m[2] - u.home_xyz_m[2]
            if agl < 1.0:
                return None, "UAV_ON_GROUND", "NOT_COVERING"
            r = min(s.range_m, agl * tan(radians(s.fov_h_deg / 2.0)))
            return Footprint("DISC", u.position_xyz_m[0], u.position_xyz_m[1], r, u.heading_deg, 360.0), None, None
        return NO_FOOTPRINT, None, None  # traffic sensors use lane membership

    def _vehicles_for(self, s: SensorSpec, fp: Footprint, grid: VehicleGrid) -> list[Any]:
        if s.kind in CAMERA_KINDS:
            cands = grid.candidates(fp)
            self.stats["max_sensor_candidates"] = max(self.stats["max_sensor_candidates"], len(cands))
            return [v for v in cands if fp.contains(v.position_sumo[0], v.position_sumo[1], v.position_sumo[2])]
        if s.kind == "VIRTUAL_DETECTOR":
            lane, a, b = s.segment  # type: ignore[misc]
            shape = self.lane_shapes[lane]
            return [v for v in grid.by_lane.get(lane, ()) if a <= project_station(shape, v.position_sumo) <= b]
        out: list[Any] = []
        for lid in s.lane_ids:
            out.extend(grid.by_lane.get(lid, ()))
        return out

    def _sample(self, s: SensorSpec, sim_ms: int, grid: VehicleGrid, uav_lookup: dict[str, Any]) -> dict[str, Any]:
        fault = self.faults.get(s.device_id)
        if fault == "OFFLINE":
            return self._unavailable(s, sim_ms, "SENSOR_OFFLINE", "OFFLINE")
        fp, reason, cov = self._footprint(s, uav_lookup)
        if fp is None:
            return self._unavailable(s, sim_ms, reason or "NO_FOOTPRINT", cov or "NOT_COVERING")
        vs = self._vehicles_for(s, fp, grid)
        imperfect = self.profile.detection_probability < 1 or self.profile.speed_sigma_mps > 0
        rows = []
        for v in vs:
            if imperfect:
                rng = self.profile.rng("native", s.device_id, sim_ms, v.vehicle_id)
                if rng.random() >= self.profile.detection_probability:
                    continue
                speed = max(0.0, v.speed_mps + rng.gauss(0, self.profile.speed_sigma_mps))
            else:
                speed = v.speed_mps
            rows.append((v, speed))
        n = len(rows)
        classes: dict[str, int] = defaultdict(int)
        dirs = {"N": 0, "E": 0, "S": 0, "W": 0}
        sx = sy = 0.0
        halting = 0
        queue = 0.0
        for v, spd in rows:
            classes[CLASS_BY_TYPE.get(v.type_id, v.type_id)] += 1
            h = v.heading_deg % 360.0
            dirs["N" if h >= 315 or h < 45 else "E" if h < 135 else "S" if h < 225 else "W"] += 1
            sx += sin(radians(h))
            sy += cos(radians(h))
            if spd <= HALTING_SPEED_MPS:
                halting += 1
                queue += v.length_m + MIN_GAP_M
        ids = frozenset(v.vehicle_id for v, _ in rows)
        prev = self._prev.get(s.device_id)
        entries = len(ids - prev) if prev is not None else None
        self._prev[s.device_id] = ids
        flow = None if entries is None else entries * 3_600_000.0 / s.sample_period_ms
        measured = "MEASURED_SIM" if not imperfect else "ESTIMATED"
        p = self._base(s, sim_ms)
        p.update(
            observation_class=(
                ObservationClass.UAV_SENSOR_OBSERVATION.value if s.kind == "UAV_CAMERA" else ObservationClass.FIXED_SENSOR_OBSERVATION.value
            ),
            status="AVAILABLE",
            reason=None,
            coverage_status="COVERED",
            footprint=fp.to_dict() if s.kind in CAMERA_KINDS else None,
            measurement={
                "vehicle_count": n,
                "class_counts": dict(sorted(classes.items())),
                "mean_speed_mps": round(sum(sp for _, sp in rows) / n, 3) if n else None,
                "direction_counts": dirs,
                "mean_heading_deg": round(bearing_deg(sx, sy), 1) if n and (sx or sy) else None,
                "halting_count": halting,
                "queue_estimate_m": round(queue, 2),
                "flow_vph": None if flow is None else round(flow, 1),
            },
            field_quality={
                "vehicle_count": measured,
                "class_counts": measured,
                "mean_speed_mps": measured if n else "UNAVAILABLE",
                "direction_counts": measured,
                "halting_count": measured,
                "queue_estimate_m": "ESTIMATED",
                "flow_vph": "ESTIMATED" if flow is not None else "UNAVAILABLE",
            },
        )
        return p

    # ------------------------------------------------------------------ reads
    def read(self, device_id: str, now_ms: int) -> dict[str, Any]:
        need(device_id in self.specs, f"unknown sensor {device_id}")
        s = self.specs[device_id]
        p = self.latest.get(device_id)
        if p is None:
            return {"device_id": device_id, "observation_class": ObservationClass.UNAVAILABLE_OBSERVATION.value,
                    "status": "UNAVAILABLE", "reason": "NO_OBSERVATION_YET", "freshness_s": None, "now_sim_ms": now_ms,
                    "measurement": None}
        age_ms = now_ms - p["sample_sim_ms"]
        if p["status"] == "AVAILABLE" and age_ms > s.max_age_ms:
            return {"device_id": device_id, "observation_class": ObservationClass.UNAVAILABLE_OBSERVATION.value,
                    "status": "UNAVAILABLE", "reason": "STALE_DATA", "freshness_s": round(age_ms / 1000.0, 3),
                    "last_sample_sim_ms": p["sample_sim_ms"], "now_sim_ms": now_ms,
                    "measurement": None}
        return dict(p, freshness_s=round(age_ms / 1000.0, 3), now_sim_ms=now_ms)

    def read_all(self, now_ms: int) -> list[dict[str, Any]]:
        return [self.read(d, now_ms) for d in sorted(self.specs)]


class LaneCoverageIndex:
    """Lane-centre coverage of footprints over native lane shapes (modeled geometry coverage, not field coverage)."""

    def __init__(self, lane_shapes: dict[str, list[tuple[float, float, float]]], sample_m: float = 2.0) -> None:
        self.shapes = lane_shapes
        self.sample_m = sample_m
        self.bbox = {
            lid: (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
            for lid, pts in lane_shapes.items() if len(pts) >= 2
        }

    def spans(self, fp: Footprint) -> dict[str, tuple[tuple[float, float], ...]]:
        if fp.shape == "NONE":
            return {}
        x0, y0, x1, y1 = fp.bbox()
        out: dict[str, tuple[tuple[float, float], ...]] = {}
        for lid, (bx0, by0, bx1, by1) in self.bbox.items():
            if bx1 < x0 or bx0 > x1 or by1 < y0 or by0 > y1:
                continue
            acc = 0.0
            cur: list[tuple[float, float]] = []
            start = None
            pts = self.shapes[lid]
            for a, b in zip(pts, pts[1:]):
                seg = hypot(b[0] - a[0], b[1] - a[1])
                if seg <= 1e-9:
                    continue
                n = max(1, int(seg // self.sample_m))
                for k in range(n):
                    u = (k + 0.5) / n
                    px, py = a[0] + u * (b[0] - a[0]), a[1] + u * (b[1] - a[1])
                    pz = a[2] + u * (b[2] - a[2])
                    s0, s1 = acc + k * seg / n, acc + (k + 1) * seg / n
                    if fp.contains(px, py, pz):
                        if start is None:
                            start = s0
                        last = s1
                    elif start is not None:
                        cur.append((start, last))
                        start = None
                acc += seg
            if start is not None:
                cur.append((start, last))
            if cur:
                out[lid] = merge(cur)
        return out

    @staticmethod
    def length(spans: dict[str, tuple[tuple[float, float], ...]]) -> float:
        return sum(b - a for sp in spans.values() for a, b in sp)

    def union(self, footprints: list[Footprint]) -> dict[str, tuple[tuple[float, float], ...]]:
        by: dict[str, list[tuple[float, float]]] = defaultdict(list)
        for fp in footprints:
            for lid, sp in self.spans(fp).items():
                by[lid].extend(sp)
        return {lid: merge(v) for lid, v in by.items()}

    @staticmethod
    def difference(a: dict, b: dict) -> dict[str, tuple[tuple[float, float], ...]]:
        """Spans covered by ``a`` and not covered by ``b``."""
        from .coverage import subtract

        out = {}
        for lid, sp in a.items():
            rem = subtract(tuple(sp), b.get(lid, ()))
            if rem:
                out[lid] = rem
        return out


def validate_packet(p: dict[str, Any]) -> dict[str, Any]:
    """Observation envelope guard: no truth class, no vehicle identity, unavailable has no measurement."""
    need(p.get("observation_class") != ObservationClass.SUMO_GROUND_TRUTH.value, "ground truth must not be exposed as observation")
    flat = repr(p)
    need(not any(f"'{k}'" in flat for k in OBS_FIELDS_FORBIDDEN), "observation leaks vehicle identity")
    if p.get("status") == "UNAVAILABLE":
        need(p.get("measurement") is None, "unavailable observation must not carry measurements")
    else:
        need(isinstance(p["measurement"]["vehicle_count"], int) and p["measurement"]["vehicle_count"] >= 0, "count")
    return p
