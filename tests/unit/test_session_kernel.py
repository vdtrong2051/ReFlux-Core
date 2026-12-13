import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from dataclasses import dataclass

from core.simulation.kernel import Kernel
from core.simulation.events import EventBus
from shared.contracts.session_v1 import validate_session
from adapters.mqtt.transport import MqttTransport


@dataclass(frozen=True)
class FakeState:
    simulation_ms: int
    vehicles: tuple = ()
    signals: tuple = ()
    departed: tuple = ()
    arrived: tuple = ()
    unavailable: tuple = ()
    min_expected: int = 0


class FakeRuntime:
    def __init__(self, scenario, factory):
        self.scenario = scenario
        self.factory = factory
        self.engine = None
        self.snapshot = None
        self.status = SimpleNamespace(value="NEW")
        self.run = 0

    def start(self):
        self.run += 1
        self.engine = self.factory(self.scenario)
        self.status.value = "RUNNING"
        self.snapshot = SimpleNamespace(
            session=SimpleNamespace(run_id=f"run{self.run}", tick=0), engine=FakeState(0)
        )
        return self.snapshot

    def pause(self):
        self.status.value = "PAUSED"

    def resume(self):
        self.status.value = "RUNNING"

    def step(self):
        self.snapshot.session.tick += 1
        self.snapshot.engine = FakeState(self.snapshot.session.tick * self.scenario.step_ms)
        return self.snapshot

    def stop(self):
        self.engine = None
        self.status.value = "STOPPED"


class KernelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        scenario = SimpleNamespace(map_id="fixture", map_revision="v1", seed=17, step_ms=100)
        self.k = Kernel(
            "test",
            scenario,
            "a" * 64,
            "b" * 64,
            "c" * 64,
            lambda _: object(),
            Path(self.tmp.name) / "journal.sqlite",
            runtime_type=FakeRuntime,
        )
        self.addCleanup(self.k.close)

    def test_lifecycle(self):
        self.assertEqual(self.k.session()["status"], "READY")
        self.k.action("start")
        self.k.action("pause")
        self.k.action("step")
        self.assertEqual(self.k.session()["tick"], 1)
        self.assertEqual(self.k.session()["simulation_ms"], 100)
        self.assertEqual(self.k.session()["status"], "PAUSED")
        self.k.action("resume")
        self.k.advance()
        self.assertEqual(self.k.session()["tick"], 2)
        self.k.action("stop")
        self.assertIsNone(self.k.runtime.engine)

    def test_reset_isolation(self):
        self.k.action("start")
        old = self.k.session()["run_id"]
        self.k.advance()
        self.k.action("reset")
        self.assertNotEqual(old, self.k.session()["run_id"])
        self.assertEqual(self.k.session()["tick"], 0)
        self.assertTrue(all(e["run_id"] != old for e in self.k.events.after(0)))

    def test_owner(self):
        errors = []

        def wrong():
            try:
                self.k.action("start")
            except RuntimeError as exc:
                errors.append(str(exc))

        t = threading.Thread(target=wrong)
        t.start()
        t.join()
        self.assertEqual(len(errors), 1)
        self.assertEqual(self.k.session()["status"], "READY")

    def test_projection_boundary(self):
        self.k.action("start")
        self.assertIn("traffic", self.k.view("truth"))
        self.assertNotIn("traffic", self.k.view("observation"))
        self.assertEqual(self.k.view("observation")["observation"]["status"], "UNAVAILABLE")
        with self.assertRaises(ValueError):
            self.k.view("unknown")

    def test_contract(self):
        row = self.k.session()
        validate_session(row)
        for key, value in [
            ("tick", True),
            ("simulation_ms", 1),
            ("seed", -1),
            ("schema_version", 2),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_session({**row, key: value})

    def test_invalid_transition(self):
        with self.assertRaises(ValueError):
            self.k.action("step")
        self.k.action("start")
        with self.assertRaises(ValueError):
            self.k.action("start")

    def test_bus_bounded(self):
        bus = EventBus(2)
        bus.bind("run1")
        for n in range(3):
            bus.publish("simulation.tick", n, {})
        self.assertEqual(len(bus.after(0)), 2)
        bus.bind("run2")
        self.assertEqual(bus.after(0), [])
        self.assertGreater(bus.publish("simulation.tick", 0, {})["seq"], 3)

    def test_mqtt_observation_only(self):
        sent = []
        transport = MqttTransport(lambda topic, payload: sent.append((topic, payload)))
        self.k.action("start")
        transport.publish(self.k.view("observation"))
        self.assertEqual(len(sent), 1)
        self.assertIn("/observation", sent[0][0])
        with self.assertRaises(ValueError):
            transport.publish(self.k.view("truth"))


if __name__ == "__main__":
    unittest.main()


class ExtensionTests(unittest.TestCase):
    def test_extensions(self):
        from shared.contracts.session_v1 import validate_extension

        row = {
            "schema_version": 1,
            "run_id": "r",
            "uav_id": "u",
            "role": "SCOUT",
            "battery_pct": 95,
            "status": "AVAILABLE",
        }
        self.assertEqual(validate_extension("uav", row), row)
        for change in ({"battery_pct": 101}, {"role": "UNKNOWN"}, {"run_id": ""}):
            with self.assertRaises(ValueError):
                validate_extension("uav", {**row, **change})

    def test_projection_rejects_old_events(self):
        from shared.contracts.session_v1 import validate_projection

        with tempfile.TemporaryDirectory() as directory:
            scenario = SimpleNamespace(map_id="fixture", map_revision="v1", seed=17, step_ms=100)
            k = Kernel(
                "test",
                scenario,
                "a" * 64,
                "b" * 64,
                "c" * 64,
                lambda _: object(),
                Path(directory) / "journal.sqlite",
                runtime_type=FakeRuntime,
            )
            try:
                k.action("start")
                old = k.view("observation")
                k.action("reset")
                new = k.view("observation")
                new["events"] = old["events"]
                with self.assertRaises(ValueError):
                    validate_projection(new, "observation")
            finally:
                k.close()
