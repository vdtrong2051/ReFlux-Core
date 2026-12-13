"""D2 owner-loop interlocks. SUMO only; existing static program is the safety envelope."""

import copy
import json
import logging
import math
import time
from pathlib import Path
from shared.contracts.command_v1 import IDENTITY, result, now_ms
from shared.contracts.control_v1 import (
    COMMANDS,
    CLASSES,
    MAP_KEYS,
    authorize,
    can_restore,
    check,
    payload,
    policy_hash,
    validate_policy,
)

LOG = logging.getLogger(__name__)


def require(ok, code):
    if not ok:
        raise ValueError(code)


def green(s):
    return {i for i, v in enumerate(s) if v in "gG"}


def yellow(s):
    return {i for i, v in enumerate(s) if v in "yY"}


def safe_successor(phases, idx):
    """Only native deterministic sequential plans, with clearance before next green.
    Reject unfamiliar states rather than guessing conflict geometry. No raw signal writes.
    """
    require(2 <= len(phases) <= 128 and 0 <= idx < len(phases), "UNSUPPORTED_SIGNAL_PLAN")
    states = [p.state for p in phases]
    n = len(states[0])
    require(
        n > 0 and all(len(s) == n and set(s) <= set("rRgGyY") for s in states),
        "UNSUPPORTED_SIGNAL_PLAN",
    )
    for i, p in enumerate(phases):
        require(
            tuple(p.next or ()) in ((), ((i + 1) % len(phases),))
            and math.isfinite(p.duration)
            and p.duration > 0,
            "NONSEQUENTIAL_SIGNAL_PLAN",
        )
    start = green(states[idx])
    require(start and not yellow(states[idx]), "NOT_GREEN_PHASE")
    visited = []
    cleared = set()
    for k in range(1, len(phases)):
        j = (idx + k) % len(phases)
        s = states[j]
        g = green(s)
        y = yellow(s)
        if g and not y:
            require(visited and start - g <= cleared and g != start, "MISSING_CLEARANCE")
            return j, visited
        require(
            not (g - start) and y <= start and (not y or phases[j].duration >= 2),
            "UNSAFE_CLEARANCE",
        )
        cleared |= y
        visited.append(j)
    raise ValueError("NO_NEXT_GREEN")


