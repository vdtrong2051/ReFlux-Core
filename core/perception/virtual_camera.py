"""Shared virtual camera pose, frustum, spatial query, occlusion, and projection engine (OC-06F.2).

Single authoritative math core for Python unit/integration verification matching the
frontend TypeScript module (`shared/camera/virtual_camera.ts`).

Coordinate convention (matches SUMO & ReFlux `CameraSensorContract`):
- Local metric ENU: +X = East, +Y = North, +Z = Up (meters).
- Heading `heading_deg`: clockwise from North (0° = +Y North, 90° = +X East, 180° = -Y South).
- Pitch `pitch_deg`: 0° = horizontal, negative = looking downward (-89° / -90° = Nadir).
- Roll `roll_deg`: rotation around forward axis.
- All outputs explicitly tag simulated perception as `SIMULATED_CAMERA_PROJECTION`
  (never raw `SUMO_GROUND_TRUTH`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math
from typing import Any

from core.infrastructure.contracts import CameraSensorContract, ObservationClass
from core.infrastructure.registry import DeviceRecord, DeviceType
from core.infrastructure.uav import UavUnit

EPS = 1e-9

# Approximate vehicle bounding box dimensions (length, width, height) in meters
VEHICLE_DIMENSIONS_M: dict[str, tuple[float, float, float]] = {
    "passenger": (4.5, 1.9, 1.5),
    "car": (4.5, 1.9, 1.5),
    "suv": (4.8, 2.0, 1.8),
    "bus": (11.5, 2.5, 3.1),
    "truck": (7.5, 2.4, 2.9),
    "motorcycle": (2.0, 0.8, 1.3),
    "ambulance": (5.4, 2.1, 2.4),
    "police": (4.6, 1.9, 1.6),
}


class CameraMode(str, Enum):
    FIXED_CCTV = "FIXED_CCTV"
    UAV_FPV = "UAV_FPV"
    UAV_NADIR = "UAV_NADIR"


class CameraAvailability(str, Enum):
    AVAILABLE = "AVAILABLE"
    OFFLINE = "OFFLINE"
    STALE = "STALE"
    UNAVAILABLE = "UNAVAILABLE"
    NO_PARENT = "NO_PARENT"


class VisibilityClass(str, Enum):
    VISIBLE = "VISIBLE"
    OCCLUDED = "OCCLUDED"
    OUTSIDE_FRUSTUM = "OUTSIDE_FRUSTUM"
    BEHIND_CAMERA = "BEHIND_CAMERA"
    OUT_OF_RANGE = "OUT_OF_RANGE"
    UNKNOWN = "UNKNOWN"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class Triangle:
    """Single 3D triangle in local metric ENU coordinates for ray-occlusion testing."""

    a: tuple[float, float, float]
    b: tuple[float, float, float]
    c: tuple[float, float, float]
    source_id: str = "scene_blocker"


@dataclass(frozen=True, slots=True)
class LocalTransform:
    """Camera attachment offset (East, North, Up in UAV body frame where +Y=forward) + angle offsets."""

    offset_body_m: tuple[float, float, float]
    pitch_deg: float
    roll_deg: float = 0.0
    heading_offset_deg: float = 0.0


LOCAL_ATTACHMENTS: dict[CameraMode, LocalTransform] = {
    CameraMode.FIXED_CCTV: LocalTransform(offset_body_m=(0.0, 0.0, 0.0), pitch_deg=-15.0, roll_deg=0.0),
    CameraMode.UAV_FPV: LocalTransform(offset_body_m=(0.0, 0.35, -0.35), pitch_deg=-12.0, roll_deg=0.0),
    CameraMode.UAV_NADIR: LocalTransform(offset_body_m=(0.0, 0.0, -0.90), pitch_deg=-89.0, roll_deg=0.0),
}

DEFAULT_CAMERA_PROFILES: dict[CameraMode, tuple[float, float, float]] = {
    # (fov_h_deg, near_m, far_m)
    CameraMode.FIXED_CCTV: (72.0, 0.5, 110.0),
    CameraMode.UAV_FPV: (84.0, 0.5, 180.0),
    CameraMode.UAV_NADIR: (78.0, 0.5, 180.0),
}


@dataclass(frozen=True, slots=True)
class VirtualCameraPose:
    camera_id: str
    mode: CameraMode
    run_id: str | None
    map_id: str | None
    map_revision: str | None
    parent_uav_id: str | None
    position_xyz_m: tuple[float, float, float]
    orientation_deg: tuple[float, float, float]  # (heading_deg, pitch_deg, roll_deg)
    fov_h_deg: float
    fov_v_deg: float
    aspect: float
    near_m: float
    far_m: float
    timestamp_sim_ms: int | None
    freshness_s: float | None
    availability: CameraAvailability
    reason: str = "OK"
    local_transform: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "camera_id": self.camera_id,
            "mode": self.mode.value,
            "run_id": self.run_id,
            "map_id": self.map_id,
            "map_revision": self.map_revision,
            "parent_uav_id": self.parent_uav_id,
            "position_xyz_m": [round(v, 4) for v in self.position_xyz_m],
            "orientation_deg": [round(v, 4) for v in self.orientation_deg],
            "fov_h_deg": round(self.fov_h_deg, 3),
            "fov_v_deg": round(self.fov_v_deg, 3),
            "aspect": round(self.aspect, 4),
            "near_m": self.near_m,
            "far_m": self.far_m,
            "timestamp_sim_ms": self.timestamp_sim_ms,
            "freshness_s": None if self.freshness_s is None else round(self.freshness_s, 3),
            "availability": self.availability.value,
            "reason": self.reason,
            "local_transform": dict(self.local_transform),
        }


def compute_fov_v_deg(fov_h_deg: float, aspect: float) -> float:
    half_h = math.radians(fov_h_deg) * 0.5
    return math.degrees(2.0 * math.atan(math.tan(half_h) / max(0.1, aspect)))


def body_offset_to_enu(
    offset_body_m: tuple[float, float, float],
    heading_deg: float,
) -> tuple[float, float, float]:
    """Transform body-local (right, forward, up) offset into ENU (east, north, up)."""
    hr = math.radians(heading_deg)
    sin_h = math.sin(hr)
    cos_h = math.cos(hr)
    rx, fy, uz = offset_body_m
    east = rx * cos_h + fy * sin_h
    north = -rx * sin_h + fy * cos_h
    return (east, north, uz)


def camera_basis(
    heading_deg: float,
    pitch_deg: float,
    roll_deg: float = 0.0,
) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    """Return orthonormal (right, up, forward) basis vectors in ENU (+X=East, +Y=North, +Z=Up)."""
    hr = math.radians(heading_deg)
    pr = math.radians(pitch_deg)
    rr = math.radians(roll_deg)

    # Forward direction from clockwise-from-North heading and pitch (negative = down)
    cos_p = math.cos(pr)
    fwd = (
        math.sin(hr) * cos_p,
        math.cos(hr) * cos_p,
        math.sin(pr),
    )
    # Horizontal right vector perpendicular to heading
    right0 = (math.cos(hr), -math.sin(hr), 0.0)
    # Up0 = right0 x fwd
    up0 = (
        right0[1] * fwd[2] - right0[2] * fwd[1],
        right0[2] * fwd[0] - right0[0] * fwd[2],
        right0[0] * fwd[1] - right0[1] * fwd[0],
    )
    # Apply roll around forward axis
    if abs(rr) > EPS:
        cr = math.cos(rr)
        sr = math.sin(rr)
        right = tuple(right0[i] * cr + up0[i] * sr for i in range(3))
        up = tuple(-right0[i] * sr + up0[i] * cr for i in range(3))
    else:
        right = right0
        up = up0
    return (right, up, fwd)  # type: ignore[return-value]


def _dot(u: tuple[float, float, float], v: tuple[float, float, float]) -> float:
    return u[0] * v[0] + u[1] * v[1] + u[2] * v[2]


def _sub(u: tuple[float, float, float], v: tuple[float, float, float]) -> tuple[float, float, float]:
    return (u[0] - v[0], u[1] - v[1], u[2] - v[2])


def _cross(u: tuple[float, float, float], v: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        u[1] * v[2] - u[2] * v[1],
        u[2] * v[0] - u[0] * v[2],
        u[0] * v[1] - u[1] * v[0],
    )


def _norm(u: tuple[float, float, float]) -> float:
    return math.sqrt(_dot(u, u))


def ray_triangle_distance(
    origin: tuple[float, float, float],
    direction: tuple[float, float, float],
    tri: Triangle,
) -> float | None:
    """Möller–Trumbore ray-triangle intersection returning positive distance t, or None."""
    e1 = _sub(tri.b, tri.a)
    e2 = _sub(tri.c, tri.a)
    h = _cross(direction, e2)
    det = _dot(e1, h)
    if -EPS < det < EPS:
        return None
    inv_det = 1.0 / det
    s = _sub(origin, tri.a)
    u = inv_det * _dot(s, h)
    if u < -EPS or u > 1.0 + EPS:
        return None
    q = _cross(s, e1)
    v = inv_det * _dot(direction, q)
    if v < -EPS or u + v > 1.0 + EPS:
        return None
    t = inv_det * _dot(e2, q)
    return t if t > EPS else None


def _liang_barsky_clip_01(
    u0: float, v0: float, u1: float, v1: float
) -> tuple[float, float, float, float] | None:
    """Clip 2D segment (u0,v0)-(u1,v1) against unit viewport [0,1]x[0,1]."""
    du = u1 - u0
    dv = v1 - v0
    t0 = 0.0
    t1 = 1.0
    for p, q in ((-du, u0), (du, 1.0 - u0), (-dv, v0), (dv, 1.0 - v0)):
        if abs(p) < EPS:
            if q < 0.0:
                return None
        else:
            r = q / p
            if p < 0.0:
                if r > t1:
                    return None
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return None
                if r < t1:
                    t1 = r
    return (u0 + t0 * du, v0 + t0 * dv, u0 + t1 * du, v0 + t1 * dv)


def _cross2(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _convex_hull_2d(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Andrew's monotonic chain 2D convex hull (CCW). Handles 0/1/2/collinear points."""
    uniq = sorted({(round(p[0], 10), round(p[1], 10)) for p in pts})
    if len(uniq) <= 2:
        return list(uniq)
    lower: list[tuple[float, float]] = []
    for p in uniq:
        while len(lower) >= 2 and _cross2(lower[-2], lower[-1], p) <= 1e-12:
            lower.pop()
        lower.append(p)
    upper: list[tuple[float, float]] = []
    for p in reversed(uniq):
        while len(upper) >= 2 and _cross2(upper[-2], upper[-1], p) <= 1e-12:
            upper.pop()
        upper.append(p)
    hull = lower[:-1] + upper[:-1]
    return hull if hull else list(uniq)


