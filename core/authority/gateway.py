"""Separate loopback command channel; only an owner-loop read-only PROBE in D1."""

import asyncio
import contextlib
import hmac
import json
import os
from pathlib import Path
from shared.contracts.command_v1 import (
    IDENTITY,
    MAX_BYTES,
    decode,
    digest,
    encode,
    now_ms,
    result,
    validate,
)


class Ledger:
    def __init__(self, context, capacity=1024, clock=now_ms, control=None):
        self.context, self.capacity, self.clock = context, capacity, clock
        self.control = control
        self.entries = {}
        self.applied = 0

    def execute(self, command):
        validate(command)
        key = command["command_id"]
        previous = self.entries.get(key)
        if previous:
            if previous["digest"] != digest(command):
                return result(command, "REJECTED", "ID_CONFLICT")
            return previous
        if len(self.entries) >= self.capacity:
            return result(command, "BUSY", "LEDGER_FULL")
        current = self.context()
        now = self.clock()
        if any(command[k] != current.get(k) for k in IDENTITY):
            row = result(
                command,
                "REJECTED",
                "CONTEXT_MISMATCH",
                current_session_id=current.get("session_id"),
            )
        elif command["issued_ms"] > now + 1000:
            row = result(command, "REJECTED", "CLOCK_SKEW")
        elif now >= command["issued_ms"] + command["ttl_ms"]:
            row = result(command, "REJECTED", "EXPIRED")
        elif current.get("status") not in ("RUNNING", "PAUSED"):
            row = result(command, "REJECTED", "NO_ACTIVE_RUN")
        elif self.control is not None and command["command_type"] != "PROBE":
            row = self.control.execute(command, current)
            if row["status"] == "APPLIED":
                self.applied += 1
        elif (
            command["command_type"] != "PROBE"
            or command["target_id"] != "simulator"
            or command["payload"] != {}
        ):
            row = result(command, "REJECTED", "UNSUPPORTED_D1_COMMAND")
        else:
            self.applied += 1
            row = result(
                command,
                "APPLIED",
                "PROBE_APPLIED",
                **{k: current[k] for k in IDENTITY},
                tick=current["tick"],
                traffic_mutated=False,
            )
        self.entries[key] = row
        return row


def observed_context(observer):
    row = observer.latest or {}
    return {
        **{k: row.get(k) for k in IDENTITY},
        "status": row.get("status", "UNAVAILABLE"),
        "tick": row.get("tick"),
    }


