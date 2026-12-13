import sys, tempfile, unittest, copy
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from c6_soak_fixture import CYCLE, scaled_definition, balanced_routes, fixture_hashes
from c6_checks import sha

TYPES = {"car": {"length": 4.5}, "bus": {"length": 10}}
MIX = ("car", "bus")


def add_types(root):
    for k in TYPES:
        ET.SubElement(root, "vType", id=k, length=str(TYPES[k]["length"]))


def make_network(path, length=2400, missing=False):
    root = ET.Element("net")
    for seq in (CYCLE, tuple(reversed(CYCLE))):
        edges = [a + "_" + b for a, b in zip(seq, seq[1:] + seq[:1])]
        for i, e in enumerate(edges):
            row = ET.SubElement(root, "edge", id=e)
            ET.SubElement(row, "lane", index="0", length=str(length), speed="13.89")
            ET.SubElement(row, "lane", index="1", length=str(length), speed="13.89")
            if not missing or i:
                ET.SubElement(
                    root,
                    "connection",
                    {"from": e, "to": edges[(i + 1) % len(edges)], "fromLane": "0", "toLane": "0"},
                )
    ET.ElementTree(root).write(path)


def make_def():
    return {
        "map_id": "urban-sandbox-01",
        "revision": "a",
        "nodes": [{"x": 2, "y": -3, "z": 6}],
        "links": [{"shape": [[3, 4, 6]]}],
        "support_points": [[2, 3, 0]],
        "bounds": [-5, -5, 5, 5],
        "buildings": {"spacing_m": 25, "count": 100, "margin_m": 4, "clearance_m": 2},
    }


class Fix01(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        self.net = self.d / "net.xml"
        self.routes = self.d / "routes.xml"

    def generate(self, **kw):
        make_network(self.net, **kw)
        return balanced_routes(self.net, self.routes, TYPES, MIX, add_types)

    def test_scaled_xy_preserves_elevation(self):
        d = make_def()
        before = copy.deepcopy(d)
        a = scaled_definition(d, 4)
        self.assertEqual(d, before)
        self.assertEqual(a["nodes"][0], {"x": 8, "y": -12, "z": 6})
        self.assertEqual(a["links"][0]["shape"][0], [12, 16, 6])
        self.assertEqual(a["buildings"]["count"], 100)

    def test_new_revision(self):
        self.assertEqual(scaled_definition(make_def(), 6)["revision"], "c6-soak-s6")

    def test_scale_bound(self):
        with self.assertRaises(RuntimeError):
            scaled_definition(make_def(), 100)

    def test_exact_balanced_counts(self):
        r = self.generate()
        self.assertEqual(r["direction_counts"], [500, 500])
        self.assertEqual(len(ET.parse(self.routes).findall("vehicle")), 1000)

    def test_routes_repeat_legal_connections(self):
        r = self.generate()
        allowed = {(x.get("from"), x.get("to")) for x in ET.parse(self.net).findall("connection")}
        for route in ET.parse(self.routes).findall("route"):
            walk = route.get("edges").split()
            self.assertTrue(all(x in allowed for x in zip(walk, walk[1:])))
        self.assertTrue(all(x["distance_m"] >= r["route_distance_floor_m"] for x in r["routes"]))

    def test_depart_lanes_and_positions(self):
        self.generate()
        groups = {}
        for v in ET.parse(self.routes).findall("vehicle"):
            self.assertEqual(v.get("departLane"), "0")
            self.assertEqual(v.get("departSpeed"), "0")
            groups.setdefault(v.get("route"), []).append(
                (float(v.get("departPos")), TYPES[v.get("type")]["length"])
            )
        for g in groups.values():
            self.assertTrue(all(a[0] - a[1] - b[0] >= 7.999 for a, b in zip(g, g[1:])))
            self.assertTrue(all(pos > length for pos, length in g))

    def test_deterministic(self):
        self.generate()
        a = sha(self.routes)
        self.generate()
        self.assertEqual(a, sha(self.routes))

    def test_missing_connection_refused(self):
        with self.assertRaises(RuntimeError):
            self.generate(missing=True)

    def test_capacity_refused(self):
        with self.assertRaises(RuntimeError):
            self.generate(length=60)

    def test_fixture_hash_drift(self):
        from types import SimpleNamespace

        for n in ("sandbox.net.xml", "routes.rou.xml", "sandbox.sumocfg", "scenario.json"):
            (self.d / n).write_text(n)
        s = SimpleNamespace(config_file=self.d / "sandbox.sumocfg")
        a = fixture_hashes(s)
        (self.d / "routes.rou.xml").write_text("changed")
        self.assertNotEqual(a, fixture_hashes(s))


class BrowserLaneTest(unittest.IsolatedAsyncioTestCase):
    async def test_dedicated_event_loop(self):
        import asyncio, threading
        from verify_c6_soak import BrowserLane

        main = threading.get_ident()
        seen = []

        class Fake:
            errors = []

            async def start(self):
                self.ident = threading.get_ident()
                self.loop = asyncio.get_running_loop()
                return self.ident

            async def js(self, value):
                assert (
                    self.ident == threading.get_ident() and self.loop is asyncio.get_running_loop()
                )
                return value

            async def stop(self):
                seen.append(threading.get_ident())

        lane = BrowserLane(Fake)
        try:
            tid = await lane.call("start")
            self.assertNotEqual(tid, main)
            self.assertEqual(await lane.call("js", "ok"), "ok")
            self.assertEqual(await lane.call("errors"), [])
        finally:
            await lane.close()
        self.assertEqual(seen, [tid])
        self.assertFalse(lane.thread.is_alive())

    async def test_browser_failure_propagated_and_cleanup(self):
        from verify_c6_soak import BrowserLane

        seen = []

        class Fake:
            async def start(self):
                raise RuntimeError("CDP failed")

            async def stop(self):
                seen.append(True)

        lane = BrowserLane(Fake)
        try:
            with self.assertRaisesRegex(RuntimeError, "CDP failed"):
                await lane.call("start")
        finally:
            await lane.close()
        self.assertEqual(seen, [True])
        self.assertFalse(lane.thread.is_alive())


if __name__ == "__main__":
    unittest.main()
