import json, sys, tempfile, unittest, subprocess, copy
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from c6_checks import (
    percentile,
    memory_gate,
    validate_soak,
    grow_routes,
    audit_tree,
    signal_digest,
    MIB,
)


def mem(growth=0):
    return [
        {
            "phase": "running",
            "elapsed_s": t,
            "private_bytes": 1024 * MIB + int(growth * t / 1800 * MIB),
        }
        for t in range(0, 1801, 10)
    ]


def traces():
    ident = dict(map_id="m", map_revision="1", map_hash="a" * 64, geometry_hash="b" * 64)
    sig = {"a": "G"}
    owner = [
        dict(
            tick=t,
            run_id="run",
            session="session",
            sent_ms=t * 100,
            count=1000,
            signals_sha256=signal_digest(sig),
            **ident,
        )
        for t in range(1, 601)
    ]
    rr = [dict(tick=t, run="run", session="session", receipt_ms=20) for t in range(1, 601)]
    draw = [
        dict(
            tick=t,
            run="run",
            session="session",
            count=1000,
            signals=sig,
            state="Running",
            draw_ms=40,
            **ident,
        )
        for t in range(1, 601)
    ]
    chunk = {
        "rows": draw,
        "receipts": rr,
        "intervals": [16.7] * 3600,
        "visibility": [{"state": "visible"}],
        "states": [{"run": "run", "state": "Running", "tick": 1}],
        "errors": [],
    }
    return owner, [chunk], [1000] * 600, [40] * 600


class C6Checks(unittest.TestCase):
    def test_percentile_nearest_rank(self):
        self.assertEqual(percentile(list(range(1, 101))), 95)

    def test_percentile_invalid(self):
        for x in ([], [-1], [float("nan")]):
            with self.assertRaises(RuntimeError):
                percentile(x)

    def test_memory_stable(self):
        self.assertEqual(memory_gate(mem())["status"], "PASS")

    def test_memory_growth(self):
        self.assertEqual(memory_gate(mem(1024))["status"], "FAIL")

    def test_memory_missing(self):
        with self.assertRaises(RuntimeError):
            memory_gate(mem()[:90])

    def test_memory_small_growth(self):
        self.assertEqual(memory_gate(mem(80))["status"], "PASS")

    def test_trace_valid(self):
        self.assertEqual(validate_soak(*traces(), seconds=60)["status"], "PASS")

    def test_trace_drop(self):
        o, c, n, s = traces()
        c[0]["rows"] = c[0]["rows"][40:]
        self.assertEqual(validate_soak(o, c, n, s, 60)["status"], "FAIL")

    def test_trace_no_terminal_draw(self):
        o, c, n, s = traces()
        c[0]["rows"].pop()
        self.assertEqual(validate_soak(o, c, n, s, 60)["status"], "FAIL")

    def test_trace_wrong_signal(self):
        o, c, n, s = traces()
        c[0]["rows"][50]["signals"] = {"a": "r"}
        with self.assertRaises(RuntimeError):
            validate_soak(o, c, n, s, 60)

    def test_trace_wrong_identity(self):
        o, c, n, s = traces()
        c[0]["rows"][50]["map_hash"] = "x"
        with self.assertRaises(RuntimeError):
            validate_soak(o, c, n, s, 60)

    def test_trace_stale(self):
        o, c, n, s = traces()
        c[0]["states"] = [{"run": "run", "state": "Stale", "tick": 55}]
        with self.assertRaises(RuntimeError):
            validate_soak(o, c, n, s, 60)

    def test_trace_disconnect_clears_run(self):
        o, c, n, s = traces()
        c[0]["states"] = [
            {"run": "run", "state": "Running", "tick": 1},
            {"run": None, "state": "Disconnected", "tick": None},
        ]
        with self.assertRaises(RuntimeError):
            validate_soak(o, c, n, s, 60)

    def test_trace_wrong_run(self):
        o, c, n, s = traces()
        c[0]["receipts"][50]["run"] = "old"
        with self.assertRaises(RuntimeError):
            validate_soak(o, c, n, s, 60)

    def test_trace_hidden(self):
        o, c, n, s = traces()
        c[0]["visibility"].append({"state": "hidden"})
        with self.assertRaisesRegex(RuntimeError, "ENVIRONMENT_INVALID"):
            validate_soak(o, c, n, s, 60)

    def test_trace_hidden_plus_receipt_fault_not_invalid(self):
        o, c, n, s = traces()
        c[0]["visibility"].append({"state": "hidden"})
        c[0]["receipts"] = c[0]["receipts"][40:]
        self.assertEqual(validate_soak(o, c, n, s, 60)["status"], "FAIL")

    def test_trace_missing_vehicle(self):
        o, c, n, s = traces()
        n[99] = 999
        o[99]["count"] = 999
        with self.assertRaises(RuntimeError):
            validate_soak(o, c, n, s, 60)

    def test_trace_unpaced(self):
        o, c, n, s = traces()
        o[-1]["sent_ms"] = o[0]["sent_ms"] + 1000
        self.assertEqual(validate_soak(o, c, n, s, 60)["status"], "FAIL")

    def test_trace_duplicate_chunk_dedup(self):
        o, c, n, s = traces()
        c.append(copy.deepcopy(c[0]))
        r = validate_soak(o, c, n, s, 60)
        self.assertEqual((r["received"], r["drawn"]), (600, 600))

    def test_route_extension_preserves_positions_and_edges(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            net = d / "net.xml"
            routes = d / "r.xml"
            net.write_text(
                '<net><edge id="a"><lane length="100" speed="10"/></edge><edge id="b"><lane length="100" speed="10"/></edge><connection from="a" to="b"/><connection from="b" to="a"/></net>'
            )
            r = ET.Element("routes")
            ET.SubElement(r, "route", id="r", edges="a b")
            for i in range(1000):
                ET.SubElement(r, "vehicle", id=str(i), route="r", departPos=str(i))
            ET.ElementTree(r).write(routes)
            out = grow_routes(net, routes, 1800)
            tree = ET.parse(routes).getroot()
            walk = tree.find("route").get("edges").split()
            self.assertTrue(all(x != y for x, y in zip(walk, walk[1:])))
            self.assertGreaterEqual(out["minimum_route_m"], out["target_m"])
            self.assertEqual(tree.findall("vehicle")[-1].get("departPos"), "999")

    def test_architecture_boundary(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            subprocess.run(["git", "init", "-q", str(d)], check=True)
            p = d / "apps/command-center/x.py"
            p.parent.mkdir(parents=True)
            p.write_text("import traci\n")
            subprocess.run(["git", "-C", str(d), "add", "."], check=True)
            r = audit_tree(d)
            self.assertEqual(r["status"], "FAIL")
            self.assertEqual(r["findings"][0]["rule"], "cross-app runtime import")

    def test_architecture_allowed_contract(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            subprocess.run(["git", "init", "-q", str(d)], check=True)
            p = d / "apps/command-center/x.py"
            p.parent.mkdir(parents=True)
            p.write_text("from shared.contracts import observer_v1\n")
            subprocess.run(["git", "-C", str(d), "add", "."], check=True)
            self.assertEqual(audit_tree(d)["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
