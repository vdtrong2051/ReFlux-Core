"""Pure Python regression using immutable real-map R2 sources; no native runtime in CI."""

import collections, copy, hashlib, json, sys, tempfile, unittest, xml.etree.ElementTree as ET
from pathlib import Path
from dataclasses import dataclass, replace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/urban-simulator/backend")]
from scripts import generate_demand as d
from scripts.verify_gd1c1 import metrics


@dataclass(frozen=True)
class S:
    map_id: str
    map_revision: str
    config_file: Path
    step_ms: int = 100
    seed: int = 101
    demand_profile: str | None = None


class C1DemandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.networks = {k: d.Network(ROOT / "scenarios" / v / "r2") for k, v in d.MAPS.items()}
        cls.folders = {k: ROOT / "scenarios/_c1_demand" / k for k in d.MAPS}

    def test_map_inventory_bound(self):
        for k, n in self.networks.items():
            m = d.read(self.folders[k] / "profiles.json")
            self.assertEqual(m["map_manifest_sha256"], d.sha(n.pkg / "manifest.json"))
            self.assertEqual(m["network_sha256"], d.sha(n.pkg / "network.net.xml"))
            self.assertEqual(m["restriction_sha256"], d.sha(n.pkg / "restrictions.json"))

    def test_all_routes_and_hashes(self):
        for k, n in self.networks.items():
            f = self.folders[k]
            m = d.read(f / "profiles.json")
            self.assertEqual(m["od_sha256"], d.sha(f / "od.json"))
            self.assertEqual(m["b0_sha256"], d.sha(f / "b0.json"))
            self.assertEqual(
                set(m["profiles"]),
                set(d.PROFILES)
                | {"pilot", "probe"}
                | ({"stress" + str(x) for x in (200, 500, 1000, 2000)} if k == "m01" else set()),
            )
            for name, v in m["profiles"].items():
                with self.subTest(map=k, profile=name):
                    p = f / (name + ".rou.xml")
                    self.assertEqual(d.sha(p), v["sha256"])
                    actual = d.validate_routes(n, d.xml(p, "routes"))
                    self.assertTrue(all(v[x] == actual[x] for x in actual))

    def test_od_pool_all_classes_and_coverage(self):
        for k, n in self.networks.items():
            f = self.folders[k]
            o = d.read(f / "od.json")
            rows = o["routes"]
            self.assertEqual(len(rows), len({r["id"] for r in rows}))
            self.assertEqual(set(o["coverage"]), set(d.KINDS))
            for kind, c in o["coverage"].items():
                rr = [r for r in rows if r["kind"] == kind]
                self.assertEqual(c["routes"], len(rr))
                self.assertGreaterEqual(len({r["origin"] for r in rr}), 3)
                for r in rr:
                    self.assertTrue(n.legal(kind, r["edges"]))
                    self.assertEqual(
                        (r["origin"], r["destination"]), (r["edges"][0], r["edges"][-1])
                    )
                    self.assertAlmostEqual(r["distance_m"], n.distance(r["edges"]), places=2)
                # Reachability claims are supported by stored sampled OD witnesses, not all network pairs.
                claims = {tuple(x) for x in c["reachable_sampled_od"]}
                self.assertTrue(claims <= {(r["origin_zone"], r["destination_zone"]) for r in rr})
                self.assertFalse(claims & {tuple(x) for x in c["unreachable_sampled_od"]})

    def test_profile_rates_and_mixes(self):
        for key, f in self.folders.items():
            p = d.read(f / "profiles.json")["profiles"]
            prev = 0
            for name, m in d.PROFILES.items():
                q = p[name]
                self.assertEqual(q["vehicles"], round(d.RATES[key] * m / 4))
                self.assertGreater(q["vehicles"], prev)
                prev = q["vehicles"]
                self.assertEqual(q["duration_s"], 900)
                self.assertEqual(set(q["by_type"]), set(d.KINDS))
                for kind, w in zip(d.KINDS, d.WEIGHTS[key]):
                    self.assertLess(abs(q["by_type"][kind] - q["vehicles"] * w / 100), 1.01)

    def test_same_seed_and_custom(self):
        for key, f in self.folders.items():
            pool = d.read(f / "od.json")["routes"]
            a = d.scheduled(key, pool, 1200, 120, 101)
            b = d.scheduled(key, pool, 1200, 120, 101)
            c = d.scheduled(key, pool, 1200, 120, 102)
            self.assertEqual(ET.tostring(a), ET.tostring(b))
            self.assertNotEqual(ET.tostring(a), ET.tostring(c))
            self.assertEqual(d.validate_routes(self.networks[key], c)["vehicles"], 40)
        with self.assertRaises(ValueError):
            d.scheduled("m01", [], 20001, 60, 101)

    def test_b0_static_and_no_invented_tls(self):
        for k, n in self.networks.items():
            b = d.read(self.folders[k] / "b0.json")
            self.assertEqual(b["baseline"], "B0_FIXED_REFERENCE")
            self.assertEqual(b["calibration"], "UNCALIBRATED_SYNTHETIC")
            self.assertFalse(b["interventions"])
            self.assertEqual(b["signal_programs"], n.tls)
            self.assertEqual(len(n.tls), {"m01": 272, "m02": 216, "m03": 208, "m04": 0}[k])

    def test_motorway_class_policy(self):
        n = self.networks["m04"]
        prohibited = set(n.ledger["corridors"]["motorway"]) | set(n.ledger["corridors"]["ramps"])
        valid, _, _ = n.graph("motorcycle")
        self.assertFalse(prohibited & {d.way(x) for x in valid})
        self.assertTrue(valid)
        for r in d.read(self.folders["m04"] / "od.json")["routes"]:
            if r["kind"] == "motorcycle":
                self.assertFalse(prohibited & {d.way(x) for x in r["edges"]})

    def test_same_od_alternatives_and_long_probe(self):
        for key in ("m02", "m03"):
            n = self.networks[key]
            w = d.read(self.folders[key] / "od.json")["same_od_detours"]
            self.assertEqual(len(w), 2)
            for x in w:
                self.assertEqual(
                    (x["normal"][0], x["normal"][-1]), (x["detour"][0], x["detour"][-1])
                )
                self.assertTrue(n.legal("car", x["normal"]))
                self.assertTrue(n.legal("car", x["detour"]))
        m = d.read(self.folders["m04"] / "profiles.json")
        rows = [x for x in m["profiles"]["probe"]["witnesses"] if x["group"] == "north-full"]
        self.assertEqual({x["kind"] for x in rows}, {"car", "truck"})
        self.assertTrue(all(x["distance_m"] >= 9490 - 1 for x in rows))
        m = d.read(self.folders["m01"] / "profiles.json")
        self.assertTrue(
            any(
                x["group"] == "sharp-lane" and "1282715053" in x["edges"]
                for x in m["profiles"]["probe"]["witnesses"]
            )
        )

    def test_reject_edited_route_and_type(self):
        n = self.networks["m01"]
        r = d.xml(self.folders["m01"] / "normal.rou.xml", "routes")
        r.find("vehicle/route").set("edges", "made-up-edge nonexistent")
        with self.assertRaises(ValueError):
            d.validate_routes(n, r)
        r = d.xml(self.folders["m01"] / "normal.rou.xml", "routes")
        r.find("vType").set("vClass", "truck")
        with self.assertRaises(ValueError):
            d.validate_routes(n, r)

    def test_profile_resolution_and_catalog(self):
        c = {
            k: (S(n.meta["map_id"], "r2", n.pkg / "simulation.sumocfg"), object())
            for k, n in self.networks.items()
        }
        extended = d.extend_profiles(c.copy())
        self.assertEqual(len(extended), 20)
        for k, (s, n) in c.items():
            for name in d.PROFILES:
                s2, n2 = extended[k + "-" + name]
                self.assertIs(n, n2)
                self.assertEqual(s, replace(s2, demand_profile=None))
                self.assertEqual(d.resolve(s2, ROOT), self.folders[k] / (name + ".rou.xml"))
        s = next(iter(c.values()))[0]
        for profile in ("../../outside", "made-up"):
            with self.assertRaises(ValueError):
                d.resolve(replace(s, demand_profile=profile), ROOT)
        with self.assertRaises(ValueError):
            d.resolve(replace(s, demand_profile="normal", seed=102), ROOT)

    def test_stress_placements(self):
        n = self.networks["m01"]
        f = self.folders["m01"]
        prev = set()
        for count in (200, 500, 1000, 2000):
            r = d.xml(f / ("stress" + str(count) + ".rou.xml"), "routes")
            v = d.validate_routes(n, r)
            self.assertEqual(v["vehicles"], count)
            self.assertEqual(v["by_type"], {"car": count})
            positions = {
                (x.find("route").get("edges").split()[0], x.get("departLane"), x.get("departPos"))
                for x in r.findall("vehicle")
            }
            self.assertEqual(len(positions), count)
            self.assertTrue(prev <= positions)
            prev = positions


