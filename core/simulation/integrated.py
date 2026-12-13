"""Integrate one native owner with run-scoped, observation-only processing."""

from .kernel import Kernel


class IntegratedKernel(Kernel):
    def __init__(self, *args, pipeline_factory=None, **kwargs):
        self.pipeline_factory = pipeline_factory
        self.pipeline = None
        super().__init__(*args, **kwargs)

    def _dispose_pipeline(self):
        p, self.pipeline = self.pipeline, None
        if p is not None:
            p.close()

    def _bind_run(self):
        self._dispose_pipeline()
        super()._bind_run()
        if self.pipeline_factory is not None:
            try:
                self.pipeline = self.pipeline_factory(self.session())
                self._sample()
            except Exception:
                self.close()
                raise

    def _sample(self):
        if self.pipeline is None or self.status not in ("RUNNING", "PAUSED"):
            return
        event = getattr(self.runtime.engine, "event_engine", None)
        notice = None
        if event is not None and event.arm == "event" and event.phase in ("ACTIVE", "RESTORED"):
            notice = dict(
                source="MODELED_SCENARIO_NOTICE", case=event.plan["case"], phase=event.phase
            )
        try:
            self.pipeline.update(self.session(), self.runtime.snapshot, notice)
        except Exception:
            self.close()
            raise

    def advance(self):
        state = super().advance()
        self._sample()
        return state

    def action(self, action):
        state = super().action(action)
        if action in ("pause", "resume", "step"):
            self._sample()
        return state

    def view(self, audience):
        self._assert_owner()
        if self.pipeline is not None and self.status in ("RUNNING", "PAUSED"):
            self._observation = self.pipeline.summary()
        else:
            self._observation = {"status": "UNAVAILABLE", "reason": "NO_ACTIVE_PERCEPTION_RUN"}
        return super().view(audience)

    def observation_page(self, kind, offset=0, limit=100):
        self._assert_owner()
        if self.pipeline is None or self.status not in ("RUNNING", "PAUSED"):
            return {
                "status": "UNAVAILABLE",
                "identity": None,
                "tick": None,
                "total": 0,
                "items": [],
            }
        return self.pipeline.page(kind, offset, limit)

    def set_sensor_fault(self, device_id, fault):
        """Local scenario/test hook only; not exposed as a network command."""
        self._assert_owner()
        if self.pipeline is None or self.status not in ("RUNNING", "PAUSED"):
            raise ValueError("NO_ACTIVE_PERCEPTION_RUN")
        self.pipeline.set_fault(device_id, fault, self.session()["tick"])
        self._sample()

    def close(self):
        self._assert_owner()
        try:
            self._dispose_pipeline()
        finally:
            super().close()
