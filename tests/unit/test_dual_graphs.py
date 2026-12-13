import copy, json, unittest
from types import SimpleNamespace as NS
from test_station_perception import make, packet, wire
from test_virtual_sensors import fixture, IDENTITY, vehicle
from core.perception.station import PerceptionReadModel, validate_wire
from core.graphs.model import GraphTopology, notice_shape


def graph_fixture():
    l, e = make()
    ix = fixture()
    lanes = []
    roads = []
    for lid, x in ix.lanes.items():
        rid = "R" + lid
        roads.append(NS(road_id=rid, from_junction="A", to_junction="B", internal=False))
        lanes.append(
            NS(
                lane_id=lid,
                road_id=rid,
                geometry=x.geometry,
                sumo_length_m=x.geometry.stations()[-1],
                width_m=3.2,
                speed_limit_mps=15.0,
            )
        )
    j = [NS(junction_id="A", position=(0, 0, 0)), NS(junction_id="B", position=(0, 100, 0))]
    m = NS(
        map_id="fixture",
        revision="r2",
        content_hash=lambda: IDENTITY["map_hash"],
        lanes=lanes,
        junctions=j,
        roads=roads,
        road_index={r.road_id: r for r in roads},
        connections=[NS(from_lane="L", to_lane="P", via_lane=None)],
    )
    n = NS(map=m, geometry_hash=lambda: IDENTITY["geometry_hash"], raw_sha256="d" * 64)
    plans = {
        "construction": dict(
            map_id="fixture",
            network_sha256="d" * 64,
            case="construction",
            start_s=1,
            end_s=3,
            actions=[
                dict(
                    kind="class_close",
                    lane_id="L",
                    classes=["passenger", "motorcycle", "truck", "bus"],
                ),
                dict(kind="speed_cap", lane_id="BACK", speed_mps=3),
            ],
        )
    }
    return l, e, GraphTopology(n, l, plans), n


