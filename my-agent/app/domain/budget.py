"""One counter of model requests per visit, shared by the planner and the reviewer."""

from __future__ import annotations

import threading

ALLOWANCE_MESSAGE = (
    "This visit has used its allowance of model requests. Your progress so far is saved; "
    "come back in a new visit to continue."
)


class BudgetExhausted(RuntimeError):
    """No model requests left in this visit."""


class Budget:
    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0
        self._lock = threading.Lock()

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    def spend(self) -> None:
        with self._lock:
            if self.used >= self.limit:
                raise BudgetExhausted(ALLOWANCE_MESSAGE)
            self.used += 1
