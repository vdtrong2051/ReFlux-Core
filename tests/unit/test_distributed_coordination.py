"""Unit tests for OC-05C hierarchical distributed resource coordination."""

from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/command-center/backend"), str(ROOT / "apps/urban-simulator/backend")]

from core.infrastructure import (
    AssetRegistry,
    CoordinationConfig,
    DeviceRecord,
    DeviceType,
    InfrastructureRegistry,
    InfrastructureRuntime,
    UavSpecs,
    UavState,
)
from core.infrastructure.actuators import DeviceCommandBus
from core.infrastructure.contracts import DeviceAuthorityPolicy
from core.infrastructure.coordination import ClusterStationBinder, MissionRequest
from core.infrastructure.state import DeviceHealth
from core.optimizer.config import OptimizerConfig, OptimizerMode
from core.optimizer.detector import CongestionState, DetectionRecord, DetectionSource


def _dev(did, dtype, sub, st_id, parent_id, pos, *, role=None, cap=None, obs=None, tls=None, lane_refs=()):
    ar = AssetRegistry.load()
    return DeviceRecord(
        device_id=did,
        device_type=dtype,
        legacy_subtype=sub,
        map_key="m-coord",
        position_xyz_m=pos,
        orientation_deg=(0.0, 0.0, 0.0),
        coordinate_reference="SUMO_LOCAL_METRIC_XYZ",
        authority_owner=st_id or "IOC",
        parent_station_id=st_id,
        parent_device_id=parent_id,
        cluster_id=st_id,
        capabilities=cap or (),
        operational_state="READY",
        connectivity_state="ONLINE",
        health=DeviceHealth(did, "ONLINE", "OK"),
        observation_capability=obs,
        execution_capability={"native_tls_id": tls} if tls else None,
        timestamp_sim_ms=None,
        freshness_s=None,
        config_ref="coord-fixture",
        asset_ref=ar.resolve(dtype.value),
        provenance="SIMULATED_OVERLAY",
        deployment_category="SIMULATED_FIXED" if dtype != DeviceType.MEMBER_UAV else "MOBILE",
        native_tls_id=tls,
        direct_station_link=(dtype in (DeviceType.FIXED_CAMERA, DeviceType.FIXED_TRAFFIC_SIGNAL, DeviceType.VARIABLE_MESSAGE_SIGN)),
        lane_segment_refs=lane_refs,
        metadata={"uav_role": role} if role else ({} if obs is None or "owner_uav_id" not in obs else {"owner_uav_id": obs["owner_uav_id"]}),
    )


