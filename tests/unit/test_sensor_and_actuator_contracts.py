"""Unit tests for camera, signal, VMS/directional board, and authority contracts."""

from __future__ import annotations

import unittest

from core.infrastructure import (
    AdvisorySignContract,
    AssetRegistry,
    CameraSensorContract,
    DeviceAuthorityPolicy,
    DeviceRecord,
    DeviceType,
    ObservationClass,
    SignalActuatorContract,
    UavUnit,
)
from core.infrastructure.state import DeviceHealth


class SensorAndActuatorContractTests(unittest.TestCase):
    def test_camera_fov_filtering_and_ground_truth_isolation(self):
        cam = CameraSensorContract(
            device_id="cam-1",
            device_type=DeviceType.FIXED_CAMERA,
            position_xyz_m=(0.0, 0.0, 6.0),
            orientation_deg=(90.0, 20.0, 0.0),  # Facing east (+X)
            fov_h_deg=90.0,
            range_m=75.0,
            sampling_interval_ms=1000,
            max_age_s=3.0,
        )
        # In front within range -> visible; behind or out-of-range -> NOT visible (non-omniscient)
        self.assertTrue(cam.in_fov((40.0, 0.0, 0.0)))
        self.assertFalse(cam.in_fov((-20.0, 0.0, 0.0)))
        self.assertFalse(cam.in_fov((120.0, 0.0, 0.0)))

        # Ground truth rejected
        with self.assertRaises(ValueError):
            cam.validate_observation({"observation_class": ObservationClass.SUMO_GROUND_TRUTH.value}, 2000)

        # Fresh vs stale observation handling
        cls_ok, p_ok = cam.validate_observation(
            {"observation_class": ObservationClass.SENSOR_OBSERVATION.value, "sample_sim_ms": 1500, "count": 4},
            2000,
        )
        self.assertEqual(cls_ok, ObservationClass.SENSOR_OBSERVATION)
        self.assertAlmostEqual(p_ok["freshness_s"], 0.5)

        cls_stale, p_stale = cam.validate_observation(
            {"observation_class": ObservationClass.SENSOR_OBSERVATION.value, "sample_sim_ms": 1000},
            10_000,
        )
        self.assertEqual(cls_stale, ObservationClass.UNAVAILABLE_OBSERVATION)
        self.assertEqual(p_stale["status"], "STALE")
        self.assertIsNone(p_stale["speed_mps"])

    def test_uav_camera_tracks_dynamic_owner_uav_pose(self):
        uav = UavUnit("uav-1", "SCOUT", "st-1", (0.0, 0.0, 0.0), (200.0, 100.0, 45.0), heading_deg=0.0)
        cam = CameraSensorContract(
            device_id="uav-1-cam",
            device_type=DeviceType.UAV_CAMERA,
            position_xyz_m=(0.0, 0.0, 0.0),
            orientation_deg=(0.0, 45.0, 0.0),
            fov_h_deg=90.0,
            range_m=100.0,
            sampling_interval_ms=1000,
            owner_uav_id="uav-1",
        )
        self.assertTrue(cam.in_fov((200.0, 150.0, 0.0), uav_lookup={"uav-1": uav}))
        self.assertFalse(cam.in_fov((0.0, 0.0, 0.0), uav_lookup={"uav-1": uav}))

    def test_signal_fixed_vs_temporary_and_advisory_vms_contracts(self):
        fixed = SignalActuatorContract(
            device_id="tls-dev-1",
            is_temporary=False,
            authority_owner="st-1",
            native_tls_id="11568485806",
        )
        auth = fixed.authorize_action("st-1", "SIGNAL_EXTEND_GREEN")
        self.assertTrue(auth["authorized"])
        with self.assertRaises(ValueError):
            SignalActuatorContract(
                device_id="bad-temp",
                is_temporary=True,
                authority_owner="st-1",
                creates_synthetic_sumo_tls=True,
            )

        vms = AdvisorySignContract(device_id="vms-1", device_type=DeviceType.VARIABLE_MESSAGE_SIGN, compliance_rate_rho=0.4)
        pending = vms.publish_advisory(
            display_text="CONG TRINH PHIA TRUOC - DI DUONG TRANH",
            direction_hint="LEFT",
            recommended_corridor="corridor-002",
            related_event_id="evt-construction",
            valid_until_sim_s=600.0,
            now_sim_s=240.0,
        )
        self.assertEqual(pending.execution_state, "PENDING")
        active = pending.confirm_readback(1, "CONG TRINH PHIA TRUOC - DI DUONG TRANH")
        self.assertEqual(active.execution_state, "ACTIVE")
        with self.assertRaises(ValueError):
            AdvisorySignContract(device_id="vms-bad", device_type=DeviceType.DIRECTIONAL_BOARD, routing_mode="FORCED")

    def test_direct_fixed_device_station_authority_without_command_uav(self):
        assets = AssetRegistry.load()
        fixed_cam = DeviceRecord(
            device_id="cam-fixed-1",
            device_type=DeviceType.FIXED_CAMERA,
            legacy_subtype="CCTV_CAMERA",
            map_key="m01",
            position_xyz_m=(10.0, 20.0, 6.0),
            orientation_deg=(0.0, 25.0, 0.0),
            coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
            authority_owner="st-1",
            parent_station_id="st-1",
            parent_device_id="st-1",
            cluster_id="st-1",
            capabilities=("OBSERVE",),
            operational_state="READY",
            connectivity_state="ONLINE",
            health=DeviceHealth("cam-fixed-1"),
            observation_capability=None,
            execution_capability=None,
            timestamp_sim_ms=0,
            freshness_s=0.0,
            config_ref="fixture",
            asset_ref=assets.resolve("FIXED_CAMERA"),
            provenance="MODELED_GD2_NOT_SURVEYED",
            deployment_category="SIMULATED_FIXED",
            direct_station_link=True,
        )
        self.assertTrue(DeviceAuthorityPolicy.can_command("GUARD_STATION", fixed_cam))
        self.assertFalse(DeviceAuthorityPolicy.can_command("COMMAND_UAV", fixed_cam))


if __name__ == "__main__":
    unittest.main()
