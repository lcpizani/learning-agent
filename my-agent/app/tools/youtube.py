"""YouTube lectures and talks: search_videos and read_video (YouTube Data API v3).

Optional: the tools exist only when a key is available: the visitor's own key,
sent with each request in the X-YouTube-Key header, or the server's
YOUTUBE_API_KEY (or in the scripted fixture). A search costs 100 quota units and
a read costs 1, out of a free 10,000 a day. The key goes only into the request;
it is never stored or traced, and recordings drop it.

Titles and descriptions in search snippets are HTML-escaped; video lengths are
ISO 8601 durations (PT1H2M3S); statistics are strings and may be hidden.

Every video gets a quality score from 0 to 100 (see assess_video), so a good
video from an ordinary channel can win over a weak one from a university. A
search fetches the length and statistics of its hits in one extra request
(1 quota unit), so results can be judged without reading each one.
"""

from __future__ import annotations

import html
import re
from contextvars import ContextVar
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from app.schemas import SourceItem
from app.tools.http import SourceError, get_json

BASE = "https://www.googleapis.com/youtube/v3"
KEY_HEADER = "X-YouTube-Key"
KEY_SHAPE = re.compile(r"[A-Za-z0-9_-]{20,100}")
# The visitor's key for the current request only; main.py sets it from KEY_HEADER and resets it after.
VISITOR_KEY: ContextVar[str] = ContextVar("youtube_visitor_key", default="")
# At most 20 videos per search, for now (see docs/decisions.md). A search costs
# 100 quota units whatever its size, and the API allows up to 50.
MAX_RESULTS = 20
DESCRIPTION_LIMIT = 1500
SNIPPET_LIMIT = 120
STATS_PARTS = "contentDetails,statistics"
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")

# University and course channels whose lectures are a safe default for foundations.
TRUSTED_CHANNELS = {
    "UCEBb1b_L6zDS3xTUrIALZOw": "MIT OpenCourseWare",
    "UC4EY_qnSeAP1xGsh61eOoJA": "Yale Courses",
    "UCBa5G_ESCn8Yd4vw5U-gIcg": "Stanford Online",
    "UC4a-Gbdw7vOaccHmFo40b9g": "Khan Academy",
}


# Titles that sell instead of teach: money promises, get-rich claims, shouting.
CLICKBAIT = re.compile(
    r"\$\s?\d|\b(get rich|passive income|make money|per (day|month)|a month|guaranteed|secret|signals?|"
    r"you won'?t believe|shocking|copy my)\b|!!|\?!",
    re.IGNORECASE,
)


def _is_clickbait(title: str) -> bool:
    letters = [c for c in title if c.isalpha()]
    shouting = len(letters) >= 12 and sum(c.isupper() for c in letters) / len(letters) > 0.7
    return shouting or bool(CLICKBAIT.search(title))


def assess_video(*, title: str, trusted: bool, published: str | None, views: int | None = None,
                 likes: int | None = None, minutes: int | None = None, captions: bool | None = None,
                 today: datetime | None = None) -> dict[str, Any]:
    """A 0-100 quality score with the reasons, from signals any channel can earn.

    Audience approval (likes per view) and reach for its age carry the most weight,
    then a length that can teach in a session, captions, and a known university
    channel as a bonus, never a requirement. A clickbait title costs the most.
    Hidden statistics are neutral. Ratings: 70+ strong, 45-69 good, below 45 weak.
    """
    score, notes = 50, []
    if likes is not None and views:
        ratio = likes / views
        # Real teaching videos sit around 0.5-2% likes per view; long documentaries at the low end.
        if ratio >= 0.03:
            score, note = score + 20, "liked a lot"
        elif ratio >= 0.015:
            score, note = score + 12, "well liked"
        elif ratio >= 0.005:
            score, note = score + 4, "liked"
        else:
            score, note = score - 10, "few likes"
        notes.append(f"{note} ({ratio:.1%} of viewers)")
    if views is not None:
        now = today or datetime.now().astimezone()
        start = datetime.fromisoformat(published).replace(tzinfo=now.tzinfo) if published else None
        years = max((now - start).days / 365, 0.25) if start else 1.0
        per_year = views / years
        if per_year >= 50_000:
            score += 10
            notes.append(f"popular ({views:,} views)")
        elif per_year >= 5_000:
            score += 5
            notes.append(f"{views:,} views")
        elif per_year < 500:
            score -= 10
            notes.append(f"barely watched ({views:,} views)")
    if minutes is not None:
        if minutes < 4:
            score -= 20
            notes.append(f"{minutes} min, too short to teach")
        elif minutes < 8:
            score -= 5
            notes.append(f"{minutes} min, short")
        elif minutes <= 120:
            score += 10
            notes.append(f"{minutes} min")
        else:
            notes.append(f"{minutes} min, split it across sessions")
    if captions:
        score += 5
        notes.append("captions")
    if trusted:
        score += 10
        notes.append("university or course channel")
    if _is_clickbait(title):
        score -= 30
        notes.append("clickbait title")
    score = max(0, min(100, score))
    rating = "strong" if score >= 70 else "good" if score >= 45 else "weak"
    return {"score": score, "rating": rating, "why": "; ".join(notes) or "no statistics"}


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


