import json, sys, unittest, xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend")]
from scripts import prepare_gd1b4 as b4
from geometry_pipeline.map_packages import (
    extend_catalog,
    load_package,
    check_observer,
    verify_selected_package,
)
from simulator_ui.controller import WorkspaceController
from shared.contracts.observer_v1 import MAX_BYTES, encode_wire


class B4Packages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = extend_catalog({})

    def test_catalog_and_history(self):
        self.assertTrue(set(b4.MAPS) <= set(self.catalog))
        for key, mid in b4.MAPS.items():
            with self.subTest(key=key):
                m, s, n = load_package(ROOT / "scenarios" / mid / "r1")
                self.assertEqual(s.map_revision, "r1")
                s2, n2 = self.catalog[key]
                self.assertEqual(s2.map_revision, "r2")
                self.assertNotEqual(n.map.content_hash(), n2.map.content_hash())

    def test_packages_and_visual_context(self):
        for key, mid in b4.MAPS.items():
            with self.subTest(key=key):
                s, n = self.catalog[key]
                f = s.config_file.parent
                ledger = b4.b2.read(f / "candidate_manifest.json")
                r = b4.b2.read(f / "restrictions.json")
                net = b4.b2.xml(f / "network.net.xml", "net")
                routes = b4.b2.xml(f / "demand.rou.xml", "routes")
                self.assertGreater(b4.validate(net, routes, r, ledger), 0)
                verify_selected_package(s, n)
                visual = b4.b2.read(f / "visual_roads.json")
                self.assertTrue(visual["roads"])
                self.assertFalse(set(ledger["selected"]) & {x["osm_way"] for x in visual["roads"]})
                self.assertEqual(
                    set(ledger["selected"]),
                    {x.get("id") for x in b4.b2.xml(f / "source.osm", "osm").findall("way")},
                )
                self.assertTrue(set(ledger["core"]) <= set(ledger["selected"]))
                w = WorkspaceController(self.catalog, lambda *_: None, key)
                self.assertLessEqual(check_observer(n, w.heads), MAX_BYTES)
                self.assertLessEqual(len(encode_wire(w.map_message()).encode()), MAX_BYTES)
                self.assertTrue(w.geometry["surfaces"])
                self.assertEqual(n.map.content_hash(), w.geometry["map_hash"])

    def test_core_and_detours(self):
        for key in ("m01", "m02", "m03"):
            s, n = self.catalog[key]
            f = s.config_file.parent
            r = b4.b2.read(f / "restrictions.json")
            l = b4.b2.read(f / "candidate_manifest.json")
            self.assertTrue(all(l["required"].values()))
            if key == "m01":
                self.assertTrue({"696204911", "35950952"} <= set(l["required"]["tran cao van"]))
                self.assertEqual(r["coverage"]["tran cao van"]["directions"], 2)
                for path in r["coverage"]["tran cao van"]["paths"]:
                    self.assertTrue({"696204911", "35950952"} <= set(map(b4.b2.source_id, path)))
            else:
                for k in ("main", "alternate"):
                    self.assertEqual(r["coverage"][k]["directions"], 2)
                self.assertEqual(len(r["coverage"]["same_od_detours"]), 2)
                for x in r["coverage"]["same_od_detours"]:
                    self.assertEqual(
                        (x["normal"][0], x["normal"][-1]), (x["detour"][0], x["detour"][-1])
                    )
                    self.assertFalse(
                        set(map(b4.b2.source_id, x["detour"])) & set(l["groups"]["main"])
                    )
                    self.assertTrue(
                        set(map(b4.b2.source_id, x["detour"])) & set(l["groups"]["alternate"])
                    )

    def test_m04_north(self):
        s, n = self.catalog["m04"]
        f = s.config_file.parent
        r = b4.b2.read(f / "restrictions.json")
        h = r["highway"]["probes"]
        self.assertGreaterEqual(h["north_approach"]["north_reach_m"], 4000)
        self.assertGreaterEqual(h["north_approach"]["path_length_m"], 4000)
        self.assertFalse(h["north_approach"]["censored_below_4km"])
        self.assertFalse(set(h["unavailable"]) & {"ql14b_to_motorway", "motorway_to_ql14b"})

    def test_modified_route_rejected(self):
        s, n = self.catalog["m03"]
        f = s.config_file.parent
        r = b4.b2.read(f / "restrictions.json")
        l = b4.b2.read(f / "candidate_manifest.json")
        net = b4.b2.xml(f / "network.net.xml", "net")
        routes = b4.b2.xml(f / "demand.rou.xml", "routes")
        routes.find("vehicle/route").set("edges", "invalid invalid")
        with self.assertRaises(ValueError):
            b4.validate(net, routes, r, l)


class B4BoundedLaneJoin(unittest.TestCase):
    def test_actual_sharp_native_lane(self):
        from geometry_pipeline.mesh import strip, surface
        from shared.geospatial.coordinates import GeoReference

        p = ((4256.16, 4717.09, 0.0), (4256.86, 4714.03, 0.0), (4256.14, 4717.19, 0.0))
        with self.assertRaisesRegex(ValueError, "Sharp join"):
            strip(p, 3.2)
        tri = strip(p, 3.2, bounded_joins=True)
        self.assertEqual(len(tri), 5)
        ref = GeoReference("LOCAL_METRIC", (0.0, 0.0), (0.0, 0.0, 0.0))
        self.assertEqual(len(surface("lane", "1282715053_0", tri, ref)["vertices"]), 15)
        import math

        for t in tri:
            for v in t:
                self.assertLessEqual(min(math.dist(v, q) for q in p), 1.60000001)

    def test_reversal_bounded_and_normal_unchanged(self):
        from geometry_pipeline.mesh import strip

        p = ((0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        self.assertEqual(len(strip(p, 3.2, bounded_joins=True)), 4)
        normal = ((0.0, 0.0, 0.0), (10.0, 0.0, 1.0), (10.0, 10.0, 1.0))
        self.assertEqual(strip(normal, 3.2), strip(normal, 3.2, bounded_joins=True))
        with self.assertRaisesRegex(ValueError, "Zero-length"):
            strip(((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)), 3.2, bounded_joins=True)


if __name__ == "__main__":
    unittest.main()
