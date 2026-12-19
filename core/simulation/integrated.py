"""Integrate one native owner with run-scoped, observation-only processing."""

from .kernel import Kernel
from .event_manager import OperationalEventManager


class IntegratedKernel(Kernel):
    def __init__(
        self, *args, pipeline_factory=None, optimizer_factory=None, infrastructure_factory=None, **kwargs
    ):
        self.pipeline_factory = pipeline_factory
        self.optimizer_factory = optimizer_factory
        self.infrastructure_factory = infrastructure_factory
        self.pipeline = None
        self.optimizer = None
        self.infrastructure = None
        self.event_manager = OperationalEventManager()
        super().__init__(*args, **kwargs)

    def _dispose_pipeline(self):
        p, self.pipeline = self.pipeline, None
        if p is not None:
            p.close()
        self.optimizer = None
        self.infrastructure = None

    def _bind_run(self):
        self._dispose_pipeline()
        super()._bind_run()
        self.event_manager.bind_run(self.session().get("run_id"))
        if (
            self.pipeline_factory is not None
            or self.optimizer_factory is not None
            or self.infrastructure_factory is not None
        ):
            try:
                if self.pipeline_factory is not None:
                    self.pipeline = self.pipeline_factory(self.session())
                if self.optimizer_factory is not None:
                    self.optimizer = self.optimizer_factory(self.session())
                if self.infrastructure_factory is not None:
                    self.infrastructure = self.infrastructure_factory(self.session())
                self._sample()
            except Exception:
                self.close()
                raise

    def _sample(self):
        if self.status not in ("RUNNING", "PAUSED"):
            return
        event = getattr(self.runtime.engine, "event_engine", None)
        notice = None
        if event is not None and event.arm == "event" and event.phase in ("ACTIVE", "RESTORED"):
            notice = dict(
                source="MODELED_SCENARIO_NOTICE", case=event.plan["case"], phase=event.phase
            )
        try:
            sim_s = self.session()["simulation_ms"] / 1000.0
            self.event_manager.step(
                sim_s,
                engine=self.runtime.engine,
                infrastructure=self.infrastructure,
                optimizer=self.optimizer,
            )
            if self.pipeline is not None:
                self.pipeline.update(self.session(), self.runtime.snapshot, notice)
            if self.infrastructure is not None:
                self.infrastructure.step_observe(
                    self.session(),
                    self.runtime.snapshot,
                    engine=self.runtime.engine,
                    optimizer=self.optimizer,
                )
            if self.optimizer is not None:
                self.optimizer.step(self.session(), self.runtime.snapshot, self.runtime.engine)
            if self.infrastructure is not None:
                self.infrastructure.step_coordinate(
                    self.session(),
                    optimizer=self.optimizer,
                    engine=self.runtime.engine,
                )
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
            obs = dict(self.pipeline.summary())
        else:
            obs = {"status": "UNAVAILABLE", "reason": "NO_ACTIVE_PERCEPTION_RUN"}
        if self.optimizer is not None and self.status in ("RUNNING", "PAUSED"):
            opt = self.optimizer.status()
            obs["optimizer"] = {
                "mode": opt["mode"],
                "fallback_active": opt["fallback_active"],
                "fallback_reason": opt["fallback_reason"],
                "counters": opt["counters"],
                "detections": opt["detections"],
                "coordination_directives": opt["coordination_directives"],
                "traffic_state": opt["traffic_state"],
                "pending_proposals_count": len(opt["pending_proposals"]),
                "recent_executed_count": len(opt["recent_executed"]),
            }
        if self.infrastructure is not None and self.status in ("RUNNING", "PAUSED"):
            obs["infrastructure"] = self.infrastructure.summary()
        self._observation = obs
        return super().view(audience)

    def _require_infrastructure(self):
        self._assert_owner()
        if self.infrastructure is None or self.status not in ("RUNNING", "PAUSED"):
            raise ValueError("NO_ACTIVE_INFRASTRUCTURE")
        return self.infrastructure

    def infrastructure_summary(self):
        return self._require_infrastructure().summary()

    def infrastructure_devices(self, device_type=None, station_id=None, offset=0, limit=100):
        return self._require_infrastructure().devices_page(
            device_type=device_type, station_id=station_id, offset=offset, limit=limit
        )

    def infrastructure_uavs(self):
        return self._require_infrastructure().uavs_list()

    def infrastructure_stations(self):
        return self._require_infrastructure().stations_list()

    def infrastructure_observations(self, device_id=None, kind=None, offset=0, limit=100):
        return self._require_infrastructure().observations_page(
            device_id=device_id, kind=kind, offset=offset, limit=limit
        )

    def infrastructure_telemetry(self):
        return self._require_infrastructure().telemetry()

    def infrastructure_commands(self, limit=100):
        return self._require_infrastructure().commands_page(limit=limit)

    def infrastructure_coordination(self):
        return self._require_infrastructure().coordination_status()

    def infrastructure_dispatch_mission(
        self,
        station_id,
        role,
        mission_id,
        target_xyz_m,
        waypoints=(),
        loiter_s=None,
        auto_start=True,
    ):
        return self._require_infrastructure().dispatch_mission(
            station_id,
            role,
            mission_id,
            tuple(float(v) for v in target_xyz_m),
            waypoints=tuple(tuple(float(v) for v in w) for w in waypoints),
            loiter_s=loiter_s,
            auto_start=bool(auto_start),
        )

    def infrastructure_submit_command(
        self, device_id, actor, actor_type, action_type, payload, ttl_ms=15000
    ):
        infra = self._require_infrastructure()
        conn = getattr(self.runtime.engine, "conn", None) if self.runtime.engine is not None else None
        return infra.submit_command(
            device_id=device_id,
            actor=actor,
            actor_type=actor_type,
            action_type=action_type,
            payload=dict(payload),
            conn=conn,
            ttl_ms=int(ttl_ms),
        )

    def _require_optimizer(self):
        self._assert_owner()
        if self.optimizer is None or self.status not in ("RUNNING", "PAUSED"):
            raise ValueError("NO_ACTIVE_OPTIMIZER")
        return self.optimizer

    def managed_events_snapshot(self):
        self._assert_owner()
        return self.event_manager.snapshot()

    def managed_event_submit(self, payload, actor="operator"):
        self._assert_owner()
        if self.status not in ("RUNNING", "PAUSED"):
            raise ValueError("RUN_NOT_ACTIVE")
        sim_s = self.session()["simulation_ms"] / 1000.0
        return self.event_manager.submit(
            payload,
            sim_s=sim_s,
            actor=actor,
            engine=self.runtime.engine,
            infrastructure=self.infrastructure,
            optimizer=self.optimizer,
        )

    def managed_event_restore(self, event_id):
        self._assert_owner()
        if self.status not in ("RUNNING", "PAUSED"):
            raise ValueError("RUN_NOT_ACTIVE")
        sim_s = self.session()["simulation_ms"] / 1000.0
        return self.event_manager.restore(
            event_id,
            sim_s=sim_s,
            engine=self.runtime.engine,
            infrastructure=self.infrastructure,
            optimizer=self.optimizer,
        )

    def optimizer_status(self):
        return self._require_optimizer().status()

    def optimizer_decisions(self, status=None, offset=0, limit=100):
        return self._require_optimizer().decisions(
            approval_state=status, offset=offset, limit=limit
        )

    def optimizer_set_mode(self, mode, actor="operator"):
        return self._require_optimizer().set_mode(mode, actor=actor)

    def optimizer_approve(self, decision_id, actor="ioc"):
        opt = self._require_optimizer()
        sim_s = self.session()["simulation_ms"] / 1000.0
        conn = getattr(self.runtime.engine, "conn", None) if self.runtime.engine is not None else None
        return opt.approve_decision(decision_id, actor, simulation_s=sim_s, conn=conn)

    def optimizer_reject(self, decision_id, actor="ioc", reason="operator_rejected"):
        return self._require_optimizer().reject_decision(decision_id, actor, reason=reason)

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
