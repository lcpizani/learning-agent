"""YouTube lectures and talks: search_videos and read_video (YouTube Data API v3).

Optional: the tools exist only when YOUTUBE_API_KEY is set (or in the scripted
fixture). A search costs 100 quota units and a read costs 1, out of a free
10,000 a day. The key goes only into the request; recordings drop it.

Titles and descriptions in search snippets are HTML-escaped; video lengths are
ISO 8601 durations (PT1H2M3S); statistics are strings and may be hidden.
"""

from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from app.schemas import SourceItem
from app.tools.http import SourceError, get_json

BASE = "https://www.googleapis.com/youtube/v3"
# At most 20 videos per search, for now (see docs/decisions.md). A search costs
# 100 quota units whatever its size, and the API allows up to 50.
MAX_RESULTS = 20
DESCRIPTION_LIMIT = 1500
SNIPPET_LIMIT = 120
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")

# University and course channels whose lectures are a safe default for foundations.
TRUSTED_CHANNELS = {
    "UCEBb1b_L6zDS3xTUrIALZOw": "MIT OpenCourseWare",
    "UC4EY_qnSeAP1xGsh61eOoJA": "Yale Courses",
    "UCBa5G_ESCn8Yd4vw5U-gIcg": "Stanford Online",
    "UC4a-Gbdw7vOaccHmFo40b9g": "Khan Academy",
}


def video_id(value: str) -> str:
    """youtube:ID, ID, or a youtube.com / youtu.be link -> ID. Raises ValueError otherwise."""
    text = value.strip().removeprefix("youtube:")
    if "/" in text:
        parts = urlsplit(text if "://" in text else f"https://{text}")
        host = parts.netloc.lower().removeprefix("www.").removeprefix("m.")
        path = [p for p in parts.path.split("/") if p]
        if host == "youtu.be" and path:
            text = path[0]
        elif host in ("youtube.com", "youtube-nocookie.com"):
            if path[:1] == ["watch"]:
                text = (parse_qs(parts.query).get("v") or [""])[0]
            elif len(path) >= 2 and path[0] in ("embed", "shorts", "live"):
                text = path[1]
    if not VIDEO_ID.fullmatch(text):
        raise ValueError("not a YouTube video id; use an item_id returned by search_videos")
    return text


def item_id(vid: str) -> str:
    return f"youtube:{vid}"


def watch_url(vid: str) -> str:
    return f"https://www.youtube.com/watch?v={vid}"


def duration_minutes(value: str | None) -> int | None:
    match = DURATION.fullmatch(value or "")
    if not match or not any(match.groups()):
        return None
    days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
    return round((days * 86400 + hours * 3600 + minutes * 60 + seconds) / 60)


def _count(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _date(value: str | None) -> str | None:
    return value[:10] if value else None


def _year(value: str | None) -> int | None:
    return _count(value[:4]) if value else None


def _params(key: str, **values: Any) -> dict[str, Any]:
    return {**values, "key": key} if key else values


def search_videos(client: httpx.Client, key: str, query: str, limit: int) -> tuple[list[dict], list[SourceItem]]:
    body = get_json(client, "YouTube", f"{BASE}/search",
                    _params(key, part="snippet", type="video", q=query, maxResults=limit))
    results, items = [], []
    now = datetime.now().astimezone()
    for hit in (body.get("items") or [])[:limit]:
        vid = (hit.get("id") or {}).get("videoId")
        if not vid:
            continue
        snippet = hit.get("snippet") or {}
        channel = html.unescape(snippet.get("channelTitle") or "")
        description = html.unescape(snippet.get("description") or "")
        entry = {
            "item_id": item_id(vid),
            "title": html.unescape(snippet.get("title") or "") or "(untitled)",
            "channel": channel or None,
            "published": _date(snippet.get("publishedAt")),
            "trusted_channel": snippet.get("channelId") in TRUSTED_CHANNELS,
            "description": description[:SNIPPET_LIMIT] or None,
        }
        results.append(entry)
        items.append(
            SourceItem(
                id=entry["item_id"], kind="video", title=entry["title"], authors=[channel] if channel else [],
                year=_year(snippet.get("publishedAt")), url=watch_url(vid), summary=description[:600],
                signals={"channel": entry["channel"], "trusted_channel": entry["trusted_channel"]},
                fetched_at=now,
            )
        )
    return results, items


def read_video(client: httpx.Client, key: str, value: str) -> tuple[dict, SourceItem]:
    vid = video_id(value)
    body = get_json(client, "YouTube", f"{BASE}/videos",
                    _params(key, part="snippet,contentDetails,statistics", id=vid))
    found = body.get("items") or []
    if not found:
        raise SourceError("YouTube", "not found")
    video = found[0]
    snippet = video.get("snippet") or {}
    details = video.get("contentDetails") or {}
    stats = video.get("statistics") or {}
    channel = snippet.get("channelTitle") or None
    description = (snippet.get("description") or "").strip()
    result = {
        "item_id": item_id(vid),
        "title": snippet.get("title"),
        "channel": channel,
        "trusted_channel": snippet.get("channelId") in TRUSTED_CHANNELS,
        "published": _date(snippet.get("publishedAt")),
        "duration_minutes": duration_minutes(details.get("duration")),
        "captions": details.get("caption") == "true",
        "views": _count(stats.get("viewCount")),
        "likes": _count(stats.get("likeCount")),
        "description": description[:DESCRIPTION_LIMIT] or None,
    }
    item = SourceItem(
        id=result["item_id"], kind="video", title=result["title"] or "(untitled)", authors=[channel] if channel else [],
        year=_year(snippet.get("publishedAt")), url=watch_url(vid), summary=description[:600],
        signals={"channel": channel, "trusted_channel": result["trusted_channel"],
                 "duration_minutes": result["duration_minutes"], "views": result["views"]},
        fetched_at=datetime.now().astimezone(),
    )
    return result, item
