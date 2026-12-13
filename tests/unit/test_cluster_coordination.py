import copy, unittest
from types import SimpleNamespace as NS
from test_dual_graphs import graph_fixture
from test_station_perception import packet, wire
from core.perception.station import PerceptionReadModel
from core.clusters.model import ClusterTopology, BoundaryExchange


class TestClusters(unittest.TestCase):
    def setUp(self):
        self.l, self.e, self.t, self.n = graph_fixture()
        self.m = PerceptionReadModel()
        self.m.connect()
        self.ps = packet(self.l, self.e)
        self.m.accept(wire(self.l, self.ps), self.l)
        self.c = ClusterTopology(self.t, 2)

    def projection(self):
        return self.c.project(self.t.project(self.m.projection()))

    def message(self):
        return copy.deepcopy(next(iter(self.projection()["exchange"].messages.values())))

    def reject(self, change):
        m = self.message()
        change(m)
        e = BoundaryExchange(self.c, self.l.identity, self.m.wire["tick"])
        with self.assertRaises(ValueError):
            e.accept(m)

    def test_inventory(self):
        self.assertEqual(set(self.c.membership), set(self.t.lanes))
        self.assertEqual(sum(x["lane_count"] for x in self.c.clusters.values()), 5)

    def test_deterministic(self):
        self.assertEqual(self.c.cluster_hash, ClusterTopology(self.t, 2).cluster_hash)

    def test_direction(self):
        a, b = self.c.membership["L"], self.c.membership["P"]
        self.assertNotEqual(a, b)
        self.assertEqual(self.c.adjacency, [dict(from_cluster=a, to_cluster=b, boundary_count=1)])

    def test_disconnected(self):
        self.assertNotEqual(self.c.membership["HIGH"], self.c.membership["L"])
        self.assertEqual(self.c.component_count, 4)

    def test_no_false_geometric_connection(self):
        self.assertEqual(len(self.c.boundaries), 1)
        self.assertFalse(
            any("HIGH" in (x["from_lane"], x["to_lane"]) for x in self.c.boundaries.values())
        )

    def test_residual_not_merged(self):
        self.assertEqual(self.c.stats()["residual_clusters"], 3)
        self.assertEqual(self.c.stats()["clusters"], 5)

    def test_single_component_budget(self):
        self.assertEqual(ClusterTopology(self.t, 1).stats()["boundaries"], 0)

    def test_hash_budget(self):
        self.assertNotEqual(ClusterTopology(self.t, 1).cluster_hash, self.c.cluster_hash)

    def test_via_owner(self):
        t = copy.deepcopy(self.t)
        t.lanes["I"] = dict(t.lanes["L"], lane_id="I", internal=True, eligible=False)
        t.connections = [
            dict(from_lane="L", to_lane="P", via_lane="I"),
            dict(from_lane="I", to_lane="P", via_lane=None),
        ]
        c = ClusterTopology(t, 2)
        self.assertEqual(c.membership["I"], c.membership["L"])
        self.assertEqual(c.root["I"], "L")
        b = next(iter(c.boundaries.values()))
        self.assertEqual(
            (b["from_lane"], b["to_lane"], b["upstream_observation_lane"]), ("I", "P", "L")
        )

    def test_via_conflict(self):
        t = copy.deepcopy(self.t)
        t.lanes["I"] = dict(t.lanes["L"], lane_id="I", internal=True, eligible=False)
        t.connections = [
            dict(from_lane="L", to_lane="P", via_lane="I"),
            dict(from_lane="P", to_lane="L", via_lane="I"),
        ]
        with self.assertRaises(ValueError):
            ClusterTopology(t, 2)

    def test_coverage_conservation(self):
        p = self.projection()
        self.assertAlmostEqual(sum(x["available_m"] for x in p["clusters"]), self.t.nominal_m)

    def test_no_data_unknown(self):
        p = self.projection()
        c = next(x for x in p["clusters"] if x["cluster_id"] == self.c.membership["BACK"])
        self.assertEqual(c["quality"], "UNKNOWN")
        self.assertEqual(c["observed_lane_count"], 0)

    def test_scope_not_transfer(self):
        p = self.projection()
        self.assertEqual(len(p["exchange"].messages), 2)
        self.assertTrue(
            all(
                x["movement_flow_vph"] is None and x["endpoint"]["receiving_flow_vph"] is None
                for x in p["exchange"].messages.values()
            )
        )

    def test_boundary_receive(self):
        p = self.projection()
        for_l = p["exchange"].received(self.c.membership["L"])
        self.assertEqual(len(for_l), 1)
        self.assertEqual(for_l[0]["sender_cluster"], self.c.membership["P"])
        self.assertEqual(for_l[0]["endpoint"]["lane_id"], "P")

    def test_boundary_empty_neighbors(self):
        self.assertEqual(self.projection()["exchange"].received(self.c.membership["BACK"]), [])

    def test_wrong_sender(self):
        self.reject(lambda m: m.update(sender_cluster="alien"))

    def test_wrong_receiver(self):
        self.reject(lambda m: m.update(receiver_cluster="alien"))

    def test_wrong_boundary(self):
        self.reject(lambda m: m.update(boundary_id="alien"))

    def test_wrong_tick(self):
        self.reject(lambda m: m.update(tick=m["tick"] + 1))

    def test_wrong_run(self):
        self.reject(lambda m: m["identity"].update(run_id="old"))

    def test_wrong_hash(self):
        self.reject(lambda m: m.update(cluster_hash="bad"))

    def test_wrong_lane(self):
        self.reject(lambda m: m["endpoint"].update(lane_id="BACK"))

    def test_extra_truth_field(self):
        self.reject(lambda m: m["endpoint"].update(vehicles=[]))

    def test_nested_truth(self):
        self.reject(lambda m: m["endpoint"].update(count_visible={"vehicle_id": "secret"}))

    def test_fake_movement_flow(self):
        self.reject(lambda m: m.update(movement_flow_vph=12))

    def test_unknown_not_zero(self):
        self.reject(lambda m: m["endpoint"].update(quality="UNKNOWN", count_visible=0))

    def test_duplicate(self):
        m = self.message()
        e = BoundaryExchange(self.c, self.l.identity, self.m.wire["tick"])
        e.accept(m)
        with self.assertRaises(ValueError):
            e.accept(m)

    def test_station_scope(self):
        p = self.projection()
        sid = "station1"
        cid = next(iter(self.c.station_lanes[sid]))
        rows = self.c.station_view(p, self.m.projection(sid), sid, cid)
        self.assertEqual({x["lane_id"] for x in rows}, self.c.station_lanes[sid][cid])
        self.assertTrue(all(self.c.membership[x["lane_id"]] == cid for x in rows))

    def test_station_outside_scope(self):
        with self.assertRaises(ValueError):
            self.c.station_view(
                self.projection(),
                self.m.projection("station1"),
                "station1",
                self.c.membership["BACK"],
            )

    def test_station_clock(self):
        sid = "station1"
        cid = next(iter(self.c.station_lanes[sid]))
        local = self.m.projection(sid)
        local["tick"] += 1
        with self.assertRaises(ValueError):
            self.c.station_view(self.projection(), local, sid, cid)

    def test_fault(self):
        self.m.accept(
            wire(self.l, [], 11, 2, faults={"station1": "LINK_OFFLINE", "station2": "LINK_OFFLINE"})
        )
        p = self.projection()
        self.assertEqual(sum(x["available_m"] for x in p["clusters"]), 0)
        self.assertEqual(p["cluster_hash"], self.c.cluster_hash)
        self.assertTrue(
            all(x["endpoint"]["count_visible"] is None for x in p["exchange"].messages.values())
        )

    def test_disconnect(self):
        self.m.disconnect()
        self.assertEqual(self.projection()["coverage"]["available_m"], 0)

    def test_projection_wrong_map(self):
        p = self.t.project(self.m.projection())
        p["identity"]["map_hash"] = "bad"
        with self.assertRaises(ValueError):
            self.c.project(p)

    def test_foreign_station_projection(self):
        sid = "station1"
        cid = next(iter(self.c.station_lanes[sid]))
        local = self.m.projection("station2")
        with self.assertRaises(ValueError):
            self.c.station_view(self.projection(), local, sid, cid)

    def test_foreign_station_selected_device(self):
        sid = "station1"
        cid = next(iter(self.c.station_lanes[sid]))
        local = self.m.projection(sid)
        row = next(x for x in local["lanes"].values() if x["selected"])
        row["selected"][0]["device_id"] = "cam2"
        with self.assertRaises(ValueError):
            self.c.station_view(self.projection(), local, sid, cid)

    def test_bfs_comparator(self):
        c = ClusterTopology(self.t, 2, "MULTISOURCE_BFS")
        self.assertEqual(set(c.membership), set(self.c.membership))
        self.assertEqual(c.stats()["method"], "MULTISOURCE_BFS")
        self.assertNotEqual(c.cluster_hash, self.c.cluster_hash)

    def test_invalid_method(self):
        with self.assertRaises(ValueError):
            ClusterTopology(self.t, 2, "fake")

    def test_copy_boundary_message(self):
        m = self.message()
        e = BoundaryExchange(self.c, self.l.identity, self.m.wire["tick"])
        e.accept(m)
        key = (m["boundary_id"], m["direction"])
        m["endpoint"]["lane_id"] = "tampered"
        self.assertNotEqual(e.messages[key]["endpoint"]["lane_id"], "tampered")
