"""Offline geometry/data regression. NetConvert/Godot are independently gated live."""

import copy, hashlib, json, math, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend")]
from geometry_pipeline.network import read_network
from geometry_pipeline.mesh import build_geometry
from urban_world.world import (
    definition,
    build_world,
    offset,
    subsegments,
    length,
    digest,
    clearance,
    asset_check,
    write_fixture,
    link_points,
    network_geometry_report,
    profile_runs,
)


def synthetic_network(d, output):
    # Offline stand-in only: explicit lane offsets and nodes. Not a SUMO runtime result.
    net = ET.Element("net")
    ET.SubElement(net, "location", projParameter="!", netOffset="0,0")
    ns = {n["id"]: n for n in d["nodes"]}
    for n in ns.values():
        ET.SubElement(
            net, "junction", id=n["id"], x=str(n["x"]), y=str(n["y"]), z=str(n["z"]), type=n["type"]
        )
    for r in d["links"]:
        for a, b in ((r["a"], r["b"]), (r["b"], r["a"])):
            center = link_points(r, ns)
            if a != r["a"]:
                center.reverse()
            e = ET.SubElement(net, "edge", id=a + "_" + b, **{"from": a, "to": b})
            for i in range(r["lanes"]):
                pts = offset(center, -(r["lanes"] - i - 0.5) * 3.2)
                ET.SubElement(
                    e,
                    "lane",
                    id=f"{a}_{b}_{i}",
                    index=str(i),
                    speed="13.89",
                    width="3.2",
                    length=str(length(center)),
                    shape=" ".join(",".join(map(str, v)) for v in pts),
                )
    ET.ElementTree(net).write(output, encoding="utf-8")
    return read_network(output, d["map_id"], d["revision"])


class DefinitionTests(unittest.TestCase):
    def test_fixture(self):
        d = definition()
        self.assertEqual(sum(n["type"] == "traffic_light" for n in d["nodes"]), 6)
        self.assertEqual(d["buildings"]["count"], 100)
        self.assertEqual(max(p[2] for l in d["links"] for p in l.get("shape", [])), 6)

    def invalid(self, mutate):
        d = definition()
        mutate(d)
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "world.json"
            p.write_text(json.dumps(d))
            with self.assertRaises(ValueError):
                definition(p)

    def test_duplicate_nodes(self):
        self.invalid(lambda d: d["nodes"].append(d["nodes"][0]))

    def test_invalid_route(self):
        self.invalid(lambda d: d["routes"].append(["unknown", "invalid"]))

    def test_duplicate_link(self):
        self.invalid(lambda d: d["links"].append(d["links"][0]))

    def test_nonfinite(self):
        self.invalid(lambda d: d["nodes"][0].update(x=float("nan")))

    def test_fixture_xml_structure(self):
        class Install:
            netconvert = "fake-netconvert"

        with tempfile.TemporaryDirectory() as t, patch("urban_world.world.subprocess.run") as call:
            call.side_effect = lambda *args, **kwargs: synthetic_network(
                definition(), kwargs["cwd"] / "sandbox.net.xml"
            )
            work = Path(t) / "run"
            s = write_fixture(work, Install())
            self.assertEqual(s.map_id, "urban-sandbox-01")
            self.assertEqual(s.step_ms, 100)
            self.assertEqual(
                len(ET.parse(work / "edges.edg.xml").getroot()), len(definition()["links"]) * 2
            )
            self.assertEqual(
                len(ET.parse(work / "routes.rou.xml").findall("route")), len(definition()["routes"])
            )
            self.assertIn("--offset.disable-normalization", call.call_args.args[0])


