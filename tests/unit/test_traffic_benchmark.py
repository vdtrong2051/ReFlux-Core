"""Python-side gates. Actual Godot tests are separate Windows runtime acceptance."""

import sys, unittest, copy
from pathlib import Path
from collections import Counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from benchmark_c3c2 import fixture_xml, metrics, percentile, TARGETS, TICKS, check_load_tick


class Fixture(unittest.TestCase):
    def test_load_counts(self):
        for count in (*TARGETS, 2000, 5000):
            with self.subTest(count=count):
                n, e, r, length = fixture_xml(count)
                self.assertEqual(len(n.findall("node")), 20)
                self.assertEqual(len(e.findall("edge")), 10)
                self.assertEqual(len(r.findall("vehicle")), count)
                self.assertEqual(len({v.get("id") for v in r.findall("vehicle")}), count)

    def test_uniform_and_spacing(self):
        for count in TARGETS:
            _, _, r, length = fixture_xml(count)
            by = Counter(v.get("route") for v in r.findall("vehicle"))
            self.assertEqual(set(by.values()), {count // 10})
            for route in by:
                p = sorted(
                    float(v.get("departPos"))
                    for v in r.findall("vehicle")
                    if v.get("route") == route
                )
                self.assertTrue(all(b - a >= 24 for a, b in zip(p, p[1:])))
                self.assertLess(p[-1] + 8 * 60, length)

    def test_unsupported(self):
        with self.assertRaises(ValueError):
            fixture_xml(17)

    def test_determinism(self):
        import xml.etree.ElementTree as E

        self.assertEqual(E.tostring(fixture_xml(500)[2]), E.tostring(fixture_xml(500)[2]))


class LoadRegression(unittest.TestCase):
    def test_front_to_back_per_lane(self):
        for count in (*TARGETS, 2000, 5000):
            _, _, routes, _ = fixture_xml(count)
            for lane in range(10):
                positions = [
                    float(v.get("departPos"))
                    for v in routes.findall("vehicle")
                    if v.get("route") == f"R{lane}"
                ]
                self.assertEqual(positions, sorted(positions, reverse=True))

    def test_safe_deterministic_insertion(self):
        _, _, routes, _ = fixture_xml(1000)
        self.assertEqual(routes.find("vType").get("speedDev"), "0")
        for v in routes.findall("vehicle"):
            self.assertEqual(v.get("departSpeed"), "0")
            self.assertEqual(v.get("speedFactor"), "1")
            self.assertIsNone(v.get("insertionChecks"))

    def test_preflight_warmup(self):
        check_load_tick(1, 10, 200, 0, 0, 0, 0)
        check_load_tick(10, 200, 200, 0, 0, 0, 0)
        check_load_tick(600, 200, 200, 0, 0, 0, 0)

    def test_observed_failed_load(self):
        with self.assertRaisesRegex(AssertionError, "observed 10"):
            check_load_tick(10, 10, 200, 0, 0, 0, 0)

    def test_preflight_late_loss(self):
        with self.assertRaises(AssertionError):
            check_load_tick(600, 999, 1000, 0, 0, 0, 0)

    def test_preflight_excess(self):
        with self.assertRaises(AssertionError):
            check_load_tick(1, 201, 200, 0, 0, 0, 0)

    def test_preflight_safety(self):
        for i in range(4):
            errors = [0] * 4
            errors[i] = 1
            with self.assertRaises(AssertionError):
                check_load_tick(20, 200, 200, *errors)


class PreflightRunnerTests(unittest.TestCase):
    def run_fixture(self, active, should_pass):
        import json, tempfile
        from unittest.mock import patch
        from types import SimpleNamespace as NS
        from benchmark_c3c2 import preflight_load

        class Adapter:
            def __init__(self, *args):
                self.proc = None
                self.exit_code = 0
                self.forced_shutdown = False
                self.conn = NS(
                    simulation=NS(
                        getCollidingVehiclesNumber=lambda: 0, getStartingTeleportNumber=lambda: 0
                    )
                )

        class Runtime:
            def __init__(self, *args):
                pass

            def start(self):
                pass

            def stop(self):
                pass

            def step(self):
                return NS(
                    engine=NS(
                        vehicles=[None] * active,
                        departed=(),
                        arrived=(),
                        unavailable=(),
                        min_expected=200,
                    )
                )

        with (
            tempfile.TemporaryDirectory() as temp,
            patch("benchmark_c3c2.SumoAdapter", Adapter),
            patch("benchmark_c3c2.SimulationRuntime", Runtime),
        ):
            out = Path(temp) / "run"
            if should_pass:
                self.assertEqual(preflight_load(out, None, None, 200)["status"], "PASS")
            else:
                with self.assertRaisesRegex(AssertionError, "tick 10"):
                    preflight_load(out, None, None, 200)
            report = json.loads((out / "result.json").read_text())
            self.assertEqual(report["status"], "PASS" if should_pass else "FAIL")
            self.assertEqual(report["ticks"], 600 if should_pass else 10)
            self.assertEqual(len((out / "ticks.jsonl").read_text().splitlines()), report["ticks"])

    def test_complete_preflight_mock(self):
        self.run_fixture(200, True)

    def test_failed_preflight_stops_at_tick_10_mock(self):
        self.run_fixture(10, False)


class GateTests(unittest.TestCase):
    def setUp(self):
        self.sent = list(range(1, 601))
        self.counts = [200] * 600
        self.steps = [10.0] * 600
        self.r = dict(
            received_ticks=self.sent[:],
            received=600,
            frame_ms=[16.67] * 3500,
            lag_ms=[20.0] * 600,
            max_cars=200,
            min_steady=200,
            last_count=200,
            last_part_instances=1000,
            parts=5,
            duration_ms=59900,
            viewport=[1920, 1080],
            moving=True,
            interpolated_frames=1000,
            transfers=100,
            peak_groups=50,
            peak_capacity=2000,
            draw_calls=[60.0] * 100,
            primitives=[1000.0] * 100,
            video_mem=[0.0] * 100,
        )

    def check(self):
        return metrics(self.r, self.sent, self.counts, self.steps, 200, 600)

    def test_pass(self):
        self.assertEqual(self.check()["status"], "PASS")

    def test_peak_not_steady(self):
        self.counts[15] = 199
        self.assertFalse(self.check()["checks"]["steady_sumo"])

    def test_render_count(self):
        self.r["last_part_instances"] = 995
        self.assertFalse(self.check()["checks"]["steady_renderer"])

    def test_latency(self):
        self.r["lag_ms"] = [251.0] * 600
        self.assertFalse(self.check()["checks"]["latency"])

    def test_frame_time(self):
        self.r["frame_ms"] = [51.0] * 100
        self.assertFalse(self.check()["checks"]["frame_time"])

    def test_fps(self):
        self.r["frame_ms"] = [35.0] * 100
        self.assertFalse(self.check()["checks"]["fps"])

    def test_drop(self):
        self.r["received_ticks"] = self.sent[31:]
        self.r["received"] = 569
        self.r["lag_ms"] = [10.0] * 569
        self.assertFalse(self.check()["checks"]["delivery"])

    def test_end_tick(self):
        self.r["received_ticks"] = self.sent[:-1]
        self.r["received"] = 599
        self.r["lag_ms"] = [10.0] * 599
        with self.assertRaises(ValueError):
            self.check()

    def test_duplicate(self):
        self.r["received_ticks"][1] = 1
        with self.assertRaises(ValueError):
            self.check()

    def test_resolution(self):
        self.r["viewport"] = [1280, 720]
        self.assertFalse(self.check()["checks"]["resolution"])

    def test_no_interpolation(self):
        self.r["interpolated_frames"] = 0
        self.assertFalse(self.check()["checks"]["movement_interpolation"])

    def test_no_transfer(self):
        self.r["transfers"] = 0
        self.assertFalse(self.check()["checks"]["chunk_transfer"])

    def test_missing_draw_metrics(self):
        self.r["draw_calls"] = []
        self.assertFalse(self.check()["checks"]["draw_metrics"])

    def test_bad_duration(self):
        self.r["duration_ms"] = 70000
        self.assertFalse(self.check()["checks"]["realtime"])

    def test_step(self):
        self.steps = [101.0] * 600
        self.assertFalse(self.check()["checks"]["simulation_step"])

    def test_nan(self):
        self.r["lag_ms"][10] = float("nan")
        self.assertRaises(ValueError, self.check)

    def test_percentile(self):
        self.assertEqual(percentile(list(range(1, 101)), 0.95), 95)
