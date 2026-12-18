"""OC-05B B1/B3: native camera and traffic-sensor observation behavior (component level, no SUMO)."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/command-center/backend"), str(ROOT / "apps/urban-simulator/backend")]

from core.infrastructure.contracts import ObservationClass
from core.infrastructure.uav import UavState, UavUnit
from core.perception.engine import Profile
from core.perception.native_observation import (
    Footprint,
    LaneCoverageIndex,
    NativeObservationEngine,
    SensorSpec,
    validate_packet,
)


def veh(i, x, y, speed=8.0, heading=0.0, lane="L1", z=0.0, t="car", length=4.5):
    return SimpleNamespace(vehicle_id=i, position_sumo=(x, y, z), heading_deg=heading, speed_mps=speed,
                           lane_id=lane, type_id=t, length_m=length)


def cam(**kw):
    base = dict(device_id="cam-1", kind="FIXED_CAMERA", station_id="st-1", position=(0.0, 0.0, 6.0), heading_deg=0.0,
                fov_h_deg=90.0, range_m=60.0, sample_period_ms=1000, latency_ms=0, max_age_ms=3000, ground_z=0.0)
    base.update(kw)
    return SensorSpec(**base)


class FixedCameraTests(unittest.TestCase):
    def test_only_vehicles_in_fov_are_counted_and_no_identity_leaks(self):
        eng = NativeObservationEngine([cam()], step_ms=500)
        vs = [veh("a", 0, 30), veh("b", 10, 40, heading=90, t="bus"), veh("out_range", 0, 90),
              veh("behind", 0, -20), veh("side", 50, 5)]
        eng.update(500, vs)
        self.assertEqual(eng.latest, {})  # not due at 500 ms
        eng.update(1000, vs)
        p = validate_packet(eng.read("cam-1", 1000))
        self.assertEqual(p["observation_class"], ObservationClass.FIXED_SENSOR_OBSERVATION.value)
        m = p["measurement"]
        self.assertEqual(m["vehicle_count"], 2)
        self.assertEqual(m["class_counts"], {"bus": 1, "passenger": 1})
        self.assertEqual(m["direction_counts"]["E"], 1)
        self.assertEqual(m["direction_counts"]["N"], 1)
        self.assertEqual(p["field_quality"]["vehicle_count"], "MEASURED_SIM")
        self.assertEqual(p["coverage_status"], "COVERED")
        self.assertNotIn("vehicle_id", repr(p))
        self.assertEqual(p["model"], "HORIZONTAL_FOOTPRINT_NO_OCCLUSION_NO_OPTICS")

    def test_enter_and_exit_fov_changes_count_and_flow_is_estimated(self):
        eng = NativeObservationEngine([cam()], step_ms=500)
        eng.update(1000, [veh("a", 0, 100)])  # outside
        p0 = eng.read("cam-1", 1000)
        self.assertEqual(p0["measurement"]["vehicle_count"], 0)
        self.assertEqual(p0["status"], "AVAILABLE")  # measured empty, not unavailable
        self.assertIsNone(p0["measurement"]["flow_vph"])  # no baseline yet
        eng.update(2000, [veh("a", 0, 40)])  # entered
        p1 = eng.read("cam-1", 2000)
        self.assertEqual(p1["measurement"]["vehicle_count"], 1)
        self.assertEqual(p1["measurement"]["flow_vph"], 3600.0)
        self.assertEqual(p1["field_quality"]["flow_vph"], "ESTIMATED")
        eng.update(3000, [veh("a", 0, 120)])  # exited
        self.assertEqual(eng.read("cam-1", 3000)["measurement"]["vehicle_count"], 0)

    def test_grade_filter_excludes_stacked_road(self):
        eng = NativeObservationEngine([cam()], step_ms=500)
        eng.update(1000, [veh("bridge", 0, 30, z=9.0), veh("ground", 0, 31, z=0.2)])
        self.assertEqual(eng.read("cam-1", 1000)["measurement"]["vehicle_count"], 1)

    def test_offline_is_unavailable_not_zero_and_recovers(self):
        eng = NativeObservationEngine([cam()], step_ms=500)
        eng.update(1000, [veh("a", 0, 30)])
        eng.set_fault("cam-1", "OFFLINE")
        eng.update(2000, [veh("a", 0, 30)])
        p = eng.read("cam-1", 2000)
        self.assertEqual(p["observation_class"], "UNAVAILABLE_OBSERVATION")
        self.assertEqual(p["reason"], "SENSOR_OFFLINE")
        self.assertIsNone(p["measurement"])
        eng.set_fault("cam-1", None)
        eng.update(3000, [veh("a", 0, 30)])
        eng.update(4000, [veh("a", 0, 30)])
        self.assertEqual(eng.read("cam-1", 4000)["status"], "AVAILABLE")

    def test_link_lost_goes_stale_after_max_age(self):
        eng = NativeObservationEngine([cam(max_age_ms=2000)], step_ms=500)
        eng.update(1000, [veh("a", 0, 30)])
        eng.set_fault("cam-1", "LINK_LOST")
        for t in (2000, 3000, 4000):
            eng.update(t, [veh("a", 0, 30)])
        self.assertEqual(eng.read("cam-1", 2000)["status"], "AVAILABLE")  # age 1 s <= 2 s
        stale = eng.read("cam-1", 4000)
        self.assertEqual(stale["reason"], "STALE_DATA")
        self.assertEqual(stale["observation_class"], "UNAVAILABLE_OBSERVATION")
        self.assertEqual(eng.stats["dropped_link_lost"], 3)

    def test_latency_delays_visibility_and_freshness_counts_from_sample(self):
        eng = NativeObservationEngine([cam(latency_ms=1000)], step_ms=500)
        eng.update(1000, [veh("a", 0, 30)])
        self.assertNotIn("cam-1", eng.latest)
        eng.update(1500, [])
        self.assertNotIn("cam-1", eng.latest)
        eng.update(2000, [])  # delivered, sampled at 1000
        p = eng.read("cam-1", 2000)
        self.assertEqual(p["sample_sim_ms"], 1000)
        self.assertEqual(p["freshness_s"], 1.0)

    def test_sampling_interval_avoids_scans_and_builds_one_grid_per_due_tick(self):
        specs = [cam(device_id="c1", sample_period_ms=2000), cam(device_id="c2", sample_period_ms=2000, position=(100, 0, 6)),
                 cam(device_id="c3", sample_period_ms=5000)]
        eng = NativeObservationEngine(specs, step_ms=500)
        vs = [veh(f"v{i}", i, 20) for i in range(50)]
        for t in range(500, 4500, 500):
            eng.update(t, vs)
        # due ticks: 2000 (c1,c2), 4000 (c1,c2) -> exactly two grid builds, 6 idle ticks of 8
        self.assertEqual(eng.stats["grid_builds"], 2)
        self.assertEqual(eng.stats["idle_ticks"], 6)
        self.assertEqual(eng.stats["samples"], 4)
        self.assertEqual(eng.stats["vehicle_scan_cost"], 100)

    def test_detection_noise_is_seeded_and_marked_estimated(self):
        spec = cam()
        vs = [veh(f"v{i}", 0, 10 + i) for i in range(40)]
        a = NativeObservationEngine([spec], step_ms=500, profile=Profile(seed=7, detection_probability=0.5, speed_sigma_mps=1.0))
        b = NativeObservationEngine([spec], step_ms=500, profile=Profile(seed=7, detection_probability=0.5, speed_sigma_mps=1.0))
        for e in (a, b):
            e.bind_run("r1")
            e.update(1000, vs)
        pa, pb = a.read("cam-1", 1000), b.read("cam-1", 1000)
        self.assertEqual(pa["measurement"], pb["measurement"])
        self.assertLess(pa["measurement"]["vehicle_count"], 40)
        self.assertEqual(pa["field_quality"]["vehicle_count"], "ESTIMATED")


class TrafficSensorTests(unittest.TestCase):
    def test_lane_edge_junction_and_virtual_detector_use_native_ids(self):
        shapes = {"E1_0": [(0.0, 0.0, 0.0), (200.0, 0.0, 0.0)]}
        specs = [
            SensorSpec("s-lane", "LANE", lane_ids=("E1_0",), native_ref={"lane_id": "E1_0"}, sample_period_ms=1000),
            SensorSpec("s-edge", "EDGE", lane_ids=("E1_0", "E1_1"), native_ref={"edge_id": "E1"}, sample_period_ms=1000),
            SensorSpec("s-junc", "JUNCTION", lane_ids=("E1_0", "E1_1"), native_ref={"junction_id": "J9"}, sample_period_ms=1000),
            SensorSpec("s-det", "VIRTUAL_DETECTOR", segment=("E1_0", 50.0, 100.0), native_ref={"lane_id": "E1_0"}, sample_period_ms=1000),
        ]
        eng = NativeObservationEngine(specs, step_ms=500, lane_shapes=shapes)
        vs = [veh("a", 20, 0, lane="E1_0"), veh("b", 70, 0, speed=0.0, lane="E1_0"), veh("c", 80, 3, lane="E1_1", speed=0.05),
              veh("d", 5, 0, lane="OTHER")]
        eng.update(1000, vs)
        self.assertEqual(eng.read("s-lane", 1000)["measurement"]["vehicle_count"], 2)
        self.assertEqual(eng.read("s-edge", 1000)["measurement"]["vehicle_count"], 3)
        self.assertEqual(eng.read("s-junc", 1000)["measurement"]["halting_count"], 2)
        det = eng.read("s-det", 1000)
        self.assertEqual(det["measurement"]["vehicle_count"], 1)
        self.assertEqual(det["native_ref"], {"lane_id": "E1_0"})
        self.assertGreater(det["measurement"]["queue_estimate_m"], 0)

    def test_traffic_sensor_requires_native_lane_binding(self):
        with self.assertRaises(ValueError):
            SensorSpec("bad", "LANE")


def uav(state=UavState.ON_MISSION, pos=(100.0, 100.0, 45.0), home=(0.0, 0.0, 0.0)):
    u = UavUnit(uav_id="u1", role="SCOUT", station_id="st-1", home_xyz_m=home, position_xyz_m=pos, heading_deg=90.0)
    u.state = state
    return u


class UavCameraTests(unittest.TestCase):
    def spec(self, **kw):
        base = dict(device_id="u1-cam", kind="UAV_CAMERA", owner_uav_id="u1", fov_h_deg=90.0, range_m=120.0,
                    sample_period_ms=1000, max_age_ms=3000)
        base.update(kw)
        return SensorSpec(**base)

    def test_footprint_follows_owner_pose_and_changes_when_uav_moves(self):
        eng = NativeObservationEngine([self.spec()], step_ms=500)
        u = uav()
        near_a = [veh("a", 120, 100)]
        eng.update(1000, near_a, {"u1": u})
        pa = eng.read("u1-cam", 1000)
        self.assertEqual(pa["observation_class"], ObservationClass.UAV_SENSOR_OBSERVATION.value)
        self.assertEqual(pa["measurement"]["vehicle_count"], 1)
        self.assertAlmostEqual(pa["footprint"]["radius_m"], 45.0, places=1)  # h*tan(45deg)
        self.assertEqual(pa["footprint"]["center_xy_m"], [100.0, 100.0])
        u.position_xyz_m = (500.0, 100.0, 45.0)  # left the area
        eng.update(2000, near_a, {"u1": u})
        pb = eng.read("u1-cam", 2000)
        self.assertEqual(pb["measurement"]["vehicle_count"], 0)
        self.assertEqual(pb["footprint"]["center_xy_m"], [500.0, 100.0])

    def test_not_airborne_or_link_down_is_unavailable(self):
        eng = NativeObservationEngine([self.spec()], step_ms=500)
        for state, reason in ((UavState.READY, "UAV_NOT_AIRBORNE"), (UavState.CHARGING, "UAV_NOT_AIRBORNE")):
            eng.update(1000 if state is UavState.READY else 2000, [veh("a", 100, 100)], {"u1": uav(state)})
            self.assertEqual(eng.read("u1-cam", 1000 if state is UavState.READY else 2000)["reason"], reason)
        u = uav()
        u.connectivity_state = "OFFLINE"
        eng.update(3000, [], {"u1": u})
        self.assertEqual(eng.read("u1-cam", 3000)["reason"], "UAV_LINK_DOWN")
        eng.update(4000, [], {})
        self.assertEqual(eng.read("u1-cam", 4000)["reason"], "UAV_OWNER_UNKNOWN")

    def test_uav_requires_owner(self):
        with self.assertRaises(ValueError):
            SensorSpec("x", "UAV_CAMERA")


class CoverageTests(unittest.TestCase):
    def test_uav_extends_fixed_coverage_on_uncovered_lane(self):
        shapes = {"A_0": [(0.0, 0.0, 0.0), (0.0, 200.0, 0.0)], "B_0": [(300.0, 0.0, 0.0), (300.0, 200.0, 0.0)]}
        idx = LaneCoverageIndex(shapes)
        fixed = Footprint("SECTOR", 0.0, 0.0, 60.0, 0.0, 90.0, 0.0)
        uavfp = Footprint("DISC", 300.0, 100.0, 45.0)
        f = idx.union([fixed])
        u = idx.union([uavfp])
        both = idx.union([fixed, uavfp])
        lf, lu, lb = idx.length(f), idx.length(u), idx.length(both)
        self.assertGreater(lf, 40.0)
        self.assertGreater(lu, 80.0)
        self.assertAlmostEqual(lb, lf + lu, places=3)  # disjoint lanes -> pure extension
        gain = idx.difference(u, f)
        self.assertEqual(set(gain), {"B_0"})


if __name__ == "__main__":
    unittest.main()
