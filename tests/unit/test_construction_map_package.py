import sys, unittest, math, tempfile, json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend"), str(ROOT / "scripts")]
from prepare_gd1b2 import norm, source_id, slope_envelope, MAPS, xml
from geometry_pipeline.map_packages import extend_catalog, load_package, check_observer
from simulator_ui.controller import WorkspaceController


class B2Algorithm(unittest.TestCase):
    def test_names(self):
        self.assertEqual(norm("Đường Cách Mạng Tháng Tám"), "cach mang thang tam")
        self.assertEqual(norm("Cầu Hoà Xuân"), "cau hoa xuan")

    def test_id(self):
        self.assertEqual(source_id("-123#2"), "123")

    def test_slope(self):
        a = slope_envelope([0, 10, 0], [[(1, 1)], [(0, 1), (2, 1)], [(1, 1)]])
        self.assertTrue(all(abs(x - y) <= 1.00000001 for x, y in zip(a, a[1:])))
        self.assertEqual(a[0], a[2])

    def test_constant(self):
        self.assertEqual(slope_envelope([5, 5], [[(1, 1)], [(0, 1)]]), [5, 5])

    def test_xml_reject(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x"
            p.write_text("<!DOCTYPE osm><osm/>")
            self.assertRaises(ValueError, xml, p, "osm")


class B2Packages(unittest.TestCase):
    def test_maps(self):
        c = extend_catalog({})
        self.assertTrue({"m01", "m02", "m03"} <= set(c))
        self.assertEqual(len({c[k][1].map.content_hash() for k in ("m01", "m02", "m03")}), 3)
        for k in ("m02", "m03"):
            m, s, n = load_package(ROOT / "scenarios" / MAPS[k]["map_id"] / "r1")
            c[k] = (s, n)
            self.assertEqual(m["map_id"], MAPS[k]["map_id"])
            self.assertEqual(m["quality"], "L1")
            w = WorkspaceController(c, lambda *_: None, k)
            self.assertLessEqual(check_observer(n, w.heads), 8 * 1024 * 1024)
            self.assertTrue(w.heads)
            e = json.loads(
                (s.config_file.parent / "event_metadata.json").read_text(encoding="utf-8")
            )
            self.assertEqual(e["status"], "DOCUMENTED_NOT_ACTUATED")
            from geometry_pipeline.network import read_network

            original = read_network(
                s.config_file.parent / "network.net.xml", m["map_id"], m["revision"]
            )
            self.assertEqual(n.map.content_hash(), original.map.content_hash())
            self.assertEqual(n.raw_sha256, original.raw_sha256)
            ledger = json.loads(
                (s.config_file.parent / "render_junction_repairs.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                set(w.geometry["skipped_degenerate_junctions"]), set(ledger["degenerate_junctions"])
            )
            self.assertEqual(len(ledger["repairs"]), 4 if k == "m02" else 9)
            self.assertNotEqual(n.geometry_hash(), original.geometry_hash())
