"""Unit tests for dynamic routing, OC-02 LaneAccess validation, and OD preservation."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from core.optimizer import CongestionDetector, DynamicRouteOptimizer, OptimizerConfig, OptimizerTopology, TrafficStateEstimator
from core.optimizer.coordinator import CoordinationPlan
from core.traffic.model import SignalState, VehicleState

from tests.unit.test_traffic_state_estimation import FIXTURE_NET, make_snapshot


class FakeVehicleAPI:
    def __init__(self, routes: dict[str, tuple[list[str], int, float, str]]):
        self.routes = routes
        self.set_route_calls = []

    def getIDList(self):
        return list(self.routes)

    def getRoute(self, vid):
        return list(self.routes[vid][0])

    def getRouteIndex(self, vid):
        return self.routes[vid][1]

    def getLanePosition(self, vid):
        return self.routes[vid][2]

    def getRoadID(self, vid):
        r, idx, _, _ = self.routes[vid]
        return r[idx]

    def getLaneID(self, vid):
        return self.routes[vid][3]

    def setRoute(self, vid, edges):
        self.set_route_calls.append((vid, list(edges)))
        r, idx, pos, lid = self.routes[vid]
        self.routes[vid] = (r[:idx] + list(edges), idx, pos, lid)


class DynamicRoutingValidationTests(unittest.TestCase):
    def test_reroutes_around_congested_edge_with_lane_access_and_policy_check(self):
        with tempfile.TemporaryDirectory() as td:
            net_path = Path(td) / "network.net.xml"
            net_path.write_text(FIXTURE_NET, encoding="utf-8")
            # Add a pre-entry edge e_pre -> e_in so vehicle on e_pre can choose between e_mid and e_alt?
            # In FIXTURE_NET, e_in_0 connects to e_mid_0, and e_in_1 connects to e_alt_0 (changeLeft/Right allowed).
            policy_path = Path(td) / "route_policy.json"
            policy_path.write_text(json.dumps({"schema_version": 1, "rules": []}), encoding="utf-8")
            topo = OptimizerTopology.from_files(net_path, policy_path)
            cfg = OptimizerConfig(
                observation_interval_s=1.0,
                local_decision_interval_s=2.0,
                supervisory_interval_s=4.0,
                entry_persistence_samples=1,
                min_travel_time_gain_s=2.0,
                min_travel_time_gain_ratio=0.05,
                reroute_cooldown_s=10.0,
            )
            est = TrafficStateEstimator(topo, cfg)
            det = CongestionDetector(topo, cfg)
            rte = DynamicRouteOptimizer(topo, cfg)
            coord = CoordinationPlan(0.0, (), {"e_mid": 4.0}, {}, {})

            # Vehicle veh0 on e_in_0 (lane 0), currently routed [e_in, e_mid, e_out].
            # e_mid is heavily congested; e_alt is clear and reachable via lane change to e_in_1.
            veh0 = VehicleState("veh0", (10.0, 0.0, 0.0), 90.0, 10.0, "e_in_0", "car", 4.5)
            mid_jam = tuple(VehicleState(f"j{i}", (110.0 + i * 7, 0.0, 0.0), 90.0, 0.0, "e_mid_0", "car", 6.0) for i in range(6))
            sig = SignalState("n1", "0", 0, "GGrr")
            vapi = FakeVehicleAPI({"veh0": (["e_in", "e_mid", "e_out"], 0, 10.0, "e_in_0")})
            conn = SimpleNamespace(vehicle=vapi)

            s0, snap0 = make_snapshot(0, 1000, (veh0,) + mid_jam, (sig,))
            e0, _ = est.update(s0, snap0)
            d0 = det.update(e0)
            props, _ = rte.propose(
                snap0, e0, d0, coord, conn, preassigned_diversion_ids=frozenset({"pre0"})
            )
            self.assertEqual(len(props), 1)
            p = props[0]
            self.assertEqual(p.vehicle_id, "veh0")
            self.assertEqual(p.candidate_route, ("e_in", "e_alt", "e_out"))
            self.assertEqual(p.destination_edge, "e_out")
            self.assertTrue(p.validation_results["lane_access_valid"])
            self.assertFalse(p.is_preassigned_scenario_diversion)

            ok, code, rb = rte.validate_and_execute(p, conn, 0.0, e0)
            self.assertTrue(ok, code)
            self.assertEqual(rb["readback_route_edges"], ["e_in", "e_alt", "e_out"])

    def test_rejects_route_violating_via_way_policy(self):
        with tempfile.TemporaryDirectory() as td:
            net_path = Path(td) / "network.net.xml"
            net_path.write_text(FIXTURE_NET, encoding="utf-8")
            # Forbid passenger from traversing e_in -> e_alt -> e_out
            policy = {
                "schema_version": 1,
                "rules": [
                    {
                        "id": "ban-alt",
                        "type": "no_entry",
                        "classes": ["passenger"],
                        "from_edges": ["e_in"],
                        "via_edge_groups": [["e_alt"]],
                        "to_edges": ["e_out"],
                    }
                ],
            }
            policy_path = Path(td) / "route_policy.json"
            policy_path.write_text(json.dumps(policy), encoding="utf-8")
            topo = OptimizerTopology.from_files(net_path, policy_path)
            cfg = OptimizerConfig(
                observation_interval_s=1.0,
                local_decision_interval_s=2.0,
                supervisory_interval_s=4.0,
                entry_persistence_samples=1,
                min_travel_time_gain_s=1.0,
                min_travel_time_gain_ratio=0.01,
            )
            est = TrafficStateEstimator(topo, cfg)
            det = CongestionDetector(topo, cfg)
            rte = DynamicRouteOptimizer(topo, cfg)
            coord = CoordinationPlan(0.0, (), {"e_mid": 4.0}, {}, {})

            veh0 = VehicleState("veh0", (10.0, 0.0, 0.0), 90.0, 10.0, "e_in_0", "car", 4.5)
            mid_jam = tuple(VehicleState(f"j{i}", (110.0 + i * 7, 0.0, 0.0), 90.0, 0.0, "e_mid_0", "car", 6.0) for i in range(6))
            sig = SignalState("n1", "0", 0, "GGrr")
            vapi = FakeVehicleAPI({"veh0": (["e_in", "e_mid", "e_out"], 0, 10.0, "e_in_0")})
            conn = SimpleNamespace(vehicle=vapi)

            s0, snap0 = make_snapshot(0, 1000, (veh0,) + mid_jam, (sig,))
            e0, _ = est.update(s0, snap0)
            d0 = det.update(e0)
            props, rej = rte.propose(snap0, e0, d0, coord, conn)
            self.assertEqual(props, [])
            self.assertTrue(any(r["reason"] == "ROUTE_POLICY_VIA_WAY_VIOLATION" for r in rej))


if __name__ == "__main__":
    unittest.main()
