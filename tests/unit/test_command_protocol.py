import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
]
from shared.contracts.command_v1 import (
    IDENTITY,
    encode,
    decode,
    validate,
    digest,
    now_ms,
    validate_result,
)
from core.authority.gateway import Ledger, Gateway
from cc_backend.command_service import Journal, Channel, Dispatcher, install_routes

CTX = dict(
    session_id="s1",
    map_id="map",
    map_revision="r1",
    map_hash="a" * 64,
    geometry_hash="b" * 64,
    run_id="run1",
    status="RUNNING",
    tick=15,
)


def cmd(**kwargs):
    return (
        dict(
            schema_version=1,
            command_id="c1",
            issuer_id="operator",
            target_id="simulator",
            command_type="PROBE",
            issued_ms=now_ms(),
            ttl_ms=10000,
            payload={},
            **{k: CTX[k] for k in IDENTITY},
        )
        | kwargs
    )


class Contract(unittest.TestCase):
    def test_roundtrip(self):
        c = cmd()
        self.assertEqual(validate(decode(encode(c))), c)
        self.assertEqual(digest(c), digest(dict(reversed(list(c.items())))))

    def test_fields(self):
        for row in (
            cmd(extra=1),
            cmd(schema_version=True),
            cmd(ttl_ms=True),
            cmd(ttl_ms=10001),
            cmd(run_id="bad space"),
            cmd(map_hash="x" * 64),
            cmd(payload=[]),
        ):
            with self.subTest(row=row), self.assertRaises(ValueError):
                validate(row)

    def test_strict_json(self):
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b" " * 8193):
            with self.assertRaises(ValueError):
                decode(raw)

    def test_forged_result(self):
        c = cmd()
        r = Ledger(lambda: CTX).execute(c)
        r["digest"] = "0" * 64
        with self.assertRaises(ValueError):
            validate_result(c, r)


class LedgerTests(unittest.TestCase):
    def test_apply_and_duplicate(self):
        l = Ledger(lambda: CTX)
        c = cmd()
        a = l.execute(c)
        self.assertEqual(a["status"], "APPLIED")
        self.assertEqual(l.execute(c), a)
        self.assertEqual(l.applied, 1)
        self.assertFalse(a["detail"]["traffic_mutated"])

    def test_conflict(self):
        l = Ledger(lambda: CTX)
        c = cmd()
        l.execute(c)
        self.assertEqual(l.execute(c | {"issuer_id": "other"})["code"], "ID_CONFLICT")
        self.assertEqual(l.applied, 1)

    def test_context(self):
        for k in IDENTITY:
            l = Ledger(lambda: CTX)
            c = cmd(**{k: "c" * 64 if "hash" in k else "different"})
            self.assertEqual(l.execute(c)["code"], "CONTEXT_MISMATCH")
            self.assertEqual(l.applied, 0)

    def test_expired(self):
        self.assertEqual(
            Ledger(lambda: CTX).execute(cmd(issued_ms=now_ms() - 10001))["code"], "EXPIRED"
        )

    def test_future(self):
        self.assertEqual(
            Ledger(lambda: CTX).execute(cmd(issued_ms=now_ms() + 2000))["code"], "CLOCK_SKEW"
        )

    def test_block_actuation(self):
        for kind in ("REQUEST_SIGNAL_PHASE", "CLOSE_LANE", "SET_SPEED_LIMIT"):
            l = Ledger(lambda: CTX)
            self.assertEqual(l.execute(cmd(command_type=kind))["code"], "UNSUPPORTED_D1_COMMAND")
            self.assertEqual(l.applied, 0)

    def test_no_active_run(self):
        self.assertEqual(
            Ledger(lambda: CTX | {"status": "STOPPED"}).execute(cmd())["code"], "NO_ACTIVE_RUN"
        )

    def test_capacity_no_eviction(self):
        l = Ledger(lambda: CTX, capacity=1)
        c = cmd()
        a = l.execute(c)
        self.assertEqual(l.execute(cmd(command_id="c2"))["status"], "BUSY")
        self.assertEqual(l.execute(c), a)

    def test_reset(self):
        current = dict(CTX)
        l = Ledger(lambda: current)
        c = cmd()
        a = l.execute(c)
        current["run_id"] = "run2"
        self.assertEqual(l.execute(c), a)
        self.assertEqual(l.execute(c | {"command_id": "new"})["code"], "CONTEXT_MISMATCH")
        self.assertEqual(l.applied, 1)


