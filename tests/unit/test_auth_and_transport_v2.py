"""Unit tests for OC-06B authentication, 3-tier RBAC, CSRF/Origin, and WebSocket Transport V2."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]

from adapters.websocket.auth import (
    CSRF_HEADER,
    Role,
    SessionAuthStore,
    is_valid_host_and_origin,
)
from adapters.websocket.transport_v2 import (
    TransportV2Hub,
    build_state_payload,
)
from shared.contracts.session_v1 import validate_v2_envelope


def _session(run_id: str | None = "run-1", tick: int = 0, status: str = "RUNNING") -> dict:
    return {
        "schema_version": 1,
        "session_id": "sess-1",
        "run_id": run_id,
        "scenario_id": "scen-1",
        "map_id": "m01",
        "map_revision": "native-m01-structure-edc559bc21108bdef928",
        "map_hash": "a" * 64,
        "geometry_hash": "b" * 64,
        "network_hash": "c" * 64,
        "seed": 101,
        "tick": tick,
        "step_ms": 100,
        "simulation_ms": tick * 100,
        "status": status,
        "playback_rate": 1.0,
    }


def _view(tick: int, vehicles: list[dict], signals: list[dict] | None = None, run_id: str = "run-1") -> dict:
    return {
        "schema_version": 1,
        "session": _session(run_id=run_id, tick=tick),
        "observation": {"status": "AVAILABLE"},
        "events": [{"schema_version": 1, "run_id": run_id, "seq": tick + 1, "kind": "TICK", "tick": tick, "payload": {}}],
        "traffic": {
            "simulation_ms": tick * 100,
            "vehicles": vehicles,
            "signals": signals or [{"signal_id": "tls-1", "phase": 0, "state": "GrGr"}],
            "departed": [],
            "arrived": [],
            "unavailable": [],
            "min_expected": 0,
        },
    }


class AuthSecurityTests(unittest.TestCase):
    def test_auto_bootstrap_forbids_admin(self):
        with self.assertRaises(ValueError):
            SessionAuthStore({}, auto_browser_role="ADMIN")

    def test_bootstrap_single_use_expiry_app_scope_and_run_scope(self):
        store = SessionAuthStore({}, session_ttl_s=60, bootstrap_ttl_s=60, auto_browser_role="OPERATOR")
        ticket, _ = store.issue_bootstrap(app="urban", role="OPERATOR", run_scope="run-A")
        # Wrong app rejected
        with self.assertRaises(PermissionError):
            store.exchange_bootstrap(ticket, app="command", current_run_id="run-A")
        # Wrong run rejected
        with self.assertRaises(PermissionError):
            store.exchange_bootstrap(ticket, app="urban", current_run_id="run-B")
        # Valid exchange works once
        sid, p = store.exchange_bootstrap(ticket, app="urban", current_run_id="run-A")
        self.assertEqual(p.role, Role.OPERATOR)
        self.assertIsNotNone(p.csrf_token)
        # Replay rejected
        with self.assertRaises(PermissionError):
            store.exchange_bootstrap(ticket, app="urban", current_run_id="run-A")
        # Cross-run cookie isolated
        self.assertIsNone(store.authenticate_cookie(sid, current_run_id="run-B"))
        self.assertIsNotNone(store.authenticate_cookie(sid, current_run_id="run-A"))

        # Expired bootstrap ticket rejected
        exp_t, _ = store.issue_bootstrap(app="urban", role="OBSERVER", ttl_s=-1)
        with self.assertRaises(PermissionError):
            store.exchange_bootstrap(exp_t, app="urban")

    def test_csrf_elevation_revocation_and_origin_host_checks(self):
        store = SessionAuthStore({}, session_ttl_s=60, auto_browser_role="OBSERVER")
        sid, p = store.auto_bootstrap(app="command")
        self.assertEqual(p.role, Role.OBSERVER)
        self.assertFalse(store.verify_csrf(p, {}))
        self.assertFalse(store.verify_csrf(p, {CSRF_HEADER: "wrong"}))
        self.assertTrue(store.verify_csrf(p, {CSRF_HEADER: p.csrf_token}))

        # Elevate via single-use ADMIN ticket revokes old cookie
        adm_ticket, _ = store.issue_bootstrap(app="command", role="ADMIN")
        new_sid, new_p = store.elevate_session(p, adm_ticket)
        self.assertEqual(new_p.role, Role.ADMIN)
        self.assertIsNone(store.authenticate_cookie(sid))
        self.assertIsNotNone(store.authenticate_cookie(new_sid))

        # Revoke new cookie
        self.assertTrue(store.revoke_cookie(new_sid))
        self.assertIsNone(store.authenticate_cookie(new_sid))

        # Origin & Host checks
        ok, _ = is_valid_host_and_origin({"host": "127.0.0.1:8767", "origin": "http://127.0.0.1:8767"})
        self.assertTrue(ok)
        ok, err = is_valid_host_and_origin({"host": "127.0.0.1:8767", "origin": "http://evil.example"})
        self.assertFalse(ok)
        self.assertEqual(err, "ORIGIN_MISMATCH")
        ok, err = is_valid_host_and_origin({"host": "evil.example:8767"})
        self.assertFalse(ok)
        self.assertEqual(err, "INVALID_HOST")
        ok, err = is_valid_host_and_origin(
            {"host": "127.0.0.1:8767", "sec-fetch-site": "cross-site"},
            require_origin_for_mutation=True,
        )
        self.assertFalse(ok)
        self.assertEqual(err, "CROSS_SITE_BLOCKED")


class TransportV2Tests(unittest.TestCase):
    def test_snapshot_delta_removal_resync_backpressure_and_reliable_events(self):
        hub = TransportV2Hub()
        hub.register("c1", "truth", ["session", "traffic", "signals", "events"], max_hz=10.0)
        hub.register("c2", "truth", ["session", "traffic", "signals", "events"], max_hz=10.0)

        v1 = {"vehicle_id": "v1", "type_id": "car", "lane_id": "E1_0", "position_sumo": [0.0, 0.0, 0.0], "heading_deg": 0.0, "speed_mps": 10.0}
        v2 = {"vehicle_id": "v2", "type_id": "car", "lane_id": "E1_0", "position_sumo": [10.0, 0.0, 0.0], "heading_deg": 0.0, "speed_mps": 10.0}
        s0 = build_state_payload(view=_view(0, [v1, v2]), audience="truth")

        # Shared single-pass snapshot serialization across c1 & c2
        m1 = [validate_v2_envelope(json.loads(x)) for x in hub.build_messages_for_client("c1", s0, now_s=1.0)]
        m2 = [validate_v2_envelope(json.loads(x)) for x in hub.build_messages_for_client("c2", s0, now_s=1.0)]
        self.assertEqual(m1[0]["kind"], "snapshot")
        self.assertEqual(m2[0]["kind"], "snapshot")
        self.assertEqual(len(m1[0]["payload"]["traffic"]), 2)
        seq1 = m1[0]["seq"]

        # Pacing coalesces fast visualization ticks while keeping reliable events intact
        hub.publish_reliable_event("COMMAND_RESULT", {"command_id": "cmd-1", "status": "EXECUTED"})
        v1_moved = {**v1, "position_sumo": [5.0, 0.0, 0.0]}
        s1 = build_state_payload(view=_view(1, [v1_moved]), audience="truth")  # v2 removed!
        paced = [validate_v2_envelope(json.loads(x)) for x in hub.build_messages_for_client("c1", s1, now_s=1.02)]
        self.assertEqual(len(paced), 1)
        self.assertEqual(paced[0]["kind"], "event")
        self.assertEqual(paced[0]["payload"]["event_kind"], "COMMAND_RESULT")
        self.assertEqual(hub.stats()["dropped_vis_frames"], 1)

        # Next allowed tick emits valid delta with base_seq == seq1 and v2 in removed[]
        d_msgs = [validate_v2_envelope(json.loads(x)) for x in hub.build_messages_for_client("c1", s1, now_s=1.2)]
        self.assertEqual(len(d_msgs), 1)
        d = d_msgs[0]
        self.assertEqual(d["kind"], "delta")
        self.assertEqual(d["base_seq"], seq1)
        self.assertEqual(d["payload"]["traffic"]["removed"], ["v2"])
        self.assertEqual(d["payload"]["traffic"]["upsert"][0]["vehicle_id"], "v1")

        # Missing-delta resync sends fresh authoritative snapshot
        hub.request_resync("c1")
        rs = [validate_v2_envelope(json.loads(x)) for x in hub.build_messages_for_client("c1", s1, now_s=1.3)]
        self.assertEqual(rs[0]["kind"], "snapshot")
        self.assertIsNone(rs[0]["base_seq"])
        self.assertEqual(len(rs[0]["payload"]["traffic"]), 1)

    def test_observation_audience_cannot_subscribe_to_traffic(self):
        hub = TransportV2Hub()
        st = hub.register("obs1", "observation", ["session", "traffic", "uavs"])
        self.assertNotIn("traffic", st.channels)
        self.assertIn("session", st.channels)
        self.assertIn("uavs", st.channels)


if __name__ == "__main__":
    unittest.main()
