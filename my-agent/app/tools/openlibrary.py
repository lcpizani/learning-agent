"""Open Library books: search_books and read_book.

Descriptions are sometimes a string and sometimes {type, value}. Tables of
contents are rare and ratings are often missing, so both are optional.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx

from app.schemas import SourceItem
from app.tools.http import SourceError, get_json

BASE = "https://openlibrary.org"
SEARCH_FIELDS = "key,title,author_name,first_publish_year,edition_count,subject,ratings_average,ratings_count,publisher"
DESCRIPTION_LIMIT = 1500


def work_key(value: str) -> str:
    """openlibrary:/works/OL123W, /works/OL123W or OL123W -> OL123W"""
    return value.removeprefix("openlibrary:").rstrip("/").rsplit("/", 1)[-1]


def item_id(key: str) -> str:
    return f"openlibrary:/works/{work_key(key)}"


def text_of(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("value") or "")
    return str(value or "")


def search_books(client: httpx.Client, query: str, limit: int) -> tuple[list[dict], list[SourceItem]]:
    body = get_json(client, "Open Library", f"{BASE}/search.json", {"q": query, "limit": limit, "fields": SEARCH_FIELDS})
    results, items = [], []
    now = datetime.now().astimezone()
    for doc in (body.get("docs") or [])[:limit]:
        if not str(doc.get("key", "")).startswith("/works/"):
            continue
        entry = {
            "item_id": item_id(doc["key"]),
            "title": doc.get("title") or "(untitled)",
            "authors": (doc.get("author_name") or [])[:3],
            "first_year": doc.get("first_publish_year"),
            "editions": doc.get("edition_count"),
            "subjects": (doc.get("subject") or [])[:5],
            "publishers": (doc.get("publisher") or [])[:3],
        }
        if doc.get("ratings_count"):
            entry["ratings"] = {"average": round(doc.get("ratings_average") or 0, 2), "count": doc["ratings_count"]}
        results.append(entry)
        items.append(
            SourceItem(
                id=entry["item_id"], kind="book", title=entry["title"], authors=entry["authors"], year=entry["first_year"],
                url=f"{BASE}/works/{work_key(doc['key'])}",
                signals={"editions": entry["editions"], "publisher": entry["publishers"][:1], "ratings": entry.get("ratings")},
                fetched_at=now,
            )
        )
    return results, items


def _work(client: httpx.Client, key: str) -> dict[str, Any]:
    work = get_json(client, "Open Library", f"{BASE}/works/{key}.json")
    hops = 0
    while work.get("type", {}).get("key") == "/type/redirect" and hops < 3:
        key = work_key(work.get("location", ""))
        if not key:
            raise SourceError("Open Library", "redirect without a location")
        work = get_json(client, "Open Library", f"{BASE}/works/{key}.json")
        hops += 1
    return work


def read_book(client: httpx.Client, book_id: str) -> tuple[dict, SourceItem]:
    work = _work(client, work_key(book_id))
    key = work_key(work.get("key", book_id))
    editions = get_json(client, "Open Library", f"{BASE}/works/{key}/editions.json", {"limit": 5})
    toc: list[str] = []
    for edition in editions.get("entries") or []:
        entries = [
            text_of(e.get("title") if isinstance(e, dict) else e).strip()
            for e in edition.get("table_of_contents") or []
        ]
        entries = [e for e in entries if e]
        if entries:
            toc = entries[:40]
            break
    description = text_of(work.get("description")).strip()
    result = {
        "item_id": item_id(key),
        "title": work.get("title"),
        "description": description[:DESCRIPTION_LIMIT] or None,
        "subjects": (work.get("subjects") or [])[:10],
        "table_of_contents": toc or None,
        "editions_checked": len(editions.get("entries") or []),
    }
    item = SourceItem(
        id=result["item_id"], kind="book", title=result["title"] or "(untitled)", url=f"{BASE}/works/{key}",
        summary=description[:600], fetched_at=datetime.now().astimezone(),
    )
    return result, item
