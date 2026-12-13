import copy, json, sys, tempfile, unittest, xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps/urban-simulator/backend"))
from shared.geospatial.geometry import Polyline, PointConnector
from shared.geospatial.map_model import MapDefinition
from shared.foundation.validation import ValidationError
from geometry_pipeline.map_packages import load_package, validate_routes, safe_file, check_observer
from geometry_pipeline.mesh import build_geometry
from urban_world.live import signal_heads
from simulator_ui.controller import WorkspaceController

PKG = ROOT / "scenarios/dn-urban-arterial/r1"


class RealMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.meta, cls.scenario, cls.net = load_package(PKG)

    def test_real_inventory(self):
        m = self.net.map
        self.assertEqual(len(m.lanes), 9114)
        self.assertEqual(len(m.roads), 7211)
        self.assertEqual(len(m.connections), 11579)
        self.assertEqual(sum(isinstance(l.geometry, PointConnector) for l in m.lanes), 76)

    def test_point_semantics(self):
        p = PointConnector(((1, 2, 3), (1, 2, 3)))
        self.assertEqual(p.bounds(), ((1.0, 2.0, 3.0), (1.0, 2.0, 3.0)))
        self.assertEqual(p.sample(0), (1.0, 2.0, 3.0))
        with self.assertRaises(ValidationError):
            p.sample(0.1)
        with self.assertRaises(ValidationError):
            Polyline(((1, 2, 3), (1, 2, 3)))
        with self.assertRaises(ValidationError):
            PointConnector(((1, 2, 3), (1, 2, 4)))

    def test_strict_normal_lane(self):
        data = self.net.map.to_dict()
        roads = {r["road_id"]: r for r in data["roads"]}
        lane = next(l for l in data["lanes"] if not roads[l["road_id"]]["internal"])
        lane["geometry"] = [[0, 0, 0], [0, 0, 0]]
        lane["sumo_length_m"] = 0.1
        with self.assertRaises(ValidationError):
            MapDefinition(data)

    def test_roundtrip(self):
        self.assertEqual(
            MapDefinition(self.net.map.to_dict()).content_hash(), self.net.map.content_hash()
        )

    def test_full_mesh(self):
        g = build_geometry(self.net)
        self.assertEqual(g["map_hash"], self.net.map.content_hash())
        self.assertGreater(sum(len(s["vertices"]) // 3 for s in g["surfaces"]), 24000)

    def test_signal_and_wire(self):
        h = signal_heads(PKG / "network.net.xml", self.net.map.georeference)
        self.assertEqual(len(h), 393)
        self.assertLess(check_observer(self.net, h), 8 * 1024**2)

    def test_selection(self):
        w = WorkspaceController({"m01": (self.scenario, self.net)}, lambda *_: None, "m01")
        self.assertEqual(w.map_message()["catalog"][0]["key"], "m01")
        self.assertEqual(w.urban["world_kind"], "real_l1")
        self.assertEqual(w.urban["building_count"], 0)

    def test_unsafe_paths(self):
        for name in ("../network.net.xml", "C:/network.net.xml", "another.net.xml"):
            with self.assertRaises(ValidationError):
                safe_file(PKG, name)

    def test_route_quarantine(self):
        n = ET.parse(PKG / "network.net.xml").getroot()
        r = ET.parse(PKG / "demand.rou.xml").getroot()
        q = json.loads((PKG / "restrictions.json").read_text(encoding="utf-8"))
        self.assertEqual(validate_routes(n, r, q), 6)
        r.find("vehicle/route").set("edges", "1280219267 1280219250")
        with self.assertRaises(ValidationError):
            validate_routes(n, r, q)


if __name__ == "__main__":
    unittest.main()