def _sutherland_hodgman_clip_01(poly: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Clip a 2D convex polygon against the unit viewport rectangle [0,1]x[0,1]."""
    if not poly:
        return []
    # Half-planes: (inside_fn, intersect_fn) for u>=0, u<=1, v>=0, v<=1
    def _clip_edge(
        pts: list[tuple[float, float]],
        inside,
        intersect,
    ) -> list[tuple[float, float]]:
        if not pts:
            return []
        out: list[tuple[float, float]] = []
        prev = pts[-1]
        prev_in = inside(prev)
        for cur in pts:
            cur_in = inside(cur)
            if cur_in:
                if not prev_in:
                    out.append(intersect(prev, cur))
                out.append(cur)
            elif prev_in:
                out.append(intersect(prev, cur))
            prev = cur
            prev_in = cur_in
        return out

    def _ix_u(p0: tuple[float, float], p1: tuple[float, float], u: float) -> tuple[float, float]:
        du = p1[0] - p0[0]
        t = 0.0 if abs(du) < EPS else (u - p0[0]) / du
        return (u, p0[1] + t * (p1[1] - p0[1]))

    def _ix_v(p0: tuple[float, float], p1: tuple[float, float], v: float) -> tuple[float, float]:
        dv = p1[1] - p0[1]
        t = 0.0 if abs(dv) < EPS else (v - p0[1]) / dv
        return (p0[0] + t * (p1[0] - p0[0]), v)

    pts = list(poly)
    pts = _clip_edge(pts, lambda p: p[0] >= -EPS, lambda a, b: _ix_u(a, b, 0.0))
    pts = _clip_edge(pts, lambda p: p[0] <= 1.0 + EPS, lambda a, b: _ix_u(a, b, 1.0))
    pts = _clip_edge(pts, lambda p: p[1] >= -EPS, lambda a, b: _ix_v(a, b, 0.0))
    pts = _clip_edge(pts, lambda p: p[1] <= 1.0 + EPS, lambda a, b: _ix_v(a, b, 1.0))
    return pts


def _box_corners_cam(
    cam: VirtualCameraPose,
    base_pos_xyz_m: tuple[float, float, float],
    heading_deg: float,
    dims_lwh_m: tuple[float, float, float],
) -> tuple[list[tuple[float, float, float]], list[tuple[float, float, float]]]:
    """Return (world_corners, camera_space_corners) for an oriented 3D bounding box."""
    length, w_m, h_m = dims_lwh_m
    right, up, fwd = camera_basis(*cam.orientation_deg)
    hr = math.radians(heading_deg)
    fx, fy = math.sin(hr), math.cos(hr)
    rx, ry = math.cos(hr), -math.sin(hr)
    world_pts: list[tuple[float, float, float]] = []
    cam_pts: list[tuple[float, float, float]] = []
    for sl in (-0.5, 0.5):
        for sw in (-0.5, 0.5):
            for sz in (0.0, 1.0):
                wx = base_pos_xyz_m[0] + fx * sl * length + rx * sw * w_m
                wy = base_pos_xyz_m[1] + fy * sl * length + ry * sw * w_m
                wz = base_pos_xyz_m[2] + sz * h_m
                rel = _sub((wx, wy, wz), cam.position_xyz_m)
                world_pts.append((wx, wy, wz))
                cam_pts.append((_dot(rel, right), _dot(rel, up), _dot(rel, fwd)))
    return world_pts, cam_pts


BOX_EDGES: tuple[tuple[int, int], ...] = (
    (0, 1), (2, 3), (4, 5), (6, 7),  # vertical edges
    (0, 2), (1, 3), (4, 6), (5, 7),  # width edges
    (0, 4), (1, 5), (2, 6), (3, 7),  # length edges
)


def project_clipped_bbox_enu(
    cam: VirtualCameraPose,
    base_pos_xyz_m: tuple[float, float, float],
    heading_deg: float,
    dims_lwh_m: tuple[float, float, float],
    width: int = 1280,
    height: int = 720,
) -> dict[str, Any] | None:
    """Project an oriented 3D bounding box via convex near-plane + hull + Sutherland-Hodgman clip.

    1. Transform 8 box vertices into camera space.
    2. Clip convex 3D volume against near plane (zc = cam.near_m), keeping valid vertices
       and all 12-edge plane-intersection vertices.
    3. Project all resulting valid vertices into normalized viewport coordinates (u, v).
    4. Construct the 2D convex hull (Andrew monotonic chain).
    5. Clip the convex polygon against [0,1]x[0,1] via Sutherland-Hodgman (handles full
       viewport containment and interior viewport corners accurately).
    6. Derive final axis-aligned bbox from clipped polygon vertices.
    """
    length, w_m, h_m = dims_lwh_m
    if length < 0.0 or w_m < 0.0 or h_m < 0.0 or width <= 0 or height <= 0:
        return None
    if not all(math.isfinite(float(v)) for v in (*base_pos_xyz_m, heading_deg, length, w_m, h_m)):
        return None
    _, corners_cam = _box_corners_cam(cam, base_pos_xyz_m, heading_deg, dims_lwh_m)
    tan_h = math.tan(math.radians(cam.fov_h_deg) * 0.5)
    tan_v = math.tan(math.radians(cam.fov_v_deg) * 0.5)
    near_z = cam.near_m

    valid_3d: list[tuple[float, float, float]] = []
    near_clipped = False
    for pt in corners_cam:
        if pt[2] >= near_z - EPS:
            valid_3d.append((pt[0], pt[1], max(near_z, pt[2])))
        else:
            near_clipped = True

    if not valid_3d:
        # Check if any edge crosses near_z (cannot happen if all < near_z, kept for safety)
        return None

    for i0, i1 in BOX_EDGES:
        p0, p1 = corners_cam[i0], corners_cam[i1]
        in0 = p0[2] >= near_z - EPS
        in1 = p1[2] >= near_z - EPS
        if in0 != in1:
            dz = p1[2] - p0[2]
            if abs(dz) > EPS:
                t = max(0.0, min(1.0, (near_z - p0[2]) / dz))
                valid_3d.append((
                    p0[0] + t * (p1[0] - p0[0]),
                    p0[1] + t * (p1[1] - p0[1]),
                    near_z,
                ))

    proj_uv: list[tuple[float, float]] = []
    viewport_clipped = False
    for pt in valid_3d:
        ndc_x = (pt[0] / pt[2]) / tan_h
        ndc_y = (pt[1] / pt[2]) / tan_v
        u = 0.5 * (ndc_x + 1.0)
        v = 0.5 * (1.0 - ndc_y)
        if not (math.isfinite(u) and math.isfinite(v)):
            continue
        if u < -EPS or u > 1.0 + EPS or v < -EPS or v > 1.0 + EPS:
            viewport_clipped = True
        proj_uv.append((u, v))

    if not proj_uv:
        return None

    hull = _convex_hull_2d(proj_uv)
    if len(hull) == 1:
        u, v = hull[0]
        if not (-EPS <= u <= 1.0 + EPS and -EPS <= v <= 1.0 + EPS):
            return None
        clipped_poly = [(max(0.0, min(1.0, u)), max(0.0, min(1.0, v)))]
    elif len(hull) == 2:
        seg = _liang_barsky_clip_01(hull[0][0], hull[0][1], hull[1][0], hull[1][1])
        if seg is None:
            return None
        clipped_poly = [(seg[0], seg[1]), (seg[2], seg[3])]
    else:
        clipped_poly = _sutherland_hodgman_clip_01(hull)

    if not clipped_poly:
        return None

    us = [max(0.0, min(1.0, p[0])) for p in clipped_poly if math.isfinite(p[0])]
    vs = [max(0.0, min(1.0, p[1])) for p in clipped_poly if math.isfinite(p[1])]
    if not us or not vs:
        return None

    u_min, u_max = min(us), max(us)
    v_min, v_max = min(vs), max(vs)
    return {
        "bbox_uv": [round(u_min, 4), round(v_min, 4), round(u_max, 4), round(v_max, 4)],
        "bbox_px": [
            round(u_min * width, 2),
            round(v_min * height, 2),
            round(u_max * width, 2),
            round(v_max * height, 2),
        ],
        "near_clipped": near_clipped,
        "viewport_clipped": viewport_clipped,
        "clipped_vertices": len(clipped_poly),
    }


def _is_valid_pos3(pos: tuple[float, float, float] | None) -> bool:
    return (
        pos is not None
        and len(pos) >= 3
        and all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in pos[:3])
    )


def resolve_camera_pose(
    *,
    camera_id: str,
    device_type: DeviceType | str,
    mode: CameraMode,
    configured_position_xyz_m: tuple[float, float, float] | None = None,
    configured_orientation_deg: tuple[float, float, float] = (0.0, -15.0, 0.0),
    fov_h_deg: float | None = None,
    range_m: float | None = None,
    near_m: float = 0.5,
    aspect: float = 16.0 / 9.0,
    connectivity_state: str | None = None,
    now_sim_ms: int | None = None,
    sample_sim_ms: int | None = None,
    max_age_s: float = 5.0,
    run_id: str | None = None,
    map_id: str | None = None,
    map_revision: str | None = None,
    parent_uav_id: str | None = None,
    uav_unit: UavUnit | None = None,
    local_override: LocalTransform | None = None,
) -> VirtualCameraPose:
    """Resolve world camera pose: `camera_world = parent_world × camera_local`."""
    dtype_str = device_type.value if isinstance(device_type, DeviceType) else str(device_type)
    def_fov_h, def_near, def_far = DEFAULT_CAMERA_PROFILES[mode]
    eff_fov_h = float(fov_h_deg) if fov_h_deg is not None and fov_h_deg > 0 else def_fov_h
    eff_far = float(range_m) if range_m is not None and range_m > 0 else def_far
    eff_near = float(near_m) if near_m > 0 else def_near
    eff_fov_v = compute_fov_v_deg(eff_fov_h, aspect)
    lt = local_override or LOCAL_ATTACHMENTS[mode]
    conn = (connectivity_state or "UNKNOWN").upper()
    safe_pos = configured_position_xyz_m if _is_valid_pos3(configured_position_xyz_m) else (0.0, 0.0, 0.0)

    # Availability checks (never fabricate live poses when offline/unknown/invalid/stale/missing parent)
    if conn in ("OFFLINE", "UNKNOWN"):
        return VirtualCameraPose(
            camera_id=camera_id,
            mode=mode,
            run_id=run_id,
            map_id=map_id,
            map_revision=map_revision,
            parent_uav_id=parent_uav_id,
            position_xyz_m=safe_pos,
            orientation_deg=configured_orientation_deg,
            fov_h_deg=eff_fov_h,
            fov_v_deg=eff_fov_v,
            aspect=aspect,
            near_m=eff_near,
            far_m=eff_far,
            timestamp_sim_ms=sample_sim_ms,
            freshness_s=None,
            availability=CameraAvailability.OFFLINE if conn == "OFFLINE" else CameraAvailability.UNAVAILABLE,
            reason=f"CONNECTIVITY_{conn}",
            local_transform={"offset_body_m": list(lt.offset_body_m), "pitch_deg": lt.pitch_deg, "roll_deg": lt.roll_deg},
        )

    is_uav_mode = dtype_str == DeviceType.UAV_CAMERA.value or mode in (CameraMode.UAV_FPV, CameraMode.UAV_NADIR)
    if is_uav_mode and uav_unit is None:
        return VirtualCameraPose(
            camera_id=camera_id,
            mode=mode,
            run_id=run_id,
            map_id=map_id,
            map_revision=map_revision,
            parent_uav_id=parent_uav_id,
            position_xyz_m=safe_pos,
            orientation_deg=configured_orientation_deg,
            fov_h_deg=eff_fov_h,
            fov_v_deg=eff_fov_v,
            aspect=aspect,
            near_m=eff_near,
            far_m=eff_far,
            timestamp_sim_ms=None,
            freshness_s=None,
            availability=CameraAvailability.NO_PARENT,
            reason="PARENT_UAV_MISSING",
            local_transform={"offset_body_m": list(lt.offset_body_m), "pitch_deg": lt.pitch_deg, "roll_deg": lt.roll_deg},
        )
    if not is_uav_mode and not _is_valid_pos3(configured_position_xyz_m):
        return VirtualCameraPose(
            camera_id=camera_id,
            mode=mode,
            run_id=run_id,
            map_id=map_id,
            map_revision=map_revision,
            parent_uav_id=None,
            position_xyz_m=(0.0, 0.0, 0.0),
            orientation_deg=configured_orientation_deg,
            fov_h_deg=eff_fov_h,
            fov_v_deg=eff_fov_v,
            aspect=aspect,
            near_m=eff_near,
            far_m=eff_far,
            timestamp_sim_ms=sample_sim_ms,
            freshness_s=None,
            availability=CameraAvailability.UNAVAILABLE,
            reason="INVALID_OR_MISSING_POSE",
            local_transform={"offset_body_m": list(lt.offset_body_m), "pitch_deg": lt.pitch_deg, "roll_deg": lt.roll_deg},
        )

    eff_ts = uav_unit.last_sim_ms if (is_uav_mode and uav_unit is not None and uav_unit.last_sim_ms is not None) else sample_sim_ms
    freshness_s: float | None = None
    if now_sim_ms is not None and eff_ts is not None:
        freshness_s = (now_sim_ms - eff_ts) / 1000.0
        if freshness_s > max_age_s:
            return VirtualCameraPose(
                camera_id=camera_id,
                mode=mode,
                run_id=run_id,
                map_id=map_id,
                map_revision=map_revision,
                parent_uav_id=uav_unit.uav_id if uav_unit else parent_uav_id,
                position_xyz_m=uav_unit.position_xyz_m if uav_unit else configured_position_xyz_m,
                orientation_deg=configured_orientation_deg,
                fov_h_deg=eff_fov_h,
                fov_v_deg=eff_fov_v,
                aspect=aspect,
                near_m=eff_near,
                far_m=eff_far,
                timestamp_sim_ms=eff_ts,
                freshness_s=freshness_s,
                availability=CameraAvailability.STALE,
                reason="TELEMETRY_STALE",
                local_transform={"offset_body_m": list(lt.offset_body_m), "pitch_deg": lt.pitch_deg, "roll_deg": lt.roll_deg},
            )

    if is_uav_mode and uav_unit is not None:
        if uav_unit.connectivity_state in ("OFFLINE", "UNKNOWN"):
            return VirtualCameraPose(
                camera_id=camera_id,
                mode=mode,
                run_id=run_id,
                map_id=map_id,
                map_revision=map_revision,
                parent_uav_id=uav_unit.uav_id,
                position_xyz_m=uav_unit.position_xyz_m,
                orientation_deg=(uav_unit.heading_deg, lt.pitch_deg, lt.roll_deg),
                fov_h_deg=eff_fov_h,
                fov_v_deg=eff_fov_v,
                aspect=aspect,
                near_m=eff_near,
                far_m=eff_far,
                timestamp_sim_ms=eff_ts,
                freshness_s=freshness_s,
                availability=CameraAvailability.OFFLINE,
                reason=f"PARENT_UAV_{uav_unit.connectivity_state}",
                local_transform={"offset_body_m": list(lt.offset_body_m), "pitch_deg": lt.pitch_deg, "roll_deg": lt.roll_deg},
            )
        off_enu = body_offset_to_enu(lt.offset_body_m, uav_unit.heading_deg)
        wx = uav_unit.position_xyz_m[0] + off_enu[0]
        wy = uav_unit.position_xyz_m[1] + off_enu[1]
        wz = max(0.2, uav_unit.position_xyz_m[2] + off_enu[2])
        heading = (uav_unit.heading_deg + lt.heading_offset_deg) % 360.0
        pitch = max(-89.9, min(89.9, lt.pitch_deg))
        roll = lt.roll_deg
        return VirtualCameraPose(
            camera_id=camera_id,
            mode=mode,
            run_id=run_id,
            map_id=map_id,
            map_revision=map_revision,
            parent_uav_id=uav_unit.uav_id,
            position_xyz_m=(wx, wy, wz),
            orientation_deg=(heading, pitch, roll),
            fov_h_deg=eff_fov_h,
            fov_v_deg=eff_fov_v,
            aspect=aspect,
            near_m=eff_near,
            far_m=eff_far,
            timestamp_sim_ms=eff_ts,
            freshness_s=freshness_s,
            availability=CameraAvailability.AVAILABLE,
            reason="OK",
            local_transform={
                "offset_body_m": list(lt.offset_body_m),
                "offset_enu_m": [round(v, 4) for v in off_enu],
                "heading_offset_deg": lt.heading_offset_deg,
                "pitch_deg": lt.pitch_deg,
                "roll_deg": lt.roll_deg,
            },
        )

    # FIXED_CCTV
    h = configured_orientation_deg[0] % 360.0
    p = max(-89.9, min(89.9, configured_orientation_deg[1] if len(configured_orientation_deg) > 1 else -15.0))
    r = configured_orientation_deg[2] if len(configured_orientation_deg) > 2 else 0.0
    return VirtualCameraPose(
        camera_id=camera_id,
        mode=CameraMode.FIXED_CCTV,
        run_id=run_id,
        map_id=map_id,
        map_revision=map_revision,
        parent_uav_id=None,
        position_xyz_m=configured_position_xyz_m,
        orientation_deg=(h, p, r),
        fov_h_deg=eff_fov_h,
        fov_v_deg=eff_fov_v,
        aspect=aspect,
        near_m=eff_near,
        far_m=eff_far,
        timestamp_sim_ms=eff_ts,
        freshness_s=freshness_s,
        availability=CameraAvailability.AVAILABLE,
        reason="OK",
        local_transform={"offset_body_m": [0.0, 0.0, 0.0], "pitch_deg": p, "roll_deg": r},
    )


def project_point_enu(
    cam: VirtualCameraPose,
    point_xyz_m: tuple[float, float, float],
    width: int = 1280,
    height: int = 720,
) -> dict[str, Any]:
    """Classify and project a 3D ENU point into normalized [0,1] and pixel image coordinates."""
    right, up, fwd = camera_basis(*cam.orientation_deg)
    rel = _sub(point_xyz_m, cam.position_xyz_m)
    dist = _norm(rel)
    xc = _dot(rel, right)
    yc = _dot(rel, up)
    zc = _dot(rel, fwd)  # depth along camera forward axis

    if dist > cam.far_m:
        return {"classification": VisibilityClass.OUT_OF_RANGE.value, "distance_m": round(dist, 3), "depth_m": round(zc, 3)}
    if zc <= cam.near_m:
        return {"classification": VisibilityClass.BEHIND_CAMERA.value, "distance_m": round(dist, 3), "depth_m": round(zc, 3)}

    tan_h = math.tan(math.radians(cam.fov_h_deg) * 0.5)
    tan_v = math.tan(math.radians(cam.fov_v_deg) * 0.5)
    ndc_x = (xc / zc) / tan_h
    ndc_y = (yc / zc) / tan_v
    if abs(ndc_x) > 1.0 or abs(ndc_y) > 1.0:
        return {
            "classification": VisibilityClass.OUTSIDE_FRUSTUM.value,
            "distance_m": round(dist, 3),
            "depth_m": round(zc, 3),
            "ndc": [round(ndc_x, 4), round(ndc_y, 4)],
        }
    u = 0.5 * (ndc_x + 1.0)
    v = 0.5 * (1.0 - ndc_y)
    return {
        "classification": VisibilityClass.VISIBLE.value,
        "distance_m": round(dist, 3),
        "depth_m": round(zc, 3),
        "ndc": [round(ndc_x, 4), round(ndc_y, 4)],
        "uv": [round(u, 4), round(v, 4)],
        "px": [round(u * width, 2), round(v * height, 2)],
    }


def evaluate_targets(
    cam: VirtualCameraPose,
    targets: list[dict[str, Any]],
    blockers: list[Triangle] | None,
    *,
    geometry_available: bool = True,
    width: int = 1280,
    height: int = 720,
) -> dict[str, Any]:
    """Bounded spatial query -> frustum test -> ray-triangle occlusion -> projected bboxes."""
    if cam.availability != CameraAvailability.AVAILABLE:
        return {
            "camera_id": cam.camera_id,
            "mode": cam.mode.value,
            "availability": cam.availability.value,
            "reason": cam.reason,
            "observation_class": ObservationClass.UNAVAILABLE_OBSERVATION.value,
            "perception_source": "SIMULATED_CAMERA_PROJECTION",
            "detections": [],
            "results": [],
            "counts": {"total": len(targets), "visible": 0, "occluded": 0, "outside_frustum": 0, "behind": 0, "out_of_range": 0, "unknown": 0, "unavailable": len(targets)},
        }

    results: list[dict[str, Any]] = []
    detections: list[dict[str, Any]] = []
    counts = {"total": len(targets), "visible": 0, "occluded": 0, "outside_frustum": 0, "behind": 0, "out_of_range": 0, "unknown": 0, "unavailable": 0}
    max_r2 = cam.far_m * cam.far_m

    for tgt in targets:
        tid = str(tgt["id"])
        type_id = str(tgt.get("type_id", "passenger"))
        pos = tuple(float(v) for v in tgt["position_xyz_m"])  # (x, y, z)
        heading_deg = float(tgt.get("heading_deg", 0.0))
        length, w_m, h_m = VEHICLE_DIMENSIONS_M.get(type_id, VEHICLE_DIMENSIONS_M["passenger"])
        target_center = (pos[0], pos[1], pos[2] + min(1.2, h_m * 0.6))
        bounding_radius = 0.5 * math.sqrt(length * length + w_m * w_m + h_m * h_m)

        # Conservative bounding-sphere broad-phase range check (never center-only rejection!)
        rel = _sub(target_center, cam.position_xyz_m)
        dist2 = _dot(rel, rel)
        dist = math.sqrt(dist2)
        if dist - bounding_radius > cam.far_m:
            counts["out_of_range"] += 1
            results.append({"id": tid, "type_id": type_id, "visibility": VisibilityClass.OUT_OF_RANGE.value, "distance_m": round(dist, 3)})
            continue

        # Exact convex near-plane + hull + Sutherland-Hodgman frustum/viewport intersection
        proj = project_point_enu(cam, target_center, width=width, height=height)
        clipped = project_clipped_bbox_enu(cam, pos, heading_deg, (length, w_m, h_m), width=width, height=height)
        if clipped is None:
            _, c_pts = _box_corners_cam(cam, pos, heading_deg, (length, w_m, h_m))
            if all(p[2] <= cam.near_m for p in c_pts):
                counts["behind"] += 1
                results.append({"id": tid, "type_id": type_id, "visibility": VisibilityClass.BEHIND_CAMERA.value, "distance_m": round(dist, 3), "depth_m": proj.get("depth_m")})
            else:
                counts["outside_frustum"] += 1
                results.append({"id": tid, "type_id": type_id, "visibility": VisibilityClass.OUTSIDE_FRUSTUM.value, "distance_m": round(dist, 3), "depth_m": proj.get("depth_m")})
            continue

        if not geometry_available or blockers is None:
            counts["unknown"] += 1
            results.append({"id": tid, "type_id": type_id, "visibility": VisibilityClass.UNKNOWN.value, "reason": "SCENE_GEOMETRY_UNAVAILABLE", "distance_m": round(dist, 3), "depth_m": proj.get("depth_m")})
            continue

        # Occlusion ray target: use target center if in front of near_m, else centroid of visible world vertices
        ray_target = target_center
        if proj.get("depth_m", 0.0) <= cam.near_m:
            w_pts, c_pts = _box_corners_cam(cam, pos, heading_deg, (length, w_m, h_m))
            front_w = [w_pts[i] for i, p in enumerate(c_pts) if p[2] > cam.near_m]
            if front_w:
                ray_target = tuple(sum(p[k] for p in front_w) / len(front_w) for k in range(3))  # type: ignore[assignment]
        r_rel = _sub(ray_target, cam.position_xyz_m)
        r_dist = _norm(r_rel)
        direction = (r_rel[0] / max(EPS, r_dist), r_rel[1] / max(EPS, r_dist), r_rel[2] / max(EPS, r_dist))
        hit_t: float | None = None
        hit_src: str | None = None
        for tri in blockers:
            t = ray_triangle_distance(cam.position_xyz_m, direction, tri)
            if t is not None and cam.near_m <= t < r_dist - 0.6:
                if hit_t is None or t < hit_t:
                    hit_t = t
                    hit_src = tri.source_id

        if hit_t is not None:
            counts["occluded"] += 1
            results.append({
                "id": tid,
                "type_id": type_id,
                "visibility": VisibilityClass.OCCLUDED.value,
                "blocker_distance_m": round(hit_t, 3),
                "blocker_id": hit_src,
                "distance_m": round(dist, 3),
                "depth_m": proj.get("depth_m"),
            })
            continue

        bbox_uv = clipped["bbox_uv"]
        bbox_px = [
            round(bbox_uv[0] * width, 1),
            round(bbox_uv[1] * height, 1),
            round(bbox_uv[2] * width, 1),
            round(bbox_uv[3] * height, 1),
        ]
        center_uv = proj["uv"] if "uv" in proj else [round((bbox_uv[0] + bbox_uv[2]) * 0.5, 4), round((bbox_uv[1] + bbox_uv[3]) * 0.5, 4)]
        counts["visible"] += 1
        det = {
            "id": tid,
            "type_id": type_id,
            "visibility": VisibilityClass.VISIBLE.value,
            "distance_m": round(dist, 3),
            "depth_m": proj.get("depth_m"),
            "center_uv": center_uv,
            "bbox_uv": bbox_uv,
            "bbox_px": bbox_px,
            "near_clipped": clipped["near_clipped"],
            "viewport_clipped": clipped["viewport_clipped"],
            "perception_source": "SIMULATED_CAMERA_PROJECTION",
        }
        detections.append(det)
        results.append(det)

    return {
        "camera_id": cam.camera_id,
        "mode": cam.mode.value,
        "availability": cam.availability.value,
        "reason": cam.reason,
        "observation_class": (
            ObservationClass.UAV_SENSOR_OBSERVATION.value
            if cam.mode != CameraMode.FIXED_CCTV
            else ObservationClass.FIXED_SENSOR_OBSERVATION.value
        ),
        "perception_source": "SIMULATED_CAMERA_PROJECTION",
        "timestamp_sim_ms": cam.timestamp_sim_ms,
        "detections": detections,
        "results": results,
        "counts": counts,
    }


def make_box_triangles(
    center_xyz: tuple[float, float, float],
    size_xyz: tuple[float, float, float],
    source_id: str = "box_blocker",
) -> list[Triangle]:
    """Helper producing 12 triangles for an axis-aligned box blocker (used in deterministic occlusion tests)."""
    cx, cy, cz = center_xyz
    hx, hy, hz = size_xyz[0] * 0.5, size_xyz[1] * 0.5, size_xyz[2] * 0.5
    v = [
        (cx - hx, cy - hy, cz - hz),
        (cx + hx, cy - hy, cz - hz),
        (cx + hx, cy + hy, cz - hz),
        (cx - hx, cy + hy, cz - hz),
        (cx - hx, cy - hy, cz + hz),
        (cx + hx, cy - hy, cz + hz),
        (cx + hx, cy + hy, cz + hz),
        (cx - hx, cy + hy, cz + hz),
    ]
    faces = [
        (0, 1, 2), (0, 2, 3),  # bottom
        (4, 6, 5), (4, 7, 6),  # top
        (0, 4, 5), (0, 5, 1),  # south
        (2, 6, 7), (2, 7, 3),  # north
        (0, 3, 7), (0, 7, 4),  # west
        (1, 5, 6), (1, 6, 2),  # east
    ]
    return [Triangle(v[a], v[b], v[c], source_id=source_id) for a, b, c in faces]
