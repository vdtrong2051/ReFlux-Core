"""Unit tests for supervisory corridor coordination and spillback prevention."""

from __future__ import annotations

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from core.optimizer import CongestionDetector, CorridorCoordinator, OptimizerConfig, TrafficStateEstimator
from core.traffic.model import SignalState, VehicleState

from tests.unit.test_traffic_state_estimation import build_fixture_topology, make_snapshot


class CorridorCoordinationTests(unittest.TestCase):
    def test_emits_throttle_and_diversion_advisory_under_incident_and_spillback(self):
        with tempfile.TemporaryDirectory() as td:
            topo = build_fixture_topology(Path(td))
            cfg = OptimizerConfig(
                observation_interval_s=1.0,
                local_decision_interval_s=2.0,
                supervisory_interval_s=10.0,
                entry_persistence_samples=1,
                halting_threshold=2,
                spillback_downstream_occupancy=0.4,
            )
            est = TrafficStateEstimator(topo, cfg)
            det = CongestionDetector(topo, cfg)
            coord = CorridorCoordinator(topo, cfg)

            sig = SignalState("n1", "0", 0, "GGrr")
            mid_jam = tuple(VehicleState(f"m{i}", (110.0 + i * 8, 0.0, 0.0), 90.0, 0.0, "e_mid_0", "car", 8.0) for i in range(6))
            in_jam = tuple(VehicleState(f"i{i}", (20.0 + i * 7, 0.0, 0.0), 90.0, 0.0, "e_in_0", "car", 4.5) for i in range(3))
            ev = SimpleNamespace(
                arm="event",
                phase="ACTIVE",
                plan={"case": "construction", "actions": [{"kind": "speed_cap", "lane_id": "e_mid_0", "speed_mps": 0.5}]},
            )
            eng = SimpleNamespace(event_engine=ev, conn=None)
            s0, snap0 = make_snapshot(0, 1000, mid_jam + in_jam, (sig,))
            e0, _ = est.update(s0, snap0, eng)
            d0 = det.update(e0)
            plan = coord.update(e0, d0)

            self.assertTrue(plan.directives)
            self.assertIn("e_mid", plan.edge_penalties)
            self.assertGreater(plan.edge_penalties["e_mid"], 1.0)
            self.assertIn("e_in", plan.tls_throttle_edges.get("n1", frozenset()))


if __name__ == "__main__":
    unittest.main()
