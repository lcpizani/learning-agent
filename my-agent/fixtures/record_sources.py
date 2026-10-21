"""Record the source API fixtures once from the live public endpoints.

Free: OpenAlex, Open Library and Wikipedia need no key and no model is called.
Run from my-agent/:  uv run --locked python fixtures/record_sources.py [group ...]
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import load_settings  # noqa: E402
from app.schemas import Project  # noqa: E402
from app.tools.http import RECORDINGS_DIR, recording_key  # noqa: E402
from app.tools.registry import ToolBox  # noqa: E402

GROUPS: dict[str, list[tuple[str, dict]]] = {
    "rl": [
        ("search_papers", {"query": "reinforcement learning", "limit": 10}),
        ("search_papers", {"query": "reinforcement learning survey", "limit": 5}),
        ("search_papers", {"query": "policy gradient methods", "limit": 5}),
        ("search_papers", {"query": "deep q-network", "limit": 5}),
        ("search_papers", {"query": "reinforcement learning", "from_date": "2026-09-01", "limit": 5}),
        ("search_books", {"query": "reinforcement learning", "limit": 5}),
        ("read_book", {"item_id": "openlibrary:/works/OL19899345W"}),
        ("read_book", {"item_id": "openlibrary:/works/OL25779058W"}),
        ("search_wikipedia", {"query": "reinforcement learning", "limit": 3}),
        ("read_wikipedia", {"title": "Reinforcement learning"}),
        ("read_wikipedia", {"title": "Markov decision process"}),
        ("read_wikipedia", {"title": "Q-learning"}),
        ("read_paper", {"item_id": "openalex:W3162146087"}),
    ],
    "neuroscience": [
        ("search_papers", {"query": "computational neuroscience", "limit": 5}),
        ("search_books", {"query": "computational neuroscience", "limit": 5}),
        ("search_wikipedia", {"query": "computational neuroscience", "limit": 3}),
        ("read_wikipedia", {"title": "Computational neuroscience"}),
    ],
    "niche": [
        ("search_papers", {"query": "medieval icelandic falconry manuscripts", "limit": 5}),
        ("search_books", {"query": "medieval icelandic falconry manuscripts", "limit": 5}),
        ("search_wikipedia", {"query": "medieval icelandic falconry manuscripts", "limit": 3}),
        ("search_papers", {"query": "medieval falconry", "limit": 5}),
        ("search_books", {"query": "medieval falconry", "limit": 5}),
        ("search_wikipedia", {"query": "medieval falconry", "limit": 3}),
        ("read_wikipedia", {"title": "Falconry"}),
    ],
    "radar": [
        ("search_papers", {"query": f"Reinforcement learning {topic}", "from_date": "2026-09-01", "limit": 3})
        for topic in ("Foundations", "Value-based methods", "Policy gradient methods", "Reading RL research critically")
    ],
    "edge-cases": [
        ("read_wikipedia", {"title": "Mercury"}),
        ("read_book", {"item_id": "openlibrary:/works/OL15626917W"}),
    ],
}


class Recorder(httpx.BaseTransport):
    def __init__(self) -> None:
        self.inner = httpx.HTTPTransport()
        self.entries: list[dict] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self.inner.handle_request(request)
        response.read()
        entry = {"key": recording_key(request.method, str(request.url)), "url": str(request.url).split("&mailto=")[0],
                 "status": response.status_code}
        if "location" in response.headers:
            entry["location"] = response.headers["location"]
        try:
            entry["body"] = response.json()
        except ValueError:
            entry["body"] = None
        self.entries.append(entry)
        return response


def record(group: str, calls: list[tuple[str, dict]], extra_reads: list[tuple[str, dict]]) -> list[dict]:
    settings = load_settings({"LEARNING_AGENT_MODE": "development", "WORKSHOP_DEVELOPMENT_URL": "https://unused.invalid",
                              "WORKSHOP_DEVELOPMENT_TOKEN": "unused"})
    recorder = Recorder()
    http = httpx.Client(timeout=15, follow_redirects=True, transport=recorder,
                        headers={"User-Agent": settings.user_agent, "Accept": "application/json"})
    project = Project(id="recording", title=group, last_learner_activity_at=datetime.now(UTC), created_at=datetime.now(UTC))
    box = ToolBox(settings, project, http=http)
    observations = []
    for name, args in calls + extra_reads:
        observation = json.loads(box.call(name, args))
        observations.append(observation)
        print(f"{group}: {name}({args}) -> {'ERROR ' + observation['error'] if 'error' in observation else 'ok'}")
    return recorder.entries, observations


def main() -> None:
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    only = set(sys.argv[1:])
    for group, calls in GROUPS.items():
        if only and group not in only:
            continue
        extra: list[tuple[str, dict]] = []
        if group == "rl":
            # Read the top three papers from the main search, as the planner would.
            entries, observations = record(group, calls[:1], [])
            top = [r["item_id"] for r in observations[0]["results"][:3]]
            extra = [("read_paper", {"item_id": i}) for i in top]
        entries, _ = record(group, calls, extra)
        unique = {e["key"]: e for e in entries}
        (RECORDINGS_DIR / f"{group}.json").write_text(json.dumps({
            "label": "Recorded from the live public API (no model calls); replayed in the scripted fixture.",
            "recorded_on": date.today().isoformat(),
            "recordings": list(unique.values()),
        }, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
