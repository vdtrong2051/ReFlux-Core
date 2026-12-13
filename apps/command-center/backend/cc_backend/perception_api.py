"""Independent operational API: never imports or reads legacy telemetry state."""

import asyncio, logging
from fastapi import HTTPException, WebSocket
from shared.foundation.validation import decode
from core.perception.station import PerceptionReadModel, load_layout, validate_wire, MAX_WIRE
from core.infrastructure.catalog import canonical

LOG = logging.getLogger(__name__)


async def follow_perception(model, uri):
    from websockets.asyncio.client import connect

    cached_layout = None
    last_failure = None
    while True:
        stage = "connect"
        try:
            async with connect(
                uri,
                open_timeout=1,
                close_timeout=1,
                max_size=MAX_WIRE,
                max_queue=1,
                compression=None,
                proxy=None,
            ) as ws:
                model.connect()
                while True:
                    stage = "receive"
                    raw = await asyncio.wait_for(ws.recv(), 10 if model.wire is None else 3)
                    stage = "decode"
                    w = validate_wire(decode(raw))
                    i = w["identity"]
                    layout = None
                    if i is not None and (model.layout is None or model.layout.identity != i):
                        stage = "layout"
                        if cached_layout is None or cached_layout.identity != i:
                            started = asyncio.get_running_loop().time()
                            cached_layout, _ = await asyncio.to_thread(
                                load_layout, i, retain_network=True
                            )
                            LOG.info(
                                "perception layout validated in %.3fs",
                                asyncio.get_running_loop().time() - started,
                            )
                        layout = cached_layout
                    stage = "accept"
                    model.accept(w, layout)
                    last_failure = None
        except asyncio.CancelledError:
            model.disconnect()
            raise
        except Exception as exc:
            model.disconnect()
            failure = (stage, type(exc).__name__)
            if failure != last_failure:
                LOG.warning("perception reconnect stage=%s type=%s", *failure)
                last_failure = failure
            await asyncio.sleep(0.5)


def install_perception_routes(app, model, settings):
    def projection(station=None, lane=None):
        try:
            return model.projection(station, lane)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from None

    @app.get("/api/v1/perception/snapshot")
    async def snapshot():
        return projection()

    @app.get("/api/v1/perception/stations/{station_id}")
    async def station(station_id: str):
        return projection(station_id)

    @app.get("/api/v1/perception/lanes/{lane_id:path}")
    async def lane(lane_id: str):
        p = projection(lane=lane_id)
        return dict(
            source=p["source"],
            identity=p["identity"],
            status=p["status"],
            tick=p["tick"],
            lanes=p["lanes"],
        )

    @app.get("/api/v1/perception/devices")
    async def devices():
        p = projection()
        return {k: p[k] for k in ("source", "identity", "status", "tick", "devices")}

    @app.get("/api/v1/perception/coverage")
    async def coverage():
        p = projection()
        return {k: p[k] for k in ("source", "identity", "status", "tick", "coverage")}

    @app.get("/api/v1/perception/events")
    async def events():
        p = projection()
        return {k: p[k] for k in ("source", "identity", "status", "tick", "events")}

    clients = 0

    @app.websocket("/api/v1/perception/stream")
    async def stream(ws: WebSocket):
        nonlocal clients
        if (
            ws.headers.get("host", "").split(":")[0] not in ("localhost", "127.0.0.1", "testserver")
            or ws.headers.get("origin") not in (None, *settings.origins)
            or clients >= 4
        ):
            await ws.close(code=1008)
            return
        await ws.accept()
        clients += 1

        async def receive():
            event = await ws.receive()
            if event["type"] != "websocket.disconnect":
                await ws.close(code=1008)

        reader = asyncio.create_task(receive())
        try:
            while not reader.done():
                raw = canonical(projection())
                if len(raw.encode("utf-8")) > MAX_WIRE:
                    raise ValueError("projection bound")
                await asyncio.wait_for(ws.send_text(raw), 1)
                await asyncio.sleep(1)
        except (Exception, asyncio.CancelledError):
            pass
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
            clients -= 1
