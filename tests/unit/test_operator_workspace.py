"""Use real ASGI and TCP, no optional Starlette TestClient dependency."""

import asyncio, json, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/urban-simulator/backend"),
    str(ROOT / "apps/command-center/backend"),
]
from test_authority_and_control import Fixture, cmd, policy, CTX
from core.authority.gateway import Gateway
from cc_backend.command_service import Journal, Channel, Dispatcher
from cc_backend.api import create_app, Settings
from shared.contracts.command_v1 import now_ms, encode


class Projection(unittest.TestCase):
    def test_verified_lease(self):
        f = Fixture()
        f.run(cmd())
        row = f.controller.display()["targets"][0]
        self.assertEqual(row["speed_mps"], 5)
        self.assertEqual(row["target"], "a_0")
        self.assertGreater(row["remaining_ms"], 0)

    def test_restore_projection(self):
        f = Fixture()
        f.run(cmd())
        f.result("RESTORE_DEFAULT", body={}, command_id="two")
        self.assertFalse(f.controller.display()["targets"])

    def test_stale_run_projection(self):
        f = Fixture()
        f.run(cmd())
        f.observer.latest["run_id"] = "new"
        self.assertFalse(f.controller.display()["targets"])

    def test_no_optimistic_projection(self):
        f = Fixture()
        f.lane.bad = True
        f.run(cmd())
        self.assertFalse(f.controller.display()["targets"])

    def test_fallback_projection(self):
        f = Fixture()
        f.run(cmd())
        f.result("ACTIVATE_FALLBACK", "simulator", "ioc", {}, command_id="fb")
        self.assertEqual(f.controller.display()["fallback"], "IOC_REQUEST")
        self.assertFalse(f.controller.display()["targets"])

    def test_bounded_context(self):
        f = Fixture()
        f.controller.bind()
        for i in range(16):
            f.controller.leases["x" * 125 + str(i)] = {
                "action": "RESTRICT_LANE",
                "issuer": "y" * 128,
                "expires": 130,
                "readback": {
                    "kind": "LANE",
                    "speed_mps": 13.89,
                    "disallowed": ["truck", "bus", "passenger", "motorcycle"],
                },
            }
        self.assertLess(len(encode({"kind": "context", "context": f.controller.context()})), 8192)


