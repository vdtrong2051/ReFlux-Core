import json, struct, sys, tempfile, unittest, zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts import gd1d1_validate as v


class VisualTiles(unittest.TestCase):
    def test_roundtrip_and_tamper(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "tile.d1bin"
            r = struct.pack(
                "<18f", 0, 0, 0, 0.5, 0.4, 0.3, 1, 0, 0, 0.5, 0.4, 0.3, 0, 0, 1, 0.5, 0.4, 0.3
            )
            p.write_bytes(b"D1Z1" + struct.pack("<I", 3) + zlib.compress(r))
            row = {"vertices": 3, "sha256": v.sha(p)}
            self.assertEqual(v.validate_tile(p, row), 3)
            p.write_bytes(p.read_bytes() + b"x")
            self.assertRaises(ValueError, v.validate_tile, p, row)

    def test_bad_rgb(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "tile"
            p.write_bytes(
                b"D1Z1" + struct.pack("<I", 3) + zlib.compress(struct.pack("<18f", *([2.0] * 18)))
            )
            self.assertRaises(ValueError, v.validate_tile, p, {"vertices": 3, "sha256": v.sha(p)})

    def test_bad_length(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "tile"
            p.write_bytes(b"D1Z1" + struct.pack("<I", 3) + zlib.compress(b"x" * 100))
            self.assertRaises(ValueError, v.validate_tile, p, {"vertices": 3, "sha256": v.sha(p)})

    def test_product_packages(self):
        root = ROOT / "apps/urban-simulator/godot/rendering/gis"
        ids = v.identities()
        for k, mid in v.MAPS.items():
            with self.subTest(k=k):
                r = v.validate_map(root / mid, ids[k], deep=False)
                self.assertGreater(r["counts"]["buildings"], 0)
                self.assertGreater(r["tiles"], 0)


if __name__ == "__main__":
    unittest.main()
