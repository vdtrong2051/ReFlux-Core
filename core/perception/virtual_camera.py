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


def resolve_camera_pose(
    *,
    camera_id: str,
    device_type: DeviceType | str,
    mode: CameraMode,
    configured_position_xyz_m: tuple[float, float, float] = (0.0, 0.0, 0.0),
    configured_orientation_deg: tuple[float, float, float] = (0.0, -15.0, 0.0),
    fov_h_deg: float | None = None,
    range_m: float | None = None,
    near_m: float = 0.5,
    aspect: float = 16.0 / 9.0,
    connectivity_state: str = "ONLINE",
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

    # Availability checks (never fabricate live poses when offline/stale/missing parent)
    if connectivity_state in ("OFFLINE", "UNKNOWN"):
        return VirtualCameraPose(
            camera_id=camera_id,
            mode=mode,
            run_id=run_id,
            map_id=map_id,
            map_revision=map_revision,
            parent_uav_id=parent_uav_id,
            position_xyz_m=configured_position_xyz_m,
            orientation_deg=configured_orientation_deg,
            fov_h_deg=eff_fov_h,
            fov_v_deg=eff_fov_v,
            aspect=aspect,
            near_m=eff_near,
            far_m=eff_far,
            timestamp_sim_ms=sample_sim_ms,
            freshness_s=None,
            availability=CameraAvailability.OFFLINE,
            reason=f"CONNECTIVITY_{connectivity_state}",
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
            position_xyz_m=configured_position_xyz_m,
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

        # Bounded spatial pre-filter
        rel = _sub(target_center, cam.position_xyz_m)
        dist2 = _dot(rel, rel)
        if dist2 > max_r2:
            counts["out_of_range"] += 1
            results.append({"id": tid, "type_id": type_id, "visibility": VisibilityClass.OUT_OF_RANGE.value, "distance_m": round(math.sqrt(dist2), 3)})
            continue

        proj = project_point_enu(cam, target_center, width=width, height=height)
        cls_name = proj["classification"]
        if cls_name == VisibilityClass.BEHIND_CAMERA.value:
            counts["behind"] += 1
            results.append({"id": tid, "type_id": type_id, "visibility": cls_name, **proj})
            continue
        if cls_name == VisibilityClass.OUTSIDE_FRUSTUM.value:
            counts["outside_frustum"] += 1
            results.append({"id": tid, "type_id": type_id, "visibility": cls_name, **proj})
            continue

        if not geometry_available or blockers is None:
            counts["unknown"] += 1
            results.append({"id": tid, "type_id": type_id, "visibility": VisibilityClass.UNKNOWN.value, "reason": "SCENE_GEOMETRY_UNAVAILABLE", **proj})
            continue

        # Ray-triangle occlusion test (ignore self < near_m and target self-hit within 0.6m)
        dist = math.sqrt(dist2)
        direction = (rel[0] / max(EPS, dist), rel[1] / max(EPS, dist), rel[2] / max(EPS, dist))
        hit_t: float | None = None
        hit_src: str | None = None
        for tri in blockers:
            t = ray_triangle_distance(cam.position_xyz_m, direction, tri)
            if t is not None and cam.near_m <= t < dist - 0.6:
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
                **proj,
            })
            continue

        # Project 8 bounding box corners into clamped image bbox
        hr = math.radians(heading_deg)
        fx, fy = math.sin(hr), math.cos(hr)
        rx, ry = math.cos(hr), -math.sin(hr)
        us, vs = [], []
        for sl in (-0.5, 0.5):
            for sw in (-0.5, 0.5):
                for sz in (0.0, 1.0):
                    cx = pos[0] + fx * sl * length + rx * sw * w_m
                    cy = pos[1] + fy * sl * length + ry * sw * w_m
                    cz = pos[2] + sz * h_m
                    cp = project_point_enu(cam, (cx, cy, cz), width=width, height=height)
                    if "uv" in cp:
                        us.append(max(0.0, min(1.0, cp["uv"][0])))
                        vs.append(max(0.0, min(1.0, cp["uv"][1])))
                    elif cp["classification"] == VisibilityClass.OUTSIDE_FRUSTUM.value and cp.get("ndc"):
                        us.append(max(0.0, min(1.0, 0.5 * (cp["ndc"][0] + 1.0))))
                        vs.append(max(0.0, min(1.0, 0.5 * (1.0 - cp["ndc"][1]))))
        if not us:
            us = [max(0.0, min(1.0, proj["uv"][0]))]
            vs = [max(0.0, min(1.0, proj["uv"][1]))]
        bbox_uv = [round(min(us), 4), round(min(vs), 4), round(max(us), 4), round(max(vs), 4)]
        bbox_px = [
            round(bbox_uv[0] * width, 1),
            round(bbox_uv[1] * height, 1),
            round(bbox_uv[2] * width, 1),
            round(bbox_uv[3] * height, 1),
        ]
        counts["visible"] += 1
        det = {
            "id": tid,
            "type_id": type_id,
            "visibility": VisibilityClass.VISIBLE.value,
            "distance_m": proj["distance_m"],
            "depth_m": proj["depth_m"],
            "center_uv": proj["uv"],
            "bbox_uv": bbox_uv,
            "bbox_px": bbox_px,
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
