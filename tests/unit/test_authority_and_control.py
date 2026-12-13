import asyncio, copy, json, os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
]
from shared.contracts.control_v1 import (
    COMMANDS,
    MAP_KEYS,
    validate_policy,
    authorize,
    payload,
    policy_from_registry,
)
from shared.contracts.command_v1 import IDENTITY, now_ms, validate_result
from core.safety.executor import Controller, safe_successor
from core.authority.gateway import Ledger, Gateway
from cc_backend.command_service import Channel, Dispatcher, Journal

CTX = dict(
    session_id="s",
    run_id="r",
    map_id="map",
    map_revision="rev",
    map_hash="a" * 64,
    geometry_hash="b" * 64,
    status="RUNNING",
    tick=100,
)


def cmd(action="SET_SPEED_LIMIT", target="a_0", issuer="edge", body=None, **kw):
    return (
        dict(
            schema_version=1,
            command_id="c",
            issuer_id=issuer,
            target_id=target,
            command_type=action,
            issued_ms=now_ms(),
            ttl_ms=10000,
            payload={"speed_mps": 5, "lease_ms": 10000} if body is None else body,
            **{k: CTX[k] for k in IDENTITY},
        )
        | kw
    )


def policy():
    return {
        "schema_version": 1,
        "map": {k: CTX[k] for k in MAP_KEYS},
        "constraints": {
            "min_speed_mps": 2,
            "max_speed_mps": 13.89,
            "min_green_s": 5,
            "max_green_s": 60,
            "max_lease_ms": 30000,
            "heartbeat_timeout_ms": 3000,
        },
        "targets": {
            "a_0": {"kind": "LANE", "zone": "west"},
            "a_1": {"kind": "LANE", "zone": "west"},
            "b_0": {"kind": "LANE", "zone": "east"},
            "tls": {"kind": "SIGNAL", "zone": "west"},
        },
        "actors": {
            "ioc": {
                "kind": "IOC",
                "parent_id": None,
                "zones": ["west", "east"],
                "capabilities": sorted(COMMANDS),
            },
            "edge": {
                "kind": "EDGE_STATION",
                "parent_id": "ioc",
                "zones": ["west"],
                "capabilities": sorted(COMMANDS - {"ACTIVATE_FALLBACK"}),
            },
            "command": {
                "kind": "COMMAND_UAV",
                "parent_id": "edge",
                "zones": ["west"],
                "capabilities": ["INSPECT_TARGET", "REQUEST_SIGNAL_PHASE"],
            },
            "signal": {
                "kind": "SIGNAL_UAV",
                "parent_id": "command",
                "zones": ["west"],
                "capabilities": ["INSPECT_TARGET", "REQUEST_SIGNAL_PHASE"],
            },
            "scout": {
                "kind": "SCOUT_UAV",
                "parent_id": "command",
                "zones": ["west"],
                "capabilities": ["INSPECT_TARGET"],
            },
        },
    }


class Lane:
    def __init__(self):
        self.speed = {"a_0": 13.89, "a_1": 13.89, "b_0": 10.0}
        self.disallowed = {k: [] for k in self.speed}
        self.count = {k: 0 for k in self.speed}
        self.links = {k: [] for k in self.speed}
        self.writes = []
        self.fail = False
        self.bad = False

    def getIDList(self):
        return list(self.speed)

    def getMaxSpeed(self, i):
        return self.speed[i]

    def getDisallowed(self, i):
        return self.disallowed[i]

    def getLastStepVehicleNumber(self, i):
        return self.count[i]

    def getLinks(self, i):
        return self.links[i]

    def getEdgeID(self, i):
        return i.rsplit("_", 1)[0]

    def setMaxSpeed(self, i, v):
        self.writes.append(("speed", i, v))
        if self.fail:
            raise RuntimeError("write fault")
        if not self.bad:
            self.speed[i] = v

    def setDisallowed(self, i, v):
        self.writes.append(("permission", i, v))
        self.disallowed[i] = list(v)


