"""Serialize calls and pacing through one dedicated owner thread."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import partial


class SessionService:
    def __init__(self, factory, *, live=True):
        self.factory = factory
        self.live = live
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="reflux-owner")
        self.kernel = None
        self.task = None
        self.lock = asyncio.Lock()
        self.error = None
        self.closed = False

    async def _run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.pool, partial(fn, *args))

    async def start(self):
        self.kernel = await self._run(self.factory)
        if self.live:
            self.task = asyncio.create_task(self._pace())

    async def call(self, method, *args):
        async with self.lock:
            if self.closed or self.kernel is None:
                raise RuntimeError("SERVICE_CLOSED")
            return await self._run(getattr(self.kernel, method), *args)

    async def swap_kernel(self, factory):
        """Atomically stop/close the active kernel and start a replacement on the same owner thread."""
        async with self.lock:
            if self.closed:
                raise RuntimeError("SERVICE_CLOSED")
            old = self.kernel
            self.kernel = None
            if old is not None:
                await self._run(old.close)
            self.error = None
            created = None
            try:
                created = await self._run(factory)
                self.factory = factory
                self.kernel = created
                return await self._run(self.kernel.session)
            except BaseException:
                if created is not None:
                    try:
                        await self._run(created.close)
                    except Exception:
                        pass
                self.kernel = None
                raise

    async def _cycle(self):
        session = self.kernel.session()
        if session["status"] == "RUNNING":
            session = self.kernel.advance()
        elif session["status"] == "PAUSED":
            self.kernel.maintain()
        return session

    async def _pace(self):
        while True:
            start = asyncio.get_running_loop().time()
            try:
                # Status and step are atomic on the owner; pause cannot race the next step.
                async with self.lock:

                    def cycle():
                        if self.kernel is None:
                            return {"status": "UNAVAILABLE", "step_ms": 100, "playback_rate": 1}
                        s = self.kernel.session()
                        if s["status"] == "RUNNING":
                            return self.kernel.advance()
                        if s["status"] == "PAUSED":
                            self.kernel.maintain()
                        return s

                    s = await self._run(cycle)
                delay = (
                    s["step_ms"] / 1000 / s["playback_rate"] if s["status"] == "RUNNING" else 0.1
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.error = str(exc)
                delay = 0.2
            await asyncio.sleep(max(0.001, delay - (asyncio.get_running_loop().time() - start)))

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        try:
            async with self.lock:
                self.closed = True
                if self.kernel:
                    await self._run(self.kernel.close)
        finally:
            self.pool.shutdown(wait=True, cancel_futures=True)
