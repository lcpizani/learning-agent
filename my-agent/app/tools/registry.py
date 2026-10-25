"""The read-only tools, as LangChain tools the agents can call.

Every tool is a deterministic call with no model inside. It returns compact,
capped JSON, writes every returned item into the project's source cache (plan
validation depends on it), and turns network errors and invalid arguments into
an error observation the model can react to. The video tools are offered only
when the settings enable them (a YouTube key, or the scripted fixture).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from typing import Any

import httpx
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.config import Settings
from app.schemas import Plan, Project, SourceItem
from app.tools import history, openalex, openlibrary, skills, wikipedia, youtube
from app.tools.http import SourceError, source_client
from app.trace import Trace

OBSERVATION_LIMIT = 6000
# A full page of videos, each with its length, statistics and quality, needs more room than other results.
OBSERVATION_LIMITS = {"search_videos": 14000}
PLANNER_TOOLS = (
    "search_papers", "read_paper", "search_books", "read_book",
    "search_wikipedia", "read_wikipedia", "search_videos", "read_video", "read_plan_history", "read_skill",
)
REVIEWER_TOOLS = ("read_paper", "read_book", "read_wikipedia", "read_video", "read_skill")
VIDEO_TOOLS = ("search_videos", "read_video")


class SearchPapersArgs(BaseModel):
    query: str = Field(min_length=2, description="Keywords, in relevance order (never sorted by citations)")
    from_date: date | None = Field(default=None, description="Only works published on or after this date")
    limit: int = Field(default=5, ge=1, le=10)


class ItemArgs(BaseModel):
    item_id: str = Field(min_length=3, description="An item_id returned by a search")


class SearchBooksArgs(BaseModel):
    query: str = Field(min_length=2)
    limit: int = Field(default=5, ge=1, le=10)


class SearchWikipediaArgs(BaseModel):
    query: str = Field(min_length=2)
    limit: int = Field(default=3, ge=1, le=5)


class ReadWikipediaArgs(BaseModel):
    title: str = Field(min_length=1, description="The exact article title, or its wikipedia: item_id")


class SearchVideosArgs(BaseModel):
    query: str = Field(min_length=2, description="Keywords; adding 'lecture' or 'course' finds teaching videos")
    limit: int = Field(default=youtube.MAX_RESULTS, ge=1, le=youtube.MAX_RESULTS)


class VideoArgs(BaseModel):
    item_id: str = Field(min_length=3, description="An item_id returned by search_videos, or a YouTube link")

    @field_validator("item_id")
    @classmethod
    def known_video(cls, value: str) -> str:
        return youtube.item_id(youtube.video_id(value))


class HistoryArgs(BaseModel):
    limit: int = Field(default=10, ge=1, le=20)


class SkillArgs(BaseModel):
    name: skills.SkillName


DESCRIPTIONS = {
    "search_papers": "Search OpenAlex for papers by relevance. Returns item_id, title, year, citations, venue, first 3 authors and retracted. Skim results, then read only the few that look right.",
    "read_paper": "Read one OpenAlex paper: abstract, topics, references count, open-access link, retraction status, venue and DOI.",
    "search_books": "Search Open Library for books. Returns item_id, title, authors, first year, editions, subjects, publishers and ratings when present.",
    "read_book": "Read one Open Library book: description, subjects and a table of contents when one exists. Never the book's content.",
    "search_wikipedia": "Search Wikipedia. Returns matching article titles with short snippets and word counts.",
    "read_wikipedia": "Read one Wikipedia article's summary and section names. Disambiguation pages are reported, not usable.",
    "search_videos": f"Search YouTube for lectures and talks by relevance, up to {youtube.MAX_RESULTS} videos per search. Returns item_id, title, channel, published date, length in minutes, views, likes, trusted_channel (a known university or course channel), quality (a 0-100 score, a strong/good/weak rating and why) and a short description.",
    "read_video": "Read one YouTube video: length in minutes, views, likes, captions, channel, trusted_channel, quality (score, rating and why) and the full description. Never the video itself.",
    "read_plan_history": "Read this plan's past versions (what changed, why, how it was approved), dismissed proposals with reasons, and sessions moved before.",
    "read_skill": "Read the instructions for a role, a focus or the topic scope.",
}
ARGS = {
    "search_papers": SearchPapersArgs, "read_paper": ItemArgs, "search_books": SearchBooksArgs, "read_book": ItemArgs,
    "search_wikipedia": SearchWikipediaArgs, "read_wikipedia": ReadWikipediaArgs, "search_videos": SearchVideosArgs,
    "read_video": VideoArgs, "read_plan_history": HistoryArgs, "read_skill": SkillArgs,
}


def compact(value: Any, limit: int = OBSERVATION_LIMIT) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(text) > limit:
        text = text[: limit - 40] + '…","truncated":true}'
    return text


def merge_item(cache: dict[str, SourceItem], item: SourceItem) -> None:
    old = cache.get(item.id)
    if old is None:
        cache[item.id] = item
        return
    data = old.model_dump()
    for key, value in item.model_dump().items():
        if key == "signals":
            data["signals"] = {**old.signals, **{k: v for k, v in item.signals.items() if v is not None}}
        elif value not in (None, "", [], {}):
            data[key] = value
    cache[item.id] = SourceItem.model_validate(data)


class ToolBox:
    def __init__(
        self,
        settings: Settings,
        project: Project,
        plan: Plan | None = None,
        *,
        trace: Trace | None = None,
        http: httpx.Client | None = None,
        on_call: Callable[[str], None] | None = None,
    ):
        self.settings = settings
        self.project = project
        self.plan = plan
        self.trace = trace
        self.http = http or source_client(settings)
        self.on_call = on_call
        self.calls: list[str] = []
        self.failed_sources: set[str] = set()

    @property
    def cache(self) -> dict[str, SourceItem]:
        return self.project.source_cache

    def _run(self, name: str, args: BaseModel) -> Any:
        mailto = self.settings.openalex_mailto
        match name:
            case "search_papers":
                results, items = openalex.search_papers(self.http, mailto, args.query, args.from_date, args.limit)
                for item in items:
                    merge_item(self.cache, item)
                return {"results": results} if results else {"results": [], "note": "No papers matched; try broader words."}
            case "read_paper":
                result, item = openalex.read_paper(self.http, mailto, args.item_id)
                merge_item(self.cache, item)
                return result
            case "search_books":
                results, items = openlibrary.search_books(self.http, args.query, args.limit)
                for item in items:
                    merge_item(self.cache, item)
                return {"results": results} if results else {"results": [], "note": "No books matched; try broader words."}
            case "read_book":
                result, item = openlibrary.read_book(self.http, args.item_id)
                merge_item(self.cache, item)
                return result
            case "search_wikipedia":
                results = wikipedia.search_wikipedia(self.http, args.query, args.limit)
                for r in results:
                    merge_item(self.cache, SourceItem(id=r["item_id"], kind="article", title=r["title"],
                                                      url=wikipedia.page_url(r["title"]), summary=r["snippet"]))
                return {"results": results} if results else {"results": [], "note": "No articles matched."}
            case "read_wikipedia":
                result, item = wikipedia.read_wikipedia(self.http, args.title)
                if item is None:
                    self.cache.pop(result["item_id"], None)  # reported, never usable
                else:
                    merge_item(self.cache, item)
                return result
            case "search_videos":
                results, items = youtube.search_videos(self.http, self.youtube_key, args.query, args.limit)
                for item in items:
                    merge_item(self.cache, item)
                return {"results": results} if results else {"results": [], "note": "No videos matched; try broader words."}
            case "read_video":
                result, item = youtube.read_video(self.http, self.youtube_key, args.item_id)
                merge_item(self.cache, item)
                return result
            case "read_plan_history":
                return history.read_plan_history(self.plan, args.limit)
            case "read_skill":
                return {"name": args.name, "text": skills.read_skill(args.name)}
        raise ValueError(f"Unknown tool {name}")

    def call(self, name: str, raw_args: dict[str, Any] | None) -> str:
        """Run one tool call and return the observation text the model will see."""
        return self.observe(name, raw_args)[1]

    def observe(self, name: str, raw_args: dict[str, Any] | None) -> tuple[dict[str, Any], str]:
        """Run one tool call; return the observation and its capped text."""
        self.calls.append(name)
        if self.on_call:
            self.on_call(name)
        if name not in ARGS:
            observation = {"error": f"There is no tool named {name}."}
        elif not self.available(name):
            observation = {"error": "Video search is not set up in this app. Use papers, books and Wikipedia."}
        else:
            try:
                args = ARGS[name].model_validate(raw_args or {})
                observation = self._run(name, args)
            except ValidationError as error:
                problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in error.errors())
                observation = {"error": f"Invalid arguments for {name}: {problems}. Fix them and call again."}
            except SourceError as error:
                self.failed_sources.add(error.source)
                observation = {"error": str(error), "source": error.source,
                               "hint": "Continue with the other sources and tell the learner which one was missing."}
            except skills.UnknownSkill as error:
                observation = {"error": str(error)}
        text = compact(observation, OBSERVATION_LIMITS.get(name, OBSERVATION_LIMIT))
        if self.trace:
            self.trace.record("tool_call", project_id=self.project.id, tool=name, args=raw_args, result=text[:2000],
                              error="error" in observation)
        return observation, text

    @property
    def youtube_key(self) -> str:
        """The visitor's own key for this request, else the server's."""
        return youtube.VISITOR_KEY.get() or self.settings.youtube_api_key

    def available(self, name: str) -> bool:
        return name not in VIDEO_TOOLS or self.settings.videos_enabled or bool(youtube.VISITOR_KEY.get())

    def tools(self, names: tuple[str, ...]) -> list[StructuredTool]:
        def make(tool_name: str) -> StructuredTool:
            def run(**kwargs: Any) -> str:
                return self.call(tool_name, kwargs)

            return StructuredTool.from_function(
                func=run, name=tool_name, description=DESCRIPTIONS[tool_name], args_schema=ARGS[tool_name]
            )

        return [make(n) for n in names if self.available(n)]

    def planner_tools(self) -> list[StructuredTool]:
        return self.tools(PLANNER_TOOLS)

    def reviewer_tools(self) -> list[StructuredTool]:
        return self.tools(REVIEWER_TOOLS)