class GeometryTests(unittest.TestCase):
    def test_offset(self):
        self.assertEqual(offset([(0, 0, 0), (10, 0, 2)], 2), [(0, 2, 0), (10, 2, 2)])

    def test_clip(self):
        self.assertEqual(
            subsegments([(0, 0, 0), (10, 0, 2), (20, 0, 2)], 5, 15),
            [(5, 0, 1), (10, 0, 2), (15, 0, 2)],
        )

    def test_reverse_offset(self):
        self.assertEqual(offset([(0, 0, 0), (10, 0, 2)], -2), [(0, -2, 0), (10, -2, 2)])

    def test_length(self):
        self.assertEqual(length([(0, 0, 0), (3, 4, 6)]), 5)

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.d = definition()
        cls.net = synthetic_network(cls.d, Path(cls.temp.name) / "net.xml")
        cls.w = build_world(cls.net, cls.d)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_repeatable(self):
        self.assertEqual(self.w, build_world(self.net, self.d))

    def test_hash(self):
        w = dict(self.w)
        h = w.pop("world_hash")
        self.assertEqual(h, digest(w))
        self.assertEqual(self.w["map_hash"], self.net.map.content_hash())

    def test_building_count_clearance(self):
        w = self.w
        self.assertEqual(w["building_count"], 100)
        for b in w["footprints"]:
            pts = b["footprint"]
            x = sum(p[0] for p in pts) / 4
            y = sum(p[1] for p in pts) / 4
            r = max(math.hypot(p[0] - x, p[1] - y) for p in pts)
            self.assertTrue(
                clearance((x, y, 0), r, self.net.map.lanes, self.d["buildings"]["clearance_m"])
            )

    def test_assets_used(self):
        self.assertEqual(
            {o["asset"] for o in self.w["objects"]},
            {"city-kit-roads", "city-kit-suburban", "city-kit-commercial", "prototype-kit", "tree"},
        )
        self.assertEqual(len({o["id"] for o in self.w["objects"]}), len(self.w["objects"]))

    def test_geometry(self):
        self.assertTrue(
            {
                "lane_mark",
                "center_mark",
                "stop_mark",
                "sidewalk",
                "bridge_deck",
                "bridge_soffit",
                "rail_top",
                "rail_side",
                "building_roof",
                "building_wall",
            }
            <= set(self.w["counts"])
        )
        for s in self.w["surfaces"]:
            self.assertEqual(len(s["vertices"]), len(s["normals"]))
            self.assertEqual(len(s["vertices"]) % 3, 0)
            for v in s["vertices"]:
                self.assertTrue(all(math.isfinite(n) for n in v))

    def test_elevation(self):
        rail = [v[1] for s in self.w["surfaces"] if s["kind"] == "rail_top" for v in s["vertices"]]
        self.assertAlmostEqual(max(rail), 6.65)
        self.assertEqual(len(self.w["bridge_edges"]), 2)

    def test_wrong_map(self):
        d = copy.deepcopy(self.d)
        d["revision"] = "bad"
        with self.assertRaises(ValueError):
            build_world(self.net, d)

    def test_seed_changes_world(self):
        d = copy.deepcopy(self.d)
        d["seed"] = 17
        self.assertNotEqual(build_world(self.net, d)["world_hash"], self.w["world_hash"])


class AssetTests(unittest.TestCase):
    def test_catalog(self):
        data = json.loads((ROOT / "third_party/urban-world-assets.json").read_text())
        self.assertEqual(len(data["assets"]), 5)
        self.assertTrue(
            all(a["license"] == "CC0-1.0" and len(a["files"]) == 3 for a in data["assets"])
        )

    def test_missing_asset(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)
            (p / "third_party").mkdir()
            (p / "third_party/urban-world-assets.json").write_text(
                (ROOT / "third_party/urban-world-assets.json").read_text()
            )
            with self.assertRaises(ValueError):
                asset_check(p)


