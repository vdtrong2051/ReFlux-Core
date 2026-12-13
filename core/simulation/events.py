"""Bounded run-scoped event stream. Slow consumers resync from a full snapshot."""

from collections import deque
from shared.contracts.session_v1 import json_copy


class EventBus:
    def __init__(self, capacity: int = 128):
        if capacity < 1:
            raise ValueError("capacity")
        self._rows = deque(maxlen=capacity)
        self.run_id = None
        self.seq = 0

    def bind(self, run_id: str | None) -> None:
        if self.run_id != run_id:
            self._rows.clear()
            self.run_id = run_id

    def publish(self, kind: str, tick: int, payload: dict) -> dict:
        self.seq += 1
        row = dict(
            schema_version=1,
            run_id=self.run_id,
            seq=self.seq,
            kind=kind,
            tick=tick,
            payload=json_copy(payload),
        )
        self._rows.append(row)
        return json_copy(row)

    def after(self, seq: int) -> list[dict]:
        return [json_copy(row) for row in self._rows if row["seq"] > seq]
