"""Wikipedia articles: search_wikipedia and read_wikipedia.

Articles are long, so read_wikipedia returns the summary and the section
names, never the full text. Disambiguation pages are reported, not used.
"""

from __future__ import annotations

import html
import re
from datetime import datetime
from urllib.parse import quote

import httpx

from app.schemas import SourceItem
from app.tools.http import get_json

API = "https://en.wikipedia.org/w/api.php"
REST = "https://en.wikipedia.org/api/rest_v1/page/summary"
TAG = re.compile(r"<[^>]+>")


def item_id(title: str) -> str:
    return f"wikipedia:{title}"


def page_url(title: str) -> str:
    return f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"


def plain(snippet: str) -> str:
    return html.unescape(TAG.sub("", snippet or "")).strip()


def search_wikipedia(client: httpx.Client, query: str, limit: int) -> list[dict]:
    body = get_json(
        client, "Wikipedia", API,
        {"action": "query", "list": "search", "srsearch": query, "srlimit": limit, "format": "json"},
    )
    return [
        {"item_id": item_id(hit["title"]), "title": hit["title"], "snippet": plain(hit.get("snippet", "")), "words": hit.get("wordcount")}
        for hit in ((body.get("query") or {}).get("search") or [])[:limit]
    ]


def read_wikipedia(client: httpx.Client, title: str) -> tuple[dict, SourceItem | None]:
    title = title.removeprefix("wikipedia:").strip()
    summary = get_json(client, "Wikipedia", f"{REST}/{quote(title.replace(' ', '_'), safe='')}")
    canonical = (summary.get("titles") or {}).get("normalized") or summary.get("title") or title
    if summary.get("type") == "disambiguation":
        return {
            "item_id": item_id(canonical),
            "title": canonical,
            "type": "disambiguation",
            "note": "This is a disambiguation page, not an article. Search for a more specific title; do not cite it.",
        }, None
    sections_body = get_json(
        client, "Wikipedia", API, {"action": "parse", "page": canonical, "prop": "sections", "format": "json"}
    )
    sections = [
        plain(s.get("line", "")) for s in ((sections_body.get("parse") or {}).get("sections") or []) if s.get("toclevel") == 1
    ]
    extract = summary.get("extract") or ""
    result = {
        "item_id": item_id(canonical),
        "title": canonical,
        "type": summary.get("type", "standard"),
        "description": summary.get("description"),
        "summary": extract,
        "sections": sections[:30],
        "substantial": len(sections) >= 3 and len(extract) >= 200,
    }
    item = SourceItem(
        id=result["item_id"], kind="article", title=canonical, url=page_url(canonical), summary=extract[:600],
        signals={"sections": len(sections), "stub": not result["substantial"]}, fetched_at=datetime.now().astimezone(),
    )
    return result, item
