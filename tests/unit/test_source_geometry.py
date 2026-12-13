import sys, unittest, tempfile, json
from pathlib import Path
from dataclasses import dataclass

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from gd1b2_render_geometry import inspect_ring, derive, repair_network, signed_area, network_ledger


class GeometryRepair(unittest.TestCase):
    def setUp(self):
        self.bow = ((0.0, 0.0, 1.0), (2.0, 2.0, 2.0), (0.0, 2.0, 3.0), (2.0, 0.0, 4.0))
        self.square = ((0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (2.0, 2.0, 0.0), (0.0, 2.0, 0.0))

    def test_valid_unchanged(self):
        self.assertEqual(inspect_ring(self.square), (None, False))

    def test_bow_tie_preserves_3d_vertices(self):
        row, deg = inspect_ring(self.bow)
        self.assertFalse(deg)
        self.assertEqual(row["crossing_reversals"], 1)
        self.assertEqual(set(self.bow[i] for i in row["permutation"]), set(self.bow))
        q = tuple(self.bow[i] for i in row["permutation"])
        self.assertEqual(abs(signed_area(q)), 4.0)
        self.assertEqual(inspect_ring(q), (None, False))

    def test_collinear_keeps_degenerate_policy(self):
        self.assertEqual(
            inspect_ring(((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0))), (None, True)
        )

    def test_point_and_line(self):
        self.assertEqual(inspect_ring(((0.0, 0.0, 0.0),) * 2), (None, True))
        self.assertEqual(inspect_ring(((0.0, 0.0, 0.0), (2.0, 0.0, 0.0))), (None, True))

    def test_ring_closure(self):
        self.assertEqual(inspect_ring(self.square + self.square[:1]), (None, False))

    def test_nonadjacent_touch_rejected(self):
        with self.assertRaises(ValueError):
            inspect_ring(
                (
                    (0.0, 0.0, 0.0),
                    (4.0, 0.0, 0.0),
                    (4.0, 4.0, 0.0),
                    (2.0, 0.0, 0.0),
                    (0.0, 4.0, 0.0),
                )
            )

    def test_nonadjacent_repeat_rejected(self):
        with self.assertRaises(ValueError):
            inspect_ring(self.square + (self.square[1],))

    def test_conflicting_z_rejected(self):
        with self.assertRaises(ValueError):
            inspect_ring(((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), *self.square[1:]))

    def test_ledger_tamper_and_map_identity(self):
        @dataclass(frozen=True)
        class Network:
            map: object
            junction_shapes: tuple
            raw_sha256: str

        n = Network(object(), (("a", self.bow), ("b", self.square)), "0" * 64)
        ledger, q = derive(n.junction_shapes, n.raw_sha256)
        fixed = repair_network(n, ledger)
        self.assertIs(fixed.map, n.map)
        self.assertEqual(fixed.raw_sha256, n.raw_sha256)
        self.assertEqual(fixed.junction_shapes, q)
        self.assertEqual(fixed.junction_shapes[1], n.junction_shapes[1])
        ledger["repairs"][0]["permutation"].reverse()
        with self.assertRaisesRegex(ValueError, "ledger differs"):
            repair_network(n, ledger)

    def test_xml_ledger_binding(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "network.net.xml"
            p.write_text(
                '<net><junction id="j" shape="0,0 2,2 0,2 2,0"/><junction id="i" type="internal" shape="0,0 2,2 0,2 2,0"/></net>'
            )
            l = network_ledger(p)
            self.assertEqual(l["checked_junctions"], 1)
            self.assertEqual(l["repairs"][0]["junction_id"], "j")
            p.write_text(p.read_text() + "\n")
            self.assertNotEqual(l["network_sha256"], network_ledger(p)["network_sha256"])


if __name__ == "__main__":
    unittest.main()