def build_coord_runtime(*, scouts_st1: int = 2, scouts_st2: int = 1, cfg: CoordinationConfig | None = None):
    reg = InfrastructureRegistry("m-coord", "rev-1", AssetRegistry.load())
    reg.add_device(_dev("ioc-1", DeviceType.IOC, "IOC", None, None, (0.0, 0.0, 0.0), cap=("GOVERN",)))
    reg.add_device(_dev("st-1", DeviceType.GUARD_STATION, "EDGE_STATION", "st-1", "ioc-1", (0.0, 0.0, 0.0), cap=("ALLOCATE",)))
    reg.add_device(_dev("st-2", DeviceType.GUARD_STATION, "EDGE_STATION", "st-2", "ioc-1", (400.0, 0.0, 0.0), cap=("ALLOCATE",)))
    reg.add_device(_dev("st-1-cmd", DeviceType.COMMAND_UAV, "COMMAND_UAV", "st-1", "st-1", (0.0, 0.0, 0.0), role="COMMAND", cap=("COMMAND", "OBSERVE")))
    reg.add_device(_dev("st-1-tls", DeviceType.FIXED_TRAFFIC_SIGNAL, "TRAFFIC_LIGHT", "st-1", "st-1", (20.0, 0.0, 0.0), cap=("SIGNAL",), tls="tls_1"))
    # cam-covered covers edge E_COVERED near (0, 30, 0); E_BLIND at (150, 0, 0) has no fixed camera
    reg.add_device(
        _dev(
            "cam-covered",
            DeviceType.FIXED_CAMERA,
            "CCTV_CAMERA",
            "st-1",
            "st-1",
            (0.0, 0.0, 6.0),
            cap=("OBSERVE",),
            obs={"fov_h_deg": 90.0, "range_m": 60.0, "sample_period_ms": 1000},
            lane_refs=({"lane_id": "E_COVERED_0", "start_m": 0.0, "end_m": 50.0},),
        )
    )
    for sid, n, x in (("st-1", scouts_st1, 0.0), ("st-2", scouts_st2, 400.0)):
        for i in range(1, n + 1):
            uid = f"{sid}-scout-{i}"
            reg.add_device(_dev(uid, DeviceType.MEMBER_UAV, "SCOUT_UAV", sid, sid, (x, 0.0, 0.0), role="SCOUT", cap=("OBSERVE",)))
            reg.add_device(_dev(f"{uid}-cam", DeviceType.UAV_CAMERA, "SIMULATED_UAV_CAMERA", sid, uid, (x, 0.0, 0.0), cap=("OBSERVE",), obs={"fov_h_deg": 90.0, "range_m": 120.0, "sample_period_ms": 1000, "owner_uav_id": uid}))

    shapes = {
        "E_COVERED_0": [(0.0, 20.0, 0.0), (0.0, 40.0, 0.0)],
        "E_BLIND_0": [(140.0, 0.0, 0.0), (160.0, 0.0, 0.0)],
        "E_BLIND_B_0": [(180.0, 0.0, 0.0), (190.0, 0.0, 0.0)],
        "E_BLIND2_0": [(200.0, 0.0, 0.0), (220.0, 0.0, 0.0)],
    }
    cluster_topo = SimpleNamespace(
        membership={
            "E_COVERED_0": "cluster-001-01",
            "E_BLIND_0": "cluster-001-01",
            "E_BLIND_B_0": "cluster-001-01",
            "E_BLIND2_0": "cluster-001-02",
        },
        station_mapping=[
            {"station_id": "st-1", "cluster_id": "cluster-001-01", "service_lane_count": 3},
            {"station_id": "st-2", "cluster_id": "cluster-001-02", "service_lane_count": 1},
        ],
    )
    fast_specs = UavSpecs(cruise_speed_mps=50.0, vertical_speed_mps=20.0, cruise_altitude_m=40.0, min_mission_hold_s=4.0)
    rt = InfrastructureRuntime(
        reg,
        step_ms=500,
        cluster_topology=cluster_topo,
        lane_shapes=shapes,
        uav_specs=fast_specs,
        coordination_config=cfg or CoordinationConfig(local_decision_interval_s=5.0, supervisory_interval_s=30.0, uav_loiter_s=4.0),
    )
    rt.bind_run("run-coord-1", 0)
    return rt


def det(edge_id: str, state: CongestionState = CongestionState.SEVERE_CONGESTION, sim_s: float = 5.0):
    return DetectionRecord(
        detection_id=f"det-{edge_id}",
        location={"edge_id": edge_id, "corridor_id": "corridor-001"},
        timestamp_s=sim_s,
        state=state,
        severity=4,
        source=DetectionSource.INDEPENDENT_OBSERVATION,
        persistence_count=2,
        supporting_measurements={"speed_ratio": 0.2, "occupancy": 0.8},
    )


def veh(vid, x, y, lane="E_BLIND_0", z=0.0):
    return SimpleNamespace(vehicle_id=vid, position_sumo=(x, y, z), heading_deg=90.0, speed_mps=3.0, lane_id=lane, type_id="car", length_m=4.5)


def fake_opt(mode: OptimizerMode, detections=()):
    return SimpleNamespace(
        mode=mode,
        detector=SimpleNamespace(active_detections=lambda: list(detections)),
        estimator=SimpleNamespace(_latest=None),
        signal_opt=SimpleNamespace(config=OptimizerConfig(), _last_action_s={}),
    )


