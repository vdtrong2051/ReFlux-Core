"""Offline acquisition unit tests; not native map acceptance."""

import gzip, hashlib, json, sys, tempfile, unittest, xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from prepare_gd1b2 import acquire, normalize_offline, osm_index, MAPS

SPEC = dict(MAPS["m02"])
SPEC["bbox"] = (16.015, 108.193, 16.049, 108.244)
BASE = """<osm version="0.6" generator="test">
<bounds minlat="16.00" minlon="108.18" maxlat="16.10" maxlon="108.26"/>
<node id="1" lat="16.02" lon="108.2" user="test-account" uid="111" changeset="123"/>
<node id="2" lat="16.03" lon="108.21"/>
<node id="3" lat="16.09" lon="108.25"/>
<node id="4" lat="16.08" lon="108.25"/>
<way id="10"><nd ref="1"/><nd ref="2"/><tag k="highway" v="primary"/><tag k="name" v="Test"/></way>
<way id="11"><nd ref="2"/><nd ref="3"/><tag k="highway" v="secondary"/></way>
<way id="12"><nd ref="3"/><nd ref="4"/><tag k="highway" v="secondary"/></way>
<relation id="20"><member type="way" ref="10" role="from"/><member type="node" ref="2" role="via"/><member type="way" ref="11" role="to"/><tag k="type" v="restriction"/><tag k="restriction" v="no_left_turn"/></relation>
<relation id="21"><member type="way" ref="999" role="outer"/><tag k="type" v="multipolygon"/></relation>
</osm>"""


