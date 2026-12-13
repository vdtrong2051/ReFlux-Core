"""B3 independent corridor, class and route tests; installed package regression."""

import copy, json, math, sys, tempfile, unittest, xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "apps/urban-simulator/backend")]
import prepare_gd1b3 as b3

b2 = b3.b2


def net_fixture():
    # Test-only directed axes: actual topology is explicit, no geometry-derived turns.
    root = ET.Element("net")
    points = {
        "w0": (-300, 0),
        "w1": (-100, 0),
        "e1": (100, 0),
        "e2": (300, 0),
        "s0": (0, -300),
        "s1": (0, -100),
        "n1": (0, 100),
        "n2": (0, 4300),
        "n3": (0, 5500),
    }
    for k, (x, y) in points.items():
        ET.SubElement(root, "junction", id=k, x=str(x), y=str(y), type="priority")
    pairs = {
        "101": ("w0", "w1"),
        "102": ("w1", "e1"),
        "103": ("e1", "e2"),
        "201": ("s0", "s1"),
        "202": ("s1", "n1"),
        "203": ("n1", "n2"),
        "204": ("n2", "n3"),
        "301": ("w1", "s1"),
        "302": ("n1", "e1"),
    }
    for k, (a, b) in list(pairs.items()):
        if int(k) < 300:
            pairs["-" + k] = (b, a)
    for k, (a, b) in pairs.items():
        e = ET.SubElement(root, "edge", id=k, **{"from": a, "to": b})
        p, q = points[a], points[b]
        attrs = dict(
            id=k + "_0",
            index="0",
            speed="22",
            length=str(math.dist(p, q)),
            shape=f"{p[0]},{p[1]} {q[0]},{q[1]}",
        )
        if 200 <= abs(int(k)) < 400:
            attrs["allow"] = "passenger truck motorcycle"
        ET.SubElement(e, "lane", **attrs)
    connections = [
        ("101", "102"),
        ("102", "103"),
        ("-103", "-102"),
        ("-102", "-101"),
        ("201", "202"),
        ("202", "203"),
        ("203", "204"),
        ("-204", "-203"),
        ("-203", "-202"),
        ("-202", "-201"),
        ("101", "301"),
        ("301", "202"),
        ("202", "302"),
        ("302", "103"),
    ]
    for a, b in connections:
        ET.SubElement(root, "connection", **{"from": a, "to": b, "fromLane": "0", "toLane": "0"})
    ledger = dict(
        corridors=dict(
            ql14b=["101", "102", "103"],
            motorway=["201", "202", "203", "204"],
            ramps=["301", "302"],
            local=[],
        ),
        restriction_relations=[],
        blocked_source_ways=[],
        anchor=dict(source_ql14b_way="102", source_motorway_way="202"),
        anchor_nodes=[],
    )
    return root, ledger


def restriction_fixture(net, ledger, plan):
    return dict(
        kind="m04_corridor",
        relations=ledger["restriction_relations"],
        blocked_source_ways=plan["policy"]["blocked_source_ways"],
        movement_policy=plan["policy"],
        corridors=ledger["corridors"],
        probes=plan,
    )


