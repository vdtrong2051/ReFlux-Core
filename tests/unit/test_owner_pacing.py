import asyncio
import time
import unittest
from scripts.owner_pacing import receive_timeout, receive_control, advance_deadline


class QueueSocket:
    def __init__(self):
        self.q = asyncio.Queue()

    async def recv(self):
        return await self.q.get()


class OwnerPacing(unittest.IsolatedAsyncioTestCase):
    async def test_old_zero_timeout_starves_ready_control(self):
        w = QueueSocket()
        w.q.put_nowait("stop")
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(w.recv(), 0)
        self.assertEqual(await receive_control(w, time.monotonic() - 10, True), "stop")

    async def test_overdue_pause_resume_stop_receive(self):
        w = QueueSocket()
        for command in ("pause", "resume", "stop"):
            w.q.put_nowait(command)
            self.assertEqual(await receive_control(w, time.monotonic() - 1, True), command)

    async def test_no_command_allows_step(self):
        with self.assertRaises(TimeoutError):
            await receive_control(QueueSocket(), time.monotonic() - 1, True)

    def test_normal_and_paused_deadline(self):
        self.assertAlmostEqual(receive_timeout(10.1, 10, True), 0.1)
        self.assertEqual(receive_timeout(10, 99, False), 0.25)
        self.assertGreater(receive_timeout(10, 99, True), 0)
        self.assertAlmostEqual(advance_deadline(10, 10.04), 10.1)

    def test_overload_does_not_accumulate_wall_debt(self):
        deadline = 0.0
        for i in range(1, 101):
            now = i * 0.2
            deadline = advance_deadline(deadline, now)
            self.assertAlmostEqual(deadline, now)
            self.assertGreater(receive_timeout(deadline, now, True), 0)


if __name__ == "__main__":
    unittest.main()