def visitor_key(header: str | None) -> str:
    """The key from the request header, or "" when it is missing or not shaped like a key."""
    value = (header or "").strip()
    return value if KEY_SHAPE.fullmatch(value) else ""


def check_key(client: httpx.Client, key: str) -> str | None:
    """None when the key can use the YouTube Data API, otherwise why not. One request, 1 quota unit."""
    try:
        response = client.get(f"{BASE}/videos", params=_params(key, part="id", id="dQw4w9WgXcQ"))
    except httpx.HTTPError:
        return "YouTube didn't answer. Try again in a minute."
    if response.status_code == 200:
        return None
    if response.status_code == 400:
        return "YouTube didn't accept this key. Check that you copied all of it."
    if response.status_code == 403:
        return ("YouTube refused this key. In Google Cloud, enable the YouTube Data API v3 for the key's project "
                "and check the key's restrictions and quota.")
    return f"YouTube answered HTTP {response.status_code}. Try again later."


def _params(key: str, **values: Any) -> dict[str, Any]:
    return {**values, "key": key} if key else values


def _stats(client: httpx.Client, key: str, ids: list[str]) -> dict[str, dict]:
    """Length and statistics for a page of hits in one request. Missing stats leave the score neutral."""
    if not ids:
        return {}
    try:
        body = get_json(client, "YouTube", f"{BASE}/videos", _params(key, part=STATS_PARTS, id=",".join(ids)))
    except SourceError:
        return {}
    return {v["id"]: v for v in body.get("items") or [] if isinstance(v.get("id"), str)}


def search_videos(client: httpx.Client, key: str, query: str, limit: int) -> tuple[list[dict], list[SourceItem]]:
    body = get_json(client, "YouTube", f"{BASE}/search",
                    _params(key, part="snippet", type="video", q=query, maxResults=limit))
    hits = [h for h in (body.get("items") or [])[:limit] if (h.get("id") or {}).get("videoId")]
    stats = _stats(client, key, [h["id"]["videoId"] for h in hits])
    results, items = [], []
    now = datetime.now().astimezone()
    for hit in hits:
        vid = hit["id"]["videoId"]
        snippet = hit.get("snippet") or {}
        channel = html.unescape(snippet.get("channelTitle") or "")
        description = html.unescape(snippet.get("description") or "")
        title = html.unescape(snippet.get("title") or "") or "(untitled)"
        trusted = snippet.get("channelId") in TRUSTED_CHANNELS
        extra = stats.get(vid) or {}
        numbers = extra.get("statistics") or {}
        minutes = duration_minutes((extra.get("contentDetails") or {}).get("duration"))
        views, likes = _count(numbers.get("viewCount")), _count(numbers.get("likeCount"))
        captions = (extra.get("contentDetails") or {}).get("caption") == "true" if extra else None
        quality = assess_video(title=title, trusted=trusted, published=_date(snippet.get("publishedAt")), views=views,
                               likes=likes, minutes=minutes, captions=captions, today=now)
        entry = {
            "item_id": item_id(vid),
            "title": title,
            "channel": channel or None,
            "published": _date(snippet.get("publishedAt")),
            "trusted_channel": trusted,
            "duration_minutes": minutes,
            "views": views,
            "likes": likes,
            "quality": quality,
            "description": description[:SNIPPET_LIMIT] or None,
        }
        results.append(entry)
        items.append(
            SourceItem(
                id=entry["item_id"], kind="video", title=title, authors=[channel] if channel else [],
                year=_year(snippet.get("publishedAt")), url=watch_url(vid), summary=description[:600],
                signals={"channel": entry["channel"], "trusted_channel": trusted, "duration_minutes": minutes,
                         "views": views, "quality_score": quality["score"], "quality": quality["rating"],
                         "quality_why": quality["why"]},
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
    trusted = snippet.get("channelId") in TRUSTED_CHANNELS
    minutes = duration_minutes(details.get("duration"))
    views, likes = _count(stats.get("viewCount")), _count(stats.get("likeCount"))
    quality = assess_video(title=snippet.get("title") or "", trusted=trusted, published=_date(snippet.get("publishedAt")),
                           views=views, likes=likes, minutes=minutes, captions=details.get("caption") == "true")
    result = {
        "item_id": item_id(vid),
        "title": snippet.get("title"),
        "channel": channel,
        "trusted_channel": trusted,
        "published": _date(snippet.get("publishedAt")),
        "duration_minutes": minutes,
        "captions": details.get("caption") == "true",
        "views": views,
        "likes": likes,
        "quality": quality,
        "description": description[:DESCRIPTION_LIMIT] or None,
    }
    item = SourceItem(
        id=result["item_id"], kind="video", title=result["title"] or "(untitled)", authors=[channel] if channel else [],
        year=_year(snippet.get("publishedAt")), url=watch_url(vid), summary=description[:600],
        signals={"channel": channel, "trusted_channel": result["trusted_channel"],
                 "duration_minutes": minutes, "views": views, "quality_score": quality["score"],
                 "quality": quality["rating"], "quality_why": quality["why"]},
        fetched_at=datetime.now().astimezone(),
    )
    return result, item
