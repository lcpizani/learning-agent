"""Hosted record storage in broker visitor objects.

GET returns {"object": {"key", "schema", "value", "etag"}} or 404. PUT creates
with If-None-Match: * and updates with If-Match: <etag>. A 412 means someone
else wrote first: reload, reapply the change to the fresh value, write again.
"""

from __future__ import annotations

import copy
import time
from urllib.parse import quote

import httpx

from app.broker import STORAGE_SCHEMA, error_message
from app.store.base import Change, RecordStore, StorageError, Value, encoded_size

MAX_CONFLICT_RETRIES = 5
BUSY_WAITS = (0.5, 1, 2, 4, 8)  # seconds between tries while the hosted proxy is at its concurrency limit


def busy(response: httpx.Response) -> bool:
    """The platform refused for load, not for the request: safe to try again shortly."""
    return response.status_code in (429, 503) or "concurrency" in error_message(response).lower()


class BrokerStore(RecordStore):
    def __init__(self, http: httpx.Client, *, schema: str | None, limit_bytes: int | None):
        if schema != STORAGE_SCHEMA:
            raise StorageError(
                f"Bootstrap storage schema {schema!r} does not match the manifest's {STORAGE_SCHEMA!r}."
            )
        super().__init__(limit_bytes)
        self.http = http
        self._sizes: dict[str, int] = {}

    def _path(self, key: str) -> str:
        return f"/v1/storage/objects/{quote(key, safe='')}"

    def _send(self, method: str, key: str, **kwargs) -> httpx.Response:
        # A read, or a write guarded by If-Match / If-None-Match, so trying again never overwrites anything.
        for wait in (*BUSY_WAITS, None):
            response = self.http.request(method, self._path(key), **kwargs)
            if wait is None or not busy(response):
                return response
            time.sleep(wait)
        raise AssertionError("unreachable")

    def _get(self, key: str) -> tuple[Value | None, str | None]:
        response = self._send("GET", key)
        if response.status_code == 404:
            self._sizes.pop(key, None)
            return None, None
        if response.status_code != 200:
            raise StorageError(f"Reading {key} failed: {error_message(response)}")
        stored = response.json()["object"]
        value = stored["value"]
        self._sizes[key] = encoded_size(value)
        return value, stored["etag"]

    def load(self, key: str) -> Value | None:
        return self._get(key)[0]

    def update(self, key: str, change: Change) -> Value:
        for _attempt in range(MAX_CONFLICT_RETRIES):
            current, etag = self._get(key)
            new = change(copy.deepcopy(current))
            self.check_size(key, new)
            condition = {"If-Match": etag} if etag else {"If-None-Match": "*"}
            response = self._send("PUT", key, json={"schema": STORAGE_SCHEMA, "value": new}, headers=condition)
            if response.status_code == 412:
                continue  # Someone else wrote first; reapply to their value.
            if response.status_code not in (200, 201):
                raise StorageError(f"Writing {key} failed: {error_message(response)}")
            self._sizes[key] = encoded_size(new)
            return new
        raise StorageError(f"Writing {key} kept conflicting with other writes; nothing was overwritten.")

    def total_bytes(self, *, excluding: str | None = None) -> int:
        # Keys this process has read or written; the learner index names the rest.
        return sum(size for key, size in self._sizes.items() if key != excluding)
