"""WebSocket Transport V2: snapshot/delta/seq, topic subscriptions, reliable events & backpressure (OC-06B).

Design:
* Shares one authoritative serialization pass per tick per audience across all connected clients.
* Visualization state (vehicles, signals, UAVs, sensors) uses bounded coalescing so slow clients
  never allocate unbounded queues or crash the server.
* Operational events (commands, approvals, readbacks, session transitions, audit) flow in a
  separate reliable ring buffer and are never silently dropped during visualization coalescing.
* Deltas carry `base_seq` and `seq`; clients apply a delta ONLY when `base_seq == current_seq`,
  otherwise request/receive a full authoritative `snapshot` so no ghost vehicles or stale states persist.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import json
import math
import time
from typing import Any

PROTOCOL_VERSION = 2
ALL_CHANNELS = frozenset(
    {"session", "traffic", "signals", "uavs", "sensors", "optimizer", "coordination", "events"}
)
RELIABLE_MAX_BUFFER = 128
KEYFRAME_INTERVAL = 50


def _round_pos(pos: Any) -> list[float]:
    if not isinstance(pos, (list, tuple)) or len(pos) < 2:
        return []
    return [round(float(x), 2) for x in pos[:3]]


def _veh_changed(prev: dict[str, Any], curr: dict[str, Any]) -> bool:
    if prev.get("lane_id") != curr.get("lane_id"):
        return True
    if abs(float(prev.get("speed_mps", 0.0)) - float(curr.get("speed_mps", 0.0))) > 0.2:
        return True
    if abs(float(prev.get("heading_deg", 0.0)) - float(curr.get("heading_deg", 0.0))) > 1.5:
        return True
    p0 = prev.get("position_sumo") or (0.0, 0.0, 0.0)
    p1 = curr.get("position_sumo") or (0.0, 0.0, 0.0)
    return math.hypot(float(p1[0]) - float(p0[0]), float(p1[1]) - float(p0[1])) > 0.15


def build_state_payload(
    *,
    view: dict[str, Any],
    audience: str,
    optimizer: dict[str, Any] | None = None,
    uavs: list[dict[str, Any]] | None = None,
    observations: dict[str, Any] | None = None,
    coordination: dict[str, Any] | None = None,
    geo_fn: Any = None,
) -> dict[str, Any]:
    """Extract normalized channel dictionaries for snapshot/delta computation."""
    session = view["session"]
    traffic = view.get("traffic") if audience == "truth" else None
    vehs: dict[str, dict[str, Any]] = {}
    sigs: dict[str, dict[str, Any]] = {}
    if traffic is not None:
        for v in traffic.get("vehicles", []):
            vid = v["vehicle_id"]
            pos_sumo = _round_pos(v.get("position_sumo"))
            entry: dict[str, Any] = {
                "vehicle_id": vid,
                "type_id": v.get("type_id", "car"),
                "lane_id": v.get("lane_id", ""),
                "position_sumo": pos_sumo,
                "heading_deg": round(float(v.get("heading_deg", 0.0)), 1),
                "speed_mps": round(float(v.get("speed_mps", 0.0)), 2),
            }
            if geo_fn is not None and len(pos_sumo) >= 2:
                try:
                    gp = geo_fn(v.get("position_sumo"))
                    entry["position"] = [round(float(gp[0]), 7), round(float(gp[1]), 7), round(float(gp[2]), 2)]
                except Exception:
                    pass
            vehs[vid] = entry
        for s in traffic.get("signals", []):
            sid = s.get("signal_id") or s.get("id")
            if sid:
                sigs[sid] = {
                    "signal_id": sid,
                    "phase": s.get("phase"),
                    "state": s.get("state", ""),
                }
    uav_map: dict[str, dict[str, Any]] = {}
    for u in uavs or []:
        if isinstance(u, dict) and "uav_id" in u:
            uc = dict(u)
            up = u.get("position_xyz_m")
            if geo_fn is not None and isinstance(up, (list, tuple)) and len(up) >= 3:
                try:
                    gp = geo_fn(up)
                    uc["position"] = [round(float(gp[0]), 7), round(float(gp[1]), 7), round(float(gp[2]), 2)]
                except Exception:
                    pass
            uav_map[u["uav_id"]] = uc
    return {
        "session": session,
        "observation": view.get("observation"),
        "traffic": vehs if audience == "truth" else None,
        "signals": sigs if audience == "truth" else {},
        "uavs": uav_map,
        "sensors": observations,
        "optimizer": optimizer,
        "coordination": coordination,
        "events": list(view.get("events") or []),
    }


def compute_delta(
    prev: dict[str, Any],
    curr: dict[str, Any],
    *,
    channels: frozenset[str],
) -> tuple[dict[str, Any], bool]:
    """Return (delta_payload, has_changes) strictly matching channel filter."""
    delta: dict[str, Any] = {}
    if "session" in channels and prev["session"] != curr["session"]:
        delta["session"] = curr["session"]

    if "traffic" in channels and curr["traffic"] is not None:
        pv = prev["traffic"] or {}
        cv = curr["traffic"]
        upserts = [v for vid, v in cv.items() if vid not in pv or _veh_changed(pv[vid], v)]
        removed = [vid for vid in pv if vid not in cv]
        if upserts or removed:
            delta["traffic"] = {"upsert": upserts, "removed": removed}

    if "signals" in channels:
        ps = prev["signals"] or {}
        cs = curr["signals"] or {}
        changed = [s for sid, s in cs.items() if ps.get(sid) != s]
        removed = [sid for sid in ps if sid not in cs]
        if changed or removed:
            delta["signals"] = {"upsert": changed, "removed": removed}

    if "uavs" in channels:
        pu = prev["uavs"] or {}
        cu = curr["uavs"] or {}
        changed = [u for uid, u in cu.items() if pu.get(uid) != u]
        removed = [uid for uid in pu if uid not in cu]
        if changed or removed:
            delta["uavs"] = {"upsert": changed, "removed": removed}

    if "sensors" in channels and prev.get("sensors") != curr.get("sensors"):
        delta["sensors"] = curr.get("sensors")

    if "optimizer" in channels and prev.get("optimizer") != curr.get("optimizer"):
        delta["optimizer"] = curr.get("optimizer")

    if "coordination" in channels and prev.get("coordination") != curr.get("coordination"):
        delta["coordination"] = curr.get("coordination")

    if "events" in channels:
        pe_seqs = {e.get("seq") for e in prev.get("events") or []}
        new_events = [e for e in curr.get("events") or [] if e.get("seq") not in pe_seqs]
        if new_events:
            delta["events"] = new_events

    return delta, bool(delta)


def _snapshot_for_channels(state: dict[str, Any], channels: frozenset[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "session" in channels:
        out["session"] = state["session"]
        out["observation"] = state["observation"]
    if "traffic" in channels and state["traffic"] is not None:
        out["traffic"] = list(state["traffic"].values())
    if "signals" in channels:
        out["signals"] = list((state["signals"] or {}).values())
    if "uavs" in channels:
        out["uavs"] = list((state["uavs"] or {}).values())
    if "sensors" in channels:
        out["sensors"] = state.get("sensors")
    if "optimizer" in channels:
        out["optimizer"] = state.get("optimizer")
    if "coordination" in channels:
        out["coordination"] = state.get("coordination")
    if "events" in channels:
        out["events"] = state.get("events") or []
    return out


def make_envelope(
    *,
    kind: str,
    seq: int,
    base_seq: int | None,
    session: dict[str, Any],
    channels: frozenset[str],
    payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "protocol": PROTOCOL_VERSION,
        "kind": kind,
        "seq": seq,
        "base_seq": base_seq,
        "session_id": session["session_id"],
        "run_id": session["run_id"],
        "map_id": session["map_id"],
        "map_revision": session["map_revision"],
        "network_hash": session["network_hash"],
        "tick": session["tick"],
        "simulation_ms": session["simulation_ms"],
        "sent_ms": int(time.time() * 1000),
        "channels": sorted(channels),
        "payload": payload,
    }


@dataclass
class V2ClientState:
    client_id: str
    audience: str
    channels: frozenset[str] = field(default_factory=lambda: frozenset(ALL_CHANNELS))
    max_hz: float = 5.0
    last_sent_seq: int = 0
    last_sent_run_id: str | None = None
    last_sent_tick: int = -1
    last_sent_at_s: float = 0.0
    frames_since_snapshot: int = 0
    needs_snapshot: bool = True
    prev_state: dict[str, Any] | None = None
    reliable_queue: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=RELIABLE_MAX_BUFFER))
    reliable_overflow: bool = False
    dropped_vis_frames: int = 0
    bytes_sent: int = 0
    snapshots_sent: int = 0
    deltas_sent: int = 0
    reliable_sent: int = 0


class TransportV2Hub:
    """Tracks V2 subscribers, coalesces shared telemetry once per tick, and preserves reliable events."""

    def __init__(self) -> None:
        self._seq: int = 0
        self._clients: dict[str, V2ClientState] = {}
        self._serialized_cache_key: tuple[Any, ...] | None = None
        self._serialized_cache: dict[tuple[str, tuple[str, ...]], str] = {}
        self._recent_reliable: deque[dict[str, Any]] = deque(maxlen=256)
        self._stats = {
            "serialization_samples": 0,
            "last_serialization_ms": 0.0,
            "max_serialization_ms": 0.0,
            "last_snapshot_bytes": 0,
            "last_delta_bytes": 0,
            "dropped_vis_frames": 0,
            "reliable_events_published": 0,
            "resync_count": 0,
            "total_bytes_sent": 0,
        }

    def register(self, client_id: str, audience: str, channels: list[str] | None = None, max_hz: float = 5.0) -> V2ClientState:
        allowed = ALL_CHANNELS if audience == "truth" else (ALL_CHANNELS - {"traffic"})
        req_ch = frozenset(channels) & allowed if channels else allowed
        st = V2ClientState(
            client_id=client_id,
            audience=audience,
            channels=req_ch or frozenset({"session"}),
            max_hz=max(0.5, min(10.0, float(max_hz))),
        )
        self._clients[client_id] = st
        return st

    def unregister(self, client_id: str) -> None:
        self._clients.pop(client_id, None)

    def update_subscription(self, client_id: str, channels: list[str] | None, max_hz: float | None = None) -> None:
        st = self._clients.get(client_id)
        if st is None:
            return
        allowed = ALL_CHANNELS if st.audience == "truth" else (ALL_CHANNELS - {"traffic"})
        if channels is not None:
            st.channels = (frozenset(channels) & allowed) or frozenset({"session"})
            st.needs_snapshot = True
        if max_hz is not None:
            st.max_hz = max(0.5, min(10.0, float(max_hz)))

    def request_resync(self, client_id: str) -> None:
        st = self._clients.get(client_id)
        if st is not None:
            st.needs_snapshot = True
            self._stats["resync_count"] += 1

    def publish_reliable_event(self, event_kind: str, payload: dict[str, Any], *, audience: str | None = None) -> None:
        """Queue a reliable operational event (command/approval/readback/audit) for V2 clients."""
        self._stats["reliable_events_published"] += 1
        rec = {
            "event_kind": event_kind,
            "at_ms": int(time.time() * 1000),
            "payload": payload,
        }
        self._recent_reliable.append(rec)
        for st in self._clients.values():
            if audience is not None and st.audience != audience:
                continue
            if len(st.reliable_queue) >= RELIABLE_MAX_BUFFER:
                st.reliable_overflow = True
                st.needs_snapshot = True
                self._stats["resync_count"] += 1
            else:
                st.reliable_queue.append(rec)

    def build_messages_for_client(
        self,
        client_id: str,
        curr_state: dict[str, Any],
        *,
        now_s: float | None = None,
    ) -> list[str]:
        """Build serialized JSON strings: reliable events first, then snapshot/delta/heartbeat."""
        st = self._clients.get(client_id)
        if st is None:
            return []
        t_start = time.perf_counter()
        now = time.monotonic() if now_s is None else now_s
        session = curr_state["session"]
        run_id = session["run_id"]
        tick = session["tick"]
        out: list[str] = []

        # 1. Reliable operational events are NEVER coalesced or dropped for pacing.
        while st.reliable_queue:
            ev = st.reliable_queue.popleft()
            self._seq += 1
            env = make_envelope(
                kind="event",
                seq=self._seq,
                base_seq=None,
                session=session,
                channels=frozenset({"events"}),
                payload=ev,
            )
            encoded = json.dumps(env, separators=(",", ":"), allow_nan=False)
            out.append(encoded)
            b = len(encoded.encode("utf-8"))
            st.bytes_sent += b
            st.reliable_sent += 1
            self._stats["total_bytes_sent"] += b

        # 2. Enforce max_hz pacing on high-frequency visualization frames (coalescing skipped ticks).
        min_period = 1.0 / st.max_hz
        force_snap = (
            st.needs_snapshot
            or st.prev_state is None
            or st.last_sent_run_id != run_id
            or st.frames_since_snapshot >= KEYFRAME_INTERVAL
            or st.reliable_overflow
        )
        if not force_snap and (now - st.last_sent_at_s) < min_period:
            if tick != st.last_sent_tick:
                st.dropped_vis_frames += 1
                self._stats["dropped_vis_frames"] += 1
            return out

        cache_key = (session["run_id"], session["tick"], session["status"], session["simulation_ms"])
        if self._serialized_cache_key != cache_key:
            self._serialized_cache_key = cache_key
            self._serialized_cache.clear()

        if force_snap:
            self._seq += 1
            ck = (st.audience, tuple(sorted(st.channels)))
            kind = "resync_required" if st.reliable_overflow else "snapshot"
            if ck in self._serialized_cache and not st.reliable_overflow:
                payload_json = self._serialized_cache[ck]
            else:
                snap_payload = _snapshot_for_channels(curr_state, st.channels)
                payload_json = json.dumps(snap_payload, separators=(",", ":"), allow_nan=False)
                self._serialized_cache[ck] = payload_json
            header = make_envelope(
                kind=kind,
                seq=self._seq,
                base_seq=None,
                session=session,
                channels=st.channels,
                payload={},
            )
            header_json = json.dumps(header, separators=(",", ":"), allow_nan=False)
            encoded = header_json[:-3] + payload_json + "}"
            b = len(encoded.encode("utf-8"))
            self._stats["last_snapshot_bytes"] = b
            st.snapshots_sent += 1
            st.frames_since_snapshot = 0
            st.needs_snapshot = False
            st.reliable_overflow = False
        else:
            delta_payload, changed = compute_delta(st.prev_state, curr_state, channels=st.channels)
            self._seq += 1
            if changed:
                env = make_envelope(
                    kind="delta",
                    seq=self._seq,
                    base_seq=st.last_sent_seq,
                    session=session,
                    channels=st.channels,
                    payload=delta_payload,
                )
                encoded = json.dumps(env, separators=(",", ":"), allow_nan=False)
                b = len(encoded.encode("utf-8"))
                self._stats["last_delta_bytes"] = b
                st.deltas_sent += 1
                st.frames_since_snapshot += 1
            else:
                if (now - st.last_sent_at_s) < 1.0:
                    self._seq -= 1
                    return out
                env = make_envelope(
                    kind="heartbeat",
                    seq=self._seq,
                    base_seq=st.last_sent_seq,
                    session=session,
                    channels=frozenset({"session"}),
                    payload={"status": session["status"], "tick": tick, "simulation_ms": session["simulation_ms"]},
                )
                encoded = json.dumps(env, separators=(",", ":"), allow_nan=False)
                b = len(encoded.encode("utf-8"))

        st.last_sent_seq = self._seq
        st.last_sent_run_id = run_id
        st.last_sent_tick = tick
        st.last_sent_at_s = now
        st.prev_state = curr_state
        st.bytes_sent += b
        self._stats["total_bytes_sent"] += b
        out.append(encoded)

        elapsed_ms = (time.perf_counter() - t_start) * 1000.0
        self._stats["serialization_samples"] += 1
        self._stats["last_serialization_ms"] = round(elapsed_ms, 3)
        if elapsed_ms > self._stats["max_serialization_ms"]:
            self._stats["max_serialization_ms"] = round(elapsed_ms, 3)
        return out

    def recent_reliable(self, limit: int = 120) -> list[dict[str, Any]]:
        items = list(self._recent_reliable)
        return list(reversed(items[-max(1, min(256, limit)) :]))

    def stats(self) -> dict[str, Any]:
        return {
            **self._stats,
            "connected_clients": len(self._clients),
            "current_seq": self._seq,
            "clients": [
                {
                    "client_id": c.client_id,
                    "audience": c.audience,
                    "last_sent_seq": c.last_sent_seq,
                    "queue_depth": len(c.reliable_queue),
                    "dropped_vis_frames": c.dropped_vis_frames,
                    "snapshots_sent": c.snapshots_sent,
                    "deltas_sent": c.deltas_sent,
                    "reliable_sent": c.reliable_sent,
                    "bytes_sent": c.bytes_sent,
                }
                for c in self._clients.values()
            ],
        }