class CorridorAlgorithms(unittest.TestCase):
    def test_source_ref_variants(self):
        for ref in ("QL14B", "QL.14B", "14B", "QL 14 B", "Quốc lộ 14B"):
            self.assertTrue(b3.ql14b(dict(highway="primary", ref=ref)), ref)
        self.assertFalse(b3.ql14b(dict(highway="construction", ref="QL14B")))
        self.assertFalse(b3.ql14b(dict(highway="primary", ref="QL14", access="private")))
        self.assertFalse(b3.ql14b(dict(highway="primary", ref="QL14BC")))

    def test_segment_crossing_is_geography_only(self):
        self.assertEqual(b3.seg_distance((-1, 0), (1, 0), (0, -1), (0, 1)), (0.0, (0.0, 0.0)))
        d, _ = b3.seg_distance((0, 0), (10, 0), (0, 5), (10, 5))
        self.assertEqual(d, 5)

    def test_source_anchor_and_backbone(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            raw = p / "raw.osm"
            root = ET.Element("osm", version="0.6")
            ET.SubElement(root, "meta", osm_base="2026-12-01T00:00:00Z")
            pts = {
                "1": (108.12, 16.0),
                "2": (108.14, 16.0),
                "3": (108.13, 15.98),
                "4": (108.13, 16.0),
                "5": (108.13, 16.05),
                "6": (108.13, 16.06),
                "7": (108.135, 16.001),
                "8": (108.135, 16.0),
            }
            for k, (lon, lat) in pts.items():
                ET.SubElement(root, "node", id=k, lon=str(lon), lat=str(lat))

            def way(k, rr, **tags):
                w = ET.SubElement(root, "way", id=k)
                for n in rr:
                    ET.SubElement(w, "nd", ref=n)
                for a, b in tags.items():
                    ET.SubElement(w, "tag", k=a, v=b)

            way("10", ["1", "8", "2"], highway="primary", ref="QL14B")
            way("20", ["3", "4", "5"], highway="motorway")
            way("21", ["5", "6"], highway="motorway")
            way("30", ["8", "7", "4"], highway="motorway_link")
            way("40", ["7", "6"], highway="construction", construction="motorway")
            b2.dump(raw, root)
            folder = p / "pkg"
            folder.mkdir()
            m = b3.subset(raw, folder, {"test": True}, b3.PROFILES[0])
            self.assertAlmostEqual(m["anchor"]["lon"], 108.13, places=5)
            self.assertEqual(m["corridors"]["ql14b"], ["10"])
            self.assertEqual(m["corridors"]["motorway"], ["20", "21"])
            self.assertEqual(m["corridors"]["ramps"], ["30"])
            self.assertNotIn(
                "40", {x.get("id") for x in b2.xml(folder / "source.osm", "osm").findall("way")}
            )

    def test_class_permissions_and_topology(self):
        n, l = net_fixture()
        sig = b3.topology_signature(n)
        changed = b3.restrict_motorway(n, l)
        self.assertTrue(changed)
        self.assertEqual(sig, b3.topology_signature(n))
        e, g = b3.edge_groups(n, l)
        self.assertTrue(
            all(
                not b2.allowed(x, "motorcycle")
                for k in g["motorway"] | g["ramps"]
                for x in e[k].findall("lane")
            )
        )
        self.assertTrue(b2.allowed(e["101"].find("lane"), "motorcycle"))

    def test_empty_allow_never_opens_road(self):
        n, l = net_fixture()
        n.find("edge[@id='201']/lane").set("allow", "motorcycle")
        b3.restrict_motorway(n, l)
        lane = n.find("edge[@id='201']/lane")
        self.assertFalse(b2.allowed(lane, "passenger"))
        self.assertFalse(b2.allowed(lane, "motorcycle"))

    def test_plan_all_directions_and_coverage(self):
        n, l = net_fixture()
        b3.restrict_motorway(n, l)
        p = b3.plan_routes(n, l)
        self.assertEqual(
            {x["group"] for x in p["paths"]},
            {
                "ql14b_east",
                "ql14b_west",
                "motorway_north",
                "motorway_south",
                "ql14b_to_motorway",
                "motorway_to_ql14b",
                "truck_corridor",
                "local_motorcycle",
            },
        )
        self.assertFalse(p["north_approach"]["censored_below_4km"])
        self.assertGreaterEqual(p["north_approach"]["north_reach_m"], 4000)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "routes.xml"
            b3.write_routes(f, p)
            r = b2.xml(f, "routes")
            self.assertEqual(b3.validate_routes(n, r, restriction_fixture(n, l, p), l), 8)

    def test_missing_direction_rejected(self):
        n, l = net_fixture()
        b3.restrict_motorway(n, l)
        for c in list(n.findall("connection")):
            if c.get("from") in ("-103", "-102"):
                n.remove(c)
        with self.assertRaisesRegex(ValueError, "critical corridor"):
            b3.plan_routes(n, l)

    def test_source_restriction_blocks_turn(self):
        n, l = net_fixture()
        b3.restrict_motorway(n, l)
        l["restriction_relations"] = [
            dict(
                id="99",
                tags={"type": "restriction", "restriction": "no_right_turn"},
                members=[
                    dict(type="way", ref="101", role="from"),
                    dict(type="node", ref="w1", role="via"),
                    dict(type="way", ref="301", role="to"),
                ],
            )
        ]
        p = b3.plan_routes(n, l)
        self.assertIn("ql14b_to_motorway", p["unavailable"])
        self.assertNotIn("ql14b_to_motorway", {x["group"] for x in p["paths"]})

    def test_short_queue_coverage_explicitly_censored(self):
        n, l = net_fixture()
        b3.restrict_motorway(n, l)
        p = b3.plan_routes(n, l)
        e, g = b3.edge_groups(n, l)
        _, v, a = b3.route_graph(n, p["policy"], "passenger")
        result = b3.north_extent(e, v - {"-204", "-203"}, a, g["motorway"], tuple(p["center_sumo"]))
        self.assertTrue(result["censored_below_4km"])

    def test_tampered_route_rejected(self):
        n, l = net_fixture()
        b3.restrict_motorway(n, l)
        p = b3.plan_routes(n, l)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "routes.xml"
            b3.write_routes(f, p)
            r = b2.xml(f, "routes")
            r.find("vehicle/route").set("edges", "101 204")
            with self.assertRaises(ValueError):
                b3.validate_routes(n, r, restriction_fixture(n, l, p), l)

    def test_tampered_motorway_permission_rejected(self):
        n, l = net_fixture()
        b3.restrict_motorway(n, l)
        p = b3.plan_routes(n, l)
        n.find("edge[@id='201']/lane").set("allow", "passenger motorcycle")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "routes.xml"
            b3.write_routes(f, p)
            with self.assertRaisesRegex(ValueError, "motorway class restriction"):
                b3.validate_routes(n, b2.xml(f, "routes"), restriction_fixture(n, l, p), l)


class InstalledM04(unittest.TestCase):
    def test_real_package_and_catalog(self):
        from geometry_pipeline.map_packages import extend_catalog, load_package, check_observer
        from geometry_pipeline.network import read_network
        from simulator_ui.controller import WorkspaceController
        from shared.geospatial.spatial import LaneSpatialIndex

        c = extend_catalog({})
        self.assertTrue({"m01", "m02", "m03", "m04"} <= set(c))
        self.assertEqual(len({c[k][1].map.content_hash() for k in ("m01", "m02", "m03", "m04")}), 4)
        s, n = c["m04"]
        f = s.config_file.parent
        m, _, _ = load_package(f)
        self.assertEqual(m["map_id"], b3.MAP_ID)
        self.assertEqual(m["quality"], "L1")
        original = read_network(f / "network.net.xml", m["map_id"], m["revision"])
        self.assertEqual(n.raw_sha256, original.raw_sha256)
        self.assertEqual(n.map.content_hash(), original.map.content_hash())
        w = WorkspaceController(c, lambda *_: None, "m04")
        self.assertEqual(w.urban["world_kind"], "real_l1")
        self.assertTrue(w.geometry["surfaces"])
        self.assertLessEqual(check_observer(n, w.heads), 8 * 1024 * 1024)
        LaneSpatialIndex(n.map)
        ledger = b2.read(f / "render_junction_repairs.json")
        self.assertEqual(
            set(w.geometry["skipped_degenerate_junctions"]), set(ledger["degenerate_junctions"])
        )
        event = b2.read(f / "event_metadata.json")
        self.assertEqual(event["status"], "DOCUMENTED_NOT_ACTUATED")
        self.assertTrue(event["ground_approaches"])
        self.assertEqual(event["scenario_targets"], ["normal", "high-demand/incident", "recovery"])
        self.assertEqual(
            event["north_approach"]["censored_below_4km"],
            event["north_approach"]["north_reach_m"] < 4000,
        )
        self.assertFalse(b2.read(f / "elevation.json")["grade_failures"])
        self.assertFalse(b2.read(f / "elevation.json")["slope_violations"])


if __name__ == "__main__":
    unittest.main()
