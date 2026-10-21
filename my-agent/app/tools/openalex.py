"""OpenAlex papers: search_papers and read_paper.

Never sort a keyword search by citations (it surfaces unrelated, heavily cited
work); use relevance order and judge citations afterwards.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import httpx

from app.schemas import SourceItem
from app.tools.http import get_json

BASE = "https://api.openalex.org"
SEARCH_FIELDS = "id,display_name,publication_year,cited_by_count,is_retracted,primary_location,authorships"
ABSTRACT_LIMIT = 2500


def short_id(openalex_id: str) -> str:
    return openalex_id.rstrip("/").rsplit("/", 1)[-1]


def item_id(openalex_id: str) -> str:
    return f"openalex:{short_id(openalex_id)}"


def venue(work: dict[str, Any]) -> str | None:
    location = work.get("primary_location") or {}
    return ((location.get("source") or {}).get("display_name")) or None


def authors(work: dict[str, Any], limit: int = 3) -> list[str]:
    names = [((a.get("author") or {}).get("display_name")) for a in work.get("authorships") or []]
    return [n for n in names if n][:limit]


def rebuild_abstract(index: dict[str, list[int]] | None) -> str:
    if not index:
        return ""
    positions = sorted((pos, word) for word, places in index.items() for pos in places)
    return " ".join(word for _, word in positions)


def search_papers(client: httpx.Client, mailto: str, query: str, from_date: date | None, limit: int) -> tuple[list[dict], list[SourceItem]]:
    params: dict[str, Any] = {"search": query, "per-page": limit, "select": SEARCH_FIELDS}
    if from_date:
        params["filter"] = f"from_publication_date:{from_date.isoformat()}"
    if mailto:
        params["mailto"] = mailto
    body = get_json(client, "OpenAlex", f"{BASE}/works", params)
    results, items = [], []
    now = datetime.now().astimezone()
    for work in (body.get("results") or [])[:limit]:
        entry = {
            "item_id": item_id(work["id"]),
            "title": work.get("display_name") or "(untitled)",
            "year": work.get("publication_year"),
            "citations": work.get("cited_by_count", 0),
            "venue": venue(work),
            "authors": authors(work),
            "retracted": bool(work.get("is_retracted")),
        }
        results.append(entry)
        items.append(
            SourceItem(
                id=entry["item_id"], kind="paper", title=entry["title"], authors=entry["authors"], year=entry["year"],
                url=f"https://openalex.org/{short_id(work['id'])}",
                signals={"citations": entry["citations"], "venue": entry["venue"], "retracted": entry["retracted"]},
                fetched_at=now,
            )
        )
    return results, items


def read_paper(client: httpx.Client, mailto: str, paper_id: str) -> tuple[dict, SourceItem]:
    work_id = short_id(paper_id.removeprefix("openalex:"))
    params = {"mailto": mailto} if mailto else None
    work = get_json(client, "OpenAlex", f"{BASE}/works/{work_id}", params)
    abstract = rebuild_abstract(work.get("abstract_inverted_index"))
    oa_url = (work.get("open_access") or {}).get("oa_url")
    result = {
        "item_id": item_id(work["id"]),
        "title": work.get("display_name"),
        "year": work.get("publication_year"),
        "authors": authors(work),
        "venue": venue(work),
        "doi": work.get("doi"),
        "citations": work.get("cited_by_count", 0),
        "retracted": bool(work.get("is_retracted")),
        "primary_topic": ((work.get("primary_topic") or {}).get("display_name")),
        "topics": [t.get("display_name") for t in (work.get("topics") or [])[:5]],
        "referenced_works_count": work.get("referenced_works_count", 0),
        "open_access_url": oa_url,
        "abstract": abstract[:ABSTRACT_LIMIT] or None,
    }
    item = SourceItem(
        id=result["item_id"], kind="paper", title=result["title"] or "(untitled)", authors=result["authors"],
        year=result["year"], url=oa_url or result["doi"] or f"https://openalex.org/{work_id}",
        summary=abstract[:600],
        signals={"citations": result["citations"], "venue": result["venue"], "retracted": result["retracted"]},
        fetched_at=datetime.now().astimezone(),
    )
    return result, item