class BridgeShapeRegression(unittest.TestCase):
    def test_observed_netconvert_failure(self):
        path = ROOT / "tests/fixtures/c3e1/observed_zero_internal.net.xml"
        self.assertEqual(
            hashlib.sha256(path.read_bytes()).hexdigest(),
            "a06f68996ca2825346545613a4aa521ccd452f9c62eae46fc18db6408dde51f0",
        )
        root = ET.parse(path).getroot()
        self.assertEqual(len(root.findall(".//lane")), 200)
        bad = {}
        for lane in root.findall(".//lane"):
            pts = [tuple(float(v) for v in p.split(",")) for p in lane.get("shape").split()]
            if any(a[:2] == b[:2] for a, b in zip(pts, pts[1:])):
                bad[lane.get("id")] = (float(lane.get("length")), pts)
        self.assertEqual(set(bad), {f":BR{i}_{j}_0" for i in range(4) for j in range(2)})
        self.assertTrue(
            all(n == 0.1 and len(pts) == 2 and pts[0] == pts[1] for n, pts in bad.values())
        )
        # GD1-B1: the generic importer preserves native point connectors, while
        # the synthetic bridge fixture's stricter geometry preflight still rejects them.
        from shared.geospatial.geometry import PointConnector
        from shared.geospatial.map_model import MapDefinition

        network = read_network(path, "urban-sandbox-01", "e1-v1")
        m = network.map
        actual = {l.lane_id for l in m.lanes if isinstance(l.geometry, PointConnector)}
        self.assertEqual(actual, set(bad))
        self.assertEqual(len(m.lanes), 200)
        for lid, (length_m, pts) in bad.items():
            lane = m.lane_index[lid]
            expected = tuple(p if len(p) == 3 else (*p, 0.0) for p in pts)
            self.assertTrue(m.road_index[lane.road_id].internal)
            self.assertEqual(lane.sumo_length_m, length_m)
            self.assertEqual(lane.geometry.points, expected)
            self.assertEqual(lane.geometry.sample(0), expected[0])
        self.assertEqual(MapDefinition(m.to_dict()).content_hash(), m.content_hash())
        report = network_geometry_report(path, definition())
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["invalid_lane_count"], 8)

    def test_shaped_edge_preserves_profile_and_routes(self):
        d = definition()
        bridge = next(l for l in d["links"] if "shape" in l)
        self.assertEqual(
            link_points(bridge, {n["id"]: n for n in d["nodes"]}),
            [
                (150, -500, 0),
                (150, -340, 0),
                (150, -260, 6),
                (150, 260, 6),
                (150, 340, 0),
                (150, 500, 0),
            ],
        )
        self.assertFalse(any(n["id"].startswith("BR") for n in d["nodes"]))
        self.assertIn(["S1", "BS", "BN", "N1"], d["routes"])
        self.assertIn(["N1", "BN", "BS", "S1"], d["routes"])
        self.assertEqual(d["bridge_links"], [["BS", "BN"]])

    def test_real_input_writer_reverses_shape(self):
        class Install:
            netconvert = "fake-netconvert"

        with tempfile.TemporaryDirectory() as t, patch("urban_world.world.subprocess.run") as call:
            call.side_effect = lambda *args, **kwargs: synthetic_network(
                definition(), kwargs["cwd"] / "sandbox.net.xml"
            )
            work = Path(t) / "run"
            s = write_fixture(work, Install())
            self.assertEqual(s.map_revision, "e1-v2")
            edges = {e.get("id"): e for e in ET.parse(work / "edges.edg.xml").getroot()}
            forward = edges["BS_BN"].get("shape").split()
            reverse = edges["BN_BS"].get("shape").split()
            self.assertEqual(reverse, forward[::-1])
            self.assertEqual(len(forward), 6)
            self.assertFalse(any("BR" in k for k in edges))
            report = json.loads((work / "network_geometry_report.json").read_text())
            self.assertEqual(report["status"], "PASS")
            self.assertEqual(len(report["bridge_profiles"]), 2)

    def test_reject_duplicate_shape(self):
        DefinitionTests().invalid(
            lambda d: next(l for l in d["links"] if "shape" in l)["shape"].insert(0, [150, -500, 0])
        )

    def test_reject_vertical_only_shape(self):
        DefinitionTests().invalid(
            lambda d: next(l for l in d["links"] if "shape" in l)["shape"].insert(0, [150, -500, 6])
        )

    def test_reject_flattened_bridge(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "net.xml"
            d = definition()
            synthetic_network(d, path)
            root = ET.parse(path).getroot()
            for lane in root.findall("edge[@id='BS_BN']/lane"):
                lane.set(
                    "shape",
                    " ".join(",".join(p.split(",")[:2] + ["0"]) for p in lane.get("shape").split()),
                )
            ET.ElementTree(root).write(path, encoding="utf-8")
            r = network_geometry_report(path, d)
            self.assertEqual(r["status"], "FAIL")
            self.assertTrue(
                any(x["reason"] == "bridge elevation range mismatch" for x in r["errors"])
            )

    def test_preflight_stops_before_scenario_creation(self):
        class Install:
            netconvert = "fake-netconvert"

        with tempfile.TemporaryDirectory() as t, patch("urban_world.world.subprocess.run") as call:
            call.side_effect = lambda *args, **kwargs: (
                kwargs["cwd"] / "sandbox.net.xml"
            ).write_bytes(
                (ROOT / "tests/fixtures/c3e1/observed_zero_internal.net.xml").read_bytes()
            )
            work = Path(t) / "run"
            with self.assertRaisesRegex(ValueError, "NetConvert geometry preflight failed"):
                write_fixture(work, Install())
            self.assertFalse((work / "scenario.json").exists())
            self.assertEqual(
                json.loads((work / "network_geometry_report.json").read_text())[
                    "invalid_lane_count"
                ],
                8,
            )

    def test_deck_runs_exclude_ground_approaches(self):
        d = definition()
        l = next(l for l in d["links"] if "shape" in l)
        pts = link_points(l, {n["id"]: n for n in d["nodes"]})
        self.assertEqual(list(profile_runs(pts, True)), [pts[1:-1]])
        self.assertEqual(list(profile_runs(pts, False)), [pts[:2], pts[-2:]])

    def test_new_shaped_network_builds_core_geometry(self):
        with tempfile.TemporaryDirectory() as t:
            net = synthetic_network(definition(), Path(t) / "net.xml")
            g = build_geometry(net)
            w = build_world(net)
            self.assertEqual(w["building_count"], 100)
            self.assertTrue(g["surfaces"])
            self.assertEqual(set(w["bridge_edges"]), {"BS_BN", "BN_BS"})
            verts = [v for s in w["surfaces"] if s["kind"] == "rail_top" for v in s["vertices"]]
            self.assertAlmostEqual(max(v[1] for v in verts), 6.65)
            self.assertLessEqual(max(abs(v[2]) for v in verts), 340.001)