class TLS:
    def __init__(self):
        self.idx = 0
        self.program = "0"
        self.now = 10.0
        self.started = 0.0
        self.switch = 30.0
        self.writes = []
        self.phases = [
            NS(state=s, duration=d, next=())
            for s, d in [("GGrr", 30.0), ("yyrr", 3.0), ("rrGG", 30.0), ("rryy", 3.0)]
        ]

    def getIDList(self):
        return ["tls"]

    def getProgram(self, _):
        return self.program

    def getPhase(self, _):
        return self.idx

    def getRedYellowGreenState(self, _):
        return self.phases[self.idx].state

    def getAllProgramLogics(self, _):
        return [NS(programID=self.program, type=0, phases=self.phases)]

    def getSpentDuration(self, _):
        return self.now - self.started

    def getNextSwitch(self, _):
        return self.switch

    def setPhaseDuration(self, i, v):
        self.writes.append((i, v))
        self.switch = self.now + v


class Fixture:
    def __init__(self):
        self.clock = 100.0
        self.lane = Lane()
        self.tls = TLS()
        self.conn = NS(
            lane=self.lane,
            trafficlight=self.tls,
            edge=NS(getLaneNumber=lambda e: 2 if e == "a" else 1),
            simulation=NS(getTime=lambda: self.tls.now),
        )
        self.observer = NS(latest=dict(CTX, frame={"sent_ms": now_ms()}))
        self.closed = False
        self.workspace = NS(runtime=NS(engine=NS(conn=self.conn)), close=self.close)
        self.observer.safe_publish = lambda _: self.observer.latest.update(
            status="STOPPED", run_id=None, tick=None
        )
        self.controller = Controller(self.workspace, self.observer, policy(), lambda: self.clock)
        self.controller.heartbeat()
        self.ledger = Ledger(self.controller.context, control=self.controller)

    def close(self):
        self.closed = True
        self.workspace.runtime.engine = None

    def run(self, c):
        return self.ledger.execute(c)

    def result(self, action, target="a_0", issuer="edge", body=None, **kw):
        return self.run(cmd(action, target, issuer, body, **kw))


class PolicyTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(validate_policy(policy()), policy())

    def test_parent(self):
        p = policy()
        p["actors"]["signal"]["parent_id"] = "ioc"
        with self.assertRaisesRegex(ValueError, "DELEGATION_EXCEEDS_PARENT"):
            validate_policy(p)

    def test_scope(self):
        p = policy()
        p["actors"]["command"]["zones"].append("east")
        with self.assertRaises(ValueError):
            validate_policy(p)

    def test_capability(self):
        p = policy()
        p["actors"]["scout"]["capabilities"].append("CLOSE_LANE")
        with self.assertRaises(ValueError):
            validate_policy(p)

    def test_constraints(self):
        p = policy()
        p["constraints"]["min_green_s"] = 0
        with self.assertRaises(ValueError):
            validate_policy(p)

    def test_map(self):
        with self.assertRaisesRegex(ValueError, "POLICY_MAP_MISMATCH"):
            authorize(policy(), cmd(map_hash="c" * 64))

    def test_authority(self):
        with self.assertRaisesRegex(ValueError, "AUTHORITY_DENIED"):
            authorize(policy(), cmd(issuer="nobody"))

    def test_zone(self):
        with self.assertRaisesRegex(ValueError, "OUTSIDE_JURISDICTION"):
            authorize(policy(), cmd(target="b_0"))

    def test_target_kind(self):
        with self.assertRaisesRegex(ValueError, "CAPABILITY_TARGET_MISMATCH"):
            authorize(policy(), cmd(target="tls"))

    def test_payload_types(self):
        for x in [
            {"speed_mps": True, "lease_ms": 1000},
            {"speed_mps": 0, "lease_ms": 1000},
            {"speed_mps": 4, "lease_ms": 30001},
            {"speed_mps": 4, "lease_ms": 1000, "extra": 1},
        ]:
            with self.subTest(x=x), self.assertRaises(ValueError):
                payload(cmd(body=x), policy())

    def test_registry_export(self):
        p = policy()
        rows = [
            dict(
                id=k,
                kind=a["kind"],
                parent_id=a["parent_id"],
                zone_id=None if a["kind"] == "IOC" else a["zones"][0],
                availability="AVAILABLE",
                capabilities=a["capabilities"],
            )
            for k, a in p["actors"].items()
        ] + [
            dict(id=z, kind="ZONE", parent_id="ioc", availability="AVAILABLE")
            for z in ("west", "east")
        ]
        self.assertEqual(
            policy_from_registry(rows, list(p["actors"]), p["targets"], p["map"], p["constraints"]),
            p
            | {"actors": {**p["actors"], "ioc": p["actors"]["ioc"] | {"zones": ["east", "west"]}}},
        )
        rows[1]["availability"] = "UNAVAILABLE"
        with self.assertRaisesRegex(ValueError, "ACTOR_UNAVAILABLE"):
            policy_from_registry(rows, list(p["actors"]), p["targets"], p["map"], p["constraints"])


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()

    def test_speed_and_duplicate(self):
        f = self.f
        c = cmd()
        a = f.run(c)
        self.assertEqual(a["status"], "APPLIED")
        validate_result(c, a)
        self.assertEqual(f.lane.speed["a_0"], 5)
        self.assertEqual(f.run(c), a)
        self.assertEqual(len(f.lane.writes), 1)

    def test_unsafe_speed(self):
        self.assertEqual(
            self.f.run(cmd(body={"speed_mps": 14, "lease_ms": 1000}))["code"], "SPEED_OUT_OF_BOUNDS"
        )
        self.assertFalse(self.f.lane.writes)

    def test_native_speed_limit(self):
        self.assertEqual(
            self.f.run(cmd(target="b_0", issuer="ioc", body={"speed_mps": 12, "lease_ms": 1000}))[
                "code"
            ],
            "ABOVE_NATIVE_SPEED_LIMIT",
        )

    def test_lease_conflict(self):
        self.f.run(cmd())
        self.assertEqual(
            self.f.run(cmd(command_id="c2", issuer="ioc"))["code"], "CONFLICTING_LEASE"
        )
        self.assertEqual(len(self.f.lane.writes), 1)

    def test_lease_expiry(self):
        f = self.f
        f.run(cmd(body={"speed_mps": 5, "lease_ms": 1000}))
        f.clock += 1.1
        f.controller.heartbeat()
        f.controller.maintain()
        self.assertEqual(f.lane.speed["a_0"], 13.89)
        self.assertEqual(f.controller.leases, {})

    def test_heartbeat_fallback(self):
        f = self.f
        f.run(cmd())
        f.clock += 3.1
        f.controller.maintain()
        self.assertEqual(f.lane.speed["a_0"], 13.89)
        self.assertEqual(f.controller.fallback, "HEARTBEAT_LOST")
        f.controller.heartbeat()
        self.assertEqual(f.run(cmd(command_id="c2"))["code"], "FALLBACK_LATCHED")
        self.assertEqual(
            f.result("RESTORE_DEFAULT", "simulator", "ioc", {}, command_id="c3")["status"],
            "APPLIED",
        )
        self.assertEqual(f.run(cmd(command_id="c4"))["status"], "APPLIED")

    def test_manual_fallback(self):
        f = self.f
        f.run(cmd())
        self.assertEqual(
            f.result("ACTIVATE_FALLBACK", "simulator", "ioc", {}, command_id="c2")["status"],
            "APPLIED",
        )
        self.assertEqual(f.lane.speed["a_0"], 13.89)

    def test_restriction(self):
        f = self.f
        r = f.result("RESTRICT_LANE", body={"disallow": ["truck"], "lease_ms": 10000})
        self.assertEqual(r["status"], "APPLIED")
        self.assertEqual(f.lane.disallowed["a_0"], ["truck"])
        self.assertEqual(f.result("REOPEN_LANE", body={}, command_id="c2")["status"], "APPLIED")
        self.assertEqual(f.lane.disallowed["a_0"], [])

    def test_close_lane(self):
        f = self.f
        self.assertEqual(f.result("CLOSE_LANE", body={"lease_ms": 10000})["status"], "APPLIED")
        self.assertEqual(f.lane.disallowed["a_0"], ["all"])
        self.assertEqual(f.result("REOPEN_LANE", body={}, command_id="c2")["status"], "APPLIED")
        self.assertEqual(f.lane.disallowed["a_0"], [])

    def test_occupied_lane(self):
        self.f.lane.count["a_0"] = 1
        self.assertEqual(
            self.f.result("CLOSE_LANE", body={"lease_ms": 10000})["code"], "LANE_OCCUPIED"
        )
        self.assertFalse(self.f.lane.writes)

    def test_last_lane(self):
        self.assertEqual(
            self.f.result("CLOSE_LANE", "b_0", "ioc", {"lease_ms": 10000})["code"],
            "NO_ALTERNATIVE_LANE",
        )

    def test_unique_turn_rejected(self):
        self.f.lane.links["a_0"] = [("b_0",)]
        self.assertEqual(
            self.f.result("CLOSE_LANE", body={"lease_ms": 10000})["code"], "NO_ALTERNATIVE_LANE"
        )

    def test_blocked_alternative(self):
        self.f.lane.disallowed["a_1"] = ["all"]
        self.assertEqual(
            self.f.result("CLOSE_LANE", body={"lease_ms": 10000})["code"], "NO_ALTERNATIVE_LANE"
        )

    def test_signal_safe_transition(self):
        f = self.f
        r = f.result("REQUEST_SIGNAL_PHASE", "tls", "signal", {"phase_index": 2, "lease_ms": 10000})
        self.assertEqual(r["status"], "APPLIED")
        self.assertEqual(f.tls.idx, 0)
        self.assertEqual(f.tls.writes, [("tls", 0.1)])
        self.assertTrue(r["detail"]["readback"]["phase_change_pending"])

    def test_signal_skip_rejected(self):
        self.assertEqual(
            self.f.result(
                "REQUEST_SIGNAL_PHASE", "tls", "signal", {"phase_index": 3, "lease_ms": 10000}
            )["code"],
            "NON_NATIVE_PHASE_REQUEST",
        )
        self.assertFalse(self.f.tls.writes)

    def test_signal_min_green(self):
        self.f.tls.now = 1
        self.assertEqual(
            self.f.result(
                "REQUEST_SIGNAL_PHASE", "tls", "signal", {"phase_index": 2, "lease_ms": 10000}
            )["code"],
            "MIN_GREEN_NOT_REACHED",
        )

    def test_no_clearance(self):
        self.f.tls.phases[1].state = "rrGG"
        self.assertEqual(
            self.f.result(
                "REQUEST_SIGNAL_PHASE", "tls", "signal", {"phase_index": 2, "lease_ms": 10000}
            )["code"],
            "MISSING_CLEARANCE",
        )

    def test_short_yellow(self):
        self.f.tls.phases[1].duration = 1.0
        self.assertEqual(
            self.f.result(
                "REQUEST_SIGNAL_PHASE", "tls", "signal", {"phase_index": 2, "lease_ms": 10000}
            )["code"],
            "UNSAFE_CLEARANCE",
        )

    def test_unsafe_next(self):
        self.f.tls.phases[0].next = (2,)
        self.assertEqual(
            self.f.result(
                "REQUEST_SIGNAL_PHASE", "tls", "signal", {"phase_index": 2, "lease_ms": 10000}
            )["code"],
            "NONSEQUENTIAL_SIGNAL_PLAN",
        )

    def test_timing_restore(self):
        f = self.f
        self.assertEqual(
            f.result("SET_SIGNAL_TIMING", "tls", "edge", {"total_green_s": 20, "lease_ms": 10000})[
                "status"
            ],
            "APPLIED",
        )
        self.assertEqual(f.tls.switch, 20)
        self.assertEqual(
            f.result("RESTORE_DEFAULT", "tls", "ioc", {}, command_id="c2")["status"], "APPLIED"
        )
        self.assertEqual(f.tls.switch, 30)

    def test_no_rewind_clearance(self):
        f = self.f
        f.result("REQUEST_SIGNAL_PHASE", "tls", "signal", {"phase_index": 2, "lease_ms": 10000})
        f.tls.idx = 1
        f.tls.started = 10.1
        f.tls.now = 11
        f.tls.switch = 13.1
        f.clock += 3.1
        f.controller.maintain()
        self.assertEqual(f.tls.writes, [("tls", 0.1)])
        self.assertEqual(f.tls.idx, 1)

    def test_outside_zone(self):
        self.assertEqual(self.f.run(cmd(target="b_0"))["code"], "OUTSIDE_JURISDICTION")

    def test_scout_no_mutation(self):
        self.assertEqual(self.f.run(cmd(issuer="scout"))["code"], "AUTHORITY_DENIED")

    def test_stale_owner_frame(self):
        self.f.observer.latest["frame"]["sent_ms"] = now_ms() - 1001
        self.assertEqual(self.f.run(cmd())["code"], "STALE_OWNER_FRAME")

    def test_paused(self):
        self.f.observer.latest["status"] = "PAUSED"
        self.assertEqual(self.f.run(cmd())["code"], "RUN_NOT_ACTIVE")

    def test_reset_discards_old_run(self):
        f = self.f
        f.run(cmd())
        f.workspace.runtime.engine = NS(conn=NS())
        f.observer.latest["run_id"] = "r2"
        f.controller.maintain()
        self.assertEqual(f.controller.leases, {})
        self.assertEqual(f.run(cmd(command_id="new"))["code"], "CONTEXT_MISMATCH")

    def test_readback_failure_rolls_back(self):
        f = self.f
        f.lane.bad = True
        r = f.run(cmd())
        self.assertEqual(r["code"], "ACTUATION_ROLLED_BACK")
        self.assertEqual(f.lane.speed["a_0"], 13.89)
        self.assertEqual(f.controller.fallback, "CONTROL_FAULT")

    def test_restore_failure_stops_sim(self):
        f = self.f
        f.run(cmd())
        f.lane.fail = True
        f.clock += 4
        try:
            f.controller.maintain()
        except Exception as e:
            f.controller.fail_closed(e)
        self.assertTrue(f.closed)

    def test_result_forgery(self):
        f = self.f
        c = cmd()
        r = copy.deepcopy(f.run(c))
        r["detail"]["action"] = "CLOSE_LANE"
        with self.assertRaises(ValueError):
            validate_result(c, r)


