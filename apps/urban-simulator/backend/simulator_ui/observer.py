"""Bounded local observation channel, independent of the Godot owner socket."""

import asyncio
import contextlib
import logging
import time
import uuid
from contextlib import asynccontextmanager
from shared.contracts.observer_v1 import encode_wire, MAX_BYTES
from core.perception.live import SensorWorker

LOG = logging.getLogger(__name__)


class Observer:
    def __init__(self):
        self.session_id = uuid.uuid4().hex
        self.perception = SensorWorker(self.session_id)
        self.seq = 0
        self.latest = None
        self.map = None
        self.key = None
        self.changed = asyncio.Event()
        self.clients = 0
        self._wire_map = self._wire_current = None
        self._map_text = self._current_prefix = None

    def wire(self, current, map_data, heartbeat_ms):
        # One serialization per immutable latest object, shared by all clients.
        # Cache only one map + one observation, never a per-client history.
        if map_data is not self._wire_map:
            raw = encode_wire(map_data)
            if len(raw.encode("utf-8")) > MAX_BYTES:
                raise ValueError("observer map exceeds bound")
            self._wire_map, self._map_text = map_data, raw
        if current is not self._wire_current:
            raw = encode_wire(current)
            # Reserve space for finite numeric heartbeat metadata.
            if len(raw.encode("utf-8")) + 64 > MAX_BYTES:
                raise ValueError("observer observation exceeds bound")
            self._wire_current, self._current_prefix = current, raw[:-1]
        return self._map_text, self._current_prefix + ',"heartbeat_ms":' + encode_wire(
            heartbeat_ms
        ) + "}"

    def publish(self, controller):
        # No I/O or consumer wait. Existing frame dict is replaced, never mutated.
        network = controller.catalog[controller.key][1]
        key = (controller.key, id(network))
        if key != self.key:
            m = network.map
            self.map = dict(
                schema_version=1,
                kind="observer_map",
                session_id=self.session_id,
                map_id=m.map_id,
                map_revision=m.revision,
                map_hash=m.content_hash(),
                geometry_hash=network.geometry_hash(),
                canonical=m.to_dict(),
                signal_heads=controller.heads,
            )
            self.key = key
        status = controller.state()
        frame = controller.frame if status["status"] in ("RUNNING", "PAUSED") else None
        self.seq += 1
        self.latest = dict(
            schema_version=1,
            kind="observation",
            session_id=self.session_id,
            seq=self.seq,
            status=status["status"],
            scenario=controller.key,
            initializing=bool(
                status["status"] == "RUNNING" and frame is not None and frame["tick"] == 0
            ),
            run_id=frame["run_id"] if frame else None,
            tick=frame["tick"] if frame else None,
            **{k: self.map[k] for k in ("map_id", "map_revision", "map_hash", "geometry_hash")},
            frame=frame,
        )
        self.changed.set()
        self.changed = asyncio.Event()

    def safe_publish(self, controller):
        try:
            self.perception.from_controller(controller)
        except Exception:
            LOG.exception("perception handoff failed; owner unaffected")
        try:
            self.publish(controller)
        except Exception:
            # Observation failures never acquire or close simulator ownership.
            LOG.exception("observer publication failed")
            self.latest = None

    async def handler(self, ws):
        if ws.request.path == "/perception/v1":
            await self.perception.handler(ws)
            return
        if (
            ws.request.path != "/observe/v1"
            or ws.request.headers.get("Origin") is not None
            or self.clients >= 8
        ):
            await ws.close(1008, "local read-only observer")
            return
        self.clients += 1

        async def send(raw):
            await asyncio.wait_for(ws.send(raw), 1)

        async def reject_input():
            async for _ in ws:
                await ws.close(1008, "read-only")
                return

        reader = asyncio.create_task(reject_input())
        last_map = None
        try:
            while not reader.done():
                event, current, map_data = self.changed, self.latest, self.map
                if current is not None:
                    map_text, raw = self.wire(current, map_data, time.time_ns() / 1e6)
                    if map_data is not last_map:
                        await send(map_text)
                        last_map = map_data
                    await send(raw)
                try:
                    # Active frames wake immediately; heartbeat is only a fallback.
                    await asyncio.wait_for(event.wait(), 0.25)
                except TimeoutError:
                    pass
        except (Exception, asyncio.CancelledError):
            # Per-client transport failure; do not affect the owner.
            pass
        finally:
            reader.cancel()
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await reader
            self.clients -= 1

    @asynccontextmanager
    async def listen(self, port):
        if port is None:
            yield None
            return
        from websockets.asyncio.server import serve

        self.perception.start()
        try:
            async with serve(
                self.handler,
                "127.0.0.1",
                port,
                max_size=1024,
                max_queue=1,
                write_limit=32768,
                compression=None,
                close_timeout=1,
                ping_interval=2,
                ping_timeout=2,
            ) as server:
                yield server.sockets[0].getsockname()[1]
        finally:
            await asyncio.to_thread(self.perception.close)
