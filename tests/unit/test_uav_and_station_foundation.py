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

    def test_full_uav_lifecycle_waypoints_loiter_energy_and_recharge(self):
        reg = build_station_registry()
        mgr = StationResourceManager(reg, specs=UavSpecs(cruise_speed_mps=20.0, vertical_speed_mps=5.0, cruise_altitude_m=40.0, min_mission_hold_s=4.0))
        uav = mgr.dispatch_uav(
            "st-1",
            "SCOUT",
            "wp-mis",
            (160.0, 0.0, 40.0),
            waypoints=((80.0, 40.0, 40.0),),
            loiter_s=4.0,
        )
        self.assertEqual(uav.state, UavState.ASSIGNED)
        mgr.start_mission("wp-mis")
        self.assertEqual(uav.state, UavState.TAKEOFF)

        states_seen = [uav.state.value]
        for tick in range(1, 80):
            mgr.step_all(tick * 1000)
            if uav.state.value not in states_seen:
                states_seen.append(uav.state.value)
            self.assertGreaterEqual(uav.battery_pct, 0.0)
            self.assertLessEqual(uav.battery_pct, 100.0)
            if uav.state == UavState.CHARGING and uav.battery_pct >= 98.0:
                break
        # Must traverse complete behavioral lifecycle
        for req_s in ("TAKEOFF", "TRANSIT", "ON_MISSION", "RETURNING", "LANDING"):
            self.assertIn(req_s, states_seen)
        # Reached charging/ready and recorded non-zero multi-phase energy + distance + camera sync
        self.assertGreater(uav.distance_traveled_m, 300.0)
        self.assertIn("TAKEOFF", uav.energy_by_phase_pct)
        self.assertIn("TRANSIT", uav.energy_by_phase_pct)
        self.assertIn("HOVER", uav.energy_by_phase_pct)
        self.assertIn("RETURN", uav.energy_by_phase_pct)
        self.assertIn("LANDING", uav.energy_by_phase_pct)
        self.assertEqual(uav.specs.provenance, "SIMULATED_ASSUMPTION_NOT_MEASURED")

    def test_energy_reserve_and_ground_charge_guards(self):
        u_air = UavUnit("u-air", "SCOUT", "st-1", (0.0, 0.0, 0.0), (0.0, 0.0, 40.0), state=UavState.LANDING)
        self.assertGreater(u_air.energy_to_land_pct(), 0.0)
        with self.assertRaises(ValueError):
            u_air.transition(UavState.CHARGING)  # cannot charge while airborne

        # Reject round-trip exceeding available battery
        u_ready = UavUnit("u-short", "SCOUT", "st-1", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), battery_pct=40.0, state=UavState.READY)
        ok, reason, _ = u_ready.can_accept((10000.0, 0.0, 45.0), loiter_s=120.0)
        self.assertFalse(ok)
        self.assertEqual(reason, "INSUFFICIENT_ENERGY_FOR_ROUND_TRIP")
        with self.assertRaises(ValueError):
            u_ready.assign_mission("too-far", (10000.0, 0.0, 45.0), loiter_s=120.0)

        # Battery never goes negative or > 100
        u_chg = UavUnit("u-chg", "SCOUT", "st-1", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), battery_pct=98.0, state=UavState.CHARGING)
        u_chg.step(0)
        u_chg.step(600_000)
        self.assertLessEqual(u_chg.battery_pct, 100.0)
        self.assertEqual(u_chg.state, UavState.READY)

    def test_dock_capacity_diversion_comm_loss_and_cancel_recovery(self):
        reg = build_station_registry()
        # Add a second UAV at st-1 occupying the single dock bay in CHARGING state
        reg.add_device(
            DeviceRecord(
                device_id="st-1-guide",
                device_type=DeviceType.MEMBER_UAV,
                legacy_subtype="GUIDE_UAV",
                map_key="m01",
                position_xyz_m=(0.0, 0.0, 0.0),
                orientation_deg=(0.0, 0.0, 0.0),
                coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
                authority_owner="st-1",
                parent_station_id="st-1",
                parent_device_id="st-1",
                cluster_id="st-1",
                capabilities=("ADVISE",),
                operational_state="CHARGING",
                connectivity_state="ONLINE",
                health=DeviceHealth("st-1-guide", link_state="ONLINE", hardware_state="OK"),
                observation_capability=None,
                execution_capability=None,
                timestamp_sim_ms=0,
                freshness_s=0.0,
                config_ref="fixture",
                asset_ref=reg.asset_registry.resolve("MEMBER_UAV"),
                provenance="SIMULATED_OVERLAY",
                deployment_category="UNDEPLOYED",
                metadata={"uav_role": "GUIDE"},
            )
        )
        mgr = StationResourceManager(reg, specs=UavSpecs(comm_loss_timeout_s=3.0, dock_wait_timeout_s=3.0))
        st1 = mgr.stations["st-1"]
        st1.dock_bays = 1
        occupant = mgr.uavs["st-1-guide"]
        occupant.battery_pct = 30.0
        occupant.transition(UavState.CHARGING)
        self.assertTrue(mgr.request_dock(occupant))

        uav = mgr.dispatch_uav("st-1", "SCOUT", "mis-dock", (60.0, 0.0, 45.0), loiter_s=10.0)
        mgr.start_mission("mis-dock")
        mgr.step_all(0)
        # Ascend + fly toward target until ON_MISSION or TRANSIT
        for t in range(1, 20):
            mgr.step_all(t * 1000)
        # Trigger comm loss fallback -> RETURNING
        mgr.set_uav_connectivity("st-1-scout", "OFFLINE")
        for t in range(20, 26):
            mgr.step_all(t * 1000)
        self.assertEqual(uav.state, UavState.RETURNING)
        self.assertEqual(uav.mission_outcome, "COMM_LOSS_RETURN")

        # Return to home st-1 (bay full -> waits then diverts to st-2 or lands)
        for t in range(26, 45):
            mgr.step_all(t * 1000)
        self.assertEqual(uav.station_id, "st-2")  # diverted when dock bay stayed occupied

        # Cancel & Fault recovery cycle
        u_rec = UavUnit("u-rec", "COMMAND", "st-1", (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), state=UavState.READY, battery_pct=80.0)
        u_rec.assign_mission("c1", (50.0, 0.0, 45.0))
        u_rec.cancel_mission("OP_ABORT")
        self.assertEqual(u_rec.state, UavState.READY)
        self.assertEqual(u_rec.to_dict()["capabilities"], ["COMMAND", "RELAY", "OBSERVE"])

        u_rec.inject_fault("MOTOR_WARN")
        self.assertEqual(u_rec.state, UavState.FAULT)
        u_rec.recover()
        self.assertEqual(u_rec.state, UavState.IDLE)
        u_rec.transition(UavState.READY)
        self.assertEqual(u_rec.state, UavState.READY)


if __name__ == "__main__":
    unittest.main()
