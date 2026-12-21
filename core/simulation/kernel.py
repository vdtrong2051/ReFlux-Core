"""One owner, one native engine; transport must serialize all calls onto this owner.
Truth is exposed only through an explicitly privileged projection. Existing GD2
sensor/graph integration is wired by A3, not fabricated as an observation.
"""

from dataclasses import asdict
from pathlib import Path
from threading import get_ident
from types import SimpleNamespace
from uuid import uuid4
import time

from shared.contracts.session_v1 import json_copy, validate_session, validate_projection
from .events import EventBus


class Kernel:
    def __init__(
        self,
        scenario_id,
        scenario,
        map_hash,
        geometry_hash,
        network_hash,
        factory,
        journal_path: Path,
        *,
        runtime_type=None,
        policy=None,
    ):
        if runtime_type is None:
            from core.traffic.runtime import SimulationRuntime

            runtime_type = SimulationRuntime
        self.owner = get_ident()
        self.scenario_id = scenario_id
        self.scenario = scenario
        self.map_hash = map_hash
        self.geometry_hash = geometry_hash
        self.network_hash = network_hash
        self.runtime = runtime_type(scenario, factory)
        self.session_id = uuid4().hex
        self.events = EventBus()
        self.playback_rate = 1.0
        self.observer = SimpleNamespace(latest=None, safe_publish=lambda _: self._refresh())
        self._control = None
        self._ledger = None
        self._journal_path = Path(journal_path)
        self._journal = None
        self._policy = json_copy(policy) if policy is not None else None
        self._approved = {}
        self._observation = {"status": "UNAVAILABLE", "reason": "SENSOR_INTEGRATION_PENDING"}
        self._refresh()

    def _assert_owner(self):
        if get_ident() != self.owner:
            raise RuntimeError("kernel accessed outside owner thread")

    @property
    def status(self):
        raw = self.runtime.status.value
        return "READY" if raw == "NEW" else raw

    def session(self) -> dict:
        self._assert_owner()
        snap = self.runtime.snapshot
        tick = snap.session.tick if snap else 0
        return validate_session(
            dict(
                schema_version=1,
                session_id=self.session_id,
                run_id=snap.session.run_id if snap else None,
                scenario_id=self.scenario_id,
                map_id=self.scenario.map_id,
                map_revision=self.scenario.map_revision,
                map_hash=self.map_hash,
                geometry_hash=self.geometry_hash,
                network_hash=self.network_hash,
                seed=self.scenario.seed,
                tick=tick,
                step_ms=self.scenario.step_ms,
                simulation_ms=tick * self.scenario.step_ms,
                status=self.status,
                playback_rate=self.playback_rate,
            )
        )

    def _refresh(self):
        self.observer.latest = {**self.session(), "frame": {"sent_ms": time.time_ns() / 1e6}}

    def _bind_run(self):
        self.events.bind(self.session()["run_id"])
        self._ledger = None
        self._control = None
        self._approved.clear()
        self._observation = {"status": "UNAVAILABLE", "reason": "SENSOR_INTEGRATION_PENDING"}
        if self._policy is not None:
            from core.safety.executor import Controller

            self._control = Controller(self, self.observer, self._policy)
        self._refresh()

    def _event(self, kind, payload=None):
        self.events.publish(kind, self.session()["tick"], payload or {})

    def maintain(self):
        self._assert_owner()
        if self._control is not None and self.status in ("RUNNING", "PAUSED"):
            try:
                self._control.maintain()
            except Exception as exc:
                self._control.fail_closed(exc)
                raise

    def advance(self):
        self._assert_owner()
        if self.status != "RUNNING":
            raise ValueError("RUN_NOT_RUNNING")
        self.maintain()
        self.runtime.step()
        self._refresh()
        self._event("simulation.tick")
        return self.session()

    def set_playback_rate(self, rate: float) -> dict:
        self._assert_owner()
        val = float(rate)
        if not (0.25 <= val <= 8.0):
            raise ValueError("INVALID_PLAYBACK_RATE")
        self.playback_rate = val
        self._refresh()
        self._event("simulation.playback_rate", {"playback_rate": val})
        return self.session()

    def action(self, action: str) -> dict:
        self._assert_owner()
        allowed = {
            "READY": {"start", "stop"},
            "RUNNING": {"pause", "reset", "stop"},
            "PAUSED": {"resume", "step", "reset", "stop"},
            "STOPPED": {"start", "reset", "stop"},
            "FAILED": {"reset", "stop"},
        }
        if action not in allowed[self.status]:
            raise ValueError("INVALID_TRANSITION")
        if action in ("start", "reset"):
            if action == "reset":
                self.runtime.stop()
            self.runtime.start()
            self._bind_run()
        elif action == "step":
            self.maintain()
            self.runtime.resume()
            try:
                self.advance()
            finally:
                if self.status == "RUNNING":
                    self.runtime.pause()
        elif action == "stop":
            self.close()
        else:
            getattr(self.runtime, action)()
        self._refresh()
        self._event("simulation." + action)
        return self.session()

    def set_rate(self, rate: float):
        self._assert_owner()
        if type(rate) not in (float, int) or not 0.25 <= rate <= 8:
            raise ValueError("RATE")
        self.playback_rate = float(rate)
        return self.session()

    def view(self, audience: str) -> dict:
        self._assert_owner()
        if audience not in ("truth", "observation"):
            raise ValueError("AUDIENCE")
        # No raw vehicle states, control internals or native connection in the observation view.
        row = dict(
            schema_version=1,
            session=self.session(),
            observation=json_copy(self._observation),
            events=self.events.after(max(0, self.events.seq - 16)),
        )
        if audience == "truth":
            snap = self.runtime.snapshot
            row["traffic"] = (
                asdict(snap.engine) if snap and self.status in ("RUNNING", "PAUSED") else None
            )
        return validate_projection(row, audience)

    def heartbeat(self):
        self._assert_owner()
        if self._control is not None:
            self._control.heartbeat()

    def approve(self, command: dict, approver: str):
        """Trusted local IOC call; API separately authenticates the approver."""
        self._assert_owner()
        from shared.contracts.command_v1 import validate, digest, IDENTITY, now_ms
        from shared.contracts.control_v1 import authorize, payload

        validate(command)
        if (
            self._policy is None
            or approver not in self._policy["actors"]
            or self._policy["actors"][approver]["kind"] != "IOC"
        ):
            raise ValueError("APPROVAL_DENIED")
        if (
            any(command[k] != self.session()[k] for k in IDENTITY)
            or now_ms() >= command["issued_ms"] + command["ttl_ms"]
        ):
            raise ValueError("STALE_PLAN")
        authorize(self._policy, command)
        payload(command, self._policy)
        if len(self._approved) >= 1024:
            raise ValueError("APPROVAL_CAPACITY")
        self._approved[command["command_id"]] = digest(command)
        return {
            "plan_id": command["command_id"],
            "digest": digest(command),
            "approved_by": approver,
            "run_id": command["run_id"],
        }

    def command(self, command: dict, actor: str):
        self._assert_owner()
        from shared.contracts.command_v1 import validate, digest, result, validate_result, IDENTITY
        from shared.contracts.control_v1 import MUTATIONS
        from core.authority.gateway import Ledger
        from core.simulation.command_journal import Journal

        validate(command)
        if command["issuer_id"] != actor:
            raise ValueError("ACTOR_MISMATCH")
        if self._journal is None:
            self._journal_path.parent.mkdir(parents=True, exist_ok=True)
            self._journal = Journal(self._journal_path)
        existing = self._journal.register(command)
        # Historical durable result may be read, but must not be re-executed.
        if existing["state"] in ("APPLIED", "REJECTED"):
            return existing["result"]
        if existing["state"] != "QUEUED":
            raise ValueError("UNCERTAIN_PREVIOUS_EXECUTION")
        if any(command[k] != self.session()[k] for k in IDENTITY):
            row = result(command, "REJECTED", "CONTEXT_MISMATCH")
        elif command["command_type"] in MUTATIONS and self._approved.get(
            command["command_id"]
        ) != digest(command):
            row = result(command, "REJECTED", "APPROVAL_REQUIRED")
        else:
            if self._ledger is None:
                self._ledger = Ledger(lambda: self.observer.latest, control=self._control)
            self._journal.transition(command["command_id"], "SENT", "owner dispatch")
            self._refresh()
            row = self._ledger.execute(command)
        validate_result(command, row)
        self._journal.transition(command["command_id"], row["status"], row["code"], row)
        self._event(
            "command." + row["status"].lower(),
            {"command_id": command["command_id"], "code": row["code"]},
        )
        return json_copy(row)

    def close(self):
        self._assert_owner()
        self.runtime.stop()
        self._control = None
        self._ledger = None
        self._approved.clear()
        self._observation = {"status": "UNAVAILABLE", "reason": "RUN_STOPPED"}
        self._refresh()
