"""Deterministic horizontal lane-centre FOV, range, grade filter and explicit masks.
Offsets are horizontal geometric metres, NOT native SUMO logical lane positions.
Not a ray-traced optical/occlusion model. No topology inferred from coordinates.
"""

from collections import defaultdict
from dataclasses import dataclass
from math import cos, sin, radians, sqrt, hypot, floor, isfinite
from core.infrastructure.catalog import need, digest, map_identity

EPS = 1e-7
GRID = 100.0
MAX_CELLS = 1000000


def merge(spans):
    out = []
    for a, b in sorted(spans):
        if b - a <= EPS:
            continue
        if out and a <= out[-1][1] + EPS:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return tuple(out)


def subtract(spans, masks):
    for a, b in merge(masks):
        spans = tuple(
            v for x, y in spans for v in ((x, min(y, a)), (max(x, b), y)) if v[1] - v[0] > EPS
        )
    return merge(spans)


def clip_linear(lo, hi, a, b):
    # a+b*t >= 0
    if abs(b) < EPS:
        return (lo, hi) if a >= -EPS else None
    t = -a / b
    lo, hi = (max(lo, t), hi) if b > 0 else (lo, min(hi, t))
    return (lo, hi) if hi - lo > EPS else None


@dataclass(frozen=True)
class Camera:
    device_id: str
    station_id: str
    position: tuple
    heading_deg: float
    pitch_deg: float
    fov_h_deg: float
    range_m: float
    ground_z: float
    period_ms: int
    grade_band_m: float = 2.5

    def __post_init__(self):
        need(len(self.position) == 3 and all(isfinite(x) for x in self.position), "camera position")
        need(
            0 < self.fov_h_deg <= 180
            and 0 < self.range_m <= 1000
            and 0 <= self.heading_deg < 360
            and -90 <= self.pitch_deg <= 90
            and self.period_ms in (1000, 2000, 5000)
            and isfinite(self.ground_z)
            and 0 < self.grade_band_m <= 10,
            "camera profile",
        )

    @classmethod
    def from_row(cls, r):
        need(r["subtype"] == "CCTV_CAMERA" and r["config_enabled"], "not enabled CCTV")
        p = tuple(r["position_xyz_m"])
        return cls(
            r["device_id"],
            r["parent_id"],
            p,
            r["heading_deg"],
            r["pitch_deg"],
            r["fov_h_deg"],
            r["range_m"],
            p[2] - r["anchor"]["height_m"],
            r["sample_period_ms"],
        )

    def clip(self, a, b):
        # Horizontal cone uses SUMO clockwise north; pitch retained as metadata.
        x, y, z = (a[i] - self.position[i] for i in range(3))
        dx, dy, dz = (b[i] - a[i] for i in range(3))
        r = self.range_m
        A = dx * dx + dy * dy
        if A <= EPS:
            return None
        B = 2 * (x * dx + y * dy)
        C = x * x + y * y - r * r
        D = B * B - 4 * A * C
        if D <= 0:
            return None
        root = sqrt(D)
        lo = max(0.0, (-B - root) / (2 * A))
        hi = min(1.0, (-B + root) / (2 * A))
        if hi - lo <= EPS:
            return None
        h = radians(self.heading_deg)
        fx, fy = sin(h), cos(h)
        side_x, side_y = fy, -fx
        s, c = sin(radians(self.fov_h_deg / 2)), cos(radians(self.fov_h_deg / 2))
        f = x * fx + y * fy
        fd = dx * fx + dy * fy
        side = x * side_x + y * side_y
        sd = dx * side_x + dy * side_y
        for u, v in (
            (f, fd),
            (s * f - c * side, s * fd - c * sd),
            (s * f + c * side, s * fd + c * sd),
            (a[2] - self.ground_z + self.grade_band_m, dz),
            (self.ground_z + self.grade_band_m - a[2], -dz),
        ):
            out = clip_linear(lo, hi, u, v)
            if out is None:
                return None
            lo, hi = out
        return lo, hi


