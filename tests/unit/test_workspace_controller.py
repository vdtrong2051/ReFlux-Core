import sys, unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps/urban-simulator/backend"))
from simulator_ui.controller import WorkspaceController
from geometry_pipeline.network import read_network
from core.traffic.model import EngineState, VehicleState, SignalState


class Engine:
    def __init__(self, s):
        self.s = s
        self.tick = 0
        self.closed = False
        self.bad = False

    def open(self):
        return EngineState(0, (), ())

    def step(self):
        if self.bad:
            raise RuntimeError("test engine failure")
        self.tick += 1
        return EngineState(
            self.tick * 100,
            (VehicleState("v", (10, 20, 0), 90, 4, self.s.lane, "car", 4.5),),
            (SignalState("junction", "p", 0, "Gr"),),
        )

    def close(self):
        self.closed = True


class Workspace(unittest.TestCase):
    def setUp(self):
        net = read_network(ROOT / "shared/fixtures/c3b_cross.net.xml", "cross", "v1")
        net2 = read_network(ROOT / "shared/fixtures/c3b_elevation.net.xml", "other", "v1")
        self.engines = []

        def factory(s, n):
            e = Engine(s)
            self.engines.append(e)
            return e

        self.w = WorkspaceController(
            {
                "cross": (
                    SimpleNamespace(
                        map_id="cross",
                        map_revision="v1",
                        step_ms=100,
                        lane=net.map.lanes[0].lane_id,
                    ),
                    net,
                ),
                "other": (
                    SimpleNamespace(
                        map_id="other",
                        map_revision="v1",
                        step_ms=100,
                        lane=net2.map.lanes[0].lane_id,
                    ),
                    net2,
                ),
            },
            factory,
        )
        self.req = 0

    def tearDown(self):
        self.w.close()

    def command(self, action, **kwargs):
        self.req += 1
        return self.w.command(
            dict(kind="control", request_id=str(self.req), action=action, **kwargs)
        )

    def test_initial(self):
        self.assertEqual(self.w.state()["status"], "NEW")
        self.assertEqual(self.w.state()["allowed"], ["select", "start"])
        self.assertEqual(self.engines, [])

    def test_map(self):
        self.assertEqual(self.w.map_message()["scenario"], "cross")
        self.assertTrue(self.w.geometry["surfaces"])

    def test_start(self):
        self.assertEqual(self.command("start")["tick"], 0)
        self.assertEqual(self.w.frame["tick"], 0)
        self.assertEqual(self.w.status, "RUNNING")

    def test_step(self):
        self.command("start")
        self.assertEqual(self.w.step()["tick"], 1)
        self.assertEqual(self.w.frame["vehicles"][0]["id"], "v")

    def test_signals(self):
        self.command("start")
        self.assertEqual(self.w.step()["signals"][0]["state"], "Gr")

    def test_pause(self):
        self.command("start")
        self.w.step()
        self.command("pause")
        self.assertRaises(RuntimeError, self.w.step)
        self.assertEqual(self.w.state()["tick"], 1)

    def test_resume(self):
        self.command("start")
        r = self.w.state()["run_id"]
        self.command("pause")
        self.command("resume")
        self.assertEqual(self.w.step()["run_id"], r)

    def test_reset(self):
        self.command("start")
        r = self.w.state()["run_id"]
        self.w.step()
        self.command("reset")
        self.assertNotEqual(self.w.state()["run_id"], r)
        self.assertTrue(self.engines[0].closed)
        self.assertEqual(self.w.frame["tick"], 0)

    def test_stop(self):
        self.command("start")
        self.w.step()
        self.command("stop")
        self.assertTrue(self.engines[0].closed)
        self.assertIsNone(self.w.frame)
        self.assertEqual(self.w.state()["vehicle_count"], 0)

    def test_select(self):
        self.command("select", scenario="other")
        self.assertEqual(self.w.state()["scenario"], "other")
        self.assertEqual(self.w.status, "NEW")
        self.assertEqual(self.engines, [])

    def test_select_running_rejected(self):
        self.command("start")
        self.assertRaises(ValueError, self.command, "select", scenario="other")

    def test_bad_scenario(self):
        self.assertRaises(ValueError, self.command, "select", scenario="../../bad")
        self.assertRaises(ValueError, self.command, "select", scenario=[])

    def test_invalid_transition(self):
        self.assertRaises(ValueError, self.command, "resume")
        self.command("start")
        self.assertRaises(ValueError, self.command, "start")

    def test_bad_envelope(self):
        self.assertRaises(
            ValueError, self.w.command, {"kind": "control", "action": "start", "request_id": []}
        )
        self.assertRaises(ValueError, self.command, "start", extra="not allowed")

    def test_no_traffic_signal_write(self):
        self.command("start")
        self.assertRaises(ValueError, self.command, "set_signal", scenario="cross")

    def test_engine_failure(self):
        self.command("start")
        self.engines[-1].bad = True
        self.assertRaises(RuntimeError, self.w.step)
        self.assertEqual(self.w.status, "FAILED")
        self.assertTrue(self.engines[-1].closed)

    def test_disconnect_cleanup(self):
        self.command("start")
        self.w.close()
        self.assertTrue(self.engines[0].closed)
        self.assertEqual(self.w.status, "STOPPED")

    def test_map_changes_hash(self):
        h = self.w.geometry["map_hash"]
        self.command("select", scenario="other")
        self.assertNotEqual(self.w.geometry["map_hash"], h)


class LayoutEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / "scripts"))
        from run_simulator_ui import validate_layout_report

        cls.validate = staticmethod(validate_layout_report)

    def row(self, tag="initial", **kwargs):
        return (
            dict(
                tag=tag,
                root=[1280, 720],
                map=[760, 470],
                header_height=58,
                toolbar_height=58,
                footer_bottom=710,
                problems=[],
            )
            | kwargs
        )

    def test_valid_layout(self):
        self.validate({"layout_checks": [self.row(), self.row("benchmark-end")]}, "bench")

    def test_old_report_rejected(self):
        self.assertRaises(RuntimeError, self.validate, {"status": "PASS"}, "bench")

    def test_stretched_header_rejected(self):
        self.assertRaises(
            RuntimeError,
            self.validate,
            {"layout_checks": [self.row(header_height=400), self.row("benchmark-end")]},
            "bench",
        )

    def test_small_map_rejected(self):
        self.assertRaises(
            RuntimeError,
            self.validate,
            {"layout_checks": [self.row(map=[760, 200]), self.row("benchmark-end")]},
            "bench",
        )

    def test_hidden_footer_rejected(self):
        self.assertRaises(
            RuntimeError,
            self.validate,
            {"layout_checks": [self.row(footer_bottom=900), self.row("benchmark-end")]},
            "bench",
        )

    def test_overlap_rejected(self):
        self.assertRaises(
            RuntimeError,
            self.validate,
            {"layout_checks": [self.row(problems=["row overlap"]), self.row("benchmark-end")]},
            "bench",
        )

    def test_missing_resize_evidence(self):
        self.assertRaises(RuntimeError, self.validate, {"layout_checks": [self.row()]}, "smoke")

    def test_nonfinite_rejected(self):
        self.assertRaises(
            RuntimeError,
            self.validate,
            {"layout_checks": [self.row(header_height=float("nan")), self.row("benchmark-end")]},
            "bench",
        )


class ThemeEvidence(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        from run_simulator_ui import validate_theme_report

        self.validate = validate_theme_report
        self.checks = [
            "theme readable button states",
            "theme readable confirmation",
            "capture confirmation",
            "cancel preserves run",
        ]

    def test_complete(self):
        self.validate({"checks": self.checks})

    def test_old_report_rejected(self):
        self.assertRaises(RuntimeError, self.validate, {"checks": ["initial layout"]})

    def test_missing_cancel_rejected(self):
        self.assertRaises(RuntimeError, self.validate, {"checks": self.checks[:-1]})
