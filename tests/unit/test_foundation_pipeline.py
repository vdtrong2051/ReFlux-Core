"""Owner integration contract: test double replaces only sensing pipeline, not kernel."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from core.simulation.integrated import IntegratedKernel
from test_session_kernel import FakeRuntime


class Pipeline:
    def __init__(self, session):
        self.run = session["run_id"]
        self.calls = []
        self.closed = False

    def update(self, session, snapshot, notice=None):
        assert session["run_id"] == self.run
        self.calls.append((session["tick"], session["status"]))

    def summary(self):
        return {"status": "AVAILABLE", "identity": {"run_id": self.run}, "tick": self.calls[-1][0]}

    def close(self):
        self.closed = True


class FoundationPipelineTests(unittest.TestCase):
    def test_run_binding_and_projection(self):
        with tempfile.TemporaryDirectory() as d:
            instances = []

            def factory(s):
                p = Pipeline(s)
                instances.append(p)
                return p

            k = IntegratedKernel(
                "fixture",
                SimpleNamespace(map_id="fixture", map_revision="v1", seed=1, step_ms=100),
                "a" * 64,
                "b" * 64,
                "c" * 64,
                lambda _: object(),
                Path(d) / "commands.sqlite",
                runtime_type=FakeRuntime,
                pipeline_factory=factory,
            )
            try:
                k.action("start")
                k.advance()
                k.action("pause")
                k.action("step")
                v = k.view("observation")
                self.assertNotIn("traffic", v)
                self.assertEqual(v["observation"]["tick"], 2)
                self.assertEqual(instances[0].calls[-1], (2, "PAUSED"))
                k.action("reset")
                self.assertTrue(instances[0].closed)
                self.assertNotEqual(instances[0].run, instances[1].run)
                self.assertEqual(k.view("observation")["observation"]["tick"], 0)
                k.action("stop")
                self.assertTrue(instances[1].closed)
                self.assertEqual(k.view("observation")["observation"]["status"], "UNAVAILABLE")
            finally:
                k.close()

    def test_sensor_failure_stops_native_owner(self):
        class Broken(Pipeline):
            def update(self, session, snapshot, notice=None):
                if session["tick"] > 0:
                    raise ValueError("sensor error")
                super().update(session, snapshot, notice)

        with tempfile.TemporaryDirectory() as d:
            k = IntegratedKernel(
                "fixture",
                SimpleNamespace(map_id="fixture", map_revision="v1", seed=1, step_ms=100),
                "a" * 64,
                "b" * 64,
                "c" * 64,
                lambda _: object(),
                Path(d) / "journal.sqlite",
                runtime_type=FakeRuntime,
                pipeline_factory=Broken,
            )
            try:
                k.action("start")
                with self.assertRaises(ValueError):
                    k.advance()
                self.assertIsNone(k.runtime.engine)
                self.assertEqual(k.view("observation")["observation"]["status"], "UNAVAILABLE")
            finally:
                k.close()
