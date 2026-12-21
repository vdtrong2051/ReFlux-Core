"""OC-06F.2 unit tests for virtual camera pose, frustum, occlusion, and perception integrity."""

from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]

from core.infrastructure.registry import DeviceType
from core.infrastructure.uav import UavState, UavUnit
from core.perception.virtual_camera import (
    CameraAvailability,
    CameraMode,
    VisibilityClass,
    evaluate_targets,
    make_box_triangles,
    project_point_enu,
    resolve_camera_pose,
)


def _make_uav(pos=(100.0, 200.0, 40.0), heading=90.0, sim_ms=10000, conn="ONLINE") -> UavUnit:
    return UavUnit(
        uav_id="uav-m02-scout-1",
        role="SCOUT",
        station_id="st-1",
        home_xyz_m=(0.0, 0.0, 0.0),
        position_xyz_m=pos,
        heading_deg=heading,
        state=UavState.TRANSIT,
        connectivity_state=conn,
        last_sim_ms=sim_ms,
    )


class VirtualCameraF2Tests(unittest.TestCase):
    def test_fixed_cctv_pose_matches_config(self):
        pose = resolve_camera_pose(
            camera_id="cam-fixed-01",
            device_type=DeviceType.FIXED_CAMERA,
            mode=CameraMode.FIXED_CCTV,
            configured_position_xyz_m=(12.5, 34.0, 9.0),
            configured_orientation_deg=(45.0, -18.0, 0.0),
            fov_h_deg=72.0,
            range_m=120.0,
            connectivity_state="ONLINE",
            now_sim_ms=5000,
            sample_sim_ms=4500,
            run_id="run-1",
            map_id="m01",
            map_revision="rev-m01",
        )
        self.assertEqual(pose.availability, CameraAvailability.AVAILABLE)
        self.assertEqual(pose.position_xyz_m, (12.5, 34.0, 9.0))
        self.assertEqual(pose.orientation_deg, (45.0, -18.0, 0.0))
        self.assertIsNone(pose.parent_uav_id)
        self.assertEqual(pose.fov_h_deg, 72.0)
        self.assertEqual(pose.far_m, 120.0)

    def test_uav_fpv_and_nadir_follow_parent_transform(self):
        uav = _make_uav(pos=(50.0, 60.0, 35.0), heading=90.0, sim_ms=12000)
        fpv = resolve_camera_pose(
            camera_id="cam-uav-1",
            device_type=DeviceType.UAV_CAMERA,
            mode=CameraMode.UAV_FPV,
            connectivity_state="ONLINE",
            now_sim_ms=12000,
            uav_unit=uav,
        )
        nadir = resolve_camera_pose(
            camera_id="cam-uav-1",
            device_type=DeviceType.UAV_CAMERA,
            mode=CameraMode.UAV_NADIR,
            connectivity_state="ONLINE",
            now_sim_ms=12000,
            uav_unit=uav,
        )
        # Heading=90° (East) -> body forward +0.35m maps to +0.35m East, 0m North, -0.35m Up
        self.assertAlmostEqual(fpv.position_xyz_m[0], 50.35, places=4)
        self.assertAlmostEqual(fpv.position_xyz_m[1], 60.0, places=4)
        self.assertAlmostEqual(fpv.position_xyz_m[2], 34.65, places=4)
        self.assertEqual(fpv.orientation_deg[0], 90.0)
        self.assertEqual(fpv.orientation_deg[1], -12.0)

        # Nadir offset (0, 0, -0.90) pointing downward (-89°)
        self.assertAlmostEqual(nadir.position_xyz_m[0], 50.0, places=4)
        self.assertAlmostEqual(nadir.position_xyz_m[1], 60.0, places=4)
        self.assertAlmostEqual(nadir.position_xyz_m[2], 34.10, places=4)
        self.assertEqual(nadir.orientation_deg[0], 90.0)
        self.assertEqual(nadir.orientation_deg[1], -89.0)

    def test_offline_stale_and_missing_parent_do_not_fabricate(self):
        offline = resolve_camera_pose(
            camera_id="c-off",
            device_type=DeviceType.FIXED_CAMERA,
            mode=CameraMode.FIXED_CCTV,
            connectivity_state="OFFLINE",
            now_sim_ms=5000,
            sample_sim_ms=5000,
        )
        self.assertEqual(offline.availability, CameraAvailability.OFFLINE)
        ev_off = evaluate_targets(offline, [{"id": "v1", "type_id": "car", "position_xyz_m": (0, 20, 0)}], [])
        self.assertEqual(ev_off["observation_class"], "UNAVAILABLE_OBSERVATION")
        self.assertEqual(len(ev_off["detections"]), 0)

        no_parent = resolve_camera_pose(
            camera_id="c-np",
            device_type=DeviceType.UAV_CAMERA,
            mode=CameraMode.UAV_FPV,
            connectivity_state="ONLINE",
            now_sim_ms=5000,
            uav_unit=None,
        )
        self.assertEqual(no_parent.availability, CameraAvailability.NO_PARENT)

        stale_uav = _make_uav(sim_ms=1000)
        stale = resolve_camera_pose(
            camera_id="c-stale",
            device_type=DeviceType.UAV_CAMERA,
            mode=CameraMode.UAV_FPV,
            connectivity_state="ONLINE",
            now_sim_ms=10000,
            max_age_s=5.0,
            uav_unit=stale_uav,
        )
        self.assertEqual(stale.availability, CameraAvailability.STALE)

        # OC-06G.0 C3: Unknown connectivity & missing/invalid pose must NEVER fabricate ONLINE/coords
        unknown_conn = resolve_camera_pose(
            camera_id="c-unk-conn",
            device_type=DeviceType.FIXED_CAMERA,
            mode=CameraMode.FIXED_CCTV,
            configured_position_xyz_m=(10.0, 20.0, 8.0),
            now_sim_ms=5000,
            sample_sim_ms=5000,
        )
        self.assertEqual(unknown_conn.availability, CameraAvailability.UNAVAILABLE)
        self.assertEqual(unknown_conn.reason, "CONNECTIVITY_UNKNOWN")

        missing_pose = resolve_camera_pose(
            camera_id="c-bad-pose",
            device_type=DeviceType.FIXED_CAMERA,
            mode=CameraMode.FIXED_CCTV,
            configured_position_xyz_m=None,
            connectivity_state="ONLINE",
            now_sim_ms=5000,
            sample_sim_ms=5000,
        )
        self.assertEqual(missing_pose.availability, CameraAvailability.UNAVAILABLE)
        self.assertEqual(missing_pose.reason, "INVALID_OR_MISSING_POSE")

    def test_frustum_classifications_and_projection(self):
        cam = resolve_camera_pose(
            camera_id="cam-f",
            device_type=DeviceType.FIXED_CAMERA,
            mode=CameraMode.FIXED_CCTV,
            configured_position_xyz_m=(0.0, 0.0, 2.0),
            configured_orientation_deg=(0.0, 0.0, 0.0),  # looking straight North (+Y)
            fov_h_deg=60.0,
            range_m=100.0,
            aspect=16.0 / 9.0,
            connectivity_state="ONLINE",
            now_sim_ms=1000,
            sample_sim_ms=1000,
        )
        # Straight ahead center
        inside = project_point_enu(cam, (0.0, 50.0, 2.0), width=1280, height=720)
        self.assertEqual(inside["classification"], VisibilityClass.VISIBLE.value)
        self.assertAlmostEqual(inside["uv"][0], 0.5, places=3)
        self.assertAlmostEqual(inside["uv"][1], 0.5, places=3)
        self.assertAlmostEqual(inside["px"][0], 640.0, places=1)
        self.assertAlmostEqual(inside["px"][1], 360.0, places=1)

        # Far right outside 60 deg HFOV (tan(30)=0.577, x/y=1.0 > 0.577)
        outside = project_point_enu(cam, (50.0, 50.0, 2.0))
        self.assertEqual(outside["classification"], VisibilityClass.OUTSIDE_FRUSTUM.value)

        # Behind camera
        behind = project_point_enu(cam, (0.0, -20.0, 2.0))
        self.assertEqual(behind["classification"], VisibilityClass.BEHIND_CAMERA.value)

        # Out of range
        far = project_point_enu(cam, (0.0, 150.0, 2.0))
        self.assertEqual(far["classification"], VisibilityClass.OUT_OF_RANGE.value)

    def test_deterministic_occlusion_and_missing_geometry(self):
        cam = resolve_camera_pose(
            camera_id="cam-occ",
            device_type=DeviceType.FIXED_CAMERA,
            mode=CameraMode.FIXED_CCTV,
            configured_position_xyz_m=(0.0, 0.0, 2.0),
            configured_orientation_deg=(0.0, 0.0, 0.0),
            fov_h_deg=70.0,
            range_m=100.0,
            connectivity_state="ONLINE",
            now_sim_ms=1000,
            sample_sim_ms=1000,
        )
        targets = [
            {"id": "v-clear", "type_id": "car", "position_xyz_m": (-8.0, 50.0, 0.0), "heading_deg": 0.0},
            {"id": "v-blocked", "type_id": "car", "position_xyz_m": (0.0, 50.0, 0.0), "heading_deg": 0.0},
            {"id": "v-outside", "type_id": "car", "position_xyz_m": (45.0, 20.0, 0.0), "heading_deg": 0.0},
            {"id": "v-behind", "type_id": "car", "position_xyz_m": (0.0, -15.0, 0.0), "heading_deg": 0.0},
            {"id": "v-range", "type_id": "car", "position_xyz_m": (0.0, 140.0, 0.0), "heading_deg": 0.0},
        ]
        # 1. No blockers -> both clear & blocked are VISIBLE; others excluded
        ev_open = evaluate_targets(cam, targets, [], geometry_available=True)
        vis_open = {d["id"] for d in ev_open["detections"]}
        self.assertEqual(vis_open, {"v-clear", "v-blocked"})
        self.assertEqual(ev_open["perception_source"], "SIMULATED_CAMERA_PROJECTION")

        # 2. Place wall/building blocker at (0, 25, 4) size (6, 4, 10) -> blocks v-blocked only
        blocker = make_box_triangles((0.0, 25.0, 4.0), (6.0, 4.0, 10.0), source_id="wall-A")
        ev_blk = evaluate_targets(cam, targets, blocker, geometry_available=True)
        by_id = {r["id"]: r for r in ev_blk["results"]}
        self.assertEqual(by_id["v-clear"]["visibility"], "VISIBLE")
        self.assertEqual(by_id["v-blocked"]["visibility"], "OCCLUDED")
        self.assertEqual(by_id["v-blocked"]["blocker_id"], "wall-A")
        self.assertEqual(by_id["v-outside"]["visibility"], "OUTSIDE_FRUSTUM")
        self.assertEqual(by_id["v-behind"]["visibility"], "BEHIND_CAMERA")
        self.assertEqual(by_id["v-range"]["visibility"], "OUT_OF_RANGE")
        self.assertEqual({d["id"] for d in ev_blk["detections"]}, {"v-clear"})

        # 3. Move blocker aside -> visibility restored
        moved = make_box_triangles((30.0, 25.0, 4.0), (6.0, 4.0, 10.0), source_id="wall-A-moved")
        ev_restored = evaluate_targets(cam, targets, moved, geometry_available=True)
        self.assertEqual({d["id"] for d in ev_restored["detections"]}, {"v-clear", "v-blocked"})

        # 4. Missing geometry -> UNKNOWN (never falsely VISIBLE)
        ev_unk = evaluate_targets(cam, targets, None, geometry_available=False)
        by_id_unk = {r["id"]: r for r in ev_unk["results"]}
        self.assertEqual(by_id_unk["v-clear"]["visibility"], "UNKNOWN")
        self.assertEqual(by_id_unk["v-blocked"]["visibility"], "UNKNOWN")
        self.assertEqual(len(ev_unk["detections"]), 0)


if __name__ == "__main__":
    unittest.main()
