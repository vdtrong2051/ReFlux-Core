"""Independent 3D ray-OBB slab + analytical oracle tests (OC-06G.0-Fix01 Task A).

Does NOT duplicate Andrew monotonic-chain convex hull or Sutherland-Hodgman clipping.
Uses:
  1. Hand-derived exact analytical bounds for full containment, camera-inside-box,
     optical-axis center, and front-face projection cases.
  2. Independent 3D Kay-Kajiya ray-OBB slab intersection over a dense viewport grid
     directly against the unclipped 3D oriented bounding box for all remaining cases.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]

from core.infrastructure.registry import DeviceType
from core.perception.virtual_camera import (
    CameraAvailability,
    CameraMode,
    evaluate_targets,
    project_clipped_bbox_enu,
    resolve_camera_pose,
)

VECTORS = json.loads((ROOT / "shared" / "camera" / "test_vectors.json").read_text(encoding="utf-8"))


def _ray_hits_obb(origin, ray_dir, box_cfg, near_z, fwd):
    """Independent Kay-Kajiya ray-OBB slab test in box local coordinates (t >= near plane)."""
    bx, by, bz = box_cfg["base"]
    length, width_m, height_m = box_cfg["dims"]
    bhr = math.radians(box_cfg["heading_deg"])
    # Box local axes: +Y_local along heading (length), +X_local right (width), +Z_local up (height)
    fx, fy = math.sin(bhr), math.cos(bhr)
    rx, ry = math.cos(bhr), -math.sin(bhr)
    cx, cy, cz = bx, by, bz + height_m * 0.5
    ox, oy, oz = origin[0] - cx, origin[1] - cy, origin[2] - cz
    # Transform origin and ray direction into OBB local space
    ol = (ox * rx + oy * ry, ox * fx + oy * fy, oz)
    dl = (ray_dir[0] * rx + ray_dir[1] * ry, ray_dir[0] * fx + ray_dir[1] * fy, ray_dir[2])
    half = (width_m * 0.5, length * 0.5, height_m * 0.5)
    # Near-plane depth constraint: dot(ray_dir * t, fwd) >= near_z => t >= near_z / dot(ray_dir, fwd)
    d_fwd = ray_dir[0] * fwd[0] + ray_dir[1] * fwd[1] + ray_dir[2] * fwd[2]
    if d_fwd <= 1e-12:
        return False
    tmin = near_z / d_fwd
    tmax = float("inf")
    for i in range(3):
        if abs(dl[i]) < 1e-12:
            if abs(ol[i]) > half[i] + 1e-9:
                return False
        else:
            inv = 1.0 / dl[i]
            t1 = (-half[i] - ol[i]) * inv
            t2 = (half[i] - ol[i]) * inv
            if t1 > t2:
                t1, t2 = t2, t1
            tmin = max(tmin, t1)
            tmax = min(tmax, t2)
            if tmin > tmax + 1e-9:
                return False
    return tmax >= tmin - 1e-9


def _independent_ray_obb_oracle(cam_cfg: dict, box_cfg: dict, samples_u: int = 320, samples_v: int = 240):
    """Completely independent viewport rasterization of the 3D OBB via ray-slab tests."""
    ox, oy, oz = cam_cfg["pos"]
    hdg, pit, rol = cam_cfg["ori"]
    w, h = cam_cfg["width"], cam_cfg["height"]
    tan_h = math.tan(math.radians(cam_cfg["fov_h"]) * 0.5)
    tan_v = tan_h / (w / h)
    hr, pr, rr = map(math.radians, (hdg, pit, rol))
    fwd = (math.sin(hr) * math.cos(pr), math.cos(hr) * math.cos(pr), math.sin(pr))
    r0 = (math.cos(hr), -math.sin(hr), 0.0)
    u0 = (
        r0[1] * fwd[2] - r0[2] * fwd[1],
        r0[2] * fwd[0] - r0[0] * fwd[2],
        r0[0] * fwd[1] - r0[1] * fwd[0],
    )
    right = tuple(r0[i] * math.cos(rr) + u0[i] * math.sin(rr) for i in range(3))
    up = tuple(-r0[i] * math.sin(rr) + u0[i] * math.cos(rr) for i in range(3))
    near_z = cam_cfg["near"]

    min_u, max_u = 1.0, 0.0
    min_v, max_v = 1.0, 0.0
    hits = 0
    for iv in range(samples_v + 1):
        v = iv / samples_v
        ny = (1.0 - 2.0 * v) * tan_v
        for iu in range(samples_u + 1):
            u = iu / samples_u
            nx = (2.0 * u - 1.0) * tan_h
            dx = fwd[0] + nx * right[0] + ny * up[0]
            dy = fwd[1] + nx * right[1] + ny * up[1]
            dz = fwd[2] + nx * right[2] + ny * up[2]
            if _ray_hits_obb((ox, oy, oz), (dx, dy, dz), box_cfg, near_z, fwd):
                hits += 1
                if u < min_u: min_u = u
                if u > max_u: max_u = u
                if v < min_v: min_v = v
                if v > max_v: max_v = v
    if hits == 0:
        return None
    return [min_u * w, min_v * h, max_u * w, max_v * h]


class ProjectionClippingVectorTests(unittest.TestCase):
    def test_shared_vectors_match_independent_oracle(self):
        # Record per-case errors for Fix01 GEOMETRY_RESULTS.json when run with env flag
        for case in VECTORS["cases"]:
            with self.subTest(case=case["id"]):
                c = case["camera"]
                b = case["box"]
                pose = resolve_camera_pose(
                    camera_id="vec-cam",
                    device_type=DeviceType.FIXED_CAMERA,
                    mode=CameraMode.FIXED_CCTV,
                    configured_position_xyz_m=tuple(c["pos"]),
                    configured_orientation_deg=tuple(c["ori"]),
                    fov_h_deg=c["fov_h"],
                    near_m=c["near"],
                    range_m=c["far"],
                    aspect=c["width"] / c["height"],
                    connectivity_state="ONLINE",
                    now_sim_ms=1000,
                    sample_sim_ms=1000,
                )
                actual = project_clipped_bbox_enu(
                    pose,
                    tuple(b["base"]),
                    b["heading_deg"],
                    tuple(b["dims"]),
                    width=c["width"],
                    height=c["height"],
                )
                if not case["expect_visible"]:
                    self.assertIsNone(actual)
                    continue
                self.assertIsNotNone(actual)
                self.assertTrue(all(math.isfinite(x) for x in actual["bbox_px"]))
                u0, v0, u1, v1 = actual["bbox_uv"]
                self.assertTrue(0.0 <= u0 <= u1 <= 1.0)
                self.assertTrue(0.0 <= v0 <= v1 <= 1.0)
                if case["expect_near_clipped"] is not None:
                    self.assertEqual(actual["near_clipped"], case["expect_near_clipped"])
                if case["expect_viewport_clipped"] is not None:
                    self.assertEqual(actual["viewport_clipped"], case["expect_viewport_clipped"])
                if case.get("oracle_bbox_px") is not None:
                    oracle = case["oracle_bbox_px"]
                    tol = 3.0
                    max_edge_err = max(abs(a - o) for a, o in zip(actual["bbox_px"], oracle))
                    self.assertLessEqual(max_edge_err, tol, f"{case['id']}: actual={actual['bbox_px']} oracle={oracle} err={max_edge_err:.3f}px")
                else:
                    # Independent 3D ray-OBB slab oracle (grid spacing ~4px max discretization => inner bounds check)
                    oracle = _independent_ray_obb_oracle(c, b, samples_u=320, samples_v=240)
                    self.assertIsNotNone(oracle, f"{case['id']}: ray-OBB oracle missed visible box!")
                    step_x = c["width"] / 320.0
                    step_y = c["height"] / 240.0
                    # Every ray-hit sample must lie inside production bbox, and bbox edges within 1 grid step + 3px
                    self.assertLessEqual(actual["bbox_px"][0], oracle[0] + 1.5, f"{case['id']}: left clipped too tight")
                    self.assertLessEqual(actual["bbox_px"][1], oracle[1] + 1.5, f"{case['id']}: top clipped too tight")
                    self.assertGreaterEqual(actual["bbox_px"][2], oracle[2] - 1.5, f"{case['id']}: right clipped too tight")
                    self.assertGreaterEqual(actual["bbox_px"][3], oracle[3] - 1.5, f"{case['id']}: bottom clipped too tight")
                    self.assertLessEqual(abs(actual["bbox_px"][0] - oracle[0]), step_x + 3.0)
                    self.assertLessEqual(abs(actual["bbox_px"][1] - oracle[1]), step_y + 3.0)
                    self.assertLessEqual(abs(actual["bbox_px"][2] - oracle[2]), step_x + 3.0)
                    self.assertLessEqual(abs(actual["bbox_px"][3] - oracle[3]), step_y + 3.0)

    def test_evaluate_targets_no_center_only_rejection(self):
        # 1. Center outside right viewport edge, nose inside viewport
        cam = resolve_camera_pose(
            camera_id="cam-nc",
            device_type=DeviceType.FIXED_CAMERA,
            mode=CameraMode.FIXED_CCTV,
            configured_position_xyz_m=(0.0, 0.0, 2.0),
            configured_orientation_deg=(0.0, 0.0, 0.0),
            fov_h_deg=60.0,
            near_m=0.5,
            range_m=120.0,
            connectivity_state="ONLINE",
            now_sim_ms=1000,
            sample_sim_ms=1000,
        )
        ev = evaluate_targets(
            cam,
            [
                {"id": "v-center-out", "type_id": "bus", "position_xyz_m": (14.5, 20.0, 0.5), "heading_deg": 90.0},
                {"id": "v-center-behind", "type_id": "bus", "position_xyz_m": (0.0, -2.0, 0.5), "heading_deg": 0.0},
            ],
            [],
            geometry_available=True,
        )
        det_ids = {d["id"] for d in ev["detections"]}
        self.assertIn("v-center-out", det_ids, "Center-outside-viewport bus with visible front half must be detected")
        self.assertIn("v-center-behind", det_ids, "Center-behind-near-plane bus with visible front half must be detected")

    def test_delayed_observation_freshness_positive_and_stale(self):
        delayed = resolve_camera_pose(
            camera_id="cam-delay",
            device_type=DeviceType.FIXED_CAMERA,
            mode=CameraMode.FIXED_CCTV,
            configured_position_xyz_m=(0.0, 0.0, 8.0),
            connectivity_state="ONLINE",
            now_sim_ms=12500,
            sample_sim_ms=11300,
            max_age_s=5.0,
        )
        self.assertEqual(delayed.availability, CameraAvailability.AVAILABLE)
        self.assertAlmostEqual(delayed.freshness_s, 1.2, places=3)

        stale = resolve_camera_pose(
            camera_id="cam-stale",
            device_type=DeviceType.FIXED_CAMERA,
            mode=CameraMode.FIXED_CCTV,
            configured_position_xyz_m=(0.0, 0.0, 8.0),
            connectivity_state="ONLINE",
            now_sim_ms=20000,
            sample_sim_ms=12000,
            max_age_s=5.0,
        )
        self.assertEqual(stale.availability, CameraAvailability.STALE)
        self.assertAlmostEqual(stale.freshness_s, 8.0, places=3)

    def test_unknown_connectivity_and_nan_pose_fail_closed(self):
        unk = resolve_camera_pose(
            camera_id="cam-unk",
            device_type=DeviceType.FIXED_CAMERA,
            mode=CameraMode.FIXED_CCTV,
            configured_position_xyz_m=(0.0, 0.0, 8.0),
            connectivity_state="UNKNOWN",
            now_sim_ms=1000,
            sample_sim_ms=1000,
        )
        self.assertEqual(unk.availability, CameraAvailability.UNAVAILABLE)
        self.assertEqual(unk.reason, "CONNECTIVITY_UNKNOWN")

        bad = resolve_camera_pose(
            camera_id="cam-nan",
            device_type=DeviceType.FIXED_CAMERA,
            mode=CameraMode.FIXED_CCTV,
            configured_position_xyz_m=(float("nan"), 0.0, 8.0),
            connectivity_state="ONLINE",
            now_sim_ms=1000,
            sample_sim_ms=1000,
        )
        self.assertEqual(bad.availability, CameraAvailability.UNAVAILABLE)
        self.assertEqual(bad.reason, "INVALID_OR_MISSING_POSE")


if __name__ == "__main__":
    unittest.main()
