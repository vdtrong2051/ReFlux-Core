"""Local simulation session REST/WS. No raw TraCI endpoint or physical control."""

from contextlib import asynccontextmanager
import asyncio
import hmac
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from shared.contracts.session_v1 import identifier


def create_app(service, tokens, *, root: Path | None = None, shutdown=None):
    # tokens: {secret: {'audience': ..., 'actor': ..., 'admin': bool}}
    if not tokens or any(not isinstance(t, str) or len(t) < 16 for t in tokens):
        raise ValueError("LOCAL_TOKEN_REQUIRED")
    if any(
        v["audience"] not in ("truth", "observation")
        or not identifier(v["actor"])
        or type(v["admin"]) is not bool
        for v in tokens.values()
    ):
        raise ValueError("TOKEN_ROLE")

    @asynccontextmanager
    async def lifespan(_):
        try:
            await service.start()
            yield
        finally:
            await service.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    clients = set()

    def principal(secret):
        if isinstance(secret, str) and secret.isascii():
            for key, val in tokens.items():
                if hmac.compare_digest(secret, key):
                    return val
        return None

    def auth(request, admin=False):
        role = principal(request.headers.get("x-reflux-token"))
        if role is None:
            raise HTTPException(401, "TOKEN_REQUIRED")
        if admin and not role["admin"]:
            raise HTTPException(403, "ADMIN_REQUIRED")
        return role

    async def invoke(method, *args):
        try:
            return await service.call(method, *args)
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.get("/health")
    async def health():
        return {"status": "READY" if service.error is None else "ERROR"}

    @app.get("/api/v1/session")
    async def session(request: Request):
        role = auth(request)
        return await invoke("view", role["audience"])

    @app.get("/api/v1/observation/{kind}")
    async def observations(kind: str, request: Request, offset: int = 0, limit: int = 100):
        auth(request)
        return await invoke("observation_page", kind, offset, limit)

    @app.post("/api/v1/session/{action}")
    async def action(action: str, request: Request):
        auth(request, True)
        if action not in {"start", "pause", "resume", "reset", "step", "stop"}:
            raise HTTPException(404, "UNKNOWN_ACTION")
        return await invoke("action", action)

    @app.post("/api/v1/command")
    async def command(request: Request):
        role = auth(request)
        raw = await request.body()
        from shared.contracts.command_v1 import decode

        try:
            cmd = decode(raw)
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, "INVALID_COMMAND") from exc
        return await invoke("command", cmd, role["actor"])

    @app.post("/api/v1/approval")
    async def approval(request: Request):
        role = auth(request, True)
        from shared.contracts.command_v1 import decode

        try:
            cmd = decode(await request.body())
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, "INVALID_COMMAND") from exc
        return await invoke("approve", cmd, role["actor"])

    @app.post("/api/v1/heartbeat")
    async def heartbeat(request: Request):
        auth(request, True)
        await invoke("heartbeat")
        return {"status": "OK"}

    @app.get("/api/v1/optimizer")
    async def optimizer_status(request: Request):
        auth(request)
        return await invoke("optimizer_status")

    @app.get("/api/v1/optimizer/decisions")
    async def optimizer_decisions(
        request: Request, status: str | None = None, offset: int = 0, limit: int = 100
    ):
        auth(request)
        return await invoke("optimizer_decisions", status, offset, limit)

    @app.post("/api/v1/optimizer/mode")
    async def optimizer_mode(request: Request):
        role = auth(request, True)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict) or not isinstance(body.get("mode"), str):
            raise HTTPException(400, "MODE_REQUIRED")
        return await invoke("optimizer_set_mode", body["mode"], role["actor"])

    @app.post("/api/v1/optimizer/decisions/{decision_id}/approve")
    async def optimizer_approve(decision_id: str, request: Request):
        role = auth(request, True)
        return await invoke("optimizer_approve", decision_id, role["actor"])

    @app.post("/api/v1/optimizer/decisions/{decision_id}/reject")
    async def optimizer_reject(decision_id: str, request: Request):
        role = auth(request, True)
        reason = "operator_rejected"
        raw = await request.body()
        if raw:
            try:
                import json

                body = json.loads(raw)
                if isinstance(body, dict) and isinstance(body.get("reason"), str):
                    reason = body["reason"]
            except Exception as exc:
                raise HTTPException(400, "INVALID_JSON") from exc
        return await invoke("optimizer_reject", decision_id, role["actor"], reason)

    @app.get("/api/v1/infrastructure/summary")
    async def infrastructure_summary(request: Request):
        auth(request)
        return await invoke("infrastructure_summary")

    @app.get("/api/v1/infrastructure/devices")
    async def infrastructure_devices(
        request: Request,
        device_type: str | None = None,
        station_id: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ):
        auth(request)
        return await invoke("infrastructure_devices", device_type, station_id, offset, limit)

    @app.get("/api/v1/infrastructure/uavs")
    async def infrastructure_uavs(request: Request):
        auth(request)
        return await invoke("infrastructure_uavs")

    @app.get("/api/v1/infrastructure/stations")
    async def infrastructure_stations(request: Request):
        auth(request)
        return await invoke("infrastructure_stations")

    @app.get("/api/v1/infrastructure/observations")
    async def infrastructure_observations(
        request: Request,
        device_id: str | None = None,
        kind: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ):
        auth(request)
        return await invoke("infrastructure_observations", device_id, kind, offset, limit)

    @app.get("/api/v1/infrastructure/telemetry")
    async def infrastructure_telemetry(request: Request):
        auth(request)
        return await invoke("infrastructure_telemetry")

    @app.get("/api/v1/infrastructure/commands")
    async def infrastructure_commands(request: Request, limit: int = 100):
        auth(request)
        return await invoke("infrastructure_commands", limit)

    @app.get("/api/v1/infrastructure/coordination")
    async def infrastructure_coordination(request: Request):
        auth(request)
        return await invoke("infrastructure_coordination")

    @app.post("/api/v1/infrastructure/mission")
    async def infrastructure_mission(request: Request):
        auth(request, True)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict) or not body.get("station_id") or not body.get("mission_id") or not body.get("target_xyz_m"):
            raise HTTPException(400, "MISSION_FIELDS_REQUIRED")
        return await invoke(
            "infrastructure_dispatch_mission",
            body["station_id"],
            body.get("role", "SCOUT"),
            body["mission_id"],
            body["target_xyz_m"],
            body.get("waypoints", []),
            body.get("loiter_s"),
            body.get("auto_start", True),
        )

    @app.post("/api/v1/infrastructure/signal")
    async def infrastructure_signal(request: Request):
        role = auth(request, True)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict) or not body.get("device_id") or not body.get("action_type"):
            raise HTTPException(400, "SIGNAL_COMMAND_FIELDS_REQUIRED")
        return await invoke(
            "infrastructure_submit_command",
            body["device_id"],
            body.get("actor", role["actor"]),
            body.get("actor_type", "IOC"),
            body["action_type"],
            body.get("payload", {}),
            body.get("ttl_ms", 15000),
        )

    @app.post("/api/v1/infrastructure/vms")
    async def infrastructure_vms(request: Request):
        role = auth(request, True)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "INVALID_JSON") from exc
        if not isinstance(body, dict) or not body.get("device_id"):
            raise HTTPException(400, "VMS_DEVICE_REQUIRED")
        return await invoke(
            "infrastructure_submit_command",
            body["device_id"],
            body.get("actor", role["actor"]),
            body.get("actor_type", "IOC"),
            body.get("action_type", "PUBLISH_ADVISORY"),
            body.get("payload", {}),
            body.get("ttl_ms", 15000),
        )

    @app.post("/api/v1/shutdown")
    async def stop_server(request: Request):
        auth(request, True)
        if shutdown is None:
            raise HTTPException(404, "SHUTDOWN_UNAVAILABLE")
        await invoke("action", "stop")
        shutdown()
        return {"status": "STOPPING"}

    @app.websocket("/ws/session")
    async def stream(ws: WebSocket):
        # Do not accept cross-site origins or an unbounded number of connections.
        origin = ws.headers.get("origin")
        host = ws.headers.get("host", "")
        if origin is not None and origin not in ("http://" + host, "https://" + host):
            await ws.close(1008)
            return
        if len(clients) >= 8:
            await ws.close(1013)
            return
        await ws.accept()
        clients.add(ws)
        try:
            raw = await asyncio.wait_for(ws.receive_json(), 3)
            role = (
                principal(raw.get("token"))
                if isinstance(raw, dict) and set(raw) == {"token"}
                else None
            )
            if role is None:
                await ws.close(1008)
                return
            # Each frame is a full projection; no unbounded per-client event queue.
            while True:
                view = await service.call("view", role["audience"])
                await asyncio.wait_for(ws.send_json(view), 2)
                try:
                    await asyncio.wait_for(ws.receive_text(), 0.2)
                    await ws.close(1008)
                    return
                except asyncio.TimeoutError:
                    pass
        except (WebSocketDisconnect, TimeoutError, ValueError, RuntimeError):
            pass
        finally:
            clients.discard(ws)

    if root is not None:
        for prefix, name in [("urban", "urban-simulator"), ("command", "command-center")]:
            dist = root / "apps" / name / "frontend" / "dist"
            if dist.is_dir():
                app.mount("/" + prefix, StaticFiles(directory=dist, html=True), name=prefix)
    return app
