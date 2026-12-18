"""Component/fixture behavioral tests for B4 (fixed & temporary signal) and B5 (VMS/compliance)."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/command-center/backend"), str(ROOT / "apps/urban-simulator/backend")]

from core.infrastructure import AssetRegistry, DeviceRecord, DeviceType, InfrastructureRegistry
from core.infrastructure.actuators import (
    AdvisoryBoardManager,
    DeviceCommandBus,
    FixedSignalExecutor,
)
from core.infrastructure.state import DeviceHealth
from core.optimizer.topology import OptimizerTopology
from maps.native_compiler import native


# Tiny connected 4-edge diamond network with 1 valid sequential TLS at n_mid and alternate path e_in -> e_alt -> e_out
DIAMOND_NET_XML = """<?xml version="1.0" encoding="UTF-8"?>
<net version="1.20">
  <location netOffset="0,0" convBoundary="0,0,400,200" origBoundary="0,0,400,200" projParameter="!"/>
  <edge id="e_in" from="n0" to="n1" priority="1">
    <lane id="e_in_0" index="0" speed="13.89" length="100.0" allow="passenger" shape="0,0 100,0"/>
  </edge>
  <edge id="e_main" from="n1" to="n2" priority="1">
    <lane id="e_main_0" index="0" speed="13.89" length="100.0" allow="passenger" shape="100,0 200,0"/>
  </edge>
  <edge id="e_alt1" from="n1" to="n_alt" priority="1">
    <lane id="e_alt1_0" index="0" speed="13.89" length="80.0" allow="passenger" shape="100,0 150,80"/>
  </edge>
  <edge id="e_alt2" from="n_alt" to="n2" priority="1">
    <lane id="e_alt2_0" index="0" speed="13.89" length="80.0" allow="passenger" shape="150,80 200,0"/>
  </edge>
  <edge id="e_out" from="n2" to="n3" priority="1">
    <lane id="e_out_0" index="0" speed="13.89" length="100.0" allow="passenger" shape="200,0 300,0"/>
  </edge>
  <edge id="e_cross" from="nc" to="n1" priority="1">
    <lane id="e_cross_0" index="0" speed="13.89" length="80.0" allow="passenger" shape="100,-80 100,0"/>
  </edge>
  <tlLogic id="tls_n1" type="static" programID="0" offset="0">
    <phase duration="20" state="GGrr"/>
    <phase duration="3" state="yyrr"/>
    <phase duration="20" state="rrGG"/>
    <phase duration="3" state="rryy"/>
  </tlLogic>
  <junction id="n0" type="dead_end" x="0" y="0" incLanes="" intLanes="" shape="0,0"/>
  <junction id="n1" type="traffic_light" x="100" y="0" incLanes="e_in_0 e_cross_0" intLanes="" shape="100,0"/>
  <junction id="n_alt" type="priority" x="150" y="80" incLanes="e_alt1_0" intLanes="" shape="150,80"/>
  <junction id="n2" type="priority" x="200" y="0" incLanes="e_main_0 e_alt2_0" intLanes="" shape="200,0"/>
  <junction id="n3" type="dead_end" x="300" y="0" incLanes="e_out_0" intLanes="" shape="300,0"/>
  <junction id="nc" type="dead_end" x="100" y="-80" incLanes="" intLanes="" shape="100,-80"/>
  <connection from="e_in" to="e_main" fromLane="0" toLane="0" tl="tls_n1" linkIndex="0"/>
  <connection from="e_in" to="e_alt1" fromLane="0" toLane="0" tl="tls_n1" linkIndex="1"/>
  <connection from="e_cross" to="e_main" fromLane="0" toLane="0" tl="tls_n1" linkIndex="2"/>
  <connection from="e_cross" to="e_alt1" fromLane="0" toLane="0" tl="tls_n1" linkIndex="3"/>
  <connection from="e_main" to="e_out" fromLane="0" toLane="0"/>
  <connection from="e_alt1" to="e_alt2" fromLane="0" toLane="0"/>
  <connection from="e_alt2" to="e_out" fromLane="0" toLane="0"/>
