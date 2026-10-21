"""Event log for the Trace view: model requests, tool calls, review rounds,
validation failures and rule decisions. It is the only place the reviewer appears."""

from __future__ import annotations

import threading
from collections import deque
from datetime import UTC, datetime
from typing import Any

MAX_EVENTS = 3000


class Trace:
    def __init__(self, max_events: int = MAX_EVENTS):
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._seq = 0
        self._lock = threading.Lock()

    def record(self, kind: str, *, project_id: str | None = None, **data: Any) -> int:
        with self._lock:
            self._seq += 1
            self._events.append(
                {"seq": self._seq, "at": datetime.now(UTC).isoformat(), "kind": kind, "project_id": project_id, **data}
            )
            return self._seq

    def since(self, seq: int = 0, project_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            return [
                e for e in self._events
                if e["seq"] > seq and (project_id is None or e["project_id"] in (None, project_id))
            ]

    def kinds(self, project_id: str | None = None) -> list[str]:
        return [e["kind"] for e in self.since(0, project_id)]

    @property
    def last_seq(self) -> int:
        return self._seq
