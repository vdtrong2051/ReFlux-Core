"""Wire schema for S1 sessions. Legacy command_v1 remains the actuation contract."""

import json
import re
from typing import Any

STATUSES = frozenset({"READY", "RUNNING", "PAUSED", "STOPPED", "FAILED"})
IDENTITY = ("session_id", "run_id", "map_id", "map_revision", "map_hash", "geometry_hash")
SESSION_FIELDS = frozenset(
    {
        "schema_version",
        *IDENTITY,
        "scenario_id",
        "network_hash",
        "seed",
        "tick",
        "step_ms",
        "simulation_ms",
        "status",
        "playback_rate",
    }
)


def check(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def identifier(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value) is not None


def json_copy(value: Any) -> Any:
    return json.loads(json.dumps(value, allow_nan=False, ensure_ascii=True))


def validate_session(row: dict) -> dict:
    check(isinstance(row, dict) and set(row) == SESSION_FIELDS, "SESSION_FIELDS")
    check(type(row["schema_version"]) is int and row["schema_version"] == 1, "VERSION")
    for key in ("session_id", "scenario_id", "map_id", "map_revision"):
        check(identifier(row[key]), key)
    check(row["run_id"] is None or identifier(row["run_id"]), "run_id")
    for key in ("network_hash", "map_hash", "geometry_hash"):
        check(isinstance(row[key], str) and re.fullmatch("[a-f0-9]{64}", row[key]) is not None, key)
    for key in ("seed", "tick", "step_ms", "simulation_ms"):
        check(type(row[key]) is int and row[key] >= 0, key)
    check(1 <= row["step_ms"] <= 1000 and row["seed"] <= 2147483647, "SESSION_RANGE")
    check(row["simulation_ms"] == row["tick"] * row["step_ms"], "CLOCK_MISMATCH")
    check(isinstance(row["status"], str) and row["status"] in STATUSES, "STATUS")
    check(
        row["status"] not in ("RUNNING", "PAUSED") or row["run_id"] is not None,
        "ACTIVE_RUN_REQUIRED",
    )
    check(type(row["playback_rate"]) in (float, int) and 0.25 <= row["playback_rate"] <= 8, "RATE")
    return json_copy(row)


def validate_extension(kind: str, payload: dict) -> dict:
    """Versioned placeholders are actual validated wire records, not simulated capabilities."""
    fields = {
        "mission": {"schema_version", "run_id", "mission_id", "role", "status"},
        "uav": {"schema_version", "run_id", "uav_id", "role", "battery_pct", "status"},
        "station": {"schema_version", "run_id", "station_id", "status"},
        "experiment": {"schema_version", "run_id", "experiment_id", "seed", "baseline"},
    }
    check(
        kind in fields and isinstance(payload, dict) and set(payload) == fields[kind],
        "EXTENSION_FIELDS",
    )
    check(type(payload["schema_version"]) is int and payload["schema_version"] == 1, "VERSION")
    for key in fields[kind] - {"schema_version", "battery_pct", "seed"}:
        check(identifier(payload[key]), key)
    if "role" in payload:
        check(payload["role"] in {"COMMAND", "SCOUT", "GUIDE", "SIGNAL"}, "ROLE")
    if "battery_pct" in payload:
        check(
            type(payload["battery_pct"]) in (int, float) and 0 <= payload["battery_pct"] <= 100,
            "BATTERY",
        )
    if "seed" in payload:
        check(type(payload["seed"]) is int and 0 <= payload["seed"] <= 2147483647, "SEED")
    return json_copy(payload)


def validate_projection(view: dict, audience: str) -> dict:
    check(audience in ("truth", "observation"), "AUDIENCE")
    fields = {"schema_version", "session", "observation", "events"}
    check(
        isinstance(view, dict)
        and set(view) == fields | ({"traffic"} if audience == "truth" else set()),
        "PROJECTION_FIELDS",
    )
    check(type(view["schema_version"]) is int and view["schema_version"] == 1, "VERSION")
    session = validate_session(view["session"])
    check(
        isinstance(view["events"], list)
        and all(
            isinstance(e, dict) and e.get("run_id") == session["run_id"] for e in view["events"]
        ),
        "EVENT_RUN",
    )
    check(
        isinstance(view["observation"], dict)
        and view["observation"].get("status") in ("UNAVAILABLE", "AVAILABLE"),
        "OBSERVATION",
    )
    return json_copy(view)


V2_KINDS = frozenset({"snapshot", "delta", "heartbeat", "event", "resync_required", "error"})


def validate_v2_envelope(msg: dict) -> dict:
    """Validate additive WebSocket Transport V2 wire envelope."""
    req = {
        "protocol",
        "kind",
        "seq",
        "base_seq",
        "session_id",
        "run_id",
        "map_id",
        "map_revision",
        "network_hash",
        "tick",
        "simulation_ms",
        "sent_ms",
        "channels",
        "payload",
    }
    check(isinstance(msg, dict) and set(msg) == req, "V2_FIELDS")
    check(type(msg["protocol"]) is int and msg["protocol"] == 2, "V2_PROTOCOL")
    check(msg["kind"] in V2_KINDS, "V2_KIND")
    check(type(msg["seq"]) is int and msg["seq"] >= 1, "V2_SEQ")
    check(msg["base_seq"] is None or (type(msg["base_seq"]) is int and msg["base_seq"] >= 0), "V2_BASE_SEQ")
    if msg["kind"] == "delta":
        check(msg["base_seq"] is not None, "DELTA_REQUIRES_BASE_SEQ")
    for k in ("session_id", "map_id", "map_revision"):
        check(identifier(msg[k]), k)
    check(msg["run_id"] is None or identifier(msg["run_id"]), "run_id")
    check(isinstance(msg["network_hash"], str) and re.fullmatch("[a-f0-9]{64}", msg["network_hash"]) is not None, "network_hash")
    for k in ("tick", "simulation_ms", "sent_ms"):
        check(type(msg[k]) is int and msg[k] >= 0, k)
    check(isinstance(msg["channels"], list) and all(isinstance(c, str) for c in msg["channels"]), "V2_CHANNELS")
    check(isinstance(msg["payload"], dict), "V2_PAYLOAD")
    return json_copy(msg)
