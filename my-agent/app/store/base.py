"""Record storage: one JSON value per key ("learner", "project-<id>").

Writes take a change function, not a value, so a conflicting write can be
reapplied to the fresh value instead of overwriting someone else's change.
"""

from __future__ import annotations

import copy
import json
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

Value = dict[str, Any]
Change = Callable[[Value | None], Value]


class StorageError(RuntimeError):
    """Storage refused a read or write."""


class StorageFull(StorageError):
    """The write would exceed the visitor storage allowance."""


def encoded_size(value: Value) -> int:
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


class RecordStore(ABC):
    def __init__(self, limit_bytes: int | None = None):
        self.limit_bytes = limit_bytes

    @abstractmethod
    def load(self, key: str) -> Value | None:
        """The stored value, or None when the key does not exist yet."""

    @abstractmethod
    def update(self, key: str, change: Change) -> Value:
        """Apply change to the current value (None if absent) and store the result."""

    @abstractmethod
    def total_bytes(self, *, excluding: str | None = None) -> int:
        """Bytes used by every stored key, optionally leaving one out."""

    def save(self, key: str, value: Value) -> Value:
        return self.update(key, lambda _current: copy.deepcopy(value))

    def check_size(self, key: str, value: Value) -> None:
        if self.limit_bytes is None:
            return
        total = self.total_bytes(excluding=key) + encoded_size(value)
        if total > self.limit_bytes:
            raise StorageFull(
                f"Saving {key} would use {total} bytes of the {self.limit_bytes}-byte visitor storage."
            )
