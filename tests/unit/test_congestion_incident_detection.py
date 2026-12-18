"""Unit tests for deterministic congestion and incident detection with hysteresis."""

from __future__ import annotations

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from core.optimizer import CongestionDetector, CongestionState, DetectionSource, OptimizerConfig, TrafficStateEstimator
from core.traffic.model import SignalState, VehicleState

from tests.unit.test_traffic_state_estimation import build_fixture_topology, make_snapshot


class CongestionIncidentDetectionTests(unittest.TestCase):
    def test_persistence_hysteresis_and_eight_states(self):
        with tempfile.TemporaryDirectory() as td:
            topo = build_fixture_topology(Path(td))
            cfg = OptimizerConfig(
                observation_interval_s=1.0,
                local_decision_interval_s=2.0,
                supervisory_interval_s=4.0,
                entry_persistence_samples=2,
                exit_persistence_samples=2,
                halting_threshold=2,
            )
            est = TrafficStateEstimator(topo, cfg)
            det = CongestionDetector(topo, cfg)
            sig = SignalState("n1", "0", 0, "GGrr")

            # Single-tick transient blip must NOT trigger congestion (entry_persistence_samples=2)
            halted = tuple(VehicleState(f"h{i}", (10.0 + i * 7, 0.0, 0.0), 90.0, 0.0, "e_in_0", "car", 4.5) for i in range(3))
            s0, snap0 = make_snapshot(0, 1000, halted, (sig,))
            e0, _ = est.update(s0, snap0)
            d0 = det.update(e0)
            self.assertEqual(d0, [])

            # Second consecutive sample triggers congestion
            s1, snap1 = make_snapshot(1, 1000, halted, (sig,))
            e1, _ = est.update(s1, snap1)
            d1 = det.update(e1)
            self.assertTrue(any(r.location["edge_id"] == "e_in" for r in d1))
            rec = next(r for r in d1 if r.location["edge_id"] == "e_in")
            self.assertIn(rec.state, (CongestionState.CONGESTED, CongestionState.SEVERE_CONGESTION, CongestionState.SUSPECTED_INCIDENT))
            self.assertEqual(rec.source, DetectionSource.INDEPENDENT_OBSERVATION)
            self.assertIn("halting_count", rec.supporting_measurements)

            # Free-flow recovery enters RECOVERY first, then NORMAL after exit_persistence_samples
            fast = (VehicleState("f1", (50.0, 0.0, 0.0), 90.0, 13.5, "e_in_0", "car", 4.5),)
            s2, snap2 = make_snapshot(2, 1000, fast, (sig,))
            d2 = det.update(est.update(s2, snap2)[0])
            rec2 = next(r for r in d2 if r.location["edge_id"] == "e_in")
            self.assertEqual(rec2.state, CongestionState.RECOVERY)

            s3, snap3 = make_snapshot(3, 1000, fast, (sig,))
            d3 = det.update(est.update(s3, snap3)[0])
            self.assertFalse(any(r.location["edge_id"] == "e_in" for r in d3))

    def test_scheduled_event_vs_spillback_and_restoration(self):
        with tempfile.TemporaryDirectory() as td:
            topo = build_fixture_topology(Path(td))
            cfg = OptimizerConfig(
                observation_interval_s=1.0,
                local_decision_interval_s=2.0,
                supervisory_interval_s=4.0,
                entry_persistence_samples=1,
                exit_persistence_samples=2,
                halting_threshold=2,
                spillback_downstream_occupancy=0.5,
            )
            est = TrafficStateEstimator(topo, cfg)
            det = CongestionDetector(topo, cfg)
            sig = SignalState("n1", "0", 0, "GGrr")

            # Scheduled event active on e_mid -> CONFIRMED_INCIDENT (SCHEDULED_SCENARIO_EVENT)
            # Downstream e_mid heavily occupied, upstream e_in halting -> SPILLBACK (INDEPENDENT_OBSERVATION)
            mid_vehs = tuple(VehicleState(f"m{i}", (110.0 + i * 6, 0.0, 0.0), 90.0, 0.2, "e_mid_0", "car", 9.0) for i in range(6))
            in_vehs = tuple(VehicleState(f"u{i}", (20.0 + i * 7, 0.0, 0.0), 90.0, 0.0, "e_in_0", "car", 4.5) for i in range(3))
            ev = SimpleNamespace(
                arm="event",
                phase="ACTIVE",
                plan={"case": "construction", "actions": [{"kind": "speed_cap", "lane_id": "e_mid_0", "speed_mps": 0.5}]},
            )
            eng = SimpleNamespace(event_engine=ev, conn=None)
            s0, snap0 = make_snapshot(0, 1000, mid_vehs + in_vehs, (sig,))
            d0 = det.update(est.update(s0, snap0, eng)[0])
            by_edge = {r.location["edge_id"]: r for r in d0}
            self.assertEqual(by_edge["e_mid"].state, CongestionState.CONFIRMED_INCIDENT)
            self.assertEqual(by_edge["e_mid"].source, DetectionSource.SCHEDULED_SCENARIO_EVENT)
            self.assertEqual(by_edge["e_in"].state, CongestionState.SPILLBACK)
            self.assertEqual(by_edge["e_in"].source, DetectionSource.INDEPENDENT_OBSERVATION)

            # Event restored while e_mid cleared -> transitions to RECOVERY
            ev.phase = "RESTORED"
            s1, snap1 = make_snapshot(1, 1000, (), (sig,))
            d1 = det.update(est.update(s1, snap1, eng)[0])
            by_edge_1 = {r.location["edge_id"]: r for r in d1}
            self.assertEqual(by_edge_1["e_mid"].state, CongestionState.RECOVERY)


if __name__ == "__main__":
    unittest.main()