class SupervisorTests(unittest.TestCase):
    def test_policy_snapshot_is_immutable_across_backend_restart(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import reflux as r

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            session = root / "session"
            home.mkdir()
            session.mkdir()
            r.write(home / "d2-policy.json", policy())
            sup = r.Supervisor(home, Path(sys.executable), session)
            calls = []

            def owned(py, script, args, log, env):
                calls.append(dict(env))
                return NS(proc=NS(pid=123, poll=lambda: None))

            with (
                patch.object(r, "Owned", side_effect=owned),
                patch.object(r, "port_free"),
                patch.object(r, "ready", return_value=True),
            ):
                sup.launch("backend")
                first = r.read(session / "d2-policy.json")
                p = policy()
                p["constraints"]["max_speed_mps"] = 8
                r.write(home / "d2-policy.json", p)
                sup.services.clear()
                sup.launch("backend")
            self.assertEqual(r.read(session / "d2-policy.json"), first)
            self.assertEqual(calls[0]["REFLUX_D2_POLICY"], calls[1]["REFLUX_D2_POLICY"])

    def test_no_policy_means_read_only_even_with_inherited_env(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import reflux as r

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            session = root / "session"
            home.mkdir()
            session.mkdir()
            sup = r.Supervisor(home, Path(sys.executable), session)
            sup.env["REFLUX_D2_POLICY"] = "inherited"
            calls = []

            def owned(py, script, args, log, env):
                calls.append(dict(env))
                return NS(proc=NS(pid=123, poll=lambda: None))

            with (
                patch.object(r, "Owned", side_effect=owned),
                patch.object(r, "port_free"),
                patch.object(r, "ready", return_value=True),
            ):
                sup.launch("backend")
            self.assertNotIn("REFLUX_D2_POLICY", calls[0])
            self.assertFalse(r.read(session / "d2-policy-decision.json")["enabled"])


class Wire(unittest.IsolatedAsyncioTestCase):
    async def test_d2_wire_and_journal(self):
        f = Fixture()
        gateway = Gateway(f.controller.context, "a" * 64, control=f.controller)
        port = await gateway.start()
        self.addAsyncCleanup(gateway.close)
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)
            access = p / "d1-access.json"
            access.write_text(json.dumps({"token": "a" * 64}))
            (p / "d1-endpoint.json").write_text(json.dumps({"port": port}))
            channel = Channel(access)
            async with channel.exchange({"op": "heartbeat"}) as r:
                self.assertEqual(await channel.read(r), {"kind": "heartbeat", "status": "OK"})
            journal = Journal(p / "db")
            d = Dispatcher(journal, channel)
            c = cmd()
            a = await d.submit(c)
            self.assertEqual(a["state"], "APPLIED")
            self.assertEqual(f.lane.speed["a_0"], 5)
            self.assertEqual(await d.submit(c), a)
            self.assertEqual(len(f.lane.writes), 1)
            self.assertEqual(Journal(p / "db").get(c["command_id"]), a)

    async def test_actual_api_lifespan_heartbeat_and_control(self):
        from cc_backend.api import create_app, Settings

        f = Fixture()
        f.controller.last_contact = None
        gateway = Gateway(f.controller.context, "b" * 64, control=f.controller)
        port = await gateway.start()
        self.addAsyncCleanup(gateway.close)
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)
            access = p / "d1-access.json"
            access.write_text(json.dumps({"token": "b" * 64}))
            (p / "d1-endpoint.json").write_text(json.dumps({"port": port}))
            (p / "d2-policy.json").write_text(json.dumps(policy()))
            with patch.dict(
                os.environ,
                {"REFLUX_D1_ACCESS": str(access), "REFLUX_D2_POLICY": str(p / "d2-policy.json")},
            ):
                app = create_app(Settings(p / "db", observer_port=65530))

                async def request(method, path, body=None, auth=True):
                    raw = json.dumps(body).encode() if body is not None else b""
                    headers = [
                        (b"host", b"127.0.0.1"),
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(raw)).encode()),
                    ]
                    if auth:
                        headers.append((b"x-reflux-d1-token", b"b" * 64))
                    scope = {
                        "type": "http",
                        "asgi": {"version": "3.0", "spec_version": "2.4"},
                        "http_version": "1.1",
                        "method": method,
                        "scheme": "http",
                        "path": path,
                        "raw_path": path.encode(),
                        "query_string": b"",
                        "root_path": "",
                        "headers": headers,
                        "client": ("127.0.0.1", 12345),
                        "server": ("127.0.0.1", 8767),
                        "state": {},
                    }
                    messages = []
                    received = False

                    async def receive():
                        nonlocal received
                        if not received:
                            received = True
                            return {"type": "http.request", "body": raw, "more_body": False}
                        await asyncio.Future()

                    async def send(m):
                        messages.append(m)

                    await asyncio.wait_for(app(scope, receive, send), 5)
                    status = next(
                        m["status"] for m in messages if m["type"] == "http.response.start"
                    )
                    body = json.loads(
                        b"".join(
                            m.get("body", b"")
                            for m in messages
                            if m["type"] == "http.response.body"
                        )
                    )
                    return status, body

                async with app.router.lifespan_context(app):
                    for _ in range(40):
                        if f.controller.last_contact is not None:
                            break
                        await asyncio.sleep(0.025)
                    self.assertIsNotNone(f.controller.last_contact)
                    self.assertEqual(
                        (await request("GET", "/api/v1/d1/context", auth=False))[0], 403
                    )
                    f.observer.latest["frame"]["sent_ms"] = now_ms()
                    c = cmd()
                    status, row = await request("POST", "/api/v1/d1/commands", c)
                    self.assertEqual(status, 200)
                    self.assertEqual(row["state"], "APPLIED")
                    self.assertEqual(f.lane.speed["a_0"], 5)
                    self.assertEqual(await request("POST", "/api/v1/d1/commands", c), (200, row))
                    self.assertEqual(len(f.lane.writes), 1)
                    _, denied = await request(
                        "POST", "/api/v1/d1/commands", cmd(issuer="scout", command_id="other")
                    )
                    self.assertEqual(denied["result"]["code"], "AUTHORITY_DENIED")
                # Lifespan has closed its heartbeat task; no HTTP optional dependencies.


if __name__ == "__main__":
    unittest.main()