class LaneIndex:
    def __init__(self, network, eligible):
        self.lanes = {lid: network.map.lane_index[lid] for lid in sorted(set(eligible))}
        self.cells = defaultdict(set)
        self.segments = {}
        for lid, l in self.lanes.items():
            pts = l.geometry.points
            st = l.geometry.stations()
            segs = []
            for a, b, s, t in zip(pts, pts[1:], st, st[1:]):
                if t - s <= EPS:
                    continue
                segs.append((a, b, s, t))
                x0, x1 = sorted((floor(a[0] / GRID), floor(b[0] / GRID)))
                y0, y1 = sorted((floor(a[1] / GRID), floor(b[1] / GRID)))
                need((x1 - x0 + 1) * (y1 - y0 + 1) <= MAX_CELLS, "unbounded segment grid")
                for x in range(x0, x1 + 1):
                    for y in range(y0, y1 + 1):
                        self.cells[x, y].add(lid)
                need(len(self.cells) <= MAX_CELLS, "unbounded map grid")
            self.segments[lid] = tuple(segs)

    def nearby(self, camera):
        x, y, _ = camera.position
        r = camera.range_m
        ids = set()
        for i in range(floor((x - r) / GRID), floor((x + r) / GRID) + 1):
            for j in range(floor((y - r) / GRID), floor((y + r) / GRID) + 1):
                ids.update(self.cells.get((i, j), ()))
        return sorted(ids)

    def project(self, lid, p):
        # XY nearest projection with Z as tie-break for stacked/self-near geometry.
        best = None
        for a, b, s, t in self.segments[lid]:
            dx, dy = b[0] - a[0], b[1] - a[1]
            u = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
            q = tuple(a[i] + u * (b[i] - a[i]) for i in range(3))
            score = (sum((p[i] - q[i]) ** 2 for i in range(3)), s + u * (t - s))
            if best is None or score < best:
                best = score
        need(best is not None, "empty lane geometry")
        return best[1]


def compile_coverage(index, cameras, masks=None):
    masks = masks or {}
    by = {c.device_id: c for c in cameras}
    need(len(by) == len(cameras), "duplicate camera")
    for (cid, lid), spans in masks.items():
        need(cid in by and lid in index.lanes, "unknown mask target")
        length = index.lanes[lid].geometry.stations()[-1]
        need(
            all(isfinite(a) and isfinite(b) and 0 <= a < b <= length for a, b in spans),
            "mask bounds",
        )
    result = {}
    for c in sorted(cameras, key=lambda c: c.device_id):
        rows = {}
        for lid in index.nearby(c):
            spans = []
            for a, b, s, t in index.segments[lid]:
                clip = c.clip(a, b)
                if clip:
                    spans.append(tuple(s + u * (t - s) for u in clip))
            visible = subtract(merge(spans), masks.get((c.device_id, lid), ()))
            if visible:
                rows[lid] = visible
        result[c.device_id] = rows
    return result


def coverage_report(index, coverage, focus):
    by = defaultdict(list)
    for rows in coverage.values():
        for lid, spans in rows.items():
            by[lid].extend(spans)
    union = overlap = focus_union = focus_overlap = 0.0
    for lid, spans in by.items():
        events = sorted({x for span in spans for x in span})
        for a, b in zip(events, events[1:]):
            n = sum(x <= a + EPS and b <= y + EPS for x, y in spans)
            length = b - a
            if n:
                union += length
                focus_union += length if lid in focus else 0
            if n > 1:
                overlap += length
                focus_overlap += length if lid in focus else 0
    total = sum(l.geometry.stations()[-1] for l in index.lanes.values())
    target = sum(
        index.lanes[lid].geometry.stations()[-1] for lid in set(focus) & index.lanes.keys()
    )
    return dict(
        scope="MODELED_LANE_CENTRE_FOV_RANGE_GRADE_NOT_FIELD_COVERAGE",
        camera_count=len(coverage),
        eligible_lane_count=len(index.lanes),
        eligible_length_m=total,
        focus_length_m=target,
        union_m=union,
        overlap_m=overlap,
        focus_union_m=focus_union,
        focus_overlap_m=focus_overlap,
        focus_uncovered_m=max(0.0, target - focus_union),
        focus_fraction=focus_union / target if target else None,
        eligible_fraction=union / total if total else None,
        per_camera={
            cid: dict(
                lanes=len(rows), length_m=sum(b - a for spans in rows.values() for a, b in spans)
            )
            for cid, rows in coverage.items()
        },
    )
