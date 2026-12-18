"""Fixed/temporary traffic signal execution and VMS/Directional Board advisory control (OC-05B).

Reuses OC-04 ``AdaptiveSignalOptimizer`` / ``safe_successor`` and ``DynamicRouteOptimizer`` /
``LaneAccess`` validation so there is a single controller per TLS and one route/cooldown policy.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from hashlib import sha256
from typing import Any

from core.optimizer.config import OptimizerConfig
from core.optimizer.coordinator import CoordinationPlan
from core.optimizer.routing import DynamicRouteOptimizer, RouteProposal, VTYPE_TO_CLASS
from core.optimizer.signal_control import AdaptiveSignalOptimizer, SignalProposal
from core.optimizer.state import TrafficStateEstimate
from core.optimizer.topology import OptimizerTopology
from core.safety.executor import safe_successor

from .catalog import need
from .contracts import AdvisorySignContract, DeviceAuthorityPolicy, SignalActuatorContract
from .registry import DeviceRecord, DeviceType, InfrastructureRegistry


@dataclass
class DeviceCommand:
    command_id: str
    device_id: str
    device_type: str
    actor: str
    actor_type: str
    action_type: str
    payload: dict[str, Any]
    issued_sim_ms: int
    expires_at_sim_ms: int
    status: str = "QUEUED"  # QUEUED | EXECUTED | REJECTED | FAILED | EXPIRED | FALLBACK | UNSUPPORTED_LOCATION
    reason: str = ""
    desired_state: dict[str, Any] | None = None
    reported_state: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "command_id": self.command_id,
            "device_id": self.device_id,
            "device_type": self.device_type,
            "actor": self.actor,
            "actor_type": self.actor_type,
            "action_type": self.action_type,
            "payload": dict(self.payload),
            "issued_sim_ms": self.issued_sim_ms,
            "expires_at_sim_ms": self.expires_at_sim_ms,
            "status": self.status,
            "reason": self.reason,
            "desired_state": self.desired_state,
            "reported_state": self.reported_state,
        }


class FixedSignalExecutor:
    """Executes bounded phase extensions/early switches on native SUMO TLS via OC-04 validators."""

    def __init__(
        self,
        registry: InfrastructureRegistry,
        topology: OptimizerTopology | None = None,
        optimizer: Any = None,
    ) -> None:
        self.registry = registry
        self.topology = topology
        self.optimizer = optimizer
        self._own_sig_opt = (
            optimizer.signal_opt
            if optimizer is not None and hasattr(optimizer, "signal_opt")
            else (AdaptiveSignalOptimizer(topology, OptimizerConfig()) if topology is not None else None)
        )
        self.active_leases: dict[str, str] = {}  # tls_id -> lessee device_id (temporary signal / optimizer)
        self.signal_states: dict[str, dict[str, Any]] = {}  # device_id -> desired/reported

    def set_signal_opt(self, optimizer: Any) -> None:
        if optimizer is not None and hasattr(optimizer, "signal_opt"):
            self.optimizer = optimizer
            self._own_sig_opt = optimizer.signal_opt

    def _sig_opt(self) -> AdaptiveSignalOptimizer:
        if self.optimizer is not None and hasattr(self.optimizer, "signal_opt"):
            return self.optimizer.signal_opt
        if self._own_sig_opt is None:
            raise ValueError("SIGNAL_EXECUTOR_NO_TOPOLOGY")
        return self._own_sig_opt

    def _build_proposal(self, tls_id: str, action_type: str, payload: dict[str, Any], conn: Any) -> SignalProposal:
        need(conn is not None, "NO_TRACI_CONNECTION")
        tl = conn.trafficlight
        need(tls_id in set(tl.getIDList()), f"UNKNOWN_NATIVE_TLS:{tls_id}")
        prog = tl.getProgram(tls_id)
        phase_idx = int(tl.getPhase(tls_id))
        logics = [lg for lg in tl.getAllProgramLogics(tls_id) if lg.programID == prog and getattr(lg, "type", 0) == 0]
        need(bool(logics), f"UNSUPPORTED_SIGNAL_PROGRAM:{tls_id}:{prog}")
        phases = tuple(logics[0].phases)
        next_green, clearance = safe_successor(phases, phase_idx)
        spent = float(tl.getSpentDuration(tls_id))
        now_s = float(conn.simulation.getTime())
        next_sw = float(tl.getNextSwitch(tls_id))
        curr_rem = max(0.0, next_sw - now_s)
        cfg = self._sig_opt().config

        if action_type == "SIGNAL_EXTEND_GREEN":
            ext = float(payload.get("extension_s", cfg.green_extension_step_s))
            need(0.5 <= ext <= 30.0, "INVALID_EXTENSION_BOUNDS")
            proposed_rem = curr_rem + ext
        elif action_type == "SIGNAL_EARLY_SWITCH":
            eff_min = min(cfg.min_green_s, max(2.0, float(phases[phase_idx].duration)))
            need(spent >= eff_min, f"MIN_GREEN_NOT_MET:{spent:.2f}<{eff_min:.2f}")
            proposed_rem = float(payload.get("remaining_s", cfg.early_terminate_margin_s))
            need(0.5 <= proposed_rem < curr_rem + 1e-6, "INVALID_EARLY_SWITCH_REMAINING")
        else:
            raise ValueError(f"UNSUPPORTED_SIGNAL_ACTION:{action_type}")

        return SignalProposal(
            tls_id=tls_id,
            action_type=action_type,
            program_id=prog,
            phase_index=phase_idx,
            next_green_phase=next_green,
            clearance_phases=tuple(clearance),
            spent_s=spent,
            current_remaining_s=curr_rem,
            proposed_remaining_s=proposed_rem,
            proposed_total_green_s=spent + proposed_rem,
            current_pressure=0.0,
            next_pressure=0.0,
            downstream_occupancy=0.0,
            reason=str(payload.get("reason", "infrastructure_signal_command")),
            estimated_benefit={},
            validation_results={"safe_successor_ok": True, "next_green_phase": next_green, "clearance_phases": list(clearance)},
        )

    def execute_fixed(
        self,
        rec: DeviceRecord,
        actor: str,
        actor_type: str,
        action_type: str,
        payload: dict[str, Any],
        conn: Any,
        sim_ms: int,
    ) -> tuple[bool, str, dict[str, Any], dict[str, Any]]:
        """Return (ok, code, desired_state, reported_state)."""
        contract = SignalActuatorContract.from_device(rec)
        # Verify contract & authority
        if not DeviceAuthorityPolicy.can_command(actor_type, rec) and actor_type not in ("IOC", "OPTIMIZER_AUTO"):
            return False, "AUTHORITY_DENIED", {}, {}
        contract.authorize_action(actor if actor in (rec.authority_owner, "IOC", "OPTIMIZER_AUTO") else actor_type, action_type)

        tls_id = rec.native_tls_id or ""
        sim_s = sim_ms / 1000.0
        # Prevent two controllers driving the same native TLS concurrently
        sig_opt = self._sig_opt()
        if self.optimizer is not None and hasattr(self.optimizer, "_has_active_conflict"):
            if self.optimizer._has_active_conflict(tls_id, sim_s):
                return False, "CONFLICT_OPTIMIZER_PENDING_ON_TLS", {}, {}
        last_act = sig_opt._last_action_s.get(tls_id)
        if last_act is not None and (sim_s - last_act) < sig_opt.config.signal_cooldown_s:
            return False, "COOLDOWN_ACTIVE", {}, {}

        try:
            prop = self._build_proposal(tls_id, action_type, payload, conn)
        except Exception as exc:
            return False, str(exc), {}, {}

        desired = {
            "native_tls_id": tls_id,
            "program_id": prop.program_id,
            "phase_index": prop.phase_index,
            "action_type": action_type,
            "proposed_remaining_s": round(prop.proposed_remaining_s, 3),
        }
        if payload.get("inject_fault") == "EXECUTION_FAILURE":
            return False, "FALLBACK_NATIVE_FIXED_TIME:INJECTED_EXECUTION_FAILURE", desired, {"fallback": True}

        ok, code, rb = sig_opt.validate_and_execute(prop, conn, sim_s)
        reported = dict(rb)
        if ok:
            self.signal_states[rec.device_id] = {"desired": desired, "reported": reported, "sim_ms": sim_ms, "mode": "CONTROLLED"}
        else:
            self.signal_states[rec.device_id] = {"desired": desired, "reported": {"error": code}, "sim_ms": sim_ms, "mode": "FALLBACK"}
        return ok, code, desired, reported

    def fallback_to_default(self, rec: DeviceRecord, conn: Any, sim_ms: int, reason: str = "SAFE_FALLBACK") -> dict[str, Any]:
        tls_id = rec.native_tls_id
        self.active_leases.pop(tls_id or "", None)
        reported: dict[str, Any] = {"native_tls_id": tls_id, "reason": reason, "mode": "NATIVE_FIXED_TIME"}
        if conn is not None and tls_id:
            try:
                tl = conn.trafficlight
                prog = tl.getProgram(tls_id)
                phase = int(tl.getPhase(tls_id))
                logics = [lg for lg in tl.getAllProgramLogics(tls_id) if lg.programID == prog]
                if logics and 0 <= phase < len(logics[0].phases):
                    dur = float(logics[0].phases[phase].duration)
                    spent = float(tl.getSpentDuration(tls_id))
                    rem = max(1.0, dur - spent)
                    tl.setPhaseDuration(tls_id, rem)
                    reported.update({"program_id": prog, "phase_index": phase, "restored_remaining_s": round(rem, 3),
                                     "next_switch_s": round(float(tl.getNextSwitch(tls_id)), 3)})
            except Exception as exc:
                reported["readback_error"] = str(exc)
        self.signal_states[rec.device_id] = {"desired": {"mode": "NATIVE_FIXED_TIME"}, "reported": reported, "sim_ms": sim_ms, "mode": "FALLBACK"}
        return reported

    def execute_temporary(
        self,
        rec: DeviceRecord,
        actor_type: str,
        action_type: str,
        payload: dict[str, Any],
        conn: Any,
        sim_ms: int,
    ) -> tuple[bool, str, dict[str, Any], dict[str, Any]]:
        """Temporary signal / Signal-UAV execution via native host-TLS lease or UNSUPPORTED_LOCATION."""
        host_tls = payload.get("host_tls_id") or rec.metadata.get("host_tls_id")
        if not host_tls:
            return (
                False,
                "UNSUPPORTED_LOCATION:NO_NATIVE_HOST_TLS_WITHOUT_NETWORK_EDIT",
                {"device_id": rec.device_id, "action_type": action_type},
                {"status": "UNSUPPORTED_LOCATION"},
            )
        host_rec = self.registry.by_native_tls(str(host_tls))
        if host_rec is None:
            return (
                False,
                f"UNSUPPORTED_LOCATION:UNKNOWN_HOST_TLS:{host_tls}",
                {"device_id": rec.device_id, "host_tls_id": host_tls},
                {"status": "UNSUPPORTED_LOCATION"},
            )
        lessee = self.active_leases.get(str(host_tls))
        if lessee is not None and lessee != rec.device_id:
            return False, f"CONFLICT_TLS_LEASE_HELD_BY:{lessee}", {}, {}
        if action_type == "TEMPORARY_RELEASE":
            self.active_leases.pop(str(host_tls), None)
            rb = self.fallback_to_default(host_rec, conn, sim_ms, reason=f"TEMPORARY_RELEASE:{rec.device_id}")
            return True, "RELEASED_TO_NATIVE", {"device_id": rec.device_id, "host_tls_id": host_tls, "mode": "RELEASED"}, rb

        self.active_leases[str(host_tls)] = rec.device_id
        mapped = "SIGNAL_EXTEND_GREEN" if action_type == "TEMPORARY_HOLD" else "SIGNAL_EARLY_SWITCH"
        ok, code, desired, rb = self.execute_fixed(
            host_rec,
            actor="IOC",
            actor_type=actor_type,
            action_type=mapped,
            payload=dict(payload, reason=f"temporary_signal_lease:{rec.device_id}:{action_type}"),
            conn=conn,
            sim_ms=sim_ms,
        )
        desired["temporary_device_id"] = rec.device_id
        desired["temporary_action"] = action_type
        rb["leased_by"] = rec.device_id
        return ok, code, desired, rb


@dataclass
class ActiveAdvisoryMessage:
    message_id: str
    device_id: str
    device_type: str
    display_text: str
    direction_hint: str
    recommended_corridor: str
    recommended_route: tuple[str, ...]
    avoid_edges: frozenset[str]
    associated_incident: str | None
    activated_sim_ms: int
    expires_at_sim_ms: int
    compliance_rate_rho: float
    exposure_edges: frozenset[str]
    exposure_lanes: frozenset[str]
    contract: AdvisorySignContract
    desired_state: dict[str, Any] = field(default_factory=dict)
    reported_state: dict[str, Any] = field(default_factory=dict)
    connectivity_state: str = "ONLINE"
    active: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "device_id": self.device_id,
            "device_type": self.device_type,
            "display_text": self.display_text,
            "direction_hint": self.direction_hint,
            "recommended_corridor": self.recommended_corridor,
            "recommended_route": list(self.recommended_route),
            "avoid_edges": sorted(self.avoid_edges),
            "associated_incident": self.associated_incident,
            "activated_sim_ms": self.activated_sim_ms,
            "expires_at_sim_ms": self.expires_at_sim_ms,
            "compliance_rate_rho": self.compliance_rate_rho,
            "exposure_edges": sorted(self.exposure_edges),
            "exposure_lanes": sorted(self.exposure_lanes),
            "desired_state": dict(self.desired_state),
            "reported_state": dict(self.reported_state),
            "connectivity_state": self.connectivity_state,
            "active": self.active,
        }


class AdvisoryBoardManager:
    """VMS/DMS & Directional Board message lifecycle, bounded exposure, seeded compliance, OC-04 rerouting."""

    def __init__(
        self,
        registry: InfrastructureRegistry,
        topology: OptimizerTopology | None = None,
        optimizer: Any = None,
        *,
        seed: int = 101,
    ) -> None:
        self.registry = registry
        self.topology = topology
        self.optimizer = optimizer
        self.seed = seed
        self._own_route_opt = (
            optimizer.route_opt
            if optimizer is not None and hasattr(optimizer, "route_opt")
            else (DynamicRouteOptimizer(topology, OptimizerConfig()) if topology is not None else None)
        )
        self.messages: dict[str, ActiveAdvisoryMessage] = {}  # device_id -> active/last msg
        self._processed_per_msg: dict[tuple[str, str], str] = {}  # (message_id, vehicle_id) -> status
        self.vehicle_events: list[dict[str, Any]] = []
        self._seq = 0

    def bind_run(self, seed: int = 101) -> None:
        self.seed = seed
        self.messages.clear()
        self._processed_per_msg.clear()
        self.vehicle_events.clear()
        self._seq = 0

    def set_route_opt(self, optimizer: Any) -> None:
        if optimizer is not None and hasattr(optimizer, "route_opt"):
            self.optimizer = optimizer
            self._own_route_opt = optimizer.route_opt

    def _route_opt(self) -> DynamicRouteOptimizer | None:
        if self.optimizer is not None and hasattr(self.optimizer, "route_opt"):
            return self.optimizer.route_opt
        return self._own_route_opt

    def _exposure_for_device(self, rec: DeviceRecord, payload: dict[str, Any]) -> tuple[frozenset[str], frozenset[str]]:
        lanes = set(payload.get("exposure_lanes") or ())
        edges = set(payload.get("exposure_edges") or ())
        for ref in rec.lane_segment_refs:
            lid = ref.get("lane_id")
            if lid:
                lanes.add(lid)
        if not lanes and isinstance(rec.metadata.get("anchor"), dict):
            lid = rec.metadata["anchor"].get("lane_id")
            if lid:
                lanes.add(lid)
        if self.topology is not None:
            for lid in lanes:
                if lid in self.topology.lane_to_edge:
                    edges.add(self.topology.lane_to_edge[lid])
        else:
            for lid in lanes:
                edges.add(lid.rsplit("_", 1)[0])
        return frozenset(edges), frozenset(lanes)

    def publish(
        self,
        rec: DeviceRecord,
        payload: dict[str, Any],
        sim_ms: int,
    ) -> ActiveAdvisoryMessage:
        need(
            rec.device_type in (DeviceType.VARIABLE_MESSAGE_SIGN, DeviceType.DIRECTIONAL_BOARD)
            or (rec.device_type == DeviceType.MEMBER_UAV and rec.metadata.get("uav_role") == "GUIDE"),
            f"device {rec.device_id} cannot display advisory signs",
        )
        need(rec.connectivity_state in ("ONLINE", "DEGRADED"), "DEVICE_OFFLINE")
        self._seq += 1
        msg_id = str(payload.get("message_id") or f"vms-msg-{self._seq:04d}")
        sim_s = sim_ms / 1000.0
        duration_s = float(payload.get("duration_s", 120.0))
        expires_ms = int(payload.get("expires_at_sim_ms", sim_ms + round(duration_s * 1000)))
        need(expires_ms > sim_ms, "VMS expiration must be in the future")
        rho = float(payload.get("compliance_rate_rho", 0.5))
        need(0.0 <= rho <= 1.0, "compliance_rate_rho must be in [0, 1]")
        display_text = str(payload.get("display_text", "CONGESTION AHEAD USE ALT")).strip()
        direction_hint = str(payload.get("direction_hint", "ALT_CORRIDOR"))
        corridor = str(payload.get("recommended_corridor", ""))
        avoid = frozenset(payload.get("avoid_edges") or ())
        rec_route = tuple(payload.get("recommended_route") or ())

        prev = self.messages.get(rec.device_id)
        base_contract = (
            prev.contract
            if prev is not None
            else AdvisorySignContract(device_id=rec.device_id, device_type=rec.device_type, compliance_rate_rho=rho)
        )
        pub = base_contract.publish_advisory(
            display_text=display_text,
            direction_hint=direction_hint,
            recommended_corridor=corridor,
            related_event_id=payload.get("associated_incident"),
            valid_until_sim_s=expires_ms / 1000.0,
            now_sim_s=sim_s,
            compliance_rate_rho=rho,
        )
        # Simulated panel controller confirms displayed message back onto VmsState
        ack = pub.confirm_readback(pub.vms_state.desired_version, display_text)
        edges, lanes = self._exposure_for_device(rec, payload)
        msg = ActiveAdvisoryMessage(
            message_id=msg_id,
            device_id=rec.device_id,
            device_type=rec.device_type.value,
            display_text=display_text,
            direction_hint=direction_hint,
            recommended_corridor=corridor,
            recommended_route=rec_route,
            avoid_edges=avoid,
            associated_incident=payload.get("associated_incident"),
            activated_sim_ms=sim_ms,
            expires_at_sim_ms=expires_ms,
            compliance_rate_rho=rho,
            exposure_edges=edges,
            exposure_lanes=lanes,
            contract=ack,
            desired_state={"version": ack.vms_state.desired_version, "text": display_text, "status": "ACTIVE"},
            reported_state={"version": ack.vms_state.observed_version, "text": ack.vms_state.observed_message,
                            "ack_status": ack.vms_state.ack_status},
            connectivity_state=rec.connectivity_state,
            active=True,
        )
        self.messages[rec.device_id] = msg
        return msg

    def _is_compliant(self, message_id: str, vehicle_id: str, rho: float) -> bool:
        if rho <= 0.0:
            return False
        if rho >= 1.0:
            return True
        digest = sha256(f"{self.seed}:{message_id}:{vehicle_id}".encode("utf-8")).digest()
        u = int.from_bytes(digest[:8], "big") / float(1 << 64)
        return u < rho

    def _log_vehicle(self, sim_ms: int, msg: ActiveAdvisoryMessage, vid: str, status: str, **detail: Any) -> dict[str, Any]:
        row = {
            "sim_ms": sim_ms,
            "message_id": msg.message_id,
            "device_id": msg.device_id,
            "vehicle_id": vid,
            "status": status,
            **detail,
        }
        self._processed_per_msg[(msg.message_id, vid)] = status
        self.vehicle_events.append(row)
        if len(self.vehicle_events) > 512:
            del self.vehicle_events[: len(self.vehicle_events) - 512]
        return row

    def step(
        self,
        sim_ms: int,
        vehicles: tuple[Any, ...] | list[Any],
        conn: Any,
        *,
        estimate: TrafficStateEstimate | None = None,
    ) -> list[dict[str, Any]]:
        """Expire old messages, evaluate vehicles entering VMS exposure zones, execute compliant reroutes."""
        sim_s = sim_ms / 1000.0
        new_events: list[dict[str, Any]] = []
        for msg in self.messages.values():
            rec = self.registry.get(msg.device_id)
            if rec is not None:
                msg.connectivity_state = rec.connectivity_state
            if msg.active and sim_ms >= msg.expires_at_sim_ms:
                msg.contract = replace(msg.contract, execution_state="EXPIRED")
                msg.active = False
                msg.desired_state["status"] = "EXPIRED"

        active_msgs = [
            m for m in self.messages.values()
            if m.active and m.connectivity_state in ("ONLINE", "DEGRADED") and sim_ms < m.expires_at_sim_ms
        ]
        if not active_msgs or conn is None or not vehicles:
            return new_events

        route_opt = self._route_opt()
        if route_opt is None or self.topology is None:
            return new_events
        coord = CoordinationPlan(
            timestamp_s=sim_s,
            directives=(),
            edge_penalties={},
            tls_throttle_edges={},
            tls_priority_edges={},
        )
        est = estimate or (
            getattr(getattr(self.optimizer, "estimator", None), "_latest", None)
            if self.optimizer is not None
            else None
        ) or TrafficStateEstimate(
            status="AVAILABLE",
            simulation_s=sim_s,
            sample_tick=0,
            age_s=0.0,
            is_fresh=True,
            unavailable_reason=None,
            active_vehicle_count=len(vehicles),
            unavailable_vehicle_count=0,
            lanes={},
            edges={},
            junctions={},
            corridors={},
            scheduled_event_phase=None,
            scheduled_event_case=None,
            scheduled_event_lanes=(),
        )

        for msg in sorted(active_msgs, key=lambda x: x.device_id):
            if not msg.avoid_edges and not msg.recommended_route:
                continue
            for v in vehicles:
                if v.lane_id.startswith(":"):
                    continue
                if msg.exposure_lanes and v.lane_id not in msg.exposure_lanes:
                    edge_of_lane = self.topology.lane_to_edge.get(v.lane_id)
                    if edge_of_lane not in msg.exposure_edges:
                        continue
                vid = v.vehicle_id
                if (msg.message_id, vid) in self._processed_per_msg:
                    continue

                curr_linfo = self.topology.lanes.get(v.lane_id)
                if curr_linfo is None:
                    continue
                curr_edge = curr_linfo.edge_id
                vclass = VTYPE_TO_CLASS.get(v.type_id) or "passenger"
                if vclass not in self.topology.class_graphs:
                    continue

                try:
                    route = tuple(conn.vehicle.getRoute(vid))
                    ridx = int(conn.vehicle.getRouteIndex(vid))
                    lane_pos = float(conn.vehicle.getLanePosition(vid))
                except Exception:
                    continue
                if ridx < 0 or ridx >= len(route):
                    continue
                rem = list(route[ridx:])
                if len(rem) < 2 or rem[0] != curr_edge:
                    continue
                touches_avoid = bool(msg.avoid_edges and (set(rem[1:]) & msg.avoid_edges))
                if not touches_avoid and not msg.recommended_route:
                    continue
                if (curr_linfo.length_m - lane_pos) < route_opt.config.min_remaining_edge_dist_m:
                    continue

                # Optimizer / cooldown guard (no double rerouting conflict)
                last_rr = route_opt._last_reroute_s.get(vid)
                has_opt_conflict = (
                    self.optimizer is not None
                    and hasattr(self.optimizer, "_has_active_conflict")
                    and self.optimizer._has_active_conflict(vid, sim_s)
                )
                if has_opt_conflict or (last_rr is not None and (sim_s - last_rr) < route_opt.config.reroute_cooldown_s):
                    new_events.append(self._log_vehicle(sim_ms, msg, vid, "REJECTED", reason="COOLDOWN_OR_OPTIMIZER_CONFLICT"))
                    continue

                # Deterministic compliance sampling AFTER exposure & eligibility verified
                if not self._is_compliant(msg.message_id, vid, msg.compliance_rate_rho):
                    new_events.append(self._log_vehicle(sim_ms, msg, vid, "NON_COMPLIANT", rho=msg.compliance_rate_rho))
                    continue

                dest_edge = rem[-1]
                if dest_edge in msg.avoid_edges:
                    new_events.append(self._log_vehicle(sim_ms, msg, vid, "NO_VALID_ALTERNATIVE", from_edge=curr_edge, to_edge=dest_edge))
                    continue
                cand: list[str] | None = None
                cand_cost = 0.0
                if msg.recommended_route and msg.recommended_route[0] == curr_edge and msg.recommended_route[-1] == dest_edge:
                    cand = list(msg.recommended_route)
                    cand_cost = sum(route_opt._edge_cost(e, vclass, est, coord) for e in cand[1:])
                else:
                    cand, cand_cost = route_opt._bounded_shortest_path(
                        curr_edge, dest_edge, vclass, est, coord, msg.avoid_edges
                    )

                if cand is None or cand == rem:
                    new_events.append(self._log_vehicle(sim_ms, msg, vid, "NO_VALID_ALTERNATIVE", from_edge=curr_edge, to_edge=dest_edge))
                    continue

                ok_val, val_reason, val_detail = route_opt._validate_candidate(
                    vid, vclass, curr_edge, curr_linfo.index, dest_edge, list(route[:ridx]), cand, est
                )
                if not ok_val:
                    new_events.append(self._log_vehicle(sim_ms, msg, vid, "REJECTED", reason=val_reason, detail=val_detail))
                    continue

                prop = RouteProposal(
                    vehicle_id=vid,
                    vehicle_class=vclass,
                    current_edge=curr_edge,
                    current_lane=v.lane_id,
                    destination_edge=dest_edge,
                    original_route=tuple(rem),
                    candidate_route=tuple(cand),
                    full_route_after_change=tuple(route[:ridx]) + tuple(cand),
                    current_cost_s=round(sum(route_opt._edge_cost(e, vclass, est, coord) for e in rem[1:]), 2),
                    candidate_cost_s=round(cand_cost, 2),
                    estimated_gain_s=0.0,
                    estimated_gain_ratio=0.0,
                    reason=f"vms_advisory:{msg.message_id}:{msg.display_text}",
                    validation_results=val_detail,
                    is_preassigned_scenario_diversion=False,
                )
                ok_exec, exec_code, rb = route_opt.validate_and_execute(prop, conn, sim_s, est)
                if ok_exec:
                    new_events.append(
                        self._log_vehicle(
                            sim_ms,
                            msg,
                            vid,
                            "REROUTED",
                            compliant=True,
                            from_route=rem,
                            to_route=rb["readback_route_edges"],
                        )
                    )
                else:
                    new_events.append(self._log_vehicle(sim_ms, msg, vid, "REJECTED", reason=exec_code))
        return new_events


class DeviceCommandBus:
    """Single-owner command lifecycle & authority gate for signal, temporary signal, and VMS commands."""

    def __init__(
        self,
        registry: InfrastructureRegistry,
        signal_exec: FixedSignalExecutor,
        board_mgr: AdvisoryBoardManager,
    ) -> None:
        self.registry = registry
        self.signal_exec = signal_exec
        self.board_mgr = board_mgr
        self._seq = 0
        self.commands: list[DeviceCommand] = []

    def submit(
        self,
        *,
        device_id: str,
        actor: str,
        actor_type: str,
        action_type: str,
        payload: dict[str, Any],
        sim_ms: int,
        ttl_ms: int = 15_000,
        conn: Any = None,
    ) -> DeviceCommand:
        self._seq += 1
        cid = f"devcmd-{self._seq:06d}"
        issued_ms = int(payload.get("issued_sim_ms", sim_ms))
        exp_ms = int(payload.get("expires_at_sim_ms", issued_ms + ttl_ms))
        rec = self.registry.get(device_id)
        if rec is None:
            cmd = DeviceCommand(cid, device_id, "UNKNOWN", actor, actor_type, action_type, payload, issued_ms, exp_ms, "REJECTED", "UNKNOWN_DEVICE")
            return self._record(cmd)
        if sim_ms > exp_ms:
            cmd = DeviceCommand(cid, device_id, rec.device_type.value, actor, actor_type, action_type, payload, issued_ms, exp_ms, "EXPIRED", "COMMAND_EXPIRED")
            return self._record(cmd)
        if not DeviceAuthorityPolicy.can_command(actor_type, rec):
            cmd = DeviceCommand(cid, device_id, rec.device_type.value, actor, actor_type, action_type, payload, issued_ms, exp_ms, "REJECTED", f"UNAUTHORIZED_ACTOR:{actor_type}")
            return self._record(cmd)
        if rec.connectivity_state in ("OFFLINE", "UNKNOWN") and rec.device_type not in (DeviceType.MEMBER_UAV, DeviceType.TEMPORARY_TRAFFIC_SIGNAL):
            cmd = DeviceCommand(cid, device_id, rec.device_type.value, actor, actor_type, action_type, payload, issued_ms, exp_ms, "REJECTED", "DEVICE_OFFLINE")
            return self._record(cmd)

        if rec.device_type == DeviceType.FIXED_TRAFFIC_SIGNAL:
            ok, code, desired, rb = self.signal_exec.execute_fixed(rec, actor, actor_type, action_type, payload, conn, sim_ms)
            status = "EXECUTED" if ok else ("FALLBACK" if "FALLBACK" in code else ("FAILED" if "ERROR" in code or "MISMATCH" in code else "REJECTED"))
            cmd = DeviceCommand(cid, device_id, rec.device_type.value, actor, actor_type, action_type, payload, issued_ms, exp_ms, status, code, desired, rb)
            return self._record(cmd)

        if rec.device_type == DeviceType.TEMPORARY_TRAFFIC_SIGNAL or (rec.device_type == DeviceType.MEMBER_UAV and rec.metadata.get("uav_role") == "SIGNAL"):
            if rec.connectivity_state in ("OFFLINE", "UNKNOWN"):
                cmd = DeviceCommand(cid, device_id, rec.device_type.value, actor, actor_type, action_type, payload, issued_ms, exp_ms, "REJECTED", "DEVICE_OFFLINE")
                return self._record(cmd)
            ok, code, desired, rb = self.signal_exec.execute_temporary(rec, actor_type, action_type, payload, conn, sim_ms)
            status = "EXECUTED" if ok else ("UNSUPPORTED_LOCATION" if code.startswith("UNSUPPORTED_LOCATION") else "REJECTED")
            cmd = DeviceCommand(cid, device_id, rec.device_type.value, actor, actor_type, action_type, payload, issued_ms, exp_ms, status, code, desired, rb)
            return self._record(cmd)

        if rec.device_type in (DeviceType.VARIABLE_MESSAGE_SIGN, DeviceType.DIRECTIONAL_BOARD) or (
            rec.device_type == DeviceType.MEMBER_UAV and rec.metadata.get("uav_role") == "GUIDE"
        ):
            try:
                msg = self.board_mgr.publish(rec, payload, sim_ms)
            except Exception as exc:
                cmd = DeviceCommand(cid, device_id, rec.device_type.value, actor, actor_type, action_type, payload, issued_ms, exp_ms, "REJECTED", str(exc))
                return self._record(cmd)
            cmd = DeviceCommand(
                cid,
                device_id,
                rec.device_type.value,
                actor,
                actor_type,
                action_type,
                payload,
                issued_ms,
                exp_ms,
                "EXECUTED",
                "APPLIED",
                msg.desired_state,
                msg.reported_state,
            )
            return self._record(cmd)

        cmd = DeviceCommand(cid, device_id, rec.device_type.value, actor, actor_type, action_type, payload, issued_ms, exp_ms, "REJECTED", f"UNSUPPORTED_DEVICE_TYPE:{rec.device_type.value}")
        return self._record(cmd)

    def _record(self, cmd: DeviceCommand) -> DeviceCommand:
        self.commands.append(cmd)
        if len(self.commands) > 512:
            del self.commands[: len(self.commands) - 512]
        return cmd

    def log(self, limit: int = 100) -> list[dict[str, Any]]:
        return [c.to_dict() for c in self.commands[-limit:]]
