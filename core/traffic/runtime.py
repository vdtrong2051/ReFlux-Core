"""Single-owner synchronous simulation loop. Real-time pacing is an outer concern."""

from enum import Enum
from threading import get_ident
from shared.foundation.session import SessionContext
from .model import Snapshot


class RuntimeStatus(str, Enum):
    NEW = "NEW"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"
    FAILED = "FAILED"


class SimulationRuntime:
    def __init__(self, scenario, factory):
        self.scenario = scenario
        self.factory = factory
        self.owner = get_ident()
        self.engine = None
        self.snapshot = None
        self.status = RuntimeStatus.NEW

    def _owner(self):
        if get_ident() != self.owner:
            raise RuntimeError("TraCI runtime must be accessed from its owner thread")

    def _expect(self, *statuses):
        self._owner()
        if self.status not in statuses:
            raise RuntimeError(f"invalid transition from {self.status.value}")

    def _release(self):
        engine = self.engine
        self.engine = None
        if engine is not None:
            engine.close()

    def _failed(self, cause):
        self.status = RuntimeStatus.FAILED
        try:
            self._release()
        except Exception as cleanup:
            cause.add_note(f"Engine cleanup: {cleanup}")

    def start(self):
        self._expect(RuntimeStatus.NEW, RuntimeStatus.STOPPED)
        self.snapshot = None
        session = SessionContext.new(
            self.scenario.map_id, self.scenario.map_revision, self.scenario.step_ms
        )
        try:
            self.engine = self.factory(self.scenario)
            state = self.engine.open()
            if state.simulation_ms != 0:
                raise RuntimeError("scenario must start at simulation_ms=0")
            self.snapshot = Snapshot(session, state)
            self.status = RuntimeStatus.RUNNING
            return self.snapshot
        except BaseException as exc:
            self._failed(exc)
            raise

    def step(self):
        self._expect(RuntimeStatus.RUNNING)
        try:
            session = self.snapshot.session.at_tick(self.snapshot.session.tick + 1)
            state = self.engine.step()
            if state.simulation_ms != session.simulation_ms:
                raise RuntimeError("SUMO clock mismatch")
            self.snapshot = Snapshot(session, state)
            return self.snapshot
        except BaseException as exc:
            self._failed(exc)
            raise

    def pause(self):
        self._expect(RuntimeStatus.RUNNING)
        self.status = RuntimeStatus.PAUSED

    def resume(self):
        self._expect(RuntimeStatus.PAUSED)
        self.status = RuntimeStatus.RUNNING

    def stop(self):
        self._owner()
        try:
            self._release()
        except BaseException:
            self.status = RuntimeStatus.FAILED
            raise
        self.status = RuntimeStatus.STOPPED

    def reset(self):
        self._expect(RuntimeStatus.RUNNING, RuntimeStatus.PAUSED, RuntimeStatus.STOPPED)
        self.stop()
        return self.start()
