"""Unit tests for the 11-state UAV kinematic/energy model and GuardStation manager."""

from __future__ import annotations

import unittest

from core.infrastructure import (
    AssetRegistry,
    DeviceRecord,
    DeviceType,
    InfrastructureRegistry,
    StationResourceManager,
    UavSpecs,
    UavState,
    UavUnit,
)
from core.infrastructure.state import DeviceHealth


def build_station_registry() -> InfrastructureRegistry:
    reg = InfrastructureRegistry("m01", "rev-1", AssetRegistry.load())
    for sid, x in (("st-1", 0.0), ("st-2", 500.0)):
        reg.add_device(
            DeviceRecord(
                device_id=sid,
                device_type=DeviceType.GUARD_STATION,
                legacy_subtype="EDGE_STATION",
                map_key="m01",
                position_xyz_m=(x, 0.0, 0.0),
                orientation_deg=(0.0, 0.0, 0.0),
                coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
                authority_owner="IOC",
                parent_station_id=sid,
                parent_device_id=None,
                cluster_id=sid,
                capabilities=("AGGREGATE", "ALLOCATE", "HANDOVER"),
                operational_state="READY",
                connectivity_state="ONLINE",
                health=DeviceHealth(sid, link_state="ONLINE", hardware_state="OK"),
                observation_capability=None,
                execution_capability=None,
                timestamp_sim_ms=0,
                freshness_s=0.0,
                config_ref="fixture",
                asset_ref=reg.asset_registry.resolve("GUARD_STATION"),
                provenance="SIMULATED_OVERLAY",
                deployment_category="SIMULATED_FIXED",
                direct_station_link=False,
            )
        )
    reg.add_device(
        DeviceRecord(
            device_id="st-1-scout",
            device_type=DeviceType.MEMBER_UAV,
            legacy_subtype="SCOUT_UAV",
            map_key="m01",
            position_xyz_m=(0.0, 0.0, 0.0),
            orientation_deg=(0.0, 0.0, 0.0),
            coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
            authority_owner="st-1",
            parent_station_id="st-1",
            parent_device_id="st-1",
            cluster_id="st-1",
            capabilities=("OBSERVE",),
            operational_state="READY",
            connectivity_state="ONLINE",
            health=DeviceHealth("st-1-scout", link_state="ONLINE", hardware_state="OK"),
            observation_capability={"fov_h_deg": 90.0, "range_m": 120.0},
            execution_capability=None,
            timestamp_sim_ms=0,
            freshness_s=0.0,
            config_ref="fixture",
            asset_ref=reg.asset_registry.resolve("MEMBER_UAV"),
            provenance="SIMULATED_OVERLAY",
            deployment_category="UNDEPLOYED",
            metadata={"uav_role": "SCOUT"},
        )
    )
    reg.add_device(
        DeviceRecord(
            device_id="st-1-scout-cam",
            device_type=DeviceType.UAV_CAMERA,
            legacy_subtype="SIMULATED_UAV_CAMERA",
            map_key="m01",
            position_xyz_m=(0.0, 0.0, 0.0),
            orientation_deg=(0.0, 45.0, 0.0),
            coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
            authority_owner="st-1-scout",
            parent_station_id="st-1",
            parent_device_id="st-1-scout",
            cluster_id="st-1",
            capabilities=("OBSERVE",),
            operational_state="READY",
            connectivity_state="ONLINE",
            health=DeviceHealth("st-1-scout-cam", link_state="ONLINE", hardware_state="OK"),
            observation_capability={"fov_h_deg": 90.0, "range_m": 120.0, "owner_uav_id": "st-1-scout"},
            execution_capability=None,
            timestamp_sim_ms=0,
            freshness_s=0.0,
            config_ref="fixture",
            asset_ref=reg.asset_registry.resolve("UAV_CAMERA"),
            provenance="SIMULATED_OVERLAY",
            deployment_category="MOBILE",
            metadata={"owner_uav_id": "st-1-scout"},
        )
    )
    return reg


class UavAndStationFoundationTests(unittest.TestCase):
    def test_uav_state_transitions_and_clock_regression_guard(self):
        uav = UavUnit("u1", "SCOUT", "st-1", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        with self.assertRaises(ValueError):
            uav.transition(UavState.ON_MISSION)  # Cannot jump READY -> ON_MISSION directly
        uav.assign_mission("m1", (100.0, 0.0, 45.0))
        self.assertEqual(uav.state, UavState.ASSIGNED)
        uav.step(0)
        with self.assertRaises(ValueError):
            uav.step(0 - 1)  # Negative invalid
        uav.step(1000)
        with self.assertRaises(ValueError):
            uav.step(500)  # Clock regression rejected

    def test_kinematic_flight_energy_drain_return_charge_and_handover(self):
        reg = build_station_registry()
        mgr = StationResourceManager(reg)
        uav = mgr.dispatch_uav("st-1", "SCOUT", "mis-01", (140.0, 0.0, 45.0))
        self.assertEqual(uav.state, UavState.ASSIGNED)
        uav.transition(UavState.TAKEOFF)

        mgr.step_all(0)
        # Ascend to 45m (at 4 m/s -> 12s)
        for t_s in range(1, 15):
            mgr.step_all(t_s * 1000)
        self.assertEqual(uav.state, UavState.TRANSIT)

        # Fly 140m (at 14 m/s -> 10s)
        for t_s in range(15, 30):
            mgr.step_all(t_s * 1000)
        self.assertEqual(uav.state, UavState.ON_MISSION)
        self.assertLess(uav.battery_pct, 100.0)
        # Camera device pose tracks owner UAV pose
        cam = reg.get("st-1-scout-cam")
        self.assertEqual(cam.position_xyz_m, uav.position_xyz_m)

        # Atomic mission handover from st-1 to st-2
        ho = mgr.handover_mission("mis-01", "st-1", "st-2")
        self.assertEqual(ho["to"], "st-2")
        self.assertNotIn("mis-01", mgr.stations["st-1"].active_missions)
        self.assertEqual(mgr.stations["st-2"].active_missions["mis-01"], "st-1-scout")

        # Return, land, and charge
        uav.transition(UavState.RETURNING)
        for t_s in range(30, 80):
            mgr.step_all(t_s * 1000)
        self.assertIn(uav.state, (UavState.CHARGING, UavState.READY))

    def test_low_battery_forces_return(self):
        uav = UavUnit(
            "u-low",
            "SCOUT",
            "st-1",
            (0.0, 0.0, 0.0),
            (100.0, 0.0, 45.0),
            battery_pct=21.0,
            state=UavState.ON_MISSION,
            specs=UavSpecs(hover_drain_pct_per_min=10.0, low_battery_return_pct=20.0),
        )
        uav.step(0)
        uav.step(10_000)  # drains ~1.67% -> < 20%
        self.assertEqual(uav.state, UavState.RETURNING)


if __name__ == "__main__":
    unittest.main()