class DistributedCoordinationTests(unittest.TestCase):
    def test_feedback_retention_and_request_specific_retrieval(self):
        rt = build_coord_runtime()
        coordinator = rt.coordinator
        uav = rt.station_manager.uavs["st-1-scout-1"]
        uav.camera_id = "st-1-cam-1"
        uav.state = UavState.ON_MISSION
        uav.mission_id = "mis-creq-00001"
        station = rt.station_manager.stations["st-1"]
        station.active_missions["mis-creq-00001"] = uav.uav_id

        req = MissionRequest(
            request_id="creq-00001",
            request_key="OBSERVE:test",
            kind="OBSERVE_CONGESTION",
            priority=70,
            cluster_id="cluster-001-01",
            responsible_station_id="st-1",
            target_edge_id="E_BLIND",
            target_device_id=None,
            target_xyz_m=(150.0, 0.0, 0.0),
            required_role="SCOUT",
            input_provenance="SENSOR_OBSERVATION_GAP",
            created_sim_ms=1000,
            status="DISPATCHED",
            assigned_uav_id=uav.uav_id,
            assigned_station_id="st-1",
            mission_id="mis-creq-00001",
        )
        coordinator._register_req(req)
        coordinator._active_by_key[req.request_key] = req.request_id

        packets = [
            {
                "status": "AVAILABLE",
                "sample_sim_ms": 2000,
                "observation_class": "UAV_SENSOR_OBSERVATION",
                "measurement": {
                    "vehicle_count": 3,
                    "mean_speed_mps": 12.5,
                    "queue_estimate_m": 8.0,
                },
            },
            {"status": "UNAVAILABLE", "observation_class": "UNAVAILABLE_OBSERVATION"},
        ]
        class ObsEngine:
            def read(self, camera_id, sim_ms):
                return packets.pop(0)

        coordinator._reconcile_active_missions(2000, ObsEngine())
        accepted = coordinator.get_request("creq-00001")
        self.assertEqual(accepted["uav_feedback"]["observation_class"], "UAV_SENSOR_OBSERVATION")
        self.assertEqual(coordinator.get_request_by_mission("mis-creq-00001")["uav_feedback"]["vehicle_count"], 3)

        station.active_missions.clear()
        uav.mission_id = None
        uav.state = UavState.RETURNING
        coordinator._reconcile_active_missions(3000, ObsEngine())
        completed = coordinator.get_request("creq-00001")
        self.assertEqual(completed["status"], "COMPLETED")
        self.assertEqual(completed["uav_feedback"]["vehicle_count"], 3)

        for i in range(2, 220):
            extra = MissionRequest(
                request_id=f"creq-{i:05d}",
                request_key=f"OBSERVE:bulk-{i}",
                kind="OBSERVE_CONGESTION",
                priority=50,
                cluster_id="cluster-001-01",
                responsible_station_id="st-1",
                target_edge_id=f"E_BULK_{i}",
                target_device_id=None,
                target_xyz_m=(0.0, 0.0, 0.0),
                required_role="SCOUT",
                input_provenance="SUMO_GROUND_TRUTH_DETECTION",
                created_sim_ms=i,
                status="UNAVAILABLE",
            )
            coordinator._register_req(extra)
        status = coordinator.status()
        self.assertLessEqual(len(status["recent_requests"]), 15)
        self.assertEqual(coordinator.get_request("creq-00001")["request_id"], "creq-00001")
        self.assertEqual(coordinator.get_request_by_mission("mis-creq-00001")["mission_id"], "mis-creq-00001")

    def test_cluster_station_mapping_keeps_distinct_namespaces(self):
        rt = build_coord_runtime()
        binder = rt.cluster_binder
        self.assertEqual(binder.cluster_for_edge("E_BLIND"), "cluster-001-01")
        self.assertEqual(binder.ordered_stations("cluster-001-01")[0], "st-1")
        self.assertEqual(binder.ordered_stations("cluster-001-02")[0], "st-2")
        for row in binder.relation_rows:
            self.assertNotEqual(row["cluster_id"], row["station_id"])
        # Direct fixed link authority check: COMMAND_UAV cannot command fixed TLS
        tls_rec = rt.registry.get("st-1-tls")
        self.assertTrue(DeviceAuthorityPolicy.can_command("GUARD_STATION", tls_rec))
        self.assertFalse(DeviceAuthorityPolicy.can_command("COMMAND_UAV", tls_rec))

    def test_prefers_healthy_fixed_camera_and_dispatches_on_blind_or_offline_gap(self):
        rt = build_coord_runtime()
        # 1. Edge covered by healthy fixed camera does not dispatch UAV
        opt = fake_opt(OptimizerMode.AUTOMATIC, [det("E_COVERED")])
        snap = SimpleNamespace(engine=SimpleNamespace(vehicles=[veh("v1", 0.0, 30.0, "E_COVERED_0")]))
        rt.step({"tick": 1, "simulation_ms": 1000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=opt)
        st = rt.coordination_status()
        self.assertEqual(st["active_missions_count"], 0)
        self.assertEqual(st["request_counts"].get("SKIPPED_COVERED"), 1)

        # 2. Fixed camera goes OFFLINE -> coverage gap triggers UAV dispatch (provenance = SENSOR_OBSERVATION_GAP)
        rt.set_sensor_fault("cam-covered", "OFFLINE")
        rt.step({"tick": 12, "simulation_ms": 6000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=opt)
        st2 = rt.coordination_status()
        self.assertEqual(st2["active_missions_count"], 1)
        disp = next(r for r in st2["recent_requests"] if r["status"] == "DISPATCHED")
        self.assertEqual(disp["input_provenance"], "SENSOR_OBSERVATION_GAP")
        self.assertEqual(disp["assigned_uav_id"], "st-1-scout-1")

    def test_deterministic_allocation_dedup_energy_and_unavailable_when_exhausted(self):
        rt = build_coord_runtime(scouts_st1=1, scouts_st2=0)
        opt = fake_opt(OptimizerMode.AUTOMATIC, [det("E_BLIND"), det("E_BLIND2")])
        snap = SimpleNamespace(engine=SimpleNamespace(vehicles=[veh("v1", 150.0, 0.0), veh("v2", 210.0, 0.0, "E_BLIND2_0")]))
        rt.step({"tick": 1, "simulation_ms": 1000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=opt)
        st = rt.coordination_status()
        # Only 1 scout exists: E_BLIND allocated (alphabetical tie on same severity), E_BLIND2 explicitly UNAVAILABLE
        self.assertEqual(st["active_missions_count"], 1)
        self.assertEqual(st["request_counts"].get("UNAVAILABLE"), 1)
        # Re-stepping does not duplicate the active E_BLIND mission
        rt.step({"tick": 12, "simulation_ms": 6000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=opt)
        self.assertEqual(rt.coordination_status()["active_missions_count"], 1)

        # Low battery unit refuses mission
        rt2 = build_coord_runtime(scouts_st1=1, scouts_st2=0)
        rt2.station_manager.uavs["st-1-scout-1"].battery_pct = 15.0
        rt2.step({"tick": 1, "simulation_ms": 1000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=opt)
        self.assertEqual(rt2.coordination_status()["active_missions_count"], 0)
        self.assertEqual(rt2.coordination_status()["request_counts"].get("UNAVAILABLE"), 2)

    def test_elasticity_scale_up_and_hibernate_with_hysteresis(self):
        cfg = CoordinationConfig(
            local_decision_interval_s=5.0,
            supervisory_interval_s=30.0,
            scale_cooldown_s=5.0,
            scale_up_persistence=2,
            scale_down_persistence=2,
            min_active_scouts_per_station=1,
            max_active_scouts_per_station=2,
        )
        rt = build_coord_runtime(scouts_st1=2, scouts_st2=0, cfg=cfg)
        # Excess 2nd scout starts hibernated in IDLE
        self.assertEqual(rt.station_manager.uavs["st-1-scout-2"].state, UavState.IDLE)

        # Sustain demand > cap on st-1 for 2 local cycles (5s intervals)
        opt = fake_opt(OptimizerMode.AUTOMATIC, [det("E_BLIND"), det("E_BLIND_B")])
        snap = SimpleNamespace(engine=SimpleNamespace(vehicles=[]))
        rt.step({"tick": 10, "simulation_ms": 5000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=opt)
        rt.step({"tick": 20, "simulation_ms": 10000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=opt)
        self.assertEqual(rt.coordination_status()["active_fleet_caps"]["st-1"], 2)
        self.assertEqual(rt.station_manager.uavs["st-1-scout-2"].state, UavState.READY)

        # Clear missions & detections, wait cooldown + 2 low cycles -> scales down back to IDLE
        u1 = rt.station_manager.uavs["st-1-scout-1"]
        u1.position_xyz_m = (0.0, 0.0, 0.0)
        u1.state = UavState.READY
        u1.mission_id = None
        rt.station_manager.stations["st-1"].active_missions.clear()
        opt_clear = fake_opt(OptimizerMode.AUTOMATIC, [])
        rt.step({"tick": 32, "simulation_ms": 16000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=opt_clear)
        rt.step({"tick": 42, "simulation_ms": 21000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=opt_clear)
        self.assertEqual(rt.coordination_status()["active_fleet_caps"]["st-1"], 1)
        self.assertEqual(rt.station_manager.uavs["st-1-scout-2"].state, UavState.IDLE)

    def test_failures_recovery_handover_and_modes(self):
        rt = build_coord_runtime(scouts_st1=1, scouts_st2=1)
        opt = fake_opt(OptimizerMode.AUTOMATIC, [det("E_BLIND")])
        snap = SimpleNamespace(engine=SimpleNamespace(vehicles=[veh("v1", 150.0, 0.0)]))

        # 1. Command UAV goes OFFLINE -> station switches cleanly to direct supervision, member UAV still flies
        rt.station_manager.set_uav_connectivity("st-1-cmd", "OFFLINE")
        # 2. IOC unavailable -> local operation continues without crash
        rt.coordinator.set_ioc_available(False, 1000, "WAN_OUTAGE")
        rt.step({"tick": 2, "simulation_ms": 1000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=opt)
        st = rt.coordination_status()
        self.assertEqual(st["station_command_modes"]["st-1"], "LOCAL_DIRECT_STATION_NO_IOC")
        self.assertEqual(st["active_missions_count"], 1)
        self.assertEqual(st["recent_requests"][0]["assigned_station_id"], "st-1")

        # 3. Restore IOC, then fail st-1 -> 30s supervisory cadence performs atomic mission handover to st-2
        rt.coordinator.set_ioc_available(True, 5000, "RESTORED")
        rt.coordinator.set_station_available("st-1", False, 5000, "POWER_OUT")
        rt.step({"tick": 62, "simulation_ms": 31000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=opt)
        st_ho = rt.coordination_status()
        self.assertEqual(len(rt.station_manager.stations["st-1"].active_missions), 0)
        self.assertEqual(len(rt.station_manager.stations["st-2"].active_missions), 1)
        self.assertTrue(any(e["kind"] == "SUPERVISORY_HANDOVER" for e in st_ho["recent_events"]))
        # Reconnecting st-1 does not duplicate the already active mission
        rt.coordinator.set_station_available("st-1", True, 32000, "BACK")
        rt.step({"tick": 72, "simulation_ms": 36000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=opt)
        self.assertEqual(rt.coordination_status()["active_missions_count"], 1)

        # 4. Modes: DISABLED / OBSERVE do not auto-dispatch; MANUAL queues PROPOSAL until approved
        for mode, exp_status, exp_active in (
            (OptimizerMode.DISABLED, None, 0),
            (OptimizerMode.OBSERVE, "OBSERVE_ONLY", 0),
            (OptimizerMode.MANUAL, "PROPOSED", 0),
        ):
            rt_m = build_coord_runtime(scouts_st1=1, scouts_st2=0)
            rt_m.step({"tick": 2, "simulation_ms": 1000, "run_id": "run-coord-1", "seed": 1}, snap, optimizer=fake_opt(mode, [det("E_BLIND")]))
            stm = rt_m.coordination_status()
            self.assertEqual(stm["active_missions_count"], exp_active)
            if exp_status:
                self.assertEqual(stm["recent_requests"][0]["status"], exp_status)
            if mode == OptimizerMode.MANUAL:
                pid = stm["pending_manual_proposals"][0]["request_id"]
                res = rt_m.coordinator.approve_proposal(pid, "ioc")
                self.assertEqual(res["status"], "DISPATCHED")
                self.assertEqual(rt_m.coordination_status()["active_missions_count"], 1)

    def test_failed_actuator_fallback_and_clock_isolation(self):
        rt = build_coord_runtime(scouts_st1=1, scouts_st2=0)
        # 1. COMMAND_UAV blocked from direct fixed TLS control
        cmd_unauth = rt.submit_command(
            device_id="st-1-tls",
            actor="st-1-cmd",
            actor_type="COMMAND_UAV",
            action_type="SIGNAL_EXTEND_GREEN",
            payload={"extension_s": 5.0},
            ttl_ms=5000,
        )
        self.assertEqual(cmd_unauth["status"], "REJECTED")
        self.assertIn("UNAUTHORIZED_ACTOR", cmd_unauth["reason"])

        # 2. Failed/offline actuator is rejected cleanly, and failing TraCI triggers fallback without crashing coordination
        rt.registry.get("st-1-tls").connectivity_state = "OFFLINE"
        cmd_offline = rt.submit_command(
            device_id="st-1-tls",
            actor="st-1",
            actor_type="GUARD_STATION",
            action_type="SIGNAL_EXTEND_GREEN",
            payload={"extension_s": 5.0},
            ttl_ms=5000,
        )
        self.assertEqual(cmd_offline["status"], "REJECTED")
        self.assertEqual(cmd_offline["reason"], "DEVICE_OFFLINE")

        # Restore connectivity and inject TraCI execution failure -> safe fallback
        rt.registry.get("st-1-tls").connectivity_state = "ONLINE"
        opt_sig = fake_opt(OptimizerMode.AUTOMATIC, [])
        rt.attach_optimizer(opt_sig)
        bad_conn = SimpleNamespace(
            trafficlight=SimpleNamespace(getIDList=lambda: ["tls_1"], getProgram=lambda _id: (_ for _ in ()).throw(RuntimeError("traci_err"))),
            simulation=SimpleNamespace(getTime=lambda: 1.0),
        )
        cmd_fail = rt.submit_command(
            device_id="st-1-tls",
            actor="st-1",
            actor_type="GUARD_STATION",
            action_type="SIGNAL_EXTEND_GREEN",
            payload={"extension_s": 5.0},
            conn=bad_conn,
            ttl_ms=5000,
        )
        self.assertIn(cmd_fail["status"], ("REJECTED", "FAILED", "FALLBACK"))

        # 3. Single simulation clock & TrafficStateEstimator provenance isolation
        opt = fake_opt(OptimizerMode.AUTOMATIC, [det("E_BLIND")])
        snap = SimpleNamespace(engine=SimpleNamespace(vehicles=[veh("v1", 150.0, 0.0)]))
        rt.step_observe({"tick": 2, "simulation_ms": 1000, "run_id": "run-coord-1", "seed": 1}, snap)
        coord_out = rt.step_coordinate({"tick": 2, "simulation_ms": 1000, "run_id": "run-coord-1", "seed": 1}, optimizer=opt)
        self.assertEqual(coord_out["simulation_ms"], 1000)
        self.assertIsNone(opt.estimator._latest)  # Estimator state never overwritten by camera observation
        with self.assertRaises(ValueError):
            rt.step_coordinate({"tick": 1, "simulation_ms": 500, "run_id": "run-coord-1", "seed": 1}, optimizer=opt)


if __name__ == "__main__":
    unittest.main()
