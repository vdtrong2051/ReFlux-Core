"""Integrate one native owner with run-scoped, observation-only processing."""

from collections import deque
import time

from .kernel import Kernel
from .event_manager import OperationalEventManager
from .field_ops import FieldOpsStore

HALTING_SPEED_MPS = 0.1
FLOW_WINDOW_S = 60.0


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
        self.field_ops = FieldOpsStore()
        self._reset_analytics()
        super().__init__(*args, **kwargs)

    def _reset_analytics(self):
        self._departed_total = 0
        self._arrived_total = 0
        self._departed_at_s: dict[str, float] = {}
        self._departure_times_s: deque[float] = deque(maxlen=4096)
        self._completed_durations_s: deque[float] = deque(maxlen=256)
        self._stopped_waiting_s: dict[str, float] = {}
        self._last_analytics_sim_s: float | None = None
        self._last_analytics_tick = -1
        self._last_wall_ms = int(time.time() * 1000)

    def _dispose_pipeline(self):
        p, self.pipeline = self.pipeline, None
        if p is not None:
            p.close()
        self.optimizer = None
        self.infrastructure = None

    def _bind_run(self):
        self._dispose_pipeline()
        self._reset_analytics()
        super()._bind_run()
        self.event_manager.bind_run(self.session().get("run_id"))
        sess = self.session()
        self.field_ops.bind_run(sess.get("run_id"), sess.get("map_revision"), map_key=sess.get("scenario_id"))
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
            self._update_analytics(sim_s)
        except Exception:
            self.close()
            raise

    def _update_analytics(self, sim_s: float):
        snap = self.runtime.snapshot
        if snap is None:
            return
        tick = int(self.session().get("tick", 0))
        if tick == self._last_analytics_tick:
            return
        dt_s = 0.0 if self._last_analytics_sim_s is None else max(0.0, sim_s - self._last_analytics_sim_s)
        self._last_analytics_sim_s = sim_s
        self._last_analytics_tick = tick
        self._last_wall_ms = int(time.time() * 1000)

        for vid in getattr(snap, "departed", ()) or ():
            self._departed_total += 1
            self._departed_at_s[vid] = sim_s
            self._departure_times_s.append(sim_s)
        cutoff = sim_s - FLOW_WINDOW_S
        while self._departure_times_s and self._departure_times_s[0] < cutoff:
            self._departure_times_s.popleft()
        for vid in getattr(snap, "arrived", ()) or ():
            self._arrived_total += 1
            t0 = self._departed_at_s.pop(vid, None)
            if t0 is not None and sim_s >= t0:
                self._completed_durations_s.append(sim_s - t0)
            self._stopped_waiting_s.pop(vid, None)

        if dt_s > 0.0:
            active_ids = set()
            for v in getattr(snap, "vehicles", ()) or ():
                vid = getattr(v, "vehicle_id", None) or (v.get("vehicle_id") if isinstance(v, dict) else None)
                spd = getattr(v, "speed_mps", None)
                if spd is None and isinstance(v, dict):
                    spd = v.get("speed_mps")
                if vid is not None:
                    active_ids.add(vid)
                    if spd is not None and float(spd) < HALTING_SPEED_MPS:
                        self._stopped_waiting_s[vid] = self._stopped_waiting_s.get(vid, 0.0) + dt_s
            if len(self._stopped_waiting_s) > max(4096, len(active_ids) * 2):
                self._stopped_waiting_s = {k: v for k, v in self._stopped_waiting_s.items() if k in active_ids}

    def traffic_analytics(self):
        self._assert_owner()
        sess = self.session()
        if self.status not in ("RUNNING", "PAUSED") or self.runtime.snapshot is None:
            return {
                "schema_version": 1,
                "status": "UNAVAILABLE",
                "reason": "RUN_NOT_ACTIVE",
                "run_id": sess.get("run_id"),
                "simulation_s": round(sess.get("simulation_ms", 0) / 1000.0, 3),
                "flow_window_s": FLOW_WINDOW_S,
            }
        snap = self.runtime.snapshot
        sim_s = sess.get("simulation_ms", 0) / 1000.0
        vehs = list(getattr(snap, "vehicles", ()) or ())
        speeds = []
        halting = 0
        for v in vehs:
            spd = getattr(v, "speed_mps", None)
            if spd is None and isinstance(v, dict):
                spd = v.get("speed_mps")
            if spd is not None:
                sf = float(spd)
                speeds.append(sf)
                if sf < HALTING_SPEED_MPS:
                    halting += 1
        avg_speed_kmh = round((sum(speeds) / len(speeds)) * 3.6, 2) if speeds else None
        effective_win_s = min(FLOW_WINDOW_S, max(1.0, sim_s)) if sim_s > 0.5 else None
        flow_vph = (
            round((len(self._departure_times_s) / effective_win_s) * 3600.0, 1)
            if effective_win_s is not None
            else None
        )
        mean_travel_s = (
            round(sum(self._completed_durations_s) / len(self._completed_durations_s), 2)
            if self._completed_durations_s
            else None
        )
        active_wait_vals = [self._stopped_waiting_s.get(getattr(v, "vehicle_id", ""), 0.0) for v in vehs]
        total_stopped_s = round(sum(active_wait_vals), 2) if vehs else (0.0 if sim_s > 0 else None)
        mean_stopped_s = round(sum(active_wait_vals) / len(vehs), 2) if vehs else None

        est_summary = None
        detections = []
        queue_m = None
        congestion_counts: dict[str, int] = {}
        if self.optimizer is not None:
            st = self.optimizer.status()
            est_summary = st.get("traffic_state")
            detections = st.get("detections") or []
            for d in detections:
                sev = str(d.get("severity") or d.get("state") or "UNKNOWN")
                congestion_counts[sev] = congestion_counts.get(sev, 0) + 1
            if isinstance(est_summary, dict) and est_summary.get("status") == "AVAILABLE":
                corrs = est_summary.get("corridors") or []
                queue_m = round(sum(float(c.get("total_queue_m") or 0.0) for c in corrs), 2)

        ev = getattr(self.runtime.engine, "event_engine", None)
        active_event = None
        if ev is not None and getattr(ev, "arm", None) == "event":
            plan = getattr(ev, "plan", {}) or {}
            active_event = {
                "case": plan.get("case"),
                "phase": getattr(ev, "phase", None),
                "affected_lanes": list(plan.get("lanes") or []),
            }
        return {
            "schema_version": 1,
            "status": "AVAILABLE",
            "run_id": sess.get("run_id"),
            "map_revision": sess.get("map_revision"),
            "tick": sess.get("tick"),
            "simulation_s": round(sim_s, 3),
            "wall_ms": self._last_wall_ms,
            "flow_window_s": FLOW_WINDOW_S,
            "effective_flow_window_s": round(effective_win_s, 1) if effective_win_s is not None else None,
            "instantaneous": {
                "active_vehicles": len(vehs),
                "avg_speed_kmh": avg_speed_kmh,
                "halting_count": halting,
                "queue_m": queue_m,
                "total_estimated_stopped_s": total_stopped_s,
                "mean_estimated_stopped_s": mean_stopped_s,
            },
            "cumulative": {
                "departed": self._departed_total,
                "arrived": self._arrived_total,
            },
            "rolling_window": {
                "flow_veh_per_h": flow_vph,
                "departures_in_window": len(self._departure_times_s),
                "window_s": FLOW_WINDOW_S,
            },
            "completed_trips": {
                "samples": len(self._completed_durations_s),
                "mean_travel_time_s": mean_travel_s,
            },
            "congestion_distribution": {
                "by_state": congestion_counts,
                "corridors": (est_summary or {}).get("corridors", []) if isinstance(est_summary, dict) else [],
                "hot_edges": (est_summary or {}).get("hot_edges", []) if isinstance(est_summary, dict) else [],
            },
            "detections": detections[:25],
            "active_event_impact": active_event,
        }

    def clusters_summary(self):
        self._assert_owner()
        if self.infrastructure is None or self.status not in ("RUNNING", "PAUSED"):
            return {
                "schema_version": 1,
                "status": "UNAVAILABLE",
                "reason": "NO_ACTIVE_INFRASTRUCTURE",
                "has_authoritative_polygons": False,
                "geometry_source": "UNAVAILABLE",
                "clusters": [],
                "station_mappings": [],
            }
        binder = self.infrastructure.coordinator.binder
        topo = self.infrastructure.topology
        corridors = getattr(topo, "corridors", {}) if topo is not None else {}
        opt_corrs = {}
        if self.optimizer is not None:
            ts = self.optimizer.status().get("traffic_state") or {}
            for c in ts.get("corridors") or []:
                opt_corrs[c.get("corridor_id")] = c
        out = []
        for cid in sorted(corridors):
            ci = corridors[cid]
            stations = sorted(binder.cluster_to_stations.get(cid, []))
            oc = opt_corrs.get(cid)
            out.append({
                "cluster_id": cid,
                "kind": "SIGNALIZED_CORRIDOR" if ci.tls_ids else "CONNECTED_COMPONENT",
                "edge_count": len(ci.edge_ids),
                "sample_edges": list(ci.edge_ids[:12]),
                "tls_count": len(ci.tls_ids),
                "sample_tls": list(ci.tls_ids[:10]),
                "adjacent_clusters": list(ci.adjacent_corridors),
                "responsible_stations": stations,
                "traffic": oc,
                "geometry_source": "DERIVED_FROM_NATIVE_EDGES",
            })
        return {
            "schema_version": 1,
            "status": "AVAILABLE",
            "run_id": self.session().get("run_id"),
            "has_authoritative_polygons": False,
            "geometry_source": "DERIVED_FROM_NATIVE_EDGES",
            "clusters_total": len(out),
            "clusters": out[:120],
            "station_mappings": list(binder.relation_rows),
        }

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
        if self.status in ("RUNNING", "PAUSED") and self.runtime.snapshot is not None:
            ta = self.traffic_analytics()
            if ta.get("status") == "AVAILABLE":
                obs["traffic_metrics"] = {
                    **ta["instantaneous"],
                    "departed": ta["cumulative"]["departed"],
                    "arrived": ta["cumulative"]["arrived"],
                    "flow_veh_per_h": ta["rolling_window"]["flow_veh_per_h"],
                    "mean_travel_time_s": ta["completed_trips"]["mean_travel_time_s"],
                }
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

    def infrastructure_coordination_request(self, request_id):
        return self._require_infrastructure().coordination_request(request_id)

    def infrastructure_coordination_request_by_mission(self, mission_id):
        return self._require_infrastructure().coordination_request_by_mission(mission_id)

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

    def field_overview(self, actor=None, actor_area=None, is_admin=False, is_supervisor=False):
        self._assert_owner()
        return self.field_ops.summary(actor=actor, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor)

    def field_tasks(self, actor=None, actor_area=None, is_admin=False, is_supervisor=False):
        self._assert_owner()
        return {"items": self.field_ops.tasks_list(actor=actor, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor)}

    def field_task_get(self, task_id, actor=None, actor_area=None, is_admin=False, is_supervisor=False):
        self._assert_owner()
        return self.field_ops.get_task(task_id, actor=actor, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor)

    def field_task_create(self, payload, actor="", actor_area=None, is_admin=False, is_supervisor=False):
        self._assert_owner()
        sim_s = self.session().get("simulation_ms", 0) / 1000.0
        return self.field_ops.create_task(payload, actor=actor, sim_s=sim_s, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor)

    def field_task_status(self, task_id, new_status, actor="", note="", actor_area=None, is_admin=False, is_supervisor=False):
        self._assert_owner()
        sim_s = self.session().get("simulation_ms", 0) / 1000.0
        return self.field_ops.update_task_status(task_id, new_status, actor=actor, sim_s=sim_s, note=note, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor)

    def field_reports(self, actor=None, actor_area=None, is_admin=False, is_supervisor=False):
        self._assert_owner()
        return {"items": self.field_ops.reports_list(actor=actor, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor)}

    def field_report_get(self, report_id, actor=None, actor_area=None, is_admin=False, is_supervisor=False):
        self._assert_owner()
        return self.field_ops.get_report(report_id, actor=actor, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor)

    def field_report_submit(self, payload, actor="", actor_area=None, is_admin=False):
        self._assert_owner()
        sim_s = self.session().get("simulation_ms", 0) / 1000.0
        return self.field_ops.submit_report(payload, actor=actor, sim_s=sim_s, actor_area=actor_area, is_admin=is_admin)

    def field_report_confirm(self, report_id, action="CONFIRM", actor="", actor_area=None, is_admin=False, is_supervisor=False):
        self._assert_owner()
        sim_s = self.session().get("simulation_ms", 0) / 1000.0
        return self.field_ops.confirm_report(report_id, action, actor=actor, sim_s=sim_s, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor)

    def field_audit(self, limit=100, actor=None, actor_area=None, is_admin=False, is_supervisor=False):
        self._assert_owner()
        return {"items": self.field_ops.audit_list(limit=limit, actor=actor, actor_area=actor_area, is_admin=is_admin, is_supervisor=is_supervisor)}

    def close(self):
        self._assert_owner()
        try:
            self._dispose_pipeline()
        finally:
            super().close()