class API(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name)
        self.f = Fixture()
        self.token = "c" * 64
        self.gateway = Gateway(self.f.controller.context, self.token, control=self.f.controller)
        port = await self.gateway.start()
        self.addAsyncCleanup(self.gateway.close)
        access = self.p / "d1-access.json"
        access.write_text(json.dumps({"token": self.token}))
        (self.p / "d1-endpoint.json").write_text(json.dumps({"port": port}))
        p = self.p / "d2-policy.json"
        p.write_text(json.dumps(policy()))
        env = patch.dict(os.environ, {"REFLUX_D1_ACCESS": str(access), "REFLUX_D2_POLICY": str(p)})
        env.start()
        self.addCleanup(env.stop)
        self.app = create_app(
            Settings(self.p / "registry.sqlite3", 65530, ("http://127.0.0.1:8767",))
        )
        self.life = self.app.router.lifespan_context(self.app)
        await self.life.__aenter__()
        self.addAsyncCleanup(self.life.__aexit__, None, None, None)

    async def call(
        self,
        path,
        method="GET",
        data=None,
        header=True,
        origin="http://127.0.0.1:8767",
        site="same-origin",
        token=False,
        content="application/json",
    ):
        raw = json.dumps(data).encode() if data is not None else b""
        headers = [
            (b"host", b"127.0.0.1:8767"),
            (b"content-length", str(len(raw)).encode()),
            (b"content-type", content.encode()),
        ]
        if origin is not None:
            headers.append((b"origin", origin.encode()))
        if site is not None:
            headers.append((b"sec-fetch-site", site.encode()))
        if header:
            headers.append((b"x-reflux-workspace", b"1"))
        if token:
            headers.append((b"x-reflux-d1-token", self.token.encode()))
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": headers,
            "client": ("127.0.0.1", 1),
            "server": ("127.0.0.1", 8767),
            "root_path": "",
        }
        messages = []
        first = True

        async def receive():
            nonlocal first
            if first:
                first = False
                return {"type": "http.request", "body": raw, "more_body": False}
            await asyncio.sleep(3600)

        async def send(msg):
            messages.append(msg)

        await self.app(scope, receive, send)
        return next(
            x["status"] for x in messages if x["type"] == "http.response.start"
        ), json.loads(
            b"".join(x.get("body", b"") for x in messages if x["type"] == "http.response.body")
        )

    async def submit(self, c):
        self.f.observer.latest["frame"]["sent_ms"] = now_ms()
        self.f.controller.heartbeat()
        return await self.call("/api/v1/d3/commands", "POST", c)

    async def test_no_header(self):
        self.assertEqual((await self.call("/api/v1/d3/workspace", header=False))[0], 403)

    async def test_cross_site(self):
        self.assertEqual((await self.call("/api/v1/d3/workspace", site="cross-site"))[0], 403)

    async def test_cross_origin(self):
        self.assertEqual(
            (await self.call("/api/v1/d3/commands", "POST", cmd(), origin="https://example.org"))[
                0
            ],
            403,
        )

    async def test_post_origin_required(self):
        self.assertEqual(
            (await self.call("/api/v1/d3/commands", "POST", cmd(), origin=None))[0], 403
        )

    async def test_invalid_body(self):
        self.assertEqual((await self.call("/api/v1/d3/commands", "POST", {}))[0], 422)

    async def test_bad_content(self):
        self.assertEqual(
            (await self.call("/api/v1/d3/commands", "POST", cmd(), content="text/plain"))[0], 415
        )

    async def test_workspace_no_secret(self):
        code, row = await self.call("/api/v1/d3/workspace")
        self.assertEqual(code, 200)
        self.assertTrue(row["enabled"])
        self.assertNotIn(self.token, json.dumps(row))
        self.assertNotIn(str(self.p), json.dumps(row))
        self.assertEqual(row["policy"], policy())

    async def test_workspace_policy_mismatch(self):
        self.f.observer.latest["map_hash"] = "f" * 64
        _, row = await self.call("/api/v1/d3/workspace")
        self.assertFalse(row["enabled"])

    async def test_actuation_and_journal(self):
        c = cmd()
        code, row = await self.submit(c)
        self.assertEqual(code, 200)
        self.assertEqual(row["state"], "APPLIED")
        self.assertEqual(self.f.lane.speed["a_0"], 5)
        code, ctx = await self.call("/api/v1/d3/workspace")
        self.assertEqual(ctx["journal"][0], row)
        self.assertEqual(ctx["context"]["d2"]["targets"][0]["speed_mps"], 5)
        code, replay = await self.call(
            "/api/v1/d3/reconcile", "POST", {"command_id": c["command_id"]}
        )
        self.assertEqual(replay, row)
        self.assertEqual(len(self.f.lane.writes), 1)
        code, d1 = await self.call("/api/v1/d1/commands/" + c["command_id"], token=True)
        self.assertEqual(d1, row)

    async def test_shared_dispatcher_id_conflict(self):
        await self.submit(cmd())
        code, _ = await self.submit(cmd(issuer_id="ioc"))
        self.assertEqual(code, 409)

    async def test_authority_at_gateway(self):
        code, row = await self.submit(cmd(issuer="scout"))
        self.assertEqual(code, 200)
        self.assertEqual(row["result"]["code"], "AUTHORITY_DENIED")
        self.assertFalse(self.f.lane.writes)

    async def test_missing_reconcile(self):
        self.assertEqual(
            (await self.call("/api/v1/d3/reconcile", "POST", {"command_id": "missing"}))[0], 404
        )

    async def test_draft_no_map(self):
        self.assertEqual(
            (
                await self.call(
                    "/api/v1/d3/policy-draft",
                    "POST",
                    {"actor_ids": [], "targets": {}, "constraints": {}},
                )
            )[0],
            409,
        )


if __name__ == "__main__":
    unittest.main()
