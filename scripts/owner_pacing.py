"""Wall-clock pacing only; logical simulation ticks are never skipped."""
import asyncio
import time

# A positive receive window gives a queued control message a chance to run.
# asyncio.wait_for(coroutine, 0) cancels even a ready recv coroutine.
MIN_RECEIVE_S = 0.005
STEP_S = 0.1

def receive_timeout(deadline, now, running):
    return max(MIN_RECEIVE_S, deadline-now) if running else 0.25

async def receive_control(ws, deadline, running):
    return await asyncio.wait_for(ws.recv(), receive_timeout(deadline,time.monotonic(),running))

def advance_deadline(deadline, now):
    # Rebase overdue wall deadlines rather than accumulate catch-up debt.
    # The owner still calls controller.step() exactly once for each tick.
    return max(deadline+STEP_S, now)
