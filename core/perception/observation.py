"""Strict B2 P_SIM aggregate envelope validation for future C consumer."""

from math import isfinite
from core.infrastructure.catalog import canonical, need
from .engine import MAX_PACKET

FIELDS = {
    "schema_version",
    "kind",
    "source",
    "map_id",
    "map_revision",
    "map_hash",
    "geometry_hash",
    "config_hash",
    "session_id",
    "run_id",
    "profile_hash",
    "device_id",
    "station_id",
    "seq",
    "sample_tick",
    "window_start_sim_ms",
    "window_end_sim_ms",
    "produced_wall_ms",
    "measurements",
}
MEASURE = {
    "lane_id",
    "start_m",
    "end_m",
    "crossing_line_m",
    "count_visible",
    "sample_n",
    "density_veh_per_km",
    "crossing_count",
    "flow_vph",
    "mean_speed_mps",
    "queue_visible_m",
    "queue_censored",
    "occupancy_fraction",
    "coverage_fraction",
    "quality",
    "quality_reason",
    "confidence_score",
}


def finite(v):
    return type(v) in (float, int) and isfinite(v)


def integer(v):
    return type(v) is int and v >= 0


def validate_observation(p, identity, camera, coverage, profile_hash, *, last_seq=-1):
    need(
        isinstance(p, dict)
        and set(p) == FIELDS
        and type(p["schema_version"]) is int
        and p["schema_version"] == 1
        and p["kind"] == "sensor_observation"
        and p["source"] == "P_SIM",
        "observation envelope",
    )
    need(
        all(p.get(k) == v for k, v in identity.items()) and p["profile_hash"] == profile_hash,
        "observation identity",
    )
    need(
        p["device_id"] == camera.device_id and p["station_id"] == camera.station_id,
        "observation scope",
    )
    need(
        integer(p["seq"])
        and p["seq"] > last_seq
        and integer(p["sample_tick"])
        and integer(p["window_start_sim_ms"])
        and integer(p["window_end_sim_ms"]),
        "observation sequence/time",
    )
    need(
        p["window_end_sim_ms"] == p["sample_tick"] * 100
        and p["window_end_sim_ms"] - p["window_start_sim_ms"] == camera.period_ms
        and p["window_end_sim_ms"] % camera.period_ms == 0,
        "observation window",
    )
    need(p["produced_wall_ms"] is None or integer(p["produced_wall_ms"]), "wall time")
    need(isinstance(p["measurements"], list), "measurements")
    expected = {(lid, a, b) for lid, spans in coverage.items() for a, b in spans}
    actual = set()
    for m in p["measurements"]:
        need(isinstance(m, dict) and set(m) == MEASURE, "measurement fields")
        a, b = m["start_m"], m["end_m"]
        need(
            isinstance(m["lane_id"], str) and finite(a) and finite(b) and a < b,
            "measurement offsets",
        )
        key = (m["lane_id"], a, b)
        need(key in expected and key not in actual, "measurement target")
        actual.add(key)
        line = m["crossing_line_m"]
        need(line is None or finite(line) and a < line < b, "crossing line")
        need(
            integer(m["count_visible"])
            and m["sample_n"] == m["count_visible"]
            and integer(m["sample_n"]),
            "sample count",
        )
        need(
            finite(m["density_veh_per_km"])
            and abs(m["density_veh_per_km"] - 1000 * m["count_visible"] / (b - a)) <= 1e-7,
            "density",
        )
        speed = m["mean_speed_mps"]
        need(
            (speed is None and m["sample_n"] == 0)
            or (finite(speed) and speed >= 0 and m["sample_n"] > 0),
            "speed null rule",
        )
        q = m["queue_visible_m"]
        need(finite(q) and 0 <= q <= b - a + 1e-7 and type(m["queue_censored"]) is bool, "queue")
        for k in ("occupancy_fraction", "coverage_fraction"):
            need(finite(m[k]) and 0 <= m[k] <= 1 + 1e-7, "fraction")
        cross, flow = m["crossing_count"], m["flow_vph"]
        need(
            (cross is None and flow is None)
            or (
                line is not None
                and integer(cross)
                and finite(flow)
                and abs(flow - 3600000 * cross / camera.period_ms) < 1e-7
            ),
            "crossing/flow",
        )
        need(
            m["quality"] in ("OBSERVED", "PARTIAL", "ESTIMATED")
            and m["quality_reason"]
            in ("IDEAL_VISIBLE_SEGMENT", "FRAME_GAP_CROSSING_UNKNOWN", "MODELED_DETECTION_NOISE")
            and m["confidence_score"] is None,
            "quality",
        )
        reason = {
            "OBSERVED": "IDEAL_VISIBLE_SEGMENT",
            "ESTIMATED": "MODELED_DETECTION_NOISE",
            "PARTIAL": "FRAME_GAP_CROSSING_UNKNOWN",
        }[m["quality"]]
        need(m["quality_reason"] == reason, "quality/reason mismatch")
        need((cross is None) == (line is None or m["quality"] == "PARTIAL"), "crossing null rule")
        need(m["quality"] == "OBSERVED" or m["queue_censored"], "uncertain queue must be censored")
    need(
        actual == expected and len(canonical(p).encode("utf-8")) <= MAX_PACKET,
        "incomplete/oversized observation",
    )
    return p
