"""Local record storage in SQLite under LOCAL_DATA_DIR (fixture and development modes)."""

from __future__ import annotations

import copy
import json
import sqlite3
import threading
from pathlib import Path

from app.store.base import Change, RecordStore, Value, encoded_size


class SqliteStore(RecordStore):
    def __init__(self, path: Path, limit_bytes: int | None = None):
        super().__init__(limit_bytes)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS objects (key TEXT PRIMARY KEY, value TEXT NOT NULL, etag INTEGER NOT NULL)"
        )

    def load(self, key: str) -> Value | None:
        with self._lock:
            row = self._db.execute("SELECT value FROM objects WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def update(self, key: str, change: Change) -> Value:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute("SELECT value, etag FROM objects WHERE key = ?", (key,)).fetchone()
                current = json.loads(row[0]) if row else None
                new = change(copy.deepcopy(current))
                self._check_size_locked(key, new)
                self._db.execute(
                    "INSERT INTO objects (key, value, etag) VALUES (?, ?, 1) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, etag = objects.etag + 1",
                    (key, json.dumps(new, separators=(",", ":"), ensure_ascii=False)),
                )
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return new

    def _check_size_locked(self, key: str, value: Value) -> None:
        if self.limit_bytes is None:
            return
        self.check_size(key, value)

    def total_bytes(self, *, excluding: str | None = None) -> int:
        rows = self._db.execute("SELECT key, value FROM objects").fetchall()
        return sum(len(v.encode()) for k, v in rows if k != excluding)

    def keys(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._db.execute("SELECT key FROM objects ORDER BY key")]


def value_size(value: Value) -> int:
    return encoded_size(value)
