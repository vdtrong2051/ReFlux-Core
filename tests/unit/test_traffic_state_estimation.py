"""Unit tests for traffic state estimation, measurement units, and freshness."""

from __future__ import annotations

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from core.optimizer import MEASUREMENT_DEFINITIONS, OptimizerConfig, OptimizerTopology, TrafficStateEstimator
from core.traffic.model import EngineState, SignalState, Snapshot, VehicleState
from shared.foundation.session import SessionContext

FIXTURE_NET = """<net version="1.20">
    <location netOffset="0.00,0.00" convBoundary="0.00,0.00,400.00,200.00" origBoundary="0.0,0.0,1.0,1.0" projParameter="+proj=utm +zone=48 +datum=WGS84 +units=m +no_defs"/>
    <edge id="e_in" from="n0" to="n1" priority="1">
        <lane id="e_in_0" index="0" speed="13.89" length="100.00" shape="0.00,0.00 100.00,0.00"/>
        <lane id="e_in_1" index="1" speed="13.89" length="100.00" shape="0.00,3.20 100.00,3.20"/>
    </edge>
    <edge id="e_mid" from="n1" to="n2" priority="1">
        <lane id="e_mid_0" index="0" speed="13.89" length="100.00" shape="100.00,0.00 200.00,0.00"/>
    </edge>
    <edge id="e_alt" from="n1" to="n2" priority="1">
        <lane id="e_alt_0" index="0" speed="13.89" length="120.00" shape="100.00,0.00 150.00,50.00 200.00,0.00"/>
    </edge>
    <edge id="e_cross" from="n3" to="n1" priority="1">
        <lane id="e_cross_0" index="0" speed="13.89" length="100.00" shape="100.00,-100.00 100.00,0.00"/>
    </edge>
    <edge id="e_out" from="n2" to="n4" priority="1">
        <lane id="e_out_0" index="0" speed="13.89" length="100.00" shape="200.00,0.00 300.00,0.00"/>
    </edge>
    <tlLogic id="n1" type="static" programID="0" offset="0">
        <phase duration="30" state="GGrr"/>
        <phase duration="3" state="yyrr"/>
        <phase duration="30" state="rrGG"/>
        <phase duration="3" state="rryy"/>
    </tlLogic>
    <connection from="e_in" to="e_mid" fromLane="0" toLane="0" tl="n1" linkIndex="0"/>
    <connection from="e_in" to="e_alt" fromLane="1" toLane="0" tl="n1" linkIndex="1"/>
    <connection from="e_cross" to="e_mid" fromLane="0" toLane="0" tl="n1" linkIndex="2"/>
    <connection from="e_cross" to="e_alt" fromLane="0" toLane="0" tl="n1" linkIndex="3"/>
    <connection from="e_mid" to="e_out" fromLane="0" toLane="0"/>
    <connection from="e_alt" to="e_out" fromLane="0" toLane="0"/>
</net>
"""


def build_fixture_topology(tmpdir: Path) -> OptimizerTopology:
    net_path = tmpdir / "network.net.xml"
    net_path.write_text(FIXTURE_NET, encoding="utf-8")
    return OptimizerTopology.from_files(net_path)


def make_snapshot(tick: int, step_ms: int, vehicles: tuple[VehicleState, ...], signals: tuple[SignalState, ...], unavailable: tuple[str, ...] = ()) -> tuple[dict, Snapshot]:
    ctx = SessionContext(
        run_id="run-1",
        map_id="fixture",
        map_revision="v1",
        tick=tick,
        step_ms=step_ms,
    )
    session = {"tick": tick, "step_ms": step_ms, "simulation_ms": tick * step_ms, "run_id": "run-1"}
    snap = Snapshot(
        session=ctx,
        engine=EngineState(
            simulation_ms=tick * step_ms,
            vehicles=vehicles,
            signals=signals,
            unavailable=unavailable,
            min_expected=len(vehicles) + len(unavailable),
        ),
    )
    return session, snap