class Tests(unittest.TestCase):
    def setUp(self):
        self.l, self.e, self.g, self.n = graph_fixture()
        self.m = PerceptionReadModel()
        self.m.connect()
        self.ps = packet(self.l, self.e)
        self.w = wire(self.l, self.ps)
        self.m.accept(self.w, self.l)

    def p(self):
        return self.g.project(self.m.projection())

    def test_topology(self):
        self.assertEqual(len(self.g.lanes), 5)
        self.assertEqual(self.g.connections, [dict(from_lane="L", to_lane="P", via_lane=None)])

    def test_grade_no_fake_edge(self):
        self.assertNotIn("HIGH", self.g.successors["L"])
        self.assertNotIn("BACK", self.g.successors["L"])

    def test_stable_hash(self):
        self.assertEqual(
            self.g.topology_hash, GraphTopology(self.n, self.l, self.g.plans).topology_hash
        )

    def test_map_identity(self):
        with self.assertRaises(ValueError):
            GraphTopology(
                NS(map=self.n.map, geometry_hash=lambda: "wrong", raw_sha256="d" * 64), self.l
            )

    def test_infra_parent(self):
        self.assertIn(
            dict(source_id="cam1", target_id="station1", relation="DEPENDS_ON"),
            self.g.infrastructure_edges,
        )

    def test_overlap_relation(self):
        self.assertTrue(
            any(
                x["relation"] == "OVERLAPS" and x["overlap_m"] > 0
                for x in self.g.infrastructure_edges
            )
        )

    def test_union(self):
        self.assertAlmostEqual(self.p()["coverage"]["available_m"], self.g.nominal_m)

    def test_no_double_count(self):
        self.assertEqual(self.p()["lanes"]["L"]["count_visible"], 1)

    def test_unknown(self):
        self.assertIsNone(self.g.lane_state(self.p(), "BACK")["count_visible"])
        self.assertEqual(self.g.lane_state(self.p(), "BACK")["quality"], "UNKNOWN")

    def test_zero_valid(self):
        self.assertEqual(self.p()["lanes"]["P"]["count_visible"], 0)
        self.assertIsNone(self.p()["lanes"]["P"]["mean_speed_mps"])

    def test_capacity_not_inferred(self):
        self.assertIsNone(self.p()["lanes"]["L"]["remaining_storage_proxy"])
        self.assertIsNone(self.p()["lanes"]["L"]["receiving_flow_vph"])

    def test_uav_inactive(self):
        self.assertEqual(
            next(x for x in self.p()["devices"] if x["device_id"] == "uav")["active_capabilities"],
            [],
        )
        self.assertFalse(any(r["resource_id"] == "uav" for r in self.g.links))

    def test_no_control_grant(self):
        self.assertTrue(
            all(x["control_authority"] == "NOT_EVALUATED_NO_GRANT" for x in self.p()["devices"])
        )

    def test_relation_active(self):
        self.assertTrue(all(r["available"] for r in self.g.relation_rows(self.p())))

    def test_redundancy(self):
        r = self.g.criticality(self.g.cameras, True)
        self.assertEqual(next(x for x in r["rows"] if x["resource_ids"] == ["cam1"])["lost_m"], 0)
        self.assertAlmostEqual(
            next(x for x in r["rows"] if x["kind"] == "CAMERA_PAIR")["lost_m"], r["baseline_m"]
        )

    def test_station_redundancy(self):
        self.assertEqual(
            next(
                x
                for x in self.g.criticality(self.g.cameras)["rows"]
                if x["resource_ids"] == ["station1"]
            )["lost_m"],
            0,
        )

    def test_no_active(self):
        r = self.g.criticality([])
        self.assertEqual(r["baseline_m"], 0)
        self.assertTrue(all(x["criticality"] is None for x in r["rows"]))

    def test_camera_fault(self):
        self.m.accept(wire(self.l, [self.ps[1]], 11, 2, faults={"cam1": "LINK_OFFLINE"}))
        p = self.p()
        self.assertAlmostEqual(p["coverage"]["available_m"], self.g.nominal_m)
        self.assertTrue(
            all(not r["available"] for r in self.g.relation_rows(p) if r["resource_id"] == "cam1")
        )
        self.assertEqual(p["topology_hash"], self.g.topology_hash)

    def test_station_fault(self):
        self.m.accept(
            wire(self.l, [], 11, 2, faults={"station1": "LINK_OFFLINE", "station2": "LINK_OFFLINE"})
        )
        p = self.p()
        self.assertEqual(p["coverage"]["available_m"], 0)
        self.assertIsNone(p["lanes"]["L"]["count_visible"])

    def test_disconnect(self):
        self.m.disconnect()
        p = self.p()
        self.assertEqual(p["coverage"]["available_m"], 0)
        self.assertIsNone(p["lanes"]["L"]["count_visible"])

    def test_notice_closure(self):
        w = dict(
            self.w,
            seq=2,
            road_notice=dict(source="MODELED_SCENARIO_NOTICE", case="construction", phase="ACTIVE"),
        )
        self.m.accept(w, self.l)
        p = self.p()
        self.assertEqual(p["lanes"]["L"]["road_status"], "CLOSED_MODELED_CLASSES")
        self.assertEqual(p["lanes"]["BACK"]["declared_speed_cap_mps"], 3)
        self.assertEqual(p["topology_hash"], self.g.topology_hash)
        self.assertIsNone(p["lanes"]["BACK"]["count_visible"])

    def test_notice_restore(self):
        self.m.accept(
            dict(
                self.w,
                seq=2,
                tick=30,
                road_notice=dict(
                    source="MODELED_SCENARIO_NOTICE", case="construction", phase="RESTORED"
                ),
            ),
            self.l,
        )
        self.assertEqual(self.p()["lanes"]["L"]["road_status"], "BASELINE_RESTORED")

    def test_unannounced(self):
        self.assertEqual(self.p()["lanes"]["L"]["road_status"], "UNKNOWN")

    def test_notice_invalid(self):
        with self.assertRaises(ValueError):
            validate_wire(
                dict(
                    self.w,
                    road_notice={"source": "TRUTH", "case": "construction", "phase": "ACTIVE"},
                )
            )

    def test_notice_wrong_map(self):
        p = self.m.projection()
        p["road_notice"] = dict(source="MODELED_SCENARIO_NOTICE", case="demo", phase="ACTIVE")
        with self.assertRaises(ValueError):
            self.g.project(p)

    def test_notice_early(self):
        p = self.m.projection()
        p["tick"] = 0
        p["road_notice"] = dict(
            source="MODELED_SCENARIO_NOTICE", case="construction", phase="ACTIVE"
        )
        with self.assertRaises(ValueError):
            self.g.project(p)

    def test_notice_station_scope(self):
        self.m.accept(
            dict(
                self.w,
                seq=2,
                road_notice=dict(
                    source="MODELED_SCENARIO_NOTICE", case="construction", phase="ACTIVE"
                ),
            ),
            self.l,
        )
        self.assertNotIn("road_notice", self.m.projection("station1"))

    def test_projection_identity(self):
        p = self.m.projection()
        p["identity"]["map_hash"] = "bad"
        with self.assertRaises(ValueError):
            self.g.project(p)

    def test_hidden_vehicle_not_used(self):
        l, e = make()
        m = PerceptionReadModel()
        m.connect()
        m.accept(
            wire(l, packet(l, e, rows=[vehicle(), vehicle("private-outside", lane="BACK", s=20)])),
            l,
        )
        p = self.g.project(m.projection())
        self.assertEqual(p["lanes"]["L"]["count_visible"], self.p()["lanes"]["L"]["count_visible"])
        self.assertNotIn("private-outside", json.dumps(p))

    def test_no_fake_flow(self):
        self.assertNotIn("flow_vph", self.p()["lanes"]["L"])
        self.assertIn("flow_vph", self.p()["lanes"]["L"]["selected"][0])

    def test_coverage_mismatch(self):
        p = self.m.projection()
        p["coverage"]["available_union_m"] += 10
        with self.assertRaises(ValueError):
            self.g.project(p)


class BootstrapTests(unittest.TestCase):
    def test_layout_graph_source_optional(self):
        from dataclasses import replace

        l, e, g, n = graph_fixture()
        self.assertIsNone(l.graph_network)
        x = replace(l, graph_network=n, graph_folder="fixture")
        self.assertEqual(x.identity, l.identity)
        self.assertIs(x.graph_network, n)

    def test_retained_layout_loader_no_rebuild(self):
        from dataclasses import replace
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import sys

        l, e, g, n = graph_fixture()
        with TemporaryDirectory() as d:
            folder = Path(d)
            (folder / "network.net.xml").write_text(
                '<net><edge id="r">'
                + "".join('<lane id="' + k + '"/>' for k in g.lanes)
                + "</edge></net>"
            )
            layout = replace(l, graph_network=n, graph_folder=folder)
            # Fake B2 entry point raises if a second map load is attempted.
            from types import ModuleType

            mod = ModuleType("scripts.compile_sensor_coverage")
            mod.ROOT = folder

            def forbidden(*args):
                raise AssertionError("duplicate map load")

            mod.load = forbidden
            from core.graphs.loader import load_graph

            with patch.dict(sys.modules, {"scripts.compile_sensor_coverage": mod}):
                result = load_graph(layout.identity, layout)
                self.assertEqual(set(result.lanes), set(g.lanes))
                with self.assertRaises(ValueError):
                    load_graph(dict(layout.identity, run_id="other"), layout)


if __name__ == "__main__":
    unittest.main()