class MetricsTests(unittest.TestCase):
    def test_accounting_keeps_unfinished_and_pending(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            r = d.routes_root()
            for i, t in enumerate((0, 1, 2, 60)):
                d.append_vehicle(r, "V" + str(i), "car", ["a", "b"], t, departLane="best")
            route = p / "route.xml"
            d.dump(route, r)
            (p / "summary.xml").write_text(
                '<summary><step time="29.9" loaded="3" inserted="2" arrived="1" running="1" waiting="1" collisions="0" teleports="0" discarded="0" halting="1" duration="9"/></summary>'
            )
            (p / "tripinfo.xml").write_text(
                '<tripinfos><tripinfo id="V0" depart="0" arrival="25" duration="25" waitingTime="4" timeLoss="6" departDelay="0"/><tripinfo id="V1" depart="2" arrival="-1" duration="28" waitingTime="7" timeLoss="8" departDelay="1"/></tripinfos>'
            )
            (p / "queue.xml").write_text(
                '<queue-export><data timestep="5"><lanes><lane id="a_0" queueing_length="12.5"/></lanes></data></queue-export>'
            )
            m, h = metrics(p, route, 30)
            self.assertEqual(
                (
                    m["arrived"],
                    m["unfinished_inserted"],
                    m["not_inserted_due"],
                    m["not_yet_scheduled"],
                ),
                (1, 1, 1, 1),
            )
            self.assertEqual(m["max_lane_queue_m"], 12.5)
            self.assertEqual(m["by_type"]["car"]["travel_s_arrived"]["samples"], 1)
            self.assertEqual(m["emission_trip_coverage"], 0)
            (p / "summary.xml").write_text(
                (p / "summary.xml").read_text().replace('duration="9"', 'duration="99"')
            )
            self.assertEqual(metrics(p, route, 30)[1], h)

    def test_no_silent_missing_tripinfo(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            r = d.routes_root()
            d.append_vehicle(r, "V", "car", ["a", "b"], 0, departLane="best")
            d.dump(p / "r.xml", r)
            (p / "summary.xml").write_text(
                '<summary><step inserted="1" arrived="0" collisions="0" teleports="0"/></summary>'
            )
            (p / "tripinfo.xml").write_text("<tripinfos/>")
            self.assertRaises(ValueError, metrics, p, p / "r.xml", 30)


if __name__ == "__main__":
    unittest.main()