class TrafficStateEstimationTests(unittest.TestCase):
    def test_measurement_definitions_and_cadence_sampling(self):
        with tempfile.TemporaryDirectory() as td:
            topo = build_fixture_topology(Path(td))
            cfg = OptimizerConfig(observation_interval_s=2.0, local_decision_interval_s=4.0, supervisory_interval_s=8.0, max_observation_age_s=4.0)
            est = TrafficStateEstimator(topo, cfg)

            v1 = VehicleState("v1", (10.0, 0.0, 0.0), 90.0, 10.0, "e_in_0", "car", 4.5)
            v2 = VehicleState("v2", (20.0, 0.0, 0.0), 90.0, 0.0, "e_in_0", "car", 4.5)
            sig = SignalState("n1", "0", 0, "GGrr")

            # Tick 0 (t=0.0s): sampled
            s0, snap0 = make_snapshot(0, 500, (v1, v2), (sig,))
            res0, sampled0 = est.update(s0, snap0)
            self.assertTrue(sampled0)
            self.assertEqual(res0.status, "AVAILABLE")
            self.assertTrue(res0.is_fresh)
            self.assertIn("speed_mps", MEASUREMENT_DEFINITIONS)
            self.assertIsNone(res0.lanes["e_in_0"].flow_veh_per_h)
            self.assertEqual(res0.edges["e_in"].vehicle_count, 2)
            self.assertEqual(res0.edges["e_in"].halting_count, 1)
            self.assertAlmostEqual(res0.edges["e_in"].speed_mps, 5.0, places=3)
            # Empty lane must report speed_mps=None (never zero-imputed)
            self.assertIsNone(res0.edges["e_mid"].speed_mps)
            self.assertEqual(res0.edges["e_mid"].vehicle_count, 0)

            # Tick 2 (t=1.0s): off-cadence, skipped without full scan
            s1, snap1 = make_snapshot(2, 500, (v1, v2), (sig,))
            res1, sampled1 = est.update(s1, snap1)
            self.assertFalse(sampled1)
            self.assertEqual(res1.sample_tick, 0)
            self.assertAlmostEqual(res1.age_s, 1.0, places=3)

            # Tick 4 (t=2.0s): new vehicle v3 enters e_in_0 -> flow = 1 * 3600 / 2.0 = 1800 veh/h
            v3 = VehicleState("v3", (5.0, 0.0, 0.0), 90.0, 12.0, "e_in_0", "car", 4.5)
            s2, snap2 = make_snapshot(4, 500, (v1, v2, v3), (sig,))
            res2, sampled2 = est.update(s2, snap2)
            self.assertTrue(sampled2)
            self.assertAlmostEqual(res2.lanes["e_in_0"].flow_veh_per_h, 1800.0, places=1)

    def test_unavailable_and_stale_handling_plus_scheduled_event(self):
        with tempfile.TemporaryDirectory() as td:
            topo = build_fixture_topology(Path(td))
            cfg = OptimizerConfig(observation_interval_s=2.0, local_decision_interval_s=4.0, supervisory_interval_s=8.0, max_observation_age_s=3.0)
            est = TrafficStateEstimator(topo, cfg)

            sig = SignalState("n1", "0", 0, "GGrr")
            s0, snap0 = make_snapshot(0, 1000, (), (sig,))
            fake_event = SimpleNamespace(
                arm="event",
                phase="ACTIVE",
                plan={"case": "construction", "actions": [{"kind": "speed_cap", "lane_id": "e_mid_0", "speed_mps": 3.0}]},
            )
            fake_engine = SimpleNamespace(event_engine=fake_event, conn=None)
            res0, _ = est.update(s0, snap0, fake_engine)
            self.assertEqual(res0.edges["e_mid"].active_restriction.speed_cap_mps, 3.0)
            self.assertEqual(res0.edges["e_mid"].active_restriction.source, "SCHEDULED_SCENARIO_EVENT")

            # Advance clock without new sample beyond max_observation_age_s -> STALE
            s_late, snap_late = make_snapshot(5, 1000, (), (sig,))
            # Force off-cadence staleness via injected fault and natural unavailable
            res_missing, _ = est.update(s_late, snap_late, injected_fault="MISSING_OBSERVATION")
            self.assertEqual(res_missing.status, "UNAVAILABLE")
            self.assertFalse(res_missing.is_fresh)

            s_unavail, snap_unavail = make_snapshot(6, 1000, (), (sig,), unavailable=("v1",))
            res_unavail, _ = est.update(s_unavail, snap_unavail)
            self.assertEqual(res_unavail.status, "UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
