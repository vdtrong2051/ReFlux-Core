"""Focused regression tests for OC-06E-FinalFix and OC-AUD-A.

Covers:
- A1: Centralized fail-closed field operations authorization (SEC-01/02/03, TD-E11).
- A2: FieldReport persisted scope, lifecycle, validation & run isolation (DATA-01).
- A3: Expiration enforcement for FieldTask, optimizer decisions & DeviceCommandBus (TD-E12).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

from adapters.websocket.api import create_app
from adapters.websocket.auth import Role, SessionAuthStore
from core.infrastructure.actuators import AdvisoryBoardManager, DeviceCommandBus, FixedSignalExecutor
from core.infrastructure.registry import DeviceRecord, DeviceType, InfrastructureRegistry
from core.infrastructure.state import DeviceHealth
from core.optimizer.config import OptimizerConfig
from core.optimizer.pipeline import DecisionRecord, OptimizerMode, TrafficOptimizerEngine
from core.simulation.field_ops import FieldOpsStore, normalize_scope, scope_matches


class FieldOpsAuthorityAndIntegrityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = FieldOpsStore(max_items=16)
        self.store.bind_run("run-1", "native-m01-rev", map_key="m01")

    def test_scope_normalization_and_exact_intra_map_matching(self) -> None:
        self.assertEqual(normalize_scope(" M01:Corridor-001 "), "m01:corridor-001")
        for bad in ("", "*", "m05", "m01:", "m01:bad space", "../m01", None):
            with self.assertRaises(ValueError):
                normalize_scope(bad)  # type: ignore[arg-type]

        self.assertTrue(scope_matches("m01", "m01"))
        self.assertTrue(scope_matches("m01", "m01:corridor-001"))
        self.assertTrue(scope_matches("m01:corridor-001", "m01:corridor-001"))
        self.assertFalse(scope_matches("m01:corridor-001", "m01:corridor-002"))
        self.assertFalse(scope_matches("m01:corridor-001", "m01:corridor-0010"))
        self.assertFalse(scope_matches("m01:corridor-001", "m01"))
        self.assertFalse(scope_matches("m01", "m02"))
        self.assertFalse(scope_matches(None, "m01"))
        self.assertTrue(scope_matches(None, "m02", is_admin=True))

    def test_cross_map_same_map_intra_area_and_ownership_isolation(self) -> None:
        # Missing scope fails closed (no default "m01")
        with self.assertRaisesRegex(PermissionError, "MISSING_AREA_SCOPE"):
            self.store.create_task({"title": "No scope"}, actor="csgt-a", sim_s=5.0, actor_area=None)
        with self.assertRaisesRegex(PermissionError, "MISSING_AREA_SCOPE"):
            self.store.submit_report({"location": "X", "description": "Y"}, actor="csgt-a", sim_s=5.0, actor_area=None)

        # Cross-map denied
        with self.assertRaisesRegex(PermissionError, "CROSS_AREA_FORBIDDEN"):
            self.store.create_task({"title": "Cross map", "scope": "m02"}, actor="csgt-a", sim_s=5.0, actor_area="m01:corridor-001")
        # Intra-map cross-area denied
        with self.assertRaisesRegex(PermissionError, "CROSS_AREA_FORBIDDEN"):
            self.store.create_task({"title": "Cross area", "scope": "m01:corridor-002"}, actor="csgt-a", sim_s=5.0, actor_area="m01:corridor-001")
        # Admin cannot silently create task for wrong active map
        with self.assertRaisesRegex(PermissionError, "CROSS_MAP_FORBIDDEN"):
            self.store.create_task({"title": "Wrong map", "scope": "m02"}, actor="admin", sim_s=5.0, is_admin=True)

        # Non-admin spoofed actor / assigned_to / created_by ignored
        t1 = self.store.create_task(
            {
                "title": "Phan luong C1",
                "scope": "m01:corridor-001",
                "assigned_to": "victim",
                "created_by": "admin",
                "run_id": "fake-run",
                "status": "COMPLETED",
            },
            actor="csgt-a",
            sim_s=5.0,
            actor_area="m01:corridor-001",
        )
        self.assertEqual(t1["assigned_to"], "csgt-a")
        self.assertEqual(t1["created_by"], "csgt-a")
        self.assertEqual(t1["run_id"], "run-1")
        self.assertEqual(t1["status"], "ASSIGNED")

        # Officer in same area cannot read/mutate another officer's task
        with self.assertRaisesRegex(PermissionError, "TASK_NOT_ASSIGNED_TO_ACTOR"):
            self.store.update_task_status(
                t1["task_id"], "ACKNOWLEDGED", actor="csgt-b", sim_s=6.0, actor_area="m01:corridor-001"
            )
        with self.assertRaises(PermissionError):
            self.store.get_task(t1["task_id"], actor="csgt-b", actor_area="m01:corridor-001")
        self.assertEqual(self.store.tasks_list(actor="csgt-b", actor_area="m01:corridor-001"), [])
        self.assertEqual(len(self.store.tasks_list(actor="csgt-a", actor_area="m01:corridor-001")), 1)
        # Rejected transition did not mutate state
        self.assertEqual(
            self.store.get_task(t1["task_id"], actor="csgt-a", actor_area="m01:corridor-001")["status"],
            "ASSIGNED",
        )

        # Supervisor in SAME area CAN read & transition; supervisor in DIFFERENT area CANNOT
        with self.assertRaisesRegex(PermissionError, "CROSS_AREA_FORBIDDEN"):
            self.store.update_task_status(
                t1["task_id"],
                "ACKNOWLEDGED",
                actor="sup-c2",
                sim_s=6.0,
                actor_area="m01:corridor-002",
                is_supervisor=True,
            )
        t1_ack = self.store.update_task_status(
            t1["task_id"],
            "ACKNOWLEDGED",
            actor="sup-c1",
            sim_s=7.0,
            actor_area="m01:corridor-001",
            is_supervisor=True,
        )
        self.assertEqual(t1_ack["status"], "ACKNOWLEDGED")
        self.assertEqual(
            len(self.store.tasks_list(actor="sup-c1", actor_area="m01:corridor-001", is_supervisor=True)), 1
        )
        self.assertEqual(
            self.store.tasks_list(actor="sup-c2", actor_area="m01:corridor-002", is_supervisor=True), []
        )

    def test_field_report_persists_scope_and_enforces_supervisor_confirm(self) -> None:
        with self.assertRaisesRegex(PermissionError, "CROSS_AREA_FORBIDDEN"):
            self.store.submit_report(
                {"location": "X", "description": "Y", "scope": "m01:corridor-002"},
                actor="csgt-a",
                sim_s=6.0,
                actor_area="m01:corridor-001",
            )
        rep = self.store.submit_report(
            {"location": "Cau", "description": "Un", "scope": "m01:corridor-001", "submitted_by": "spoof"},
            actor="csgt-a",
            sim_s=6.0,
            actor_area="m01:corridor-001",
        )
        self.assertEqual(rep["scope"], "m01:corridor-001")
        self.assertEqual(rep["submitted_by"], "csgt-a")
        self.assertEqual(rep["provenance"], "FIELD_REPORT")

        # Regular operator cannot self-confirm or cross-confirm
        with self.assertRaisesRegex(PermissionError, "SUPERVISOR_REQUIRED"):
            self.store.confirm_report(
                rep["report_id"], "CONFIRM", actor="csgt-a", sim_s=7.0, actor_area="m01:corridor-001"
            )
        # Supervisor in another intra-map area rejected by stored rep.scope
        with self.assertRaisesRegex(PermissionError, "CROSS_AREA_FORBIDDEN"):
            self.store.confirm_report(
                rep["report_id"],
                "CONFIRM",
                actor="sup-c2",
                sim_s=7.0,
                actor_area="m01:corridor-002",
                is_supervisor=True,
            )
        # Invalid action rejected without mutating state
        with self.assertRaisesRegex(ValueError, "INVALID_REPORT_ACTION"):
            self.store.confirm_report(
                rep["report_id"],
                "FORCE_APPROVE",
                actor="sup-c1",
                sim_s=7.0,
                actor_area="m01:corridor-001",
                is_supervisor=True,
            )
        self.assertEqual(
            self.store.get_report(rep["report_id"], actor="csgt-a", actor_area="m01:corridor-001")["status"],
            "SUBMITTED",
        )
        # Same-area supervisor confirms successfully; scope remains immutable
        confirmed = self.store.confirm_report(
            rep["report_id"],
            "CONFIRM",
            actor="sup-c1",
            sim_s=8.0,
            actor_area="m01:corridor-001",
            is_supervisor=True,
        )
        self.assertEqual(confirmed["status"], "CONFIRMED")
        self.assertEqual(confirmed["scope"], "m01:corridor-001")
        self.assertEqual(confirmed["confirmed_by"], "sup-c1")
        # Duplicate confirm rejected
        with self.assertRaisesRegex(ValueError, "REPORT_ALREADY_CONFIRMED"):
            self.store.confirm_report(
                rep["report_id"],
                "DISMISS",
                actor="sup-c1",
                sim_s=9.0,
                actor_area="m01:corridor-001",
                is_supervisor=True,
            )

        # Coordinate validation rejects bool, NaN, out of range
        for bad_coord in (True, float("nan"), 999.0):
            with self.assertRaisesRegex(ValueError, "INVALID_LON"):
                self.store.submit_report(
                    {"location": "A", "description": "B", "lon": bad_coord},
                    actor="csgt-a",
                    sim_s=10.0,
                    actor_area="m01:corridor-001",
                )
        with self.assertRaisesRegex(ValueError, "INVALID_LAT"):
            self.store.submit_report(
                {"location": "A", "description": "B", "lat": -120},
                actor="csgt-a",
                sim_s=10.0,
                actor_area="m01:corridor-001",
            )

    def test_auth_capabilities_no_operator_bypass_and_scope_validation(self) -> None:
        auth = SessionAuthStore({"a" * 24: {"audience": "truth", "actor": "admin", "admin": True}})

        # Generic OPERATOR does NOT get field_operate implicitly
        t_gen, _ = auth.issue_bootstrap(app="command", role=Role.OPERATOR)
        _, p_gen = auth.exchange_bootstrap(t_gen, app="command")
        self.assertFalse(p_gen.to_public_dict()["permissions"]["field_operate"])
        self.assertFalse(p_gen.to_public_dict()["permissions"]["field_supervise"])

        # CSGT non-admin requires area_scope and rejects wildcard / invalid scope
        with self.assertRaisesRegex(ValueError, "CSGT_AREA_SCOPE_REQUIRED"):
            auth.issue_bootstrap(app="csgt", role=Role.OPERATOR, capabilities=["field.operate"])
        with self.assertRaisesRegex(ValueError, "WILDCARD_SCOPE_ADMIN_ONLY"):
            auth.issue_bootstrap(app="csgt", role=Role.OPERATOR, capabilities=["field.operate"], area_scope="*")
        with self.assertRaisesRegex(ValueError, "INVALID_FIELD_SCOPE"):
            auth.issue_bootstrap(app="csgt", role=Role.OPERATOR, capabilities=["field.operate"], area_scope="bad-map")
        with self.assertRaisesRegex(ValueError, "OBSERVER_CANNOT_RECEIVE_CAPABILITIES"):
            auth.issue_bootstrap(app="csgt", role=Role.OBSERVER, capabilities=["field.operate"], area_scope="m01")

        # Valid CSGT scoped ticket
        t_c, _ = auth.issue_bootstrap(
            app="csgt", role=Role.OPERATOR, capabilities=["field.operate"], area_scope="m01:corridor-001"
        )
        _, p_c = auth.exchange_bootstrap(t_c, app="csgt")
        self.assertEqual(p_c.area_scope, "m01:corridor-001")
        self.assertTrue(p_c.has_capability("field.operate"))
        self.assertFalse(p_c.has_capability("field.supervise"))

    def test_http_api_field_auth_filtering_and_no_state_mutation_on_reject(self) -> None:
        field_store = FieldOpsStore()
        field_store.bind_run("run-http", "native-m01-rev", map_key="m01")
        sim_state = {"run_id": "run-http", "map_revision": "native-m01-rev", "scenario_id": "m01", "simulation_ms": 10000}

        class _FakeSvc:
            async def call(self, method: str, *args):
                if method in ("session", "view"):
                    return sim_state
                if method == "field_overview":
                    return field_store.summary(actor=args[0], actor_area=args[1], is_admin=args[2], is_supervisor=args[3])
                if method == "field_tasks":
                    return {"items": field_store.tasks_list(actor=args[0], actor_area=args[1], is_admin=args[2], is_supervisor=args[3])}
                if method == "field_task_get":
                    return field_store.get_task(args[0], actor=args[1], actor_area=args[2], is_admin=args[3], is_supervisor=args[4])
                if method == "field_task_create":
                    return field_store.create_task(args[0], actor=args[1], sim_s=10.0, actor_area=args[2], is_admin=args[3], is_supervisor=args[4])
                if method == "field_task_status":
                    return field_store.update_task_status(args[0], args[1], actor=args[2], sim_s=10.0, note=args[3], actor_area=args[4], is_admin=args[5], is_supervisor=args[6])
                if method == "field_reports":
                    return {"items": field_store.reports_list(actor=args[0], actor_area=args[1], is_admin=args[2], is_supervisor=args[3])}
                if method == "field_report_get":
                    return field_store.get_report(args[0], actor=args[1], actor_area=args[2], is_admin=args[3], is_supervisor=args[4])
                if method == "field_report_submit":
                    return field_store.submit_report(args[0], actor=args[1], sim_s=10.0, actor_area=args[2], is_admin=args[3])
                if method == "field_report_confirm":
                    return field_store.confirm_report(args[0], args[1], actor=args[2], sim_s=10.0, actor_area=args[3], is_admin=args[4], is_supervisor=args[5])
                if method == "field_audit":
                    return {"items": field_store.audit_list(args[0], actor=args[1], actor_area=args[2], is_admin=args[3], is_supervisor=args[4])}
                return {"items": []}

        admin_tok = "a" * 32
        gen_op_tok = "g" * 32
        tok_map = {
            admin_tok: {"audience": "truth", "actor": "admin", "admin": True},
            gen_op_tok: {"audience": "truth", "actor": "cmd-op", "role": "OPERATOR", "app": "command", "admin": False},
        }
        auth_store = SessionAuthStore(tok_map)
        app = create_app(_FakeSvc(), tokens=tok_map, auth_store=auth_store)
        async def _req(
            method: str,
            path: str,
            *,
            headers: dict[str, str] | None = None,
            cookies: dict[str, str] | None = None,
            body: dict | None = None,
        ) -> tuple[int, dict, dict[str, str]]:
            raw = json.dumps(body).encode("utf-8") if body is not None else b""
            hdrs: list[tuple[bytes, bytes]] = [(b"host", b"127.0.0.1:8767")]
            if body is not None:
                hdrs.append((b"content-type", b"application/json"))
            for k, v in (headers or {}).items():
                hdrs.append((k.lower().encode("latin-1"), v.encode("latin-1")))
            if cookies:
                hdrs.append((b"cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()).encode("latin-1")))
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": method,
                "scheme": "http",
                "path": path,
                "raw_path": path.encode("ascii"),
                "query_string": b"",
                "headers": hdrs,
                "client": ("127.0.0.1", 50000),
                "server": ("127.0.0.1", 8767),
            }
            sent_body = False

            async def receive():
                nonlocal sent_body
                if sent_body:
                    return {"type": "http.request", "body": b"", "more_body": False}
                sent_body = True
                return {"type": "http.request", "body": raw, "more_body": False}

            status = 0
            resp_headers: list[tuple[bytes, bytes]] = []
            chunks: list[bytes] = []

            async def send(msg):
                nonlocal status, resp_headers
                if msg["type"] == "http.response.start":
                    status = msg["status"]
                    resp_headers = list(msg.get("headers") or [])
                elif msg["type"] == "http.response.body":
                    chunks.append(msg.get("body") or b"")

            await app(scope, receive, send)
            out_cookies: dict[str, str] = {}
            for k, v in resp_headers:
                if k.lower() == b"set-cookie":
                    pair = v.decode("latin-1").split(";", 1)[0]
                    if "=" in pair:
                        ck, cv = pair.split("=", 1)
                        out_cookies[ck.strip()] = cv.strip()
            txt = b"".join(chunks).decode("utf-8", errors="replace")
            return status, (json.loads(txt) if txt else {}), out_cookies

        async def _run_http() -> None:
            # Generic OPERATOR without field.operate is denied on field endpoints (SEC-02)
            st1, _, _ = await _req("GET", "/api/v1/field/tasks", headers={"X-Reflux-Token": gen_op_tok})
            self.assertEqual(st1, 403)
            st2, _, _ = await _req(
                "POST", "/api/v1/field/tasks", headers={"X-Reflux-Token": gen_op_tok}, body={"title": "Bypass", "scope": "m01"}
            )
            self.assertEqual(st2, 403)

            async def _cookie_session(actor: str, area: str, caps: list[str]):
                t, _ = auth_store.issue_bootstrap(app="csgt", role=Role.OPERATOR, actor=actor, area_scope=area, capabilities=caps)
                st, js, ck = await _req("POST", "/api/v1/auth/bootstrap", body={"ticket": t, "app": "csgt"})
                self.assertEqual(st, 200)
                return ck, {"X-Reflux-CSRF": js["csrf_token"]}

            ck_a, h_a = await _cookie_session("csgt-a", "m01:corridor-001", ["field.operate"])
            ck_b, h_b = await _cookie_session("csgt-b", "m01:corridor-002", ["field.operate"])
            ck_sup, h_sup = await _cookie_session("sup-c1", "m01:corridor-001", ["field.operate", "field.supervise"])

            # A creates task & report in corridor-001
            st_t, rt, _ = await _req(
                "POST", "/api/v1/field/tasks", headers=h_a, cookies=ck_a,
                body={"title": "T-A", "scope": "m01:corridor-001", "actor": "spoof"},
            )
            self.assertEqual(st_t, 200)
            tid = rt["task_id"]
            self.assertEqual(rt["created_by"], "csgt-a")

            st_r, rr, _ = await _req(
                "POST", "/api/v1/field/reports", headers=h_a, cookies=ck_a,
                body={"location": "L1", "description": "D1", "scope": "m01:corridor-001"},
            )
            self.assertEqual(st_r, 200)
            rid = rr["report_id"]
            self.assertEqual(rr["scope"], "m01:corridor-001")

            # B (same map m01, different area corridor-002) sees ZERO items and gets 403 on detail & mutate
            _, bt, _ = await _req("GET", "/api/v1/field/tasks", cookies=ck_b)
            _, br, _ = await _req("GET", "/api/v1/field/reports", cookies=ck_b)
            self.assertEqual(bt["items"], [])
            self.assertEqual(br["items"], [])
            self.assertEqual((await _req("GET", f"/api/v1/field/tasks/{tid}", cookies=ck_b))[0], 403)
            self.assertEqual((await _req("GET", f"/api/v1/field/reports/{rid}", cookies=ck_b))[0], 403)
            self.assertEqual((await _req("POST", f"/api/v1/field/tasks/{tid}/status", headers=h_b, cookies=ck_b, body={"status": "ACKNOWLEDGED"}))[0], 403)
            self.assertEqual((await _req("POST", f"/api/v1/field/reports/{rid}/confirm", headers=h_b, cookies=ck_b, body={"action": "CONFIRM"}))[0], 403)
            # Regular A cannot confirm own report
            self.assertEqual((await _req("POST", f"/api/v1/field/reports/{rid}/confirm", headers=h_a, cookies=ck_a, body={"action": "CONFIRM"}))[0], 403)

            # Same-area supervisor sees A's items and confirms report
            _, st_tasks, _ = await _req("GET", "/api/v1/field/tasks", cookies=ck_sup)
            self.assertEqual(len(st_tasks["items"]), 1)
            st_c, rc, _ = await _req("POST", f"/api/v1/field/reports/{rid}/confirm", headers=h_sup, cookies=ck_sup, body={"action": "CONFIRM"})
            self.assertEqual(st_c, 200)
            self.assertEqual(rc["status"], "CONFIRMED")
            self.assertEqual(rc["scope"], "m01:corridor-001")

        asyncio.run(_run_http())

    def test_run_replacement_clears_field_state(self) -> None:
        self.store.create_task({"title": "Cu", "scope": "m01"}, actor="csgt-a", sim_s=1.0, actor_area="m01")
        self.store.submit_report({"location": "L", "description": "D", "scope": "m01"}, actor="csgt-a", sim_s=1.0, actor_area="m01")
        self.store.bind_run("run-2", "native-m02-rev", map_key="m02")
        self.assertEqual(self.store.tasks_list(is_admin=True), [])
        self.assertEqual(self.store.reports_list(is_admin=True), [])
        self.assertEqual(self.store.audit_list(is_admin=True), [])

    def test_a3_expiration_field_task_optimizer_proposal_and_actuator_command(self) -> None:
        # 1) FieldTask expiration (on create + after sim clock advances)
        with self.assertRaisesRegex(ValueError, "TASK_ALREADY_EXPIRED"):
            self.store.create_task({"title": "Past", "scope": "m01", "expires_at_s": 2.0}, actor="csgt-a", sim_s=10.0, actor_area="m01")
        t = self.store.create_task(
            {"task_id": "t-exp", "title": "Co han", "scope": "m01", "expires_at_s": 20.0},
            actor="csgt-a",
            sim_s=10.0,
            actor_area="m01",
        )
        with self.assertRaisesRegex(ValueError, "DUPLICATE_TASK_ID"):
            self.store.create_task({"task_id": "t-exp", "title": "Dup", "scope": "m01"}, actor="csgt-a", sim_s=11.0, actor_area="m01")
        self.store.update_task_status("t-exp", "ACKNOWLEDGED", actor="csgt-a", sim_s=12.0, actor_area="m01")
        with self.assertRaisesRegex(ValueError, "INVALID_TASK_TRANSITION"):
            self.store.update_task_status("t-exp", "ACKNOWLEDGED", actor="csgt-a", sim_s=13.0, actor_area="m01")
        with self.assertRaisesRegex(ValueError, "TASK_EXPIRED"):
            self.store.update_task_status("t-exp", "IN_PROGRESS", actor="csgt-a", sim_s=25.0, actor_area="m01")
        # State untouched after expired rejection
        self.assertEqual(self.store.get_task("t-exp", actor="csgt-a", actor_area="m01")["status"], "ACKNOWLEDGED")
        self.assertEqual(self.store.get_task("t-exp", actor="csgt-a", actor_area="m01")["updated_sim_s"], 12.0)

        # 2) Optimizer proposal expiration (TD-E12)
        eng = TrafficOptimizerEngine(topology=SimpleNamespace(), config=OptimizerConfig())
        eng.mode = OptimizerMode.MANUAL
        rec = DecisionRecord(
            decision_id="dec-exp-1",
            run_id="run-1",
            tick=10,
            simulation_s=10.0,
            target="1333246117",
            target_type="TLS",
            action_type="SIGNAL_EXTEND_GREEN",
            reason="test_expiration",
            proposed_change={"extension_s": 5.0},
            estimated_benefit={},
            validation_results={},
            approval_state="PROPOSED",
            approved_by=None,
            expires_at_s=30.0,
            execution_result="NOT_EXECUTED",
        )
        eng._decisions[rec.decision_id] = rec
        eng._decision_order.append(rec.decision_id)
        fake_conn = MagicMock()
        with self.assertRaisesRegex(ValueError, "DECISION_EXPIRED"):
            eng.approve_decision(rec.decision_id, "csgt-a", simulation_s=35.0, conn=fake_conn)
        self.assertEqual(rec.approval_state, "EXPIRED")
        self.assertEqual(rec.execution_result, "REJECTED")
        self.assertEqual(eng._counters["executed"], 0)
        self.assertEqual(eng._counters["approvals"], 0)
        self.assertEqual(eng._counters["expired"], 1)
        fake_conn.trafficlight.setPhaseDuration.assert_not_called()
        # Re-attempting expired proposal does not double-count expired counter
        with self.assertRaisesRegex(ValueError, "DECISION_EXPIRED"):
            eng.approve_decision(rec.decision_id, "csgt-a", simulation_s=36.0, conn=fake_conn)
        self.assertEqual(eng._counters["expired"], 1)

        # 3) Actuator command expiration (DeviceCommandBus, TD-E12)
        reg = InfrastructureRegistry("m01", "native-m01-rev")
        reg.add_device(
            DeviceRecord(
                "sig-n1",
                DeviceType.FIXED_TRAFFIC_SIGNAL,
                "TRAFFIC_LIGHT",
                "m01",
                (100.0, 0.0, 0.0),
                (0.0, 0.0, 0.0),
                "SUMO_LOCAL_METRIC_XYZ",
                "st-1",
                "st-1",
                "st-1",
                "st-1",
                ("SIGNAL",),
                "READY",
                "ONLINE",
                DeviceHealth("sig-n1", "ONLINE", "OK"),
                None,
                {"native_tls_id": "1333246117"},
                0,
                0.0,
                "fix",
                reg.asset_registry.resolve("FIXED_TRAFFIC_SIGNAL"),
                "MAP_NATIVE_BOUND",
                "MAP_EXISTING",
                native_tls_id="1333246117",
                direct_station_link=True,
            )
        )
        sig_exec = FixedSignalExecutor(reg)
        board_mgr = MagicMock(spec=AdvisoryBoardManager)
        bus = DeviceCommandBus(reg, sig_exec, board_mgr)
        expired_cmd = bus.submit(
            device_id="sig-n1",
            actor="ioc",
            actor_type="IOC",
            action_type="SIGNAL_EXTEND_GREEN",
            payload={"issued_sim_ms": 1_000, "expires_at_sim_ms": 10_000, "extension_s": 5.0},
            sim_ms=15_000,
            conn=fake_conn,
        )
        self.assertEqual(expired_cmd.status, "EXPIRED")
        self.assertEqual(expired_cmd.reason, "COMMAND_EXPIRED")
        self.assertEqual(sig_exec.signal_states, {})
        fake_conn.trafficlight.setPhaseDuration.assert_not_called()
        board_mgr.publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