class Controller:
    def __init__(self, workspace, observer, policy, clock=time.monotonic):
        self.workspace = workspace
        self.observer = observer
        self.policy = copy.deepcopy(validate_policy(policy))
        self.policy_digest = policy_hash(self.policy)
        self.clock = clock
        self.leases = {}
        self.identity = None
        self.conn = None
        self.last_contact = None
        self.fallback = None
        self.fault = None
        self.events = []

    def context(self):
        latest = self.observer.latest or {}
        return {
            **{k: latest.get(k) for k in IDENTITY},
            "status": latest.get("status", "UNAVAILABLE"),
            "tick": latest.get("tick"),
            "d2": {
                "policy_hash": self.policy_digest,
                "fallback": self.fallback,
                "active_leases": len(self.leases),
                "fault": self.fault,
                "targets": self.display()["targets"],
            },
        }

    def display(self):
        # Bounded presentation projection of verified mutation readbacks only.
        # No extra TraCI access, no new control authority, no optimistic state.
        latest = self.observer.latest or {}
        active = (latest.get("session_id"), latest.get("run_id")) == self.identity and latest.get(
            "status"
        ) in ("RUNNING", "PAUSED")
        rows = []
        if active:
            for target, lease in self.leases.items():
                readback = lease.get("readback")
                if readback is None:
                    continue
                row = {
                    "target": target,
                    "action": lease["action"],
                    "issuer": lease["issuer"],
                    "remaining_ms": max(0, int((lease["expires"] - self.clock()) * 1000)),
                }
                if readback.get("kind") == "LANE":
                    row.update(
                        speed_mps=readback["speed_mps"],
                        disallowed=sorted(set(readback["disallowed"]) & (CLASSES | {"all"})),
                    )
                rows.append(row)
        return {
            "enabled": True,
            "fallback": self.fallback if active else None,
            "fault": self.fault if active else None,
            "targets": rows,
        }

    def event(self, kind, target, **fields):
        self.events.append({"kind": kind, "target": target, "monotonic_s": self.clock(), **fields})
        self.events = self.events[-128:]
        LOG.info("D2 %s %s %s", kind, target, fields)

    def bind(self):
        # The run and TraCI connection belong to WorkspaceController. Old-run leases
        # are discarded only when the old owner connection has actually been released.
        r = self.workspace.runtime
        engine = r.engine
        conn = engine.conn if engine is not None else None
        ctx = self.context()
        key = (ctx["session_id"], ctx["run_id"])
        if conn is not self.conn or key != self.identity:
            if self.conn is not None and conn is self.conn and self.leases:
                raise RuntimeError("D2 run identity changed on live connection")
            if self.leases:
                self.event("retired_run", "simulator", count=len(self.leases))
            self.conn = conn
            self.identity = key
            self.leases.clear()
            if conn is not None:
                self.fallback = None
                self.fault = None
        return conn, ctx

    def heartbeat(self):
        self.last_contact = self.clock()

    def lane(self, c, target):
        l = c.lane
        require(target in l.getIDList() and not target.startswith(":"), "UNKNOWN_LANE")
        return {
            "kind": "LANE",
            "speed_mps": float(l.getMaxSpeed(target)),
            "disallowed": sorted(l.getDisallowed(target)),
            "vehicle_count": int(l.getLastStepVehicleNumber(target)),
            "edge_id": l.getEdgeID(target),
        }

    def signal(self, c, target):
        t = c.trafficlight
        require(target in t.getIDList(), "UNKNOWN_SIGNAL")
        program = t.getProgram(target)
        idx = int(t.getPhase(target))
        state = t.getRedYellowGreenState(target)
        plans = [x for x in t.getAllProgramLogics(target) if x.programID == program]
        require(
            len(plans) == 1 and plans[0].type == 0 and 0 <= idx < len(plans[0].phases),
            "UNSUPPORTED_SIGNAL_PLAN",
        )
        phases = plans[0].phases
        require(
            len(phases) <= 32 and all(len(p.state) <= 128 for p in phases), "SIGNAL_PLAN_TOO_LARGE"
        )
        require(state == phases[idx].state, "SIGNAL_STATE_NOT_NATIVE")
        spent = float(t.getSpentDuration(target))
        now = float(c.simulation.getTime())
        switch = float(t.getNextSwitch(target))
        require(
            all(math.isfinite(x) for x in (spent, now, switch)) and spent >= 0,
            "INVALID_SIGNAL_TIME",
        )
        return {
            "kind": "SIGNAL",
            "program": program,
            "phase": idx,
            "state": state,
            "spent_s": spent,
            "phase_started_s": now - spent,
            "next_switch_s": switch,
            "default_duration_s": float(phases[idx].duration),
            "simulation_s": now,
            "phases": [
                {"index": i, "state": p.state, "duration_s": float(p.duration)}
                for i, p in enumerate(phases)
            ],
        }, phases

    def snapshot(self, c, target, kind):
        if kind == "LANE":
            return self.lane(c, target)
        if kind == "SIGNAL":
            return self.signal(c, target)[0]
        return {
            "kind": "GLOBAL",
            "active_leases": len(self.leases),
            "fallback": self.fallback,
            "fault": self.fault,
            "events": self.events[-8:],
        }

    def restore_one(self, target, reason):
        lease = self.leases[target]
        c = self.conn
        base = lease["before"]
        kind = base["kind"]
        if kind == "LANE":
            l = c.lane
            l.setMaxSpeed(target, base["speed_mps"])
            l.setDisallowed(target, base["disallowed"])
            row = self.lane(c, target)
            if (
                abs(row["speed_mps"] - base["speed_mps"]) > 0.02
                or row["disallowed"] != base["disallowed"]
            ):
                raise RuntimeError("D2 lane restore readback mismatch")
        else:
            row, _ = self.signal(c, target)
            if (
                row["program"] == base["program"]
                and row["phase"] == base["phase"]
                and abs(row["phase_started_s"] - base["phase_started_s"]) < 0.051
            ):
                # Restore default remainder of the same green only. Never rewind
                # a transition that already started, or shorten a clearance phase.
                remaining = max(0.1, base["default_duration_s"] - row["spent_s"])
                c.trafficlight.setPhaseDuration(target, remaining)
                row, _ = self.signal(c, target)
                if abs(row["next_switch_s"] - (row["simulation_s"] + remaining)) > 0.11:
                    raise RuntimeError("D2 signal restore readback mismatch")
        del self.leases[target]
        self.event("restored", target, reason=reason)
        return row

    def restore_all(self, reason):
        for target in tuple(self.leases):
            self.restore_one(target, reason)

    def maintain(self):
        c, ctx = self.bind()
        if c is None:
            return
        now = self.clock()
        limit = self.policy["constraints"]["heartbeat_timeout_ms"] / 1000
        if self.leases and (self.last_contact is None or now - self.last_contact >= limit):
            self.fallback = "HEARTBEAT_LOST"
            self.restore_all(self.fallback)
            self.event("fallback", "simulator", reason=self.fallback)
        else:
            for target, lease in tuple(self.leases.items()):
                if now >= lease["expires"]:
                    self.restore_one(target, "LEASE_EXPIRED")

    def fail_closed(self, exc):
        self.fault = type(exc).__name__
        self.fallback = "CONTROL_FAULT"
        LOG.exception("D2 control failure; stop owner run")
        # A failed restoration/readback cannot leave a running uncontrolled simulation.
        self.workspace.close()
        self.observer.safe_publish(self.workspace)
        self.leases.clear()
        self.conn = None

    def execute(self, cmd, ctx):
        action = cmd["command_type"]
        target = cmd["target_id"]
        issuer = cmd["issuer_id"]
        before = None
        mutating = False
        if action not in COMMANDS:
            return result(cmd, "REJECTED", "UNSUPPORTED_D2_COMMAND")
        try:
            c, current = self.bind()
            require(
                c is not None and all(current[k] == cmd[k] for k in IDENTITY), "CONTEXT_MISMATCH"
            )
            # B1 is a fixed-route representative map, never operator-actuated.
            from geometry_pipeline.map_packages import real_metadata

            scenario = getattr(self.workspace.runtime, "scenario", None)
            require(
                not (hasattr(scenario, "config_file") and real_metadata(scenario) is not None),
                "REAL_MAP_READ_ONLY_B1",
            )
            kind = authorize(self.policy, cmd)
            x = payload(cmd, self.policy)
            try:
                self.maintain()
            except Exception as exc:
                self.fail_closed(exc)
                return result(cmd, "REJECTED", "ACTUATION_FAULT_STOPPED")
            if action == "INSPECT_TARGET":
                row = self.snapshot(c, target, kind)
                return self.applied(cmd, current, row, False)
            if action == "ACTIVATE_FALLBACK":
                mutating = True
                had = bool(self.leases)
                self.fallback = "IOC_REQUEST"
                self.restore_all(self.fallback)
                self.event("fallback", "simulator", reason=self.fallback)
                return self.applied(cmd, current, self.snapshot(c, target, kind), had)
            if action == "RESTORE_DEFAULT" and kind == "GLOBAL":
                mutating = True
                had = bool(self.leases)
                self.restore_all("IOC_RESTORE")
                self.fallback = None
                self.fault = None
                return self.applied(cmd, current, self.snapshot(c, target, kind), had)
            lease = self.leases.get(target)
            if action in ("RESTORE_DEFAULT", "REOPEN_LANE"):
                require(
                    lease is None or can_restore(self.policy, issuer, lease["issuer"]),
                    "CONFLICTING_LEASE",
                )
                mutating = True
                row = (
                    self.restore_one(target, "OPERATOR_RESTORE")
                    if lease
                    else self.snapshot(c, target, kind)
                )
                return self.applied(cmd, current, row, bool(lease))
            require(self.fallback is None and self.fault is None, "FALLBACK_LATCHED")
            require(current["status"] == "RUNNING", "RUN_NOT_ACTIVE")
            frame = (self.observer.latest or {}).get("frame") or {}
            sent = frame.get("sent_ms")
            require(
                type(sent) in (int, float)
                and math.isfinite(sent)
                and -100 <= now_ms() - sent <= 1000,
                "STALE_OWNER_FRAME",
            )
            require(
                self.last_contact is not None
                and self.clock() - self.last_contact
                < self.policy["constraints"]["heartbeat_timeout_ms"] / 1000,
                "HEARTBEAT_REQUIRED",
            )
            require(lease is None, "CONFLICTING_LEASE")
            require(len(self.leases) < 16, "LEASE_CAPACITY")
            before = self.snapshot(c, target, kind)
            constraints = self.policy["constraints"]
            # All checks before mutation, and remember the original before writing.
            if kind == "LANE":
                l = c.lane
                if action == "SET_SPEED_LIMIT":
                    require(x["speed_mps"] <= before["speed_mps"], "ABOVE_NATIVE_SPEED_LIMIT")

                    def apply():
                        l.setMaxSpeed(target, x["speed_mps"])

                    def verified(row):
                        return abs(row["speed_mps"] - x["speed_mps"]) <= 0.02
                else:
                    require(before["vehicle_count"] == 0, "LANE_OCCUPIED")
                    forbidden = set(CLASSES) if action == "CLOSE_LANE" else set(x["disallow"])
                    existing = set(before["disallowed"])
                    require(
                        "all" not in existing and not CLASSES <= existing, "LANE_ALREADY_CLOSED"
                    )
                    siblings = [
                        before["edge_id"] + "_" + str(i)
                        for i in range(c.edge.getLaneNumber(before["edge_id"]))
                    ]
                    siblings = [s for s in siblings if s != target and s in l.getIDList()]

                    # Preserve outgoing road connectivity for every affected class;
                    # a physically adjacent lane alone may be a turn-only lane.
                    def links(lane_id):
                        return {l.getEdgeID(link[0]) for link in l.getLinks(lane_id)}

                    outgoing = links(target)
                    for vehicle_class in forbidden:
                        permitted = [
                            s
                            for s in siblings
                            if not (set(l.getDisallowed(s)) & {vehicle_class, "all"})
                        ]
                        require(
                            permitted and outgoing <= set().union(*(links(s) for s in permitted)),
                            "NO_ALTERNATIVE_LANE",
                        )
                    desired = ["all"] if action == "CLOSE_LANE" else sorted(existing | forbidden)

                    def apply():
                        l.setDisallowed(target, desired)

                    def verified(row):
                        return (
                            ("all" in row["disallowed"] or CLASSES <= set(row["disallowed"]))
                            if action == "CLOSE_LANE"
                            else existing | forbidden <= set(row["disallowed"])
                        )
            else:
                before, phases = self.signal(c, target)
                next_green, _ = safe_successor(phases, before["phase"])
                spent = before["spent_s"]
                require(spent >= constraints["min_green_s"], "MIN_GREEN_NOT_REACHED")
                if action == "REQUEST_SIGNAL_PHASE":
                    require(x["phase_index"] == next_green, "NON_NATIVE_PHASE_REQUEST")
                    remaining = 0.1
                else:
                    remaining = x["total_green_s"] - spent
                    require(remaining >= 0.1, "GREEN_DURATION_ELAPSED")

                def apply():
                    c.trafficlight.setPhaseDuration(target, remaining)

                def verified(row):
                    return (
                        row["phase"] == before["phase"]
                        and row["state"] == before["state"]
                        and abs(row["next_switch_s"] - (before["simulation_s"] + remaining)) <= 0.11
                    )

            self.leases[target] = {
                "issuer": issuer,
                "before": before,
                "expires": self.clock() + x["lease_ms"] / 1000,
                "action": action,
            }
            mutating = True
            apply()
            after = self.snapshot(c, target, kind)
            if not verified(after):
                raise RuntimeError("D2 mutation readback mismatch")
            self.leases[target]["readback"] = copy.deepcopy(after)
            self.event("applied", target, issuer=issuer, action=action)
            if action == "REQUEST_SIGNAL_PHASE":
                after["requested_phase"] = x["phase_index"]
                after["phase_change_pending"] = True
            return self.applied(cmd, current, after, True)
        except ValueError as exc:
            if not mutating:
                return result(cmd, "REJECTED", str(exc))
            # Errors after issuing a write are not ordinary rejections. Restore or stop.
            return self.recover(cmd, exc, target, before)
        except Exception as exc:
            return self.recover(cmd, exc, target, before)

    def recover(self, cmd, exc, target, before):
        LOG.exception("D2 execution error")
        try:
            if target in self.leases:
                self.restore_one(target, "WRITE_FAILED")
            elif target == "simulator":
                self.restore_all("WRITE_FAILED")
            else:
                raise RuntimeError("unverified mutation state")
            self.fallback = "CONTROL_FAULT"
            self.restore_all("CONTROL_FAULT")
            return result(cmd, "REJECTED", "ACTUATION_ROLLED_BACK")
        except Exception as failure:
            self.fail_closed(failure)
            return result(cmd, "REJECTED", "ACTUATION_FAULT_STOPPED")

    def applied(self, cmd, current, row, mutation):
        return result(
            cmd,
            "APPLIED",
            "D2_APPLIED",
            **{k: current[k] for k in IDENTITY},
            tick=current["tick"],
            traffic_mutated=mutation,
            action=cmd["command_type"],
            readback=row,
        )