</net>
"""


class FakeTraCI:
    def __init__(self, sim_s: float = 12.0) -> None:
        self.sim_s = sim_s
        self.phase = 0
        self.spent = 10.0
        self.next_switch = sim_s + 10.0
        self.phases = [
            SimpleNamespace(state="GGrr", duration=20.0, next=()),
            SimpleNamespace(state="yyrr", duration=3.0, next=()),
            SimpleNamespace(state="rrGG", duration=20.0, next=()),
            SimpleNamespace(state="rryy", duration=3.0, next=()),
        ]
        self.routes: dict[str, tuple[list[str], int, str, float]] = {}
        self.simulation = SimpleNamespace(getTime=lambda: self.sim_s)
        tl = self
        self.trafficlight = SimpleNamespace(
            getIDList=lambda: ["tls_n1"],
            getProgram=lambda tid: "0",
            getPhase=lambda tid: tl.phase,
            getRedYellowGreenState=lambda tid: tl.phases[tl.phase].state,
            getAllProgramLogics=lambda tid: [SimpleNamespace(programID="0", type=0, phases=tl.phases)],
            getSpentDuration=lambda tid: tl.spent,
            getNextSwitch=lambda tid: tl.next_switch,
            setPhaseDuration=self._set_dur,
        )
        vc = self
        self.vehicle = SimpleNamespace(
            getIDList=lambda: list(vc.routes),
            getRoadID=lambda vid: vc.routes[vid][0][vc.routes[vid][1]],
            getLaneID=lambda vid: vc.routes[vid][2],
            getRoute=lambda vid: list(vc.routes[vid][0]),
            getRouteIndex=lambda vid: vc.routes[vid][1],
            getLanePosition=lambda vid: vc.routes[vid][3],
            setRoute=self._set_route,
        )

    def _set_dur(self, tid: str, rem: float) -> None:
        self.next_switch = self.sim_s + float(rem)

    def _set_route(self, vid: str, edges: list[str]) -> None:
        old_route, idx, lane, pos = self.routes[vid]
        self.routes[vid] = (list(old_route[:idx]) + list(edges), idx, lane, pos)


def build_fixture():
    td = tempfile.TemporaryDirectory()
    p = Path(td.name) / "diamond.net.xml"
    p.write_text(DIAMOND_NET_XML, encoding="utf-8")
    net = native.read_net(p)
    topo = OptimizerTopology(net)
    reg = InfrastructureRegistry("m-fix", "rev-1", AssetRegistry.load())
    reg.add_device(DeviceRecord("st-1", DeviceType.GUARD_STATION, "EDGE_STATION", "m-fix", (50.0, 0.0, 0.0), (0.0, 0.0, 0.0), "SUMO_LOCAL_METRIC_XYZ", "IOC", "st-1", None, "st-1", ("AGGREGATE",), "READY", "ONLINE", DeviceHealth("st-1", "ONLINE", "OK"), None, None, 0, 0.0, "fix", reg.asset_registry.resolve("GUARD_STATION"), "SIMULATED_OVERLAY", "SIMULATED_FIXED"))
    reg.add_device(DeviceRecord("sig-n1", DeviceType.FIXED_TRAFFIC_SIGNAL, "TRAFFIC_LIGHT", "m-fix", (100.0, 0.0, 0.0), (0.0, 0.0, 0.0), "SUMO_LOCAL_METRIC_XYZ", "st-1", "st-1", "st-1", "st-1", ("SIGNAL",), "READY", "ONLINE", DeviceHealth("sig-n1", "ONLINE", "OK"), None, {"native_tls_id": "tls_n1"}, 0, 0.0, "fix", reg.asset_registry.resolve("FIXED_TRAFFIC_SIGNAL"), "MAP_NATIVE_BOUND", "MAP_EXISTING", native_tls_id="tls_n1", direct_station_link=True))
    reg.add_device(DeviceRecord("tmp-sig-1", DeviceType.TEMPORARY_TRAFFIC_SIGNAL, "TEMPORARY_TRAFFIC_SIGNAL", "m-fix", (100.0, 0.0, 0.0), (0.0, 0.0, 0.0), "SUMO_LOCAL_METRIC_XYZ", "st-1", "st-1", "st-1", "st-1", ("SIGNAL_TEMPORARY",), "READY", "ONLINE", DeviceHealth("tmp-sig-1", "ONLINE", "OK"), None, None, 0, 0.0, "fix", reg.asset_registry.resolve("TEMPORARY_TRAFFIC_SIGNAL"), "SIMULATED_OVERLAY", "MOBILE", direct_station_link=True))
    reg.add_device(DeviceRecord("vms-1", DeviceType.VARIABLE_MESSAGE_SIGN, "VARIABLE_MESSAGE_SIGN", "m-fix", (40.0, 0.0, 5.0), (90.0, 0.0, 0.0), "SUMO_LOCAL_METRIC_XYZ", "st-1", "st-1", "st-1", "st-1", ("ADVISE",), "READY", "ONLINE", DeviceHealth("vms-1", "ONLINE", "OK"), None, None, 0, 0.0, "fix", reg.asset_registry.resolve("VARIABLE_MESSAGE_SIGN"), "SIMULATED_OVERLAY", "SIMULATED_FIXED", direct_station_link=True, lane_segment_refs=({"lane_id": "e_in_0", "start_m": 0.0, "end_m": 100.0},)))
    reg.add_device(DeviceRecord("dir-1", DeviceType.DIRECTIONAL_BOARD, "DIRECTIONAL_BOARD", "m-fix", (45.0, 0.0, 5.0), (90.0, 0.0, 0.0), "SUMO_LOCAL_METRIC_XYZ", "st-1", "st-1", "st-1", "st-1", ("ADVISE",), "READY", "ONLINE", DeviceHealth("dir-1", "ONLINE", "OK"), None, None, 0, 0.0, "fix", reg.asset_registry.resolve("DIRECTIONAL_BOARD"), "SIMULATED_OVERLAY", "MOBILE", direct_station_link=True, lane_segment_refs=({"lane_id": "e_in_0", "start_m": 0.0, "end_m": 100.0},)))
    return td, topo, reg


class ActuatorBehavioralTests(unittest.TestCase):
    def test_fixed_and_temporary_signal_execution_authority_expiry_and_fallback(self):
        td, topo, reg = build_fixture()
        self.addCleanup(td.cleanup)
        conn = FakeTraCI(sim_s=12.0)
        sig_exec = FixedSignalExecutor(reg, topo)
        board = AdvisoryBoardManager(reg, topo)
        bus = DeviceCommandBus(reg, sig_exec, board)

        # Unauthorized COMMAND_UAV on fixed TLS rejected
        rej = bus.submit(device_id="sig-n1", actor="cmd-1", actor_type="COMMAND_UAV", action_type="SIGNAL_EXTEND_GREEN", payload={"extension_s": 5.0}, sim_ms=12_000, conn=conn)
        self.assertEqual(rej.status, "REJECTED")
        self.assertIn("UNAUTHORIZED_ACTOR", rej.reason)

        # Expired command rejected
        exp = bus.submit(device_id="sig-n1", actor="IOC", actor_type="IOC", action_type="SIGNAL_EXTEND_GREEN", payload={"issued_sim_ms": 1_000, "expires_at_sim_ms": 5_000}, sim_ms=12_000, conn=conn)
        self.assertEqual(exp.status, "EXPIRED")

        # Valid GUARD_STATION direct command executes with TraCI readback
        ok = bus.submit(device_id="sig-n1", actor="st-1", actor_type="GUARD_STATION", action_type="SIGNAL_EXTEND_GREEN", payload={"extension_s": 6.0}, sim_ms=12_000, conn=conn)
        self.assertEqual(ok.status, "EXECUTED")
        self.assertAlmostEqual(conn.next_switch, 28.0, places=2)  # 12 + 10 + 6

        # Cooldown conflict immediately afterward
        cd = bus.submit(device_id="sig-n1", actor="IOC", actor_type="IOC", action_type="SIGNAL_EXTEND_GREEN", payload={"extension_s": 4.0}, sim_ms=13_000, conn=conn)
        self.assertEqual(cd.status, "REJECTED")
        self.assertEqual(cd.reason, "COOLDOWN_ACTIVE")

        # Temporary signal without host TLS returns UNSUPPORTED_LOCATION (no fake TLS created)
        unsup = bus.submit(device_id="tmp-sig-1", actor="st-1", actor_type="GUARD_STATION", action_type="TEMPORARY_HOLD", payload={"extension_s": 4.0}, sim_ms=25_000, conn=conn)
        self.assertEqual(unsup.status, "UNSUPPORTED_LOCATION")

        # Temporary signal with valid native host TLS leases, executes, then releases cleanly
        conn.sim_s = 25.0
        conn.next_switch = 35.0
        tok = bus.submit(device_id="tmp-sig-1", actor="st-1", actor_type="GUARD_STATION", action_type="TEMPORARY_HOLD", payload={"host_tls_id": "tls_n1", "extension_s": 5.0}, sim_ms=25_000, conn=conn)
        self.assertEqual(tok.status, "EXECUTED")
        self.assertEqual(sig_exec.active_leases.get("tls_n1"), "tmp-sig-1")
        rel = bus.submit(device_id="tmp-sig-1", actor="st-1", actor_type="GUARD_STATION", action_type="TEMPORARY_RELEASE", payload={"host_tls_id": "tls_n1"}, sim_ms=26_000, conn=conn)
        self.assertEqual(rel.status, "EXECUTED")
        self.assertNotIn("tls_n1", sig_exec.active_leases)

        # Execution failure triggers fallback
        fb = bus.submit(device_id="sig-n1", actor="IOC", actor_type="IOC", action_type="SIGNAL_EXTEND_GREEN", payload={"extension_s": 4.0, "inject_fault": "EXECUTION_FAILURE"}, sim_ms=40_000, conn=conn)
        self.assertEqual(fb.status, "FALLBACK")

    def test_vms_exposure_compliance_rho_zero_one_mid_expiry_and_route_readback(self):
        td, topo, reg = build_fixture()
        self.addCleanup(td.cleanup)

        def run_case(rho: float, vid_count: int = 20):
            conn = FakeTraCI(sim_s=5.0)
            vs = []
            for i in range(vid_count):
                vid = f"v_{i}"
                conn.routes[vid] = (["e_in", "e_main", "e_out"], 0, "e_in_0", 10.0)
                vs.append(SimpleNamespace(vehicle_id=vid, lane_id="e_in_0", type_id="passenger"))
            # Add out-of-zone vehicle and a no-alternative vehicle (destination IS e_main)
            conn.routes["v_outside"] = (["e_cross", "e_main", "e_out"], 0, "e_cross_0", 10.0)
            vs.append(SimpleNamespace(vehicle_id="v_outside", lane_id="e_cross_0", type_id="passenger"))
            conn.routes["v_no_alt"] = (["e_in", "e_main"], 0, "e_in_0", 10.0)
            vs.append(SimpleNamespace(vehicle_id="v_no_alt", lane_id="e_in_0", type_id="passenger"))

            board = AdvisoryBoardManager(reg, topo, seed=42)
            bus = DeviceCommandBus(reg, FixedSignalExecutor(reg, topo), board)
            cmd = bus.submit(
                device_id="vms-1",
                actor="IOC",
                actor_type="IOC",
                action_type="PUBLISH_ADVISORY",
                payload={
                    "message_id": f"m_{rho}",
                    "display_text": "USE ALT CORRIDOR",
                    "recommended_corridor": "NORTH_BYPASS",
                    "avoid_edges": ["e_main"],
                    "compliance_rate_rho": rho,
                    "duration_s": 20.0,
                },
                sim_ms=5_000,
                conn=conn,
            )
            self.assertEqual(cmd.status, "EXECUTED")
            evs = board.step(6_000, vs, conn)
            rerouted = [e["vehicle_id"] for e in evs if e["status"] == "REROUTED"]
            # Check OD preservation and actual route change in TraCI for every rerouted vehicle
            for rvid in rerouted:
                self.assertEqual(conn.routes[rvid][0], ["e_in", "e_alt1", "e_alt2", "e_out"])
            # Outside vehicle untouched
            self.assertEqual(conn.routes["v_outside"][0], ["e_cross", "e_main", "e_out"])
            # No-alternative vehicle untouched
            self.assertEqual(conn.routes["v_no_alt"][0], ["e_in", "e_main"])
            return evs, rerouted, board, conn, vs

        _, rr0, _, _, _ = run_case(0.0)
        self.assertEqual(len(rr0), 0)

        evs1, rr1, board1, conn1, _ = run_case(1.0)
        self.assertEqual(len(rr1), 20)
        self.assertTrue(any(e["vehicle_id"] == "v_no_alt" and e["status"] == "NO_VALID_ALTERNATIVE" for e in evs1))

        # Mid compliance rate deterministic
        _, rr_mid_a, _, _, _ = run_case(0.5)
        _, rr_mid_b, _, _, _ = run_case(0.5)
        self.assertEqual(rr_mid_a, rr_mid_b)
        self.assertTrue(0 < len(rr_mid_a) < 20)

        # Expiration stops exposing late arrivals
        conn1.routes["v_late"] = (["e_in", "e_main", "e_out"], 0, "e_in_0", 10.0)
        late_vs = [SimpleNamespace(vehicle_id="v_late", lane_id="e_in_0", type_id="passenger")]
        board1.step(30_000, late_vs, conn1)  # past expires_at_sim_ms = 25_000
        self.assertFalse(board1.messages["vms-1"].active)
        self.assertEqual(conn1.routes["v_late"][0], ["e_in", "e_main", "e_out"])

    def test_optimizer_cooldown_prevents_double_reroute_conflict(self):
        td, topo, reg = build_fixture()
        self.addCleanup(td.cleanup)
        conn = FakeTraCI(sim_s=10.0)
        conn.routes["v_busy"] = (["e_in", "e_main", "e_out"], 0, "e_in_0", 10.0)
        board = AdvisoryBoardManager(reg, topo, seed=1)
        board._route_opt()._last_reroute_s["v_busy"] = 8.0  # optimizer recently rerouted
        msg_rec = reg.get("vms-1")
        board.publish(msg_rec, {"avoid_edges": ["e_main"], "compliance_rate_rho": 1.0}, 10_000)
        evs = board.step(10_500, [SimpleNamespace(vehicle_id="v_busy", lane_id="e_in_0", type_id="passenger")], conn)
        self.assertEqual(evs[0]["status"], "REJECTED")
        self.assertEqual(evs[0]["reason"], "COOLDOWN_OR_OPTIMIZER_CONFLICT")
        self.assertEqual(conn.routes["v_busy"][0], ["e_in", "e_main", "e_out"])


if __name__ == "__main__":
    unittest.main()
