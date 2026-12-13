"""Observed E1 NetConvert fixture plus offline live-world invariants. No simulated runtime PASS."""

import copy, json, math, sys, tempfile, unittest
from pathlib import Path
from collections import Counter, defaultdict
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend")]
from geometry_pipeline.network import read_network
from urban_world.live import (
    CATALOG,
    MIX,
    load_routes,
    signal_heads,
    signal_vector,
    mixed_routes,
    make_urban_load,
)
from urban_world.evidence import validate_live, validate_checkpoint
from core.traffic.scenario import Scenario

NET = ROOT / "tests/fixtures/c3e2/e1_sandbox_observed.net.xml"


class SignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ref = read_network(NET, "urban-sandbox-01", "e1-v2").map.georeference
        cls.heads = signal_heads(NET, cls.ref)
        cls.root = ET.parse(NET).getroot()

    def test_exact_links(self):
        expected = Counter(
            (
                c.get("tl"),
                int(c.get("linkIndex")),
                c.get("from") + "_" + c.get("fromLane"),
                c.get("to") + "_" + c.get("toLane"),
            )
            for c in self.root.findall("connection")
            if c.get("tl")
        )
        self.assertEqual(
            Counter((h["tls"], h["index"], h["from_lane"], h["to_lane"]) for h in self.heads),
            expected,
        )
        self.assertEqual(len(self.heads), 88)

    def test_unique_ids(self):
        self.assertEqual(len({h["id"] for h in self.heads}), len(self.heads))

    def test_six_intersections(self):
        self.assertEqual(len({h["tls"] for h in self.heads}), 6)

    def test_positions(self):
        self.assertTrue(
            all(math.isfinite(v) for h in self.heads for v in h["position"] + h["mount"])
        )
        self.assertTrue(all(abs(h["position"][1] - h["mount"][1] - 5) < 1e-5 for h in self.heads))

    def test_authoritative_state(self):
        signals = [
            {"id": t.get("id"), "state": t.find("phase").get("state")}
            for t in self.root.findall("tlLogic")
        ]
        states = signal_vector(self.heads, signals)
        self.assertEqual(set(states), {h["id"] for h in self.heads})
        for h in self.heads:
            self.assertEqual(
                states[h["id"]],
                next(s["state"][h["index"]] for s in signals if s["id"] == h["tls"]),
            )

    def test_missing_state_is_unknown(self):
        self.assertEqual(set(signal_vector(self.heads, []).values()), {"?"})

    def test_bad_index_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root = copy.deepcopy(self.root)
            next(c for c in root.findall("connection") if c.get("tl")).set("linkIndex", "1000")
            p = Path(t) / "net.xml"
            ET.ElementTree(root).write(p)
            with self.assertRaises(ValueError):
                signal_heads(p, self.ref)

    def test_missing_mapping_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            root = copy.deepcopy(self.root)
            root.remove(next(c for c in root.findall("connection") if c.get("tl")))
            p = Path(t) / "net.xml"
            ET.ElementTree(root).write(p)
            with self.assertRaises(ValueError):
                signal_heads(p, self.ref)


class LoadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.net = ET.parse(NET).getroot()
        cls.edges = {
            e.get("id"): e for e in cls.net.findall("edge") if not e.get("id").startswith(":")
        }
        cls.connections = {
            (c.get("from"), c.get("to"), c.get("fromLane")) for c in cls.net.findall("connection")
        }
        cls.pairs = {(a, b) for a, b, _ in cls.connections}
        cls.loads = {n: load_routes(NET, n) for n in (200, 500, 1000)}

    def test_count(self):
        for n, r in self.loads.items():
            self.assertEqual(len(r.findall("vehicle")), n)

    def test_four_types(self):
        for r in self.loads.values():
            self.assertEqual(set(v.get("type") for v in r.findall("vehicle")), set(CATALOG))

    def test_determinism(self):
        self.assertEqual(ET.tostring(self.loads[1000]), ET.tostring(load_routes(NET, 1000)))

    def test_no_dead_end_routes(self):
        for r in self.loads[1000].findall("route"):
            edges = r.get("edges").split()
            self.assertTrue(all((a, b) in self.pairs for a, b in zip(edges, edges[1:])))
            self.assertGreaterEqual(
                sum(float(self.edges[e].find("lane").get("length")) for e in edges[1:]), 1800
            )

    def test_lane_valid_first_turn(self):
        r = self.loads[1000]
        routes = {v.get("id"): v.get("edges").split() for v in r.findall("route")}
        for v in r.findall("vehicle"):
            a, b = routes[v.get("route")][:2]
            self.assertIn((a, b, v.get("departLane")), self.connections)

    def test_stopped_front_first_and_gap(self):
        r = self.loads[1000]
        routes = {v.get("id"): v.get("edges").split() for v in r.findall("route")}
        last = {}
        for v in r.findall("vehicle"):
            self.assertEqual(v.get("departSpeed"), "0")
            self.assertEqual(v.get("depart"), "0")
            k = (routes[v.get("route")][0], v.get("departLane"))
            pos = float(v.get("departPos"))
            if k in last:
                self.assertGreaterEqual(last[k][0] - pos, last[k][1] + 5 - 1e-6)
            last[k] = (pos, CATALOG[v.get("type")]["length"])

    def test_lanes_length_bounds(self):
        r = self.loads[1000]
        routes = {v.get("id"): v.get("edges").split() for v in r.findall("route")}
        for v in r.findall("vehicle"):
            edge = self.edges[routes[v.get("route")][0]]
            lane = next(l for l in edge.findall("lane") if l.get("index") == v.get("departLane"))
            pos = float(v.get("departPos"))
            self.assertLess(pos, float(lane.get("length")))
            self.assertGreater(pos, CATALOG[v.get("type")]["length"])

    def test_vehicle_dimensions(self):
        r = self.loads[1000]
        for v in r.findall("vType"):
            s = CATALOG[v.get("id")]
            self.assertEqual(float(v.get("length")), s["length"])
            self.assertEqual(float(v.get("width")), s["width"])
            self.assertEqual(v.get("vClass"), s["vclass"])
            self.assertEqual(v.get("speedDev"), "0")
        self.assertLess(CATALOG["motorcycle"]["width"], CATALOG["car"]["width"])

    def test_no_unsafe_overload(self):
        with self.assertRaisesRegex(ValueError, "capacity"):
            load_routes(NET, 2000)

    def test_make_load_keeps_network(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)
            (p / "sandbox.net.xml").write_bytes(NET.read_bytes())
            s = Scenario("urban-sandbox-01", "e1-v2", p / "sandbox.sumocfg", 100, 42)
            b = make_urban_load(p / "load", s, 200)
            self.assertEqual((p / "load/sandbox.net.xml").read_bytes(), NET.read_bytes())
            self.assertEqual(b.map_id, s.map_id)
            self.assertNotIn("insertionChecks", (p / "load/routes.rou.xml").read_text())

    def test_normal_routes_preserved(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "routes.xml"
            r = ET.Element("routes")
            ET.SubElement(r, "vType", id="car")
            ET.SubElement(r, "route", id="a", edges="J00_J10 J10_J20")
            for i in range(20):
                ET.SubElement(r, "vehicle", id=str(i), route="a", type="car", depart=str(i))
            ET.ElementTree(r).write(p)
            mixed_routes(p)
            new = ET.parse(p).getroot()
            self.assertEqual(
                [v.get("depart") for v in new.findall("vehicle")], [str(i) for i in range(20)]
            )
            self.assertEqual(set(v.get("type") for v in new.findall("vehicle")), set(CATALOG))


class EvidenceTests(unittest.TestCase):
    def sample(self):
        trace = {str(i): {"h": "r" if i < 5 else "G"} for i in range(1, 11)}
        ui = {
            "signal_samples": copy.deepcopy(trace),
            "rendered_types": list(CATALOG),
            "signal_mismatches": 0,
            "world_stats": {"buildings": 100},
        }
        return ui, trace

    def test_valid_signal_report(self):
        u, t = self.sample()
        validate_live(u, t, CATALOG, "bench")

    def test_missing_classes(self):
        u, t = self.sample()
        self.assertRaises(ValueError, validate_live, u, t, ["car"], "bench")

    def test_bad_color(self):
        u, t = self.sample()
        u["signal_mismatches"] = 1
        self.assertRaises(ValueError, validate_live, u, t, CATALOG, "bench")

    def test_wrong_signal(self):
        u, t = self.sample()
        u["signal_samples"]["1"]["h"] = "G"
        self.assertRaises(ValueError, validate_live, u, t, CATALOG, "bench")

    def test_insufficient_samples(self):
        u, t = self.sample()
        u["signal_samples"] = {}
        self.assertRaises(ValueError, validate_live, u, t, CATALOG, "bench")

    def test_missing_world(self):
        u, t = self.sample()
        u["world_stats"] = {}
        self.assertRaises(ValueError, validate_live, u, t, CATALOG, "bench")

    def test_no_old_checkpoint(self):
        self.assertRaises(
            ValueError, validate_checkpoint, {"status": "PASS", "smoke": {"status": "PASS"}}
        )

    def valid(self):
        metric = dict(
            fps_median=60,
            p95_frame_ms=25,
            p95_latency_ms=30,
            drop_pct=0,
            p95_step_ms=20,
            world_hash="hash",
            vehicle_types=list(CATALOG),
            overview={"fps_median": 60, "p95_frame_ms": 25},
            close={"fps_median": 60, "p95_frame_ms": 25},
            lod_seen={"near": 10, "far": 10},
            duration_ms=59900,
        )
        return dict(
            status="PASS",
            smoke={"status": "PASS"},
            urban={"status": "PASS", "world_stats": {"world_hash": "hash"}},
            headless={
                "status": "PASS",
                "world_hash": "hash",
                "vehicle_types": list(CATALOG),
                "ticks": 1800,
                "elevated_vehicle_count": 1,
            },
            benchmarks=[dict(metric, expected=n) for n in (200, 500, 1000)],
            preflights=[
                dict(status="PASS", expected=n, ticks=600, min_steady=n, max_active=n, exit_code=0)
                for n in (200, 500, 1000)
            ],
        )

    def test_valid_checkpoint(self):
        validate_checkpoint(self.valid())

    def test_missing_benchmark(self):
        d = self.valid()
        d["benchmarks"].pop()
        self.assertRaises(ValueError, validate_checkpoint, d)

    def test_wrong_world(self):
        d = self.valid()
        d["benchmarks"][0]["world_hash"] = "wrong"
        self.assertRaises(ValueError, validate_checkpoint, d)

    def test_bad_fps(self):
        d = self.valid()
        d["benchmarks"][0]["close"]["fps_median"] = 20
        self.assertRaises(ValueError, validate_checkpoint, d)

    def test_preflight_wrong_count(self):
        d = self.valid()
        d["preflights"][0]["min_steady"] = 199
        self.assertRaises(ValueError, validate_checkpoint, d)