class Offline(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.root = Path(self.t.name)
        self.src = self.root / "extract.osm.gz"
        self.out = self.root / "normalized.osm"

    def tearDown(self):
        self.t.cleanup()

    def put(self, text=BASE):
        self.src.write_bytes(gzip.compress(text.encode("utf8")))

    def test_unknown_snapshot(self):
        self.put()
        m = normalize_offline(self.src, self.out, SPEC)
        r, d, s = osm_index(self.out)
        self.assertIsNone(s)
        self.assertEqual(m["snapshot_status"], "not_provided")
        self.assertEqual(set(d["way"]), {"10", "11"})
        self.assertEqual(set(d["relation"]), {"20"})
        self.assertEqual(set(d["node"]), {"1", "2", "3"})
        self.assertNotIn("user", d["node"]["1"].attrib)
        self.assertEqual(m["source_file_sha256"], hashlib.sha256(self.src.read_bytes()).hexdigest())
        self.assertEqual(d["way"]["10"].find("tag[@k='name']").get("v"), "Test")

    def test_real_timestamp(self):
        self.put(
            BASE.replace('generator="test"', 'generator="test" timestamp="2026-12-01T00:00:00Z"')
        )
        m = normalize_offline(self.src, self.out, SPEC)
        self.assertEqual(m["snapshot"], "2026-12-01T00:00:00+00:00")
        self.assertEqual(osm_index(self.out)[2], m["snapshot"])

    def test_meta_timestamp(self):
        self.put(BASE.replace("<bounds", '<meta osm_base="2026-12-01T01:00:00Z"/><bounds', 1))
        m = normalize_offline(self.src, self.out, SPEC)
        self.assertEqual(m["snapshot"], "2026-12-01T01:00:00+00:00")

    def test_wrong_bounds(self):
        self.put(BASE.replace('maxlat="16.10"', 'maxlat="16.025"'))
        self.assertRaisesRegex(
            ValueError, "do not cover", normalize_offline, self.src, self.out, SPEC
        )

    def test_missing_relation_member(self):
        self.put(BASE.replace('ref="11" role="to"', 'ref="999" role="to"'))
        self.assertRaisesRegex(
            ValueError,
            "incomplete touched restriction",
            normalize_offline,
            self.src,
            self.out,
            SPEC,
        )

    def test_missing_way_node(self):
        self.put(
            BASE.replace(
                '<nd ref="3"/><tag k="highway" v="secondary"/>',
                '<nd ref="999"/><tag k="highway" v="secondary"/>',
                1,
            )
        )
        self.assertRaisesRegex(
            ValueError, "missing source nodes", normalize_offline, self.src, self.out, SPEC
        )

    def test_duplicate_node(self):
        self.put(BASE.replace("</osm>", '<node id="1" lat="16.02" lon="108.2"/></osm>'))
        self.assertRaisesRegex(
            ValueError, "duplicate source ID", normalize_offline, self.src, self.out, SPEC
        )

    def test_cache(self):
        self.put()
        cache = self.root / "cache"
        p, m = acquire(SPEC, cache, self.src)
        p2, m2 = acquire(SPEC, cache, self.src)
        self.assertEqual((p, m), (p2, m2))
        self.put(BASE.replace('v="Test"', 'v="Other"'))
        self.assertRaisesRegex(
            ValueError, "differs from cached source", acquire, SPEC, cache, self.src
        )

    def test_no_automatic_overpass(self):
        self.assertRaisesRegex(ValueError, "Overpass disabled", acquire, SPEC, self.root / "cache")

    def test_plain_xml(self):
        self.src = self.root / "x.osm"
        self.src.write_text(BASE, encoding="utf8")
        self.assertEqual(normalize_offline(self.src, self.out, SPEC)["normalized_counts"]["way"], 2)

    def test_outside_area(self):
        self.put(BASE.replace("16.02", "16.09").replace("16.03", "16.09"))
        self.assertRaisesRegex(ValueError, "no nodes", normalize_offline, self.src, self.out, SPEC)

    def test_unsafe_xml(self):
        self.put("<!DOCTYPE osm>" + BASE)
        self.assertRaisesRegex(
            ValueError, "unsafe XML", normalize_offline, self.src, self.out, SPEC
        )


from prepare_gd1b2 import restriction_policy, route_graph, probe_group, check_probe_path


class MovementRules(unittest.TestCase):
    def setUp(self):
        # 10: incoming; 20: bridge; 30: legal exit; 40: another exit; 50: approach.
        self.net = ET.Element("net")
        for j in ("1", "2", "3", "4", "5", "6"):
            ET.SubElement(self.net, "junction", id=j)
        for k, a, b in [
            ("10", "1", "2"),
            ("20", "2", "3"),
            ("30", "3", "4"),
            ("40", "3", "5"),
            ("50", "6", "1"),
        ]:
            edge = ET.SubElement(self.net, "edge", id=k, **{"from": a, "to": b})
            ET.SubElement(edge, "lane", id=k + "_0", index="0", length="100")
        for a, b in [("50", "10"), ("10", "20"), ("20", "30"), ("20", "40")]:
            ET.SubElement(
                self.net, "connection", **{"from": a, "to": b, "fromLane": "0", "toLane": "0"}
            )

    def rel(self, rule="no_left_turn", frm="20", to="40", via=(("node", "3"),), conditional=None):
        tags = (
            {"type": "restriction", "restriction": rule}
            if conditional is None
            else {"type": "restriction", "restriction:conditional": conditional}
        )
        return dict(
            id="99",
            tags=tags,
            members=[dict(type="way", ref=frm, role="from")]
            + [dict(type=k, ref=v, role="via") for k, v in via]
            + [dict(type="way", ref=to, role="to")],
        )

    def graph(self, relations):
        p = restriction_policy(self.net, relations)
        return p, route_graph(self.net, p)

    def test_no_turn_not_whole_way(self):
        p, (e, v, a) = self.graph([self.rel()])
        self.assertEqual(p["blocked_source_ways"], [])
        self.assertIn("20", v)
        self.assertEqual(a["20"], {"30"})
        self.assertEqual(probe_group(e, v, a, ["20"]), [["10", "20", "30"]])
        with self.assertRaises(ValueError):
            check_probe_path(["10", "20", "40"], e, v, a)

    def test_via_way_conservative(self):
        p, (e, v, a) = self.graph([self.rel(frm="10", via=(("way", "20"),))])
        self.assertEqual(a["20"], {"30"})
        self.assertEqual(p["decisions"][0]["mode"], "ban_all_via_to_pairs")

    def test_only_at_node(self):
        p, (e, v, a) = self.graph([self.rel(rule="only_right_turn", to="30")])
        self.assertEqual(a["20"], {"30"})

    def test_conditional_is_always_enforced(self):
        p, (e, v, a) = self.graph(
            [self.rel(to="30", conditional="only_right_turn @ (06:30-08:30,16:30-18:00)")]
        )
        self.assertEqual(a["20"], {"30"})
        self.assertTrue(p["decisions"][0]["conditional_enforced_all_times"])

    def test_unmapped_only_node_quarantine(self):
        p, (e, v, a) = self.graph([self.rel(rule="only_right_turn", via=(("node", "999"),))])
        self.assertEqual(p["blocked_source_ways"], ["20", "40"])
        self.assertNotIn("20", v)

    def test_unknown_quarantine(self):
        p, (e, v, a) = self.graph([self.rel(rule="unknown")])
        self.assertNotIn("20", v)
        self.assertNotIn("40", v)

    def test_missing_exit_not_accepted(self):
        for c in list(self.net.findall("connection")):
            if c.get("from") == "20":
                self.net.remove(c)
        p, (e, v, a) = self.graph([])
        self.assertEqual(probe_group(e, v, a, ["20"]), [])

    def test_passenger_forbidden_lane(self):
        self.net.find("edge[@id='30']/lane").set("allow", "truck")
        p, (e, v, a) = self.graph([])
        self.assertEqual(a["20"], {"40"})

    def test_internal_permission(self):
        edge = ET.SubElement(self.net, "edge", id=":3_0", function="internal")
        ET.SubElement(edge, "lane", id=":3_0_0", index="0", length="2", allow="truck")
        self.net.find("connection[@from='20'][@to='30']").set("via", ":3_0_0")
        p, (e, v, a) = self.graph([])
        self.assertEqual(a["20"], {"40"})

    def test_expanded_south_within_existing_extract(self):
        s, w, n, e = MAPS["m02"]["bbox"]
        self.assertLess(s, 16.0122416)
        self.assertGreaterEqual(s, 16.005)
        self.assertGreaterEqual(w, 108.185)
        self.assertLessEqual(e, 108.252)
        self.assertLessEqual(n, 16.095)


if __name__ == "__main__":
    unittest.main(verbosity=2)
