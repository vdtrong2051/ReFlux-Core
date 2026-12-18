"""Unit tests for adaptive signal control, safety interlocks, and fairness."""

from __future__ import annotations

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from core.optimizer import AdaptiveSignalOptimizer, CorridorCoordinator, OptimizerConfig, TrafficStateEstimator
from core.optimizer.coordinator import CoordinationPlan
from core.traffic.model import SignalState, VehicleState

from tests.unit.test_traffic_state_estimation import build_fixture_topology, make_snapshot


class FakeTrafficLightAPI:
    def __init__(self, phases, phase_idx=0, spent_s=10.0, sim_s=10.0):
        self.phases = phases
        self.phase_idx = phase_idx
        self.spent_s = spent_s
        self.sim_s = sim_s
        self.next_switch_s = sim_s + (phases[phase_idx].duration - spent_s)
        self.set_duration_calls = []
        self.set_ryg_calls = []

    def getAllProgramLogics(self, tls_id):
        return [SimpleNamespace(programID="0", type=0, phases=self.phases)]

    def getSpentDuration(self, tls_id):
        return self.spent_s

    def getNextSwitch(self, tls_id):
        return self.next_switch_s

    def getProgram(self, tls_id):
        return "0"

    def getPhase(self, tls_id):
        return self.phase_idx

    def getRedYellowGreenState(self, tls_id):
        return self.phases[self.phase_idx].state

    def setPhaseDuration(self, tls_id, rem_s):
        self.set_duration_calls.append((tls_id, rem_s))
        self.next_switch_s = self.sim_s + rem_s

    def setRedYellowGreenState(self, tls_id, state):
        self.set_ryg_calls.append((tls_id, state))


def make_fake_conn(phases, phase_idx=0, spent_s=10.0, sim_s=10.0):
    tl = FakeTrafficLightAPI(phases, phase_idx=phase_idx, spent_s=spent_s, sim_s=sim_s)
    return SimpleNamespace(trafficlight=tl, simulation=SimpleNamespace(getTime=lambda: sim_s))


class AdaptiveSignalControlTests(unittest.TestCase):
    def test_green_extension_and_early_switch_with_safe_successor(self):
        with tempfile.TemporaryDirectory() as td:
            topo = build_fixture_topology(Path(td))
            cfg = OptimizerConfig(
                observation_interval_s=1.0,
                local_decision_interval_s=2.0,
                supervisory_interval_s=4.0,
                min_green_s=8.0,
                max_green_s=45.0,
                signal_cooldown_s=5.0,
                pressure_switch_margin=1.5,
                downstream_block_occupancy=0.6,
            )
            est = TrafficStateEstimator(topo, cfg)
            sig_opt = AdaptiveSignalOptimizer(topo, cfg)
            empty_coord = CoordinationPlan(0.0, (), {}, {}, {})

            phases = [
                SimpleNamespace(state="GGrr", duration=30.0, next=()),
                SimpleNamespace(state="yyrr", duration=3.0, next=()),
                SimpleNamespace(state="rrGG", duration=30.0, next=()),
                SimpleNamespace(state="rryy", duration=3.0, next=()),
            ]

            # Case 1: Current phase (0: e_in -> e_mid/e_alt) has heavy queue near phase end (spent=27, rem=3) -> EXTEND_GREEN
            vehs_in = tuple(VehicleState(f"v{i}", (20.0 + i * 7, 0.0, 0.0), 90.0, 0.0, "e_in_0", "car", 4.5) for i in range(6))
            conn1 = make_fake_conn(phases, phase_idx=0, spent_s=27.0, sim_s=27.0)
            s1, snap1 = make_snapshot(27, 1000, vehs_in, (SignalState("n1", "0", 0, "GGrr"),))
            e1, _ = est.update(s1, snap1, SimpleNamespace(conn=conn1, event_engine=None))
            props1, rej1 = sig_opt.propose(e1, empty_coord, conn1)
            self.assertEqual(rej1, [])
            self.assertEqual(len(props1), 1)
            self.assertEqual(props1[0].action_type, "SIGNAL_EXTEND_GREEN")
            self.assertTrue(props1[0].validation_results["safe_successor_ok"])
            ok, code, rb = sig_opt.validate_and_execute(props1[0], conn1, 27.0)
            self.assertTrue(ok, code)
            self.assertEqual(len(conn1.trafficlight.set_duration_calls), 1)
            self.assertEqual(conn1.trafficlight.set_ryg_calls, [])

            # Case 2: Competing phase (e_cross) has heavy queue while current phase (e_in) is empty -> EARLY_SWITCH
            vehs_cross = tuple(VehicleState(f"c{i}", (100.0, -20.0, 0.0), 0.0, 0.0, "e_cross_0", "car", 4.5) for i in range(5))
            conn2 = make_fake_conn(phases, phase_idx=0, spent_s=12.0, sim_s=40.0)
            s2, snap2 = make_snapshot(40, 1000, vehs_cross, (SignalState("n1", "0", 0, "GGrr"),))
            e2, _ = est.update(s2, snap2, SimpleNamespace(conn=conn2, event_engine=None))
            props2, _ = sig_opt.propose(e2, empty_coord, conn2)
            self.assertEqual(len(props2), 1)
            self.assertEqual(props2[0].action_type, "SIGNAL_EARLY_SWITCH")
            self.assertEqual(props2[0].clearance_phases, (1,))
            self.assertEqual(props2[0].next_green_phase, 2)

    def test_rejects_unsafe_signal_plan_without_clearance(self):
        with tempfile.TemporaryDirectory() as td:
            topo = build_fixture_topology(Path(td))
            cfg = OptimizerConfig(observation_interval_s=1.0, local_decision_interval_s=2.0, supervisory_interval_s=4.0)
            est = TrafficStateEstimator(topo, cfg)
            sig_opt = AdaptiveSignalOptimizer(topo, cfg)
            empty_coord = CoordinationPlan(0.0, (), {}, {}, {})

            # Unsafe program missing yellow clearance between GGrr and rrGG
            bad_phases = [
                SimpleNamespace(state="GGrr", duration=30.0, next=()),
                SimpleNamespace(state="rrGG", duration=30.0, next=()),
            ]
            conn = make_fake_conn(bad_phases, phase_idx=0, spent_s=15.0, sim_s=15.0)
            s0, snap0 = make_snapshot(15, 1000, (), (SignalState("n1", "0", 0, "GGrr"),))
            e0, _ = est.update(s0, snap0, SimpleNamespace(conn=conn, event_engine=None))
            props, rej = sig_opt.propose(e0, empty_coord, conn)
            self.assertEqual(props, [])
            self.assertTrue(any("SAFE_SUCCESSOR_REJECTED" in r["reason"] for r in rej))


if __name__ == "__main__":
    unittest.main()
