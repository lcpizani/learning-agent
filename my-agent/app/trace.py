"""Event log for the Trace view: model requests, tool calls, review rounds,
validation failures and rule decisions. It is the only place the reviewer appears.

Locally every event is also printed as one readable line in the server terminal
and appended in full to a JSON Lines file, so a failed run can be read afterwards.
"""

from __future__ import annotations

import json
import sys
import threading
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

MAX_EVENTS = 3000
QUIET_KINDS = {"model_request"}  # printed only as part of the matching response line


class Trace:
    def __init__(self, max_events: int = MAX_EVENTS, *, log_path: Path | None = None,
                 echo: TextIO | None = None, echo_content: bool = True):
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._seq = 0
        self._lock = threading.Lock()
        self.log_path = log_path
        self.echo = echo
        self.echo_content = echo_content
        if log_path:
            log_path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, kind: str, *, project_id: str | None = None, **data: Any) -> int:
        with self._lock:
            self._seq += 1
            event = {"seq": self._seq, "at": datetime.now(UTC).isoformat(), "kind": kind, "project_id": project_id, **data}
            self._events.append(event)
            self._write(event)
            return self._seq

    def _write(self, event: dict[str, Any]) -> None:
        try:
            if self.log_path:
                with self.log_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(event, default=str) + "\n")
            if self.echo and event["kind"] not in QUIET_KINDS:
                print(console_line(event, content=self.echo_content), file=self.echo, flush=True)
        except OSError:
            pass  # logging never breaks a run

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


def _short(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _tokens(event: dict[str, Any]) -> str:
    usage = event.get("usage") or {}
    if not usage:
        return ""
    return f" · {usage.get('input_tokens', '?')} in / {usage.get('output_tokens', '?')} out tokens"


def console_line(event: dict[str, Any], *, content: bool = True) -> str:
    """One readable line (plus an indented detail line when something went wrong)."""
    at = event["at"][11:19]
    kind = event["kind"]
    where = f"[{event['project_id']}] " if event.get("project_id") else ""
    who = " ".join(str(event[k]) for k in ("role", "purpose") if event.get(k))
    if kind == "model_response":
        attempt = f" try {event['attempt']}" if event.get("attempt") else ""
        finish = f" · finish={event['finish_reason']}" if event.get("finish_reason") else ""
        errors = event.get("errors") or []
        if errors:
            line = f"{at} ✗ {where}{who}{attempt}: {_short(errors[0], 200)}{finish}{_tokens(event)}"
            if content and event.get("content"):
                line += f"\n           model replied with text instead: {_short(event['content'], 400)}"
            if event.get("invalid_tool_calls"):
                line += f"\n           unreadable tool call: {_short(event['invalid_tool_calls'], 400)}"
            return line
        calls = event.get("tool_calls")
        made = f" → {', '.join(c['name'] for c in calls)}" if calls else ""
        return f"{at} ✓ {where}{who}{attempt}{made}{finish}{_tokens(event)}"
    if kind == "model_error":
        return f"{at} ✗ {where}model request failed for {event.get('purpose')}: {_short(event.get('error', ''), 600)}"
    if kind == "run_failed":
        return f"{at} ✗✗ {where}{event.get('purpose')} stopped: {_short(event.get('error', ''), 600)}"
    if kind == "tool_call":
        mark = "✗" if event.get("error") else "·"
        detail = f" → {_short(event.get('result', ''), 200)}" if event.get("error") else ""
        return f"{at} {mark} {where}tool {event.get('tool')}({_short(event.get('args', {}), 120)}){detail}"
    extras = {k: v for k, v in event.items() if k not in {"seq", "at", "kind", "project_id", "messages", "scripted"}}
    return f"{at} · {where}{kind} {_short(extras, 200) if extras else ''}".rstrip()
