"""HTTP for the source tools: 15-second timeouts, the Learning Agent user agent,
and, in fixture mode, recorded responses instead of the network."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx

from app.config import APP_ROOT, Settings

TIMEOUT = httpx.Timeout(15.0)
RECORDINGS_DIR = APP_ROOT / "fixtures" / "sources"
IGNORED_PARAMS = {"mailto", "key"}


class SourceError(RuntimeError):
    """A source could not answer; it becomes an error observation for the model."""

    def __init__(self, source: str, detail: str):
        super().__init__(f"{source} is unavailable right now ({detail}).")
        self.source = source


DATED_FILTER = re.compile(r"from_publication_date:\d{4}-\d{2}-\d{2}")


def recording_key(method: str, url: str) -> str:
    """A stable key for a request: method, host, path and sorted query, without mailto or an API key.

    Dated radar searches replay one recording whatever the simulated date is.
    """
    parts = urlsplit(url)
    query = sorted(
        (k, DATED_FILTER.sub("from_publication_date:*", v))
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k not in IGNORED_PARAMS
    )
    return f"{method} {parts.netloc}{parts.path}?{urlencode(query)}"


class RecordedTransport(httpx.BaseTransport):
    """Answers from fixtures/sources/*.json; unknown requests fail like a missing source."""

    def __init__(self, directory: Path = RECORDINGS_DIR, down: set[str] | None = None):
        self.recordings: dict[str, dict[str, Any]] = {}
        self.down = down or set()
        for path in sorted(directory.glob("*.json")):
            for entry in json.loads(path.read_text())["recordings"]:
                self.recordings[entry["key"]] = entry
        self.requests: list[str] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        key = recording_key(request.method, str(request.url))
        self.requests.append(key)
        if request.url.host in self.down:
            raise httpx.ConnectTimeout("scripted outage", request=request)
        entry = self.recordings.get(key)
        if entry is None:
            return httpx.Response(
                503, json={"error": "No recorded response for this request (scripted fixture)."}, request=request
            )
        headers = {"content-type": "application/json"}
        if entry.get("location"):
            headers["location"] = entry["location"]
        return httpx.Response(entry["status"], json=entry["body"], headers=headers, request=request)


def source_client(settings: Settings, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    if transport is None and settings.scripted:
        transport = RecordedTransport()
    return httpx.Client(
        timeout=TIMEOUT,
        headers={"User-Agent": settings.user_agent, "Accept": "application/json"},
        follow_redirects=True,
        transport=transport,
    )


def get_json(client: httpx.Client, source: str, url: str, params: dict[str, Any] | None = None) -> Any:
    try:
        response = client.get(url, params=params)
    except httpx.TimeoutException:
        raise SourceError(source, "timed out") from None
    except httpx.HTTPError as error:
        raise SourceError(source, type(error).__name__) from None
    if response.status_code == 404:
        raise SourceError(source, "not found")
    if response.status_code == 503 and "scripted fixture" in response.text:
        raise SourceError(source, "no recorded response in the scripted fixture")
    if response.status_code == 429:
        raise SourceError(source, "rate limited")
    if response.status_code >= 400:
        raise SourceError(source, f"HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError:
        raise SourceError(source, "returned something that is not JSON") from None
