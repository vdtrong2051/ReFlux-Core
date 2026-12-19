"""Focused regression tests for OC-06E-FinalFix (CSGT authority, expiration, transitions & isolation)."""

from __future__ import annotations

import unittest

from adapters.websocket.auth import Role, SessionAuthStore
from core.simulation.field_ops import FieldOpsStore


class FieldOpsAuthorityAndExpirationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = FieldOpsStore(max_items=8)
        self.store.bind_run("run-1", "native-m01-rev")

    def test_cross_area_and_assignee_enforcement(self) -> None:
        # Officer assigned to m01 cannot create task in m02
        with self.assertRaisesRegex(PermissionError, "CROSS_AREA_FORBIDDEN"):
            self.store.create_task(
                {"title": "Sai khu vuc", "scope": "m02"},
                actor="csgt-a",
                sim_s=5.0,
                actor_area="m01",
            )
        # Valid task in m01 created by csgt-a; non-admin cannot forge assigned_to
        t = self.store.create_task(
            {"title": "Phan luong", "scope": "m01", "assigned_to": "other-officer"},
            actor="csgt-a",
            sim_s=5.0,
            actor_area="m01",
        )
        self.assertEqual(t["assigned_to"], "csgt-a")

        # Another non-admin operator cannot mutate csgt-a's task
        with self.assertRaisesRegex(PermissionError, "TASK_NOT_ASSIGNED_TO_ACTOR"):
            self.store.update_task_status(
                t["task_id"], "ACKNOWLEDGED", actor="csgt-b", sim_s=6.0, actor_area="m01"
            )
        # Cross-area officer cannot submit or confirm
        with self.assertRaisesRegex(PermissionError, "CROSS_AREA_FORBIDDEN"):
            self.store.submit_report(
                {"location": "X", "description": "Y", "scope": "m02"},
                actor="csgt-a",
                sim_s=6.0,
                actor_area="m01",
            )
        rep = self.store.submit_report(
            {"location": "Cau", "description": "Un", "scope": "m01"},
            actor="csgt-a",
            sim_s=6.0,
            actor_area="m01",
        )
        with self.assertRaisesRegex(PermissionError, "CROSS_AREA_FORBIDDEN"):
            self.store.confirm_report(rep["report_id"], "CONFIRM", actor="csgt-b", sim_s=7.0, actor_area="m01")

    def test_expiration_duplicate_transitions_and_payload_validation(self) -> None:
        with self.assertRaisesRegex(ValueError, "TASK_ALREADY_EXPIRED"):
            self.store.create_task({"title": "Da qua han", "expires_at_s": 2.0}, actor="csgt-a", sim_s=10.0)

        t = self.store.create_task(
            {"task_id": "t-exp", "title": "Co han", "expires_at_s": 20.0}, actor="csgt-a", sim_s=10.0
        )
        with self.assertRaisesRegex(ValueError, "DUPLICATE_TASK_ID"):
            self.store.create_task({"task_id": "t-exp", "title": "Trung"}, actor="csgt-a", sim_s=11.0)

        # Valid advance then duplicate invalid transition
        self.store.update_task_status("t-exp", "ACKNOWLEDGED", actor="csgt-a", sim_s=12.0)
        with self.assertRaisesRegex(ValueError, "INVALID_TASK_TRANSITION"):
            self.store.update_task_status("t-exp", "ACKNOWLEDGED", actor="csgt-a", sim_s=13.0)

        # Expired according to simulation clock
        with self.assertRaisesRegex(ValueError, "TASK_EXPIRED"):
            self.store.update_task_status("t-exp", "IN_PROGRESS", actor="csgt-a", sim_s=25.0)

        # Coordinate bounds validation
        with self.assertRaisesRegex(ValueError, "INVALID_LON"):
            self.store.submit_report({"location": "A", "description": "B", "lon": 999}, actor="csgt-a", sim_s=10.0)
        with self.assertRaisesRegex(ValueError, "INVALID_LAT"):
            self.store.submit_report({"location": "A", "description": "B", "lat": -120}, actor="csgt-a", sim_s=10.0)

    def test_cross_run_isolation_and_auth_area_scope(self) -> None:
        self.store.create_task({"title": "Cu"}, actor="csgt-a", sim_s=1.0)
        self.store.bind_run("run-2", "native-m02-rev")
        self.assertEqual(self.store.tasks_list(), [])
        self.assertEqual(self.store.reports_list(), [])

        auth = SessionAuthStore({"a" * 24: {"audience": "truth", "actor": "admin", "admin": True}})
        ticket, _ = auth.issue_bootstrap(
            app="csgt", role=Role.OPERATOR, capabilities=["field.operate"], area_scope="m01:corridor-001"
        )
        _, p = auth.exchange_bootstrap(ticket, app="csgt")
        self.assertEqual(p.area_scope, "m01:corridor-001")
        self.assertTrue(p.has_capability("field.operate"))
        with self.assertRaisesRegex(ValueError, "OBSERVER_CANNOT_RECEIVE_CAPABILITIES"):
            auth.issue_bootstrap(app="csgt", role=Role.OBSERVER, capabilities=["field.operate"])


if __name__ == "__main__":
    unittest.main()
