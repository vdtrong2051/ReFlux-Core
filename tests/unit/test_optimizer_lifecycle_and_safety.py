"""Unit tests for optimizer decision lifecycle, mode governance, and fault safety."""

from __future__ import annotations

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from core.optimizer import OptimizerConfig, OptimizerMode, TrafficOptimizerEngine
from core.traffic.model import SignalState, VehicleState

from tests.unit.test_adaptive_signal_control import FakeTrafficLightAPI
from tests.unit.test_traffic_state_estimation import build_fixture_topology, make_snapshot


class LifecycleAndSafetyTests(unittest.TestCase):
    def _setup_engine(self, tmpdir: Path, mode: OptimizerMode):
        topo = build_fixture_topology(tmpdir)
        cfg = OptimizerConfig(
            mode=mode,
            observation_interval_s=1.0,
            local_decision_interval_s=2.0,
            supervisory_interval_s=4.0,
            decision_ttl_s=5.0,
            min_green_s=8.0,
            max_green_s=45.0,
            entry_persistence_samples=1,
            halting_threshold=2,
        )
        eng = TrafficOptimizerEngine(topo, cfg)
        eng.bind_run("run-1")
        return eng

    def _busy_conn(self, spent_s=27.0, sim_s=27.0):
        phases = [
            SimpleNamespace(state="GGrr", duration=30.0, next=()),
            SimpleNamespace(state="yyrr", duration=3.0, next=()),
            SimpleNamespace(state="rrGG", duration=30.0, next=()),
            SimpleNamespace(state="rryy", duration=3.0, next=()),
        ]
        tl = FakeTrafficLightAPI(phases, phase_idx=0, spent_s=spent_s, sim_s=sim_s)
        return SimpleNamespace(
            trafficlight=tl,
            simulation=SimpleNamespace(getTime=lambda: sim_s),
            vehicle=SimpleNamespace(getIDList=lambda: []),
        )

    def test_observe_manual_and_automatic_modes(self):
        with tempfile.TemporaryDirectory() as td:
            vehs = tuple(VehicleState(f"v{i}", (20.0 + i * 7, 0.0, 0.0), 90.0, 0.0, "e_in_0", "car", 4.5) for i in range(6))
            sig = SignalState("n1", "0", 0, "GGrr")

            # 1. OBSERVE: generates proposal, zero TraCI side effects, cannot approve
            obs_eng = self._setup_engine(Path(td), OptimizerMode.OBSERVE)
            conn1 = self._busy_conn(27.0, 27.0)
            s0, snap0 = make_snapshot(27, 1000, vehs, (sig,))
            st_obs = obs_eng.step(s0, snap0, SimpleNamespace(conn=conn1, event_engine=None))
            self.assertEqual(st_obs["counters"]["proposals"], 1)
            self.assertEqual(st_obs["counters"]["executed"], 0)
            self.assertEqual(conn1.trafficlight.set_duration_calls, [])
            did = st_obs["pending_proposals"][0]["decision_id"]
            with self.assertRaises(ValueError):
                obs_eng.approve_decision(did, "ioc")

            # 2. MANUAL: proposes, waits for approval, executes only after approve; rejects reject_decision
            man_eng = self._setup_engine(Path(td), OptimizerMode.MANUAL)
            conn2 = self._busy_conn(27.0, 27.0)
            st_man = man_eng.step(s0, snap0, SimpleNamespace(conn=conn2, event_engine=None))
            self.assertEqual(st_man["counters"]["executed"], 0)
            did2 = st_man["pending_proposals"][0]["decision_id"]
            approved = man_eng.approve_decision(did2, "ioc", simulation_s=28.0, conn=conn2)
            self.assertEqual(approved["approval_state"], "APPROVED")
            self.assertEqual(approved["execution_result"], "EXECUTED")
            self.assertEqual(len(conn2.trafficlight.set_duration_calls), 1)
            # Duplicate approval rejected
            with self.assertRaises(ValueError):
                man_eng.approve_decision(did2, "ioc", simulation_s=28.0, conn=conn2)

            # 3. AUTOMATIC: executes immediately and validates readback
            auto_eng = self._setup_engine(Path(td), OptimizerMode.AUTOMATIC)
            conn3 = self._busy_conn(27.0, 27.0)
            st_auto = auto_eng.step(s0, snap0, SimpleNamespace(conn=conn3, event_engine=None))
            self.assertEqual(st_auto["counters"]["executed"], 1)
            self.assertEqual(st_auto["counters"]["signal_adjustments"], 1)
            self.assertEqual(len(conn3.trafficlight.set_duration_calls), 1)

    def test_ten_deterministic_safety_and_fallback_scenarios(self):
        with tempfile.TemporaryDirectory() as td:
            vehs = tuple(VehicleState(f"v{i}", (20.0 + i * 7, 0.0, 0.0), 90.0, 0.0, "e_in_0", "car", 4.5) for i in range(6))
            sig = SignalState("n1", "0", 0, "GGrr")
            eng = self._setup_engine(Path(td), OptimizerMode.MANUAL)

            # 1-2: MISSING_OBSERVATION & STALE_OBSERVATION -> fallback latched, then auto-recovers
            for fault in ("MISSING_OBSERVATION", "STALE_OBSERVATION"):
                conn = self._busy_conn(27.0, 27.0)
                s, snap = make_snapshot(27, 1000, vehs, (sig,))
                eng.inject_fault(fault)
                st = eng.step(s, snap, SimpleNamespace(conn=conn, event_engine=None))
                self.assertTrue(st["fallback_active"], fault)
                self.assertEqual(conn.trafficlight.set_duration_calls, [])
            # Clean tick clears fallback
            s_ok, snap_ok = make_snapshot(30, 1000, vehs, (sig,))
            st_ok = eng.step(s_ok, snap_ok, SimpleNamespace(conn=self._busy_conn(27.0, 30.0), event_engine=None))
            self.assertFalse(st_ok["fallback_active"])

            # 3-5: INVALID_SIGNAL_ACTION, INVALID_ROUTE, UNAVAILABLE_ALTERNATIVE -> safely rejected
            for fault in ("INVALID_SIGNAL_ACTION", "INVALID_ROUTE", "UNAVAILABLE_ALTERNATIVE"):
                eng.inject_fault(fault)
                s, snap = make_snapshot(35 + (0 if fault == "INVALID_SIGNAL_ACTION" else 3 if fault == "INVALID_ROUTE" else 6), 1000, vehs, (sig,))
                st = eng.step(s, snap, SimpleNamespace(conn=self._busy_conn(27.0, float(s["tick"])), event_engine=None))
                self.assertTrue(st["rejected_candidates"], fault)

            # 6-7: OPTIMIZER_EXCEPTION & COMPUTATION_TIMEOUT -> fallback latched & safe
            for tick_val, fault in ((45, "OPTIMIZER_EXCEPTION"), (50, "COMPUTATION_TIMEOUT")):
                eng.inject_fault(fault)
                s, snap = make_snapshot(tick_val, 1000, vehs, (sig,))
                st = eng.step(s, snap, SimpleNamespace(conn=self._busy_conn(27.0, float(tick_val)), event_engine=None))
                self.assertTrue(st["fallback_active"], fault)

            # 8: EXPIRED_DECISION -> manual approve after TTL raises DECISION_EXPIRED
            eng_exp = self._setup_engine(Path(td), OptimizerMode.MANUAL)
            conn_exp = self._busy_conn(27.0, 27.0)
            s_e, snap_e = make_snapshot(27, 1000, vehs, (sig,))
            st_e = eng_exp.step(s_e, snap_e, SimpleNamespace(conn=conn_exp, event_engine=None))
            did = st_e["pending_proposals"][0]["decision_id"]
            with self.assertRaises(ValueError):
                eng_exp.approve_decision(did, "ioc", simulation_s=100.0, conn=conn_exp)

            # 9: EXECUTION_FAILURE -> fallback latched & readback preserved
            eng_exec = self._setup_engine(Path(td), OptimizerMode.AUTOMATIC)
            eng_exec.inject_fault("EXECUTION_FAILURE")
            st_f = eng_exec.step(s_e, snap_e, SimpleNamespace(conn=conn_exp, event_engine=None))
            self.assertTrue(st_f["fallback_active"])
            self.assertGreaterEqual(st_f["counters"]["failed"], 1)

            # 10: DISABLED mode -> zero proposals/executions
            eng_dis = self._setup_engine(Path(td), OptimizerMode.DISABLED)
            st_d = eng_dis.step(s_e, snap_e, SimpleNamespace(conn=conn_exp, event_engine=None))
            self.assertEqual(st_d["counters"]["proposals"], 0)
            self.assertEqual(st_d["counters"]["executed"], 0)


if __name__ == "__main__":
    unittest.main()