class Gateway:
    def __init__(
        self, context, secret, *, capacity=1024, queue_size=8, max_clients=16, control=None
    ):
        self.control = control
        self.ledger = Ledger(context, capacity, control=control)
        self.secret = secret
        self.queue = asyncio.Queue(maxsize=queue_size)
        self.max_clients = max_clients
        self.tasks = set()
        self.server = self.worker = None

    async def work(self):
        while True:
            cmd, future = await self.queue.get()
            try:
                row = self.ledger.execute(cmd)
                if not future.done():
                    future.set_result(row)
            except Exception as exc:
                if not future.done():
                    future.set_exception(exc)
            finally:
                self.queue.task_done()

    async def send(self, writer, row):
        writer.write(encode(row) + b"\n")
        await asyncio.wait_for(writer.drain(), 1)

    async def handler(self, reader, writer):
        task = asyncio.current_task()
        if len(self.tasks) >= self.max_clients:
            writer.close()
            return
        self.tasks.add(task)
        future = None
        try:
            raw = await asyncio.wait_for(reader.readline(), 2)
            if not raw.endswith(b"\n"):
                return
            msg = decode(raw)
            if (
                not isinstance(msg, dict)
                or not isinstance(msg.get("token"), str)
                or not msg["token"].isascii()
                or not hmac.compare_digest(msg["token"], self.secret)
            ):
                return
            if set(msg) == {"token", "op"} and msg["op"] == "heartbeat":
                if self.control is not None:
                    self.control.heartbeat()
                await self.send(writer, {"kind": "heartbeat", "status": "OK"})
                return
            if set(msg) == {"token", "op"} and msg["op"] == "context":
                await self.send(writer, {"kind": "context", "context": self.ledger.context()})
                return
            if set(msg) != {"token", "op", "command"} or msg["op"] != "submit":
                return
            try:
                command = validate(msg["command"])
            except (ValueError, TypeError, RecursionError):
                await self.send(writer, {"kind": "error", "code": "INVALID_COMMAND"})
                return
            future = asyncio.get_running_loop().create_future()
            try:
                self.queue.put_nowait((command, future))
            except asyncio.QueueFull:
                await self.send(writer, result(command, "BUSY", "QUEUE_FULL"))
                return
            await self.send(
                writer,
                {
                    "kind": "ack",
                    "status": "RECEIVED",
                    "command_id": command["command_id"],
                    "digest": digest(command),
                },
            )
            row = await asyncio.wait_for(asyncio.shield(future), 3)
            await self.send(writer, row)
        except (ValueError, TypeError, OSError, TimeoutError, RecursionError):
            pass
        finally:
            if future is not None and not future.done():
                future.cancel()
            elif future is not None and not future.cancelled():
                future.exception()
            writer.close()
            with contextlib.suppress(OSError, TimeoutError):
                await asyncio.wait_for(writer.wait_closed(), 1)
            self.tasks.discard(task)

    async def start(self):
        self.worker = asyncio.create_task(self.work())
        try:
            self.server = await asyncio.start_server(self.handler, "127.0.0.1", 0, limit=MAX_BYTES)
            return self.server.sockets[0].getsockname()[1]
        except BaseException:
            await self.close()
            raise

    async def close(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()
        # Do not execute new commands after owner shutdown. Already executed ledger entries are historical.
        for task in tuple(self.tasks):
            task.cancel()
        if self.tasks:
            await asyncio.gather(*tuple(self.tasks), return_exceptions=True)
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
        while not self.queue.empty():
            _, future = self.queue.get_nowait()
            if not future.done():
                future.cancel()
            self.queue.task_done()


@contextlib.asynccontextmanager
async def managed_gateway(observer, workspace=None):
    """Opt-in only for the managed supervisor; legacy acceptance launchers unchanged."""
    access = os.environ.get("REFLUX_D1_ACCESS")
    if not access:
        yield
        return
    path = Path(access)
    config = json.loads(path.read_text(encoding="utf-8"))
    endpoint = path.with_name("d1-endpoint.json")
    control = None
    maintenance = None
    policy_path = os.environ.get("REFLUX_D2_POLICY")
    if policy_path:
        from core.safety.executor import Controller

        if workspace is None:
            raise RuntimeError("D2 requires owner workspace")
        policy_file = Path(policy_path)
        if policy_file.stat().st_size > 65536:
            raise ValueError("D2 policy exceeds bound")
        control = Controller(
            workspace, observer, json.loads(policy_file.read_text(encoding="utf-8"))
        )
    gateway = Gateway(
        control.context if control is not None else lambda: observed_context(observer),
        config["token"],
        control=control,
    )
    port = await gateway.start()

    async def maintain():
        while True:
            try:
                control.maintain()
            except Exception as exc:
                control.fail_closed(exc)
            await asyncio.sleep(0.15)

    try:
        if control is not None:
            maintenance = asyncio.create_task(maintain())
        tmp = endpoint.with_suffix(".tmp")
        tmp.write_text(json.dumps({"port": port}), encoding="utf-8")
        tmp.replace(endpoint)
        yield control
    finally:
        try:
            endpoint.unlink(missing_ok=True)
        finally:
            if maintenance is not None:
                maintenance.cancel()
                await asyncio.gather(maintenance, return_exceptions=True)
            await gateway.close()