class JournalTests(unittest.TestCase):
    def test_durable(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "db.sqlite3"
            j = Journal(p)
            c = cmd()
            j.register(c)
            j.transition("c1", "SENT")
            j.transition("c1", "ACKNOWLEDGED")
            r = Ledger(lambda: CTX).execute(c)
            j.transition("c1", "APPLIED", row=r)
            j2 = Journal(p)
            self.assertEqual(j2.get("c1")["result"], r)
            self.assertEqual(j2.transition("c1", "UNKNOWN")["state"], "APPLIED")
            self.assertEqual(j2.get("c1")["attempts"], 1)

    def test_conflicting_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            j = Journal(Path(tmp) / "db")
            c = cmd()
            j.register(c)
            with self.assertRaisesRegex(ValueError, "ID_CONFLICT"):
                j.register(c | {"issuer_id": "other"})


class WireTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.current = dict(CTX)
        self.secret = "a" * 64
        self.gateway = Gateway(lambda: self.current, self.secret)
        self.port = await self.gateway.start()
        self.addAsyncCleanup(self.gateway.close)
        self.access = self.path / "d1-access.json"
        self.access.write_text(json.dumps({"token": self.secret}))
        (self.path / "d1-endpoint.json").write_text(json.dumps({"port": self.port}))
        self.channel = Channel(self.access)
        self.journal = Journal(self.path / "db")

    async def test_tcp_context_and_command(self):
        self.assertEqual(await self.channel.context(), CTX)
        d = Dispatcher(self.journal, self.channel)
        c = cmd()
        r = await d.submit(c)
        self.assertEqual(r["state"], "APPLIED")
        self.assertEqual(
            [e["state"] for e in r["events"]], ["QUEUED", "SENT", "ACKNOWLEDGED", "APPLIED"]
        )
        self.assertEqual(await d.submit(c), r)
        self.assertEqual(self.gateway.ledger.applied, 1)

    async def test_lost_ack_result_retry(self):
        original = self.channel.submit
        count = 0

        async def lose(c, ack):
            nonlocal count
            count += 1
            r = await original(c, ack)
            if count == 1:
                raise OSError("simulated lost reply after execution")
            return r

        self.channel.submit = lose
        d = Dispatcher(self.journal, self.channel)
        r = await d.submit(cmd())
        self.assertEqual(r["state"], "APPLIED")
        self.assertEqual(r["attempts"], 2)
        self.assertEqual(self.gateway.ledger.applied, 1)

    async def test_actual_wire_ack_loss(self):
        original = self.gateway.send
        lost = False

        async def send(writer, row):
            nonlocal lost
            if row.get("kind") == "ack" and not lost:
                lost = True
                writer.close()
                raise OSError("injected lost ACK")
            await original(writer, row)

        self.gateway.send = send
        r = await Dispatcher(self.journal, self.channel).submit(cmd())
        self.assertTrue(lost)
        self.assertEqual(r["state"], "APPLIED")
        self.assertEqual(r["attempts"], 2)
        self.assertEqual(self.gateway.ledger.applied, 1)

    async def test_actual_wire_result_loss(self):
        original = self.gateway.send
        lost = False

        async def send(writer, row):
            nonlocal lost
            if row.get("kind") == "result" and not lost:
                lost = True
                writer.close()
                raise OSError("injected lost result")
            await original(writer, row)

        self.gateway.send = send
        r = await Dispatcher(self.journal, self.channel).submit(cmd())
        self.assertTrue(lost)
        self.assertEqual(r["state"], "APPLIED")
        self.assertEqual(r["attempts"], 2)
        self.assertEqual(self.gateway.ledger.applied, 1)

    async def test_expired_unknown_on_replaced_session(self):
        c = cmd(issued_ms=now_ms() - 11000)
        self.journal.register(c)
        self.journal.transition("c1", "SENT")
        self.current["session_id"] = "s2"
        r = await Dispatcher(self.journal, self.channel).submit(c)
        self.assertEqual(r["state"], "UNKNOWN")

    async def test_disconnect_and_reconcile(self):
        original = self.channel.submit

        async def lose(c, ack):
            await original(c, ack)
            raise OSError("lost")

        self.channel.submit = lose
        c = cmd()
        r = await Dispatcher(self.journal, self.channel).submit(c)
        self.assertEqual(r["state"], "UNKNOWN")
        self.assertEqual(r["attempts"], 3)
        self.channel.submit = original
        r = await Dispatcher(Journal(self.path / "db"), self.channel).submit(c)
        self.assertEqual(r["state"], "APPLIED")
        self.assertEqual(self.gateway.ledger.applied, 1)

    async def test_new_session_unknown(self):
        c = cmd()
        self.journal.register(c)
        self.journal.transition("c1", "SENT")
        self.current["session_id"] = "s2"
        r = await Dispatcher(self.journal, self.channel).submit(c)
        self.assertEqual(r["state"], "UNKNOWN")
        self.assertEqual(self.gateway.ledger.applied, 0)

    async def test_bad_auth(self):
        self.access.write_text(json.dumps({"token": "bad"}))
        with self.assertRaises(OSError):
            await self.channel.context()

    async def test_dispatch_capacity(self):
        d = Dispatcher(self.journal, self.channel, max_pending=1)
        d.pending = 1
        with self.assertRaises(OverflowError):
            await d.submit(cmd())

    async def test_queue_full(self):
        # Occupy a one-entry queue while worker is stopped; actual TCP handler must report BUSY.
        self.gateway.worker.cancel()
        await asyncio.gather(self.gateway.worker, return_exceptions=True)
        for _ in range(self.gateway.queue.maxsize):
            self.gateway.queue.put_nowait((cmd(), asyncio.get_running_loop().create_future()))

        async def ack():
            self.fail("BUSY must not ACK")

        self.assertEqual((await self.channel.submit(cmd(), ack))["code"], "QUEUE_FULL")

    async def test_wrong_run_wire(self):
        r = await Dispatcher(self.journal, self.channel).submit(cmd(run_id="old"))
        self.assertEqual(r["state"], "REJECTED")
        self.assertEqual(r["result"]["code"], "CONTEXT_MISMATCH")

    async def test_oversize(self):
        r, w = await asyncio.open_connection("127.0.0.1", self.port)
        w.write(b"x" * 9000 + b"\n")
        await w.drain()
        self.assertEqual(await asyncio.wait_for(r.read(), 3), b"")
        w.close()
        await w.wait_closed()


class ApiTests(unittest.TestCase):
    def test_disabled_by_default(self):
        from fastapi import FastAPI
        from types import SimpleNamespace

        with patch.dict(os.environ, {"REFLUX_D1_ACCESS": ""}):
            app = FastAPI()
            install_routes(app, SimpleNamespace())
            self.assertFalse(any("/d1/" in r.path for r in app.routes))

    def test_auth_and_validation(self):
        # Exercise the real ASGI request/response interface, without TestClient,
        # httpx, httpx2 or any optional transport dependency outside B09.
        from fastapi import FastAPI
        from types import SimpleNamespace

        async def scenario(tmp):
            p = Path(tmp) / "access.json"
            p.write_text(json.dumps({"token": "abc"}))
            app = FastAPI()
            with patch.dict(os.environ, {"REFLUX_D1_ACCESS": str(p)}):
                install_routes(
                    app, SimpleNamespace(db=Path(tmp) / "db", origins=("http://localhost",))
                )

            async def request(method, path, body=None, headers=None):
                payload = json.dumps(body).encode() if body is not None else b""
                h = {
                    "host": "127.0.0.1",
                    "content-type": "application/json",
                    "content-length": str(len(payload)),
                    **(headers or {}),
                }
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
                    "headers": [
                        (k.lower().encode("ascii"), v.encode("latin-1")) for k, v in h.items()
                    ],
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
                        return {"type": "http.request", "body": payload, "more_body": False}
                    await asyncio.Future()  # no disconnect until response finishes

                async def send(message):
                    messages.append(message)

                await asyncio.wait_for(app(scope, receive, send), 5)
                starts = [m for m in messages if m["type"] == "http.response.start"]
                bodies = [m for m in messages if m["type"] == "http.response.body"]
                self.assertEqual(len(starts), 1)
                self.assertTrue(bodies)
                self.assertFalse(bodies[-1].get("more_body", False))
                return starts[0]["status"], json.loads(b"".join(m.get("body", b"") for m in bodies))

            h = {"x-reflux-d1-token": "abc"}
            base = "/api/v1/d1/"
            self.assertEqual((await request("GET", base + "context"))[0], 403)
            self.assertEqual((await request("GET", base + "context", headers=h))[0], 503)
            self.assertEqual((await request("POST", base + "commands", {}, h))[0], 422)
            self.assertEqual(
                (
                    await request(
                        "POST", base + "commands", {}, h | {"origin": "https://bad.invalid"}
                    )
                )[0],
                403,
            )
            self.assertEqual((await request("GET", base + "commands/absent", headers=h))[0], 404)
            self.assertEqual(
                (await request("POST", base + "commands", {}, h | {"content-type": "text/plain"}))[
                    0
                ],
                415,
            )
            self.assertEqual(
                (await request("POST", base + "commands", {}, h | {"content-length": "8193"}))[0],
                413,
            )
            gateway = Gateway(lambda: CTX, "abc")
            port = await gateway.start()
            try:
                (p.with_name("d1-endpoint.json")).write_text(json.dumps({"port": port}))
                self.assertEqual(await request("GET", base + "context", headers=h), (200, CTX))
                c = cmd()
                status, row = await request("POST", base + "commands", c, h)
                self.assertEqual(status, 200)
                self.assertEqual(row["state"], "APPLIED")
                self.assertEqual(await request("POST", base + "commands", c, h), (200, row))
                self.assertEqual(await request("GET", base + "commands/c1", headers=h), (200, row))
                self.assertEqual(
                    (await request("POST", base + "commands", c | {"issuer_id": "other"}, h))[0],
                    409,
                )
                self.assertEqual(gateway.ledger.applied, 1)
            finally:
                await gateway.close()

        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(scenario(tmp))
