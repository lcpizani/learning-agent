"""Plan build with review, the core graph.

    sources -> more_sources -> draft -> validate -> review --pass--> finalize
                                 |  ^         |
                       invalid:  |  |         revise, round < 2
                       one fix   v  |         v
                                fix  <-  planner_revise
                                          revise at round 2 -> planner_revise -> validate -> finalize

Every model call sees a compact source list, never raw tool output or the
growing transcript of a tool loop, so each call stays small.

- sources: one planner call (SourceRequests) names a batch of searches; the
  application runs them all (at most 10, at most 4 of them video searches) and
  builds the source list from the source cache. When the planner asks for no
  video, the application adds one search: videos are required.
- more_sources: one more call sees the list and names reads (skim, then read)
  or one broader search for a niche topic, or nothing. At most 16 tool calls
  in all.
- draft: a DraftPlan citing only item_ids from the source list.
- validate (code): cached items, no retracted paper, acyclic prerequisites,
  weekly load, session days within the timeframe, and at least one video when
  the search found one that is not weak. One fix request on failure.
- review: the reviewer gets the profile, the draft and the cited items'
  metadata, never the planner's messages, and may call its read tools. A
  "revise" verdict without issues is sent back once to list them.
- planner_revise: the planner answers every issue and returns only what
  changed (PlannerRevision); code merges it into the draft. After 2 review
  rounds the latest plan goes forward with each open concern's recorded response.
- finalize (code): schedule sessions and return the content and review log.
  The application turns it into a pending proposal for the learner.

With a checkpointer and a thread, every step is saved, so a build that stopped
at a model step (a timeout, say) resumes there instead of starting over.
"""

from __future__ import annotations

import json
from typing import Any, TypedDict

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, StateGraph

from app.domain.validate import schedule_draft, validate_draft
from app.graphs.common import AgentFailure, Runtime, call_structured, run_tools
from app.schemas import (
    DraftPlan, PlannerRevision, Profile, ReviewResult, ReviewRound, SourceItem, SourceRequest, SourceRequests,
)
from app.tools.registry import ARGS, DESCRIPTIONS, REVIEWER_TOOLS, ToolBox

MAX_SOURCE_CALLS = 16  # tool calls in all, over both batches
MAX_FIRST_BATCH = 10
MAX_VIDEO_SEARCHES = 4
MAX_REVIEW_ROUNDS = 2
MAX_REVIEWER_READS = 4
SUMMARY_LIMIT = 300
# Every result lands in the source list that later calls carry, so video searches return a few, not a full page.
DEFAULT_LIMITS = {"search_videos": 5}
SOURCE_TOOLS = (
    "search_papers", "search_books", "search_wikipedia", "search_videos",
    "read_paper", "read_book", "read_wikipedia", "read_video",
)
SIGNALS = {
    "paper": ("citations", "venue"),
    "book": ("editions", "publisher", "ratings"),
    "article": ("sections", "stub"),
    "video": ("channel", "trusted_channel", "duration_minutes", "views", "quality", "quality_score", "quality_why"),
}
# Steps that call a model. A build that stopped at one resumes there; one that stopped in code starts over,
# because the same input would fail the same way.
RESUMABLE = {"sources", "more_sources", "draft", "fix", "review", "planner_revise"}
SOURCES_CALL_ID = "sources"


class PlanBuildState(TypedDict, total=False):
    project_id: str
    profile: dict[str, Any]
    request: str  # what to build: the first plan, a rebuild with the learner's reason, a derived plan
    keep: list[dict[str, Any]]  # learner items and known modules to keep
    source_requests: list[dict[str, Any]]  # every request that ran, in order
    source_ids: list[str]  # items found, in the order found
    source_problems: list[str]
    failed_sources: list[str]
    draft: dict[str, Any] | None
    errors: list[str]
    fixed: bool
    round: int
    review_log: list[dict[str, Any]]
    last_review: dict[str, Any] | None
    final: bool
    content: dict[str, Any] | None
    notes: str


def _focus_skill(profile: Profile) -> str:
    return f"focus-{profile.focus}"


def _planner_context(rt: Runtime, state: PlanBuildState) -> str:
    profile = Profile.model_validate(state["profile"])
    lines = [
        f"Today is {rt.today().isoformat()}.",
        "Learner profile:\n" + profile.model_dump_json(indent=1),
        f"Capacity: up to {len(profile.session_days)} sessions a week of at most {profile.session_minutes} minutes, "
        f"{profile.weekly_hours:g} hours a week in total, for {profile.timeframe_weeks} weeks.",
    ]
    if state.get("request"):
        lines.append("What to build: " + state["request"])
    if state.get("keep"):
        lines.append("Keep these as they are (the learner's own items and modules already known):\n" + json.dumps(state["keep"]))
    return "\n\n".join(lines)


def _tool_guide(toolbox: ToolBox) -> str:
    lines = []
    for name in SOURCE_TOOLS:
        if not toolbox.available(name):
            continue
        args = ", ".join(field + ("" if info.is_required() else "?") for field, info in ARGS[name].model_fields.items())
        lines.append(f"- {name}({args}): {DESCRIPTIONS[name]}")
    return "\n".join(lines)


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def source_entry(item: SourceItem) -> dict[str, Any]:
    """One item as the planner sees it: what it needs to choose, nothing more."""
    entry: dict[str, Any] = {"item_id": item.id, "kind": item.kind, "title": item.title}
    if item.authors and item.kind != "video":
        entry["authors"] = item.authors[:3]
    if item.year:
        entry["year"] = item.year
    for key in SIGNALS.get(item.kind, ()):
        value = item.signals.get(key)
        if value not in (None, "", [], {}):
            entry[key] = value
    if item.signals.get("retracted"):
        entry["retracted"] = True
    if item.summary:
        entry["summary"] = _clip(item.summary, SUMMARY_LIMIT)
    return entry


def merge_revision(draft: DraftPlan, revision: PlannerRevision) -> tuple[DraftPlan | None, list[str]]:
    """Apply a revision patch to the draft. Returns the new draft, or the reasons it cannot apply."""
    current = {m.id: m for m in draft.modules}
    changed = [m.id for m in revision.changed_modules]
    errors = []
    repeated = sorted({i for i in changed if changed.count(i) > 1})
    if repeated:
        errors.append(f"changed_modules lists {', '.join(repeated)} more than once; give each module once.")
    unknown = [i for i in revision.removed_modules if i not in current]
    if unknown:
        errors.append(f"removed_modules names modules the draft does not have: {', '.join(unknown)}.")
    both = sorted(set(changed) & set(revision.removed_modules))
    if both:
        errors.append(f"{', '.join(both)} is both changed and removed; do one or the other.")
    if errors:
        return None, errors
    modules = dict(current)
    order = [m.id for m in draft.modules]
    for module_id in revision.removed_modules:
        modules.pop(module_id)
        order.remove(module_id)
    for module in revision.changed_modules:
        if module.id not in modules:
            order.append(module.id)
        modules[module.id] = module
    if revision.module_order:
        if sorted(revision.module_order) != sorted(order):
            errors.append("module_order must list every module id exactly once: " + ", ".join(order) + ".")
        else:
            order = list(revision.module_order)
    if not order:
        errors.append("The revision removes every module; keep at least one.")
    if errors:
        return None, errors
    notes = draft.notes if revision.notes is None else revision.notes
    return DraftPlan(modules=[modules[i] for i in order], notes=notes), []


def build_plan_graph(rt: Runtime, toolbox: ToolBox, checkpointer: Any = None):
    def profile_of(state: PlanBuildState) -> Profile:
        return Profile.model_validate(state["profile"])

    def planner_skills(state: PlanBuildState) -> list[str]:
        return ["planner-core", "planner-research", _focus_skill(profile_of(state))]

    def sources_ask() -> HumanMessage:
        videos = ("Videos are required: include at least one search_videos for the main modules (add 'lecture', "
                  "'explained' or 'documentary' to the words). " if toolbox.available("search_videos") else "")
        return HumanMessage(content=(
            "Find sources for this learner's plan. Name a batch of searches as SourceRequests; the application runs "
            "them all and returns the sources found. Search wide with relevance search first. "
            f"At most {MAX_FIRST_BATCH} requests now, and {MAX_SOURCE_CALLS} in all; at most {MAX_VIDEO_SEARCHES} "
            f"video searches. {videos}You can read the best results next.\n\nTools:\n{_tool_guide(toolbox)}"
        ))

    def source_list(ids: list[str], problems: list[str]) -> str:
        entries = [source_entry(toolbox.cache[i]) for i in ids if i in toolbox.cache]
        data: dict[str, Any] = {"sources": entries}
        if problems:
            data["problems"] = problems
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))

    def source_messages(requests: list[dict], ids: list[str], problems: list[str]) -> list:
        """The searches as one tool exchange: the planner's requests, then the sources found."""
        return [
            sources_ask(),
            AIMessage(content="", tool_calls=[{"name": "SourceRequests", "args": {"requests": requests},
                                               "id": SOURCES_CALL_ID, "type": "tool_call"}]),
            ToolMessage(content=source_list(ids, problems), tool_call_id=SOURCES_CALL_ID, name="SourceRequests"),
        ]

    def planner_messages(state: PlanBuildState) -> list:
        return source_messages(state["source_requests"], state["source_ids"], state.get("source_problems", []))

    def run_batch(project_id: str, requests: list[SourceRequest], *, calls_left: int, videos_left: int,
                  purpose: str) -> tuple[list[dict], list[str], list[str]]:
        """Run the requests within the limits. Returns what ran, the items found and the problems."""
        ran: list[dict] = []
        ids: list[str] = []
        problems: list[str] = []
        dropped = 0
        for request in requests:
            label = f"{request.tool}({json.dumps(request.args, ensure_ascii=False)})"
            if not toolbox.available(request.tool):
                problems.append(f"{label}: video search is not set up in this app.")
                continue
            if len(ran) >= calls_left or (request.tool == "search_videos" and videos_left <= 0):
                dropped += 1
                continue
            if request.tool == "search_videos":
                videos_left -= 1
            if request.tool in DEFAULT_LIMITS and "limit" not in request.args:
                request = request.model_copy(update={"args": {**request.args, "limit": DEFAULT_LIMITS[request.tool]}})
            observation, _ = toolbox.observe(request.tool, request.args)
            ran.append(request.model_dump(mode="json"))
            if "error" in observation:
                problems.append(f"{label}: {observation['error']}")
                continue
            found = [r["item_id"] for r in observation.get("results", []) if isinstance(r, dict) and r.get("item_id")]
            if "results" in observation and not found:
                problems.append(f"{label}: nothing found.")
            if isinstance(observation.get("item_id"), str):
                found.append(observation["item_id"])
            for item_id in found:
                if item_id not in toolbox.cache:
                    problems.append(f"{item_id}: not usable ({observation.get('type') or 'no usable content'}).")
                elif item_id not in ids:
                    ids.append(item_id)
        if dropped:
            rt.trace.record("tool_limit", project_id=project_id, role="planner", purpose=purpose, limit=calls_left,
                            dropped=dropped)
        return ran, ids, problems

    def merged(old: list[str], new: list[str]) -> list[str]:
        return old + [i for i in new if i not in old]

    def sources(state: PlanBuildState) -> dict:
        ask = sources_ask()
        batch = call_structured(
            rt, project_id=state["project_id"], role="planner", purpose="plan.sources", skills=planner_skills(state),
            context=_planner_context(rt, state), messages=[ask], schema=SourceRequests,
        )
        requests = list(batch.requests)
        searched_videos = any(r.tool == "search_videos" for r in requests[:MAX_FIRST_BATCH])
        ran, ids, problems = run_batch(state["project_id"], requests, calls_left=MAX_FIRST_BATCH,
                                       videos_left=MAX_VIDEO_SEARCHES, purpose="plan.sources")
        if toolbox.available("search_videos") and not searched_videos:
            # Videos are required; a planner that names none gets one search for the topic.
            query = f"{profile_of(state).topic.lower()} lecture"
            rt.trace.record("video_search_added", project_id=state["project_id"], query=query)
            more, found, issues = run_batch(state["project_id"], [SourceRequest(tool="search_videos", args={"query": query})],
                                            calls_left=1, videos_left=1, purpose="plan.sources")
            ran, ids, problems = ran + more, merged(ids, found), problems + issues
        # A new build starts clean, even on a thread that held an earlier one.
        return {"source_requests": ran, "source_ids": ids, "source_problems": problems,
                "failed_sources": sorted(toolbox.failed_sources), "draft": None, "errors": [], "fixed": False,
                "round": 0, "review_log": [], "last_review": None, "final": False, "content": None, "notes": ""}

    def more_sources(state: PlanBuildState) -> dict:
        done = state["source_requests"]
        calls_left = MAX_SOURCE_CALLS - len(done)
        if calls_left <= 0:
            return {}
        videos_left = MAX_VIDEO_SEARCHES - sum(1 for r in done if r["tool"] == "search_videos")
        ask = HumanMessage(content=(
            "These are the sources found. Name what to read next: only the few results that look right for a module "
            "(read_paper, read_book, read_wikipedia with an article title, read_video). If the topic returned few "
            "results, add one broader search. Return no requests when you have enough for every module. "
            f"At most {calls_left} requests."
        ))
        batch = call_structured(
            rt, project_id=state["project_id"], role="planner", purpose="plan.sources.more",
            skills=planner_skills(state), context=_planner_context(rt, state),
            messages=[*planner_messages(state), ask], schema=SourceRequests,
        )
        if not batch.requests:
            return {}
        ran, ids, problems = run_batch(state["project_id"], batch.requests, calls_left=calls_left,
                                       videos_left=videos_left, purpose="plan.sources.more")
        return {"source_requests": done + ran, "source_ids": merged(state["source_ids"], ids),
                "source_problems": state.get("source_problems", []) + problems,
                "failed_sources": sorted(set(state.get("failed_sources", [])) | toolbox.failed_sources)}

    def draft(state: PlanBuildState) -> dict:
        ask = HumanMessage(content="Now write the plan as a DraftPlan. Cite only item_ids from the sources found.")
        plan = call_structured(
            rt, project_id=state["project_id"], role="planner", purpose="plan.draft", skills=planner_skills(state),
            context=_planner_context(rt, state), messages=[*planner_messages(state), ask], schema=DraftPlan,
        )
        return {"draft": plan.model_dump(mode="json"), "fixed": False, "notes": plan.notes}

    def video_errors(plan: DraftPlan) -> list[str]:
        """Videos are required whenever the search found one worth watching."""
        if not toolbox.available("search_videos"):
            return []
        cited = {r.item_id for m in plan.modules for r in m.resources}
        if any(toolbox.cache.get(i) is not None and toolbox.cache[i].kind == "video" for i in cited):
            return []
        usable = sorted(
            (i for i in toolbox.cache.values() if i.kind == "video" and i.signals.get("quality") != "weak"),
            key=lambda i: -(i.signals.get("quality_score") or 0),
        )
        if not usable:
            return []
        found = ", ".join(f"{i.id} ({i.title})" for i in usable[:5])
        return [f"The plan cites no video. Videos are required: add at least one to a foundation module. Found: {found}."]

    def validate(state: PlanBuildState) -> dict:
        draft_plan = DraftPlan.model_validate(state["draft"])
        errors = validate_draft(draft_plan, profile_of(state), toolbox.cache) + video_errors(draft_plan)
        if errors:
            rt.trace.record("validation_failure", project_id=state["project_id"], role="planner",
                            purpose="plan.validate", errors=errors, fixed_before=state.get("fixed", False))
        else:
            rt.trace.record("validation_passed", project_id=state["project_id"], purpose="plan.validate")
        return {"errors": errors}

    def after_validate(state: PlanBuildState) -> str:
        if state["errors"]:
            if state.get("fixed"):
                return "fail"
            return "fix"
        if state.get("final") or state.get("round", 0) >= MAX_REVIEW_ROUNDS:
            return "finalize"
        return "review"

    def fix(state: PlanBuildState) -> dict:
        ask = HumanMessage(content=(
            "The application rejected this draft:\n- " + "\n- ".join(state["errors"]) +
            "\nReturn a corrected DraftPlan. Keep everything else."
        ))
        plan = call_structured(
            rt, project_id=state["project_id"], role="planner", purpose="plan.fix", skills=planner_skills(state),
            context=_planner_context(rt, state),
            messages=[*planner_messages(state), HumanMessage(content="Your draft:\n" + json.dumps(state["draft"])), ask],
            schema=DraftPlan,
        )
        return {"draft": plan.model_dump(mode="json"), "fixed": True, "notes": plan.notes or state.get("notes", "")}

    def fail(state: PlanBuildState) -> dict:
        raise AgentFailure("The plan still had problems after one fix: " + "; ".join(state["errors"]))

    def review(state: PlanBuildState) -> dict:
        profile = profile_of(state)
        draft_plan = DraftPlan.model_validate(state["draft"])
        cited = sorted({r.item_id for m in draft_plan.modules for r in m.resources})
        metadata = {
            item_id: toolbox.cache[item_id].model_dump(mode="json", include={"kind", "title", "authors", "year", "url", "summary", "signals", "origin"})
            for item_id in cited if item_id in toolbox.cache
        }
        compact = dict(ensure_ascii=False, separators=(",", ":"))
        brief = HumanMessage(content=(
            "Review this draft plan against the learner's profile.\n\nProfile:\n" + profile.model_dump_json() +
            "\n\nDraft plan:\n" + json.dumps(state["draft"], **compact) +
            "\n\nCited items (metadata from the tools):\n" + json.dumps(metadata, **compact)
        ))
        number = state.get("round", 0) + 1
        skills = ["reviewer-plan", "scope", _focus_skill(profile)]
        reads = run_tools(
            rt, project_id=state["project_id"], role="reviewer", purpose="plan.review.read", skills=skills,
            context=f"Review round {number} of at most {MAX_REVIEW_ROUNDS}.", messages=[brief], toolbox=toolbox,
            tool_names=REVIEWER_TOOLS, max_calls=MAX_REVIEWER_READS,
        )
        ask = HumanMessage(content="Return your ReviewResult: a verdict and a list of issues.")
        result = call_structured(
            rt, project_id=state["project_id"], role="reviewer", purpose="plan.review", skills=skills,
            context=f"Review round {number} of at most {MAX_REVIEW_ROUNDS}.", messages=[brief, *reads, ask],
            schema=ReviewResult,
        )
        if result.verdict == "revise" and not result.issues:
            # Without issues there is nothing to revise, and the reviewer's concern would be dropped as a pass.
            # Asked once; the same answer again finalizes as before.
            rt.trace.record("review_without_issues", project_id=state["project_id"], round=number)
            result = call_structured(
                rt, project_id=state["project_id"], role="reviewer", purpose="plan.review", skills=skills,
                context=f"Review round {number} of at most {MAX_REVIEW_ROUNDS}.",
                messages=[brief, *reads, ask, AIMessage(content=result.model_dump_json()), HumanMessage(content=(
                    'Your verdict is "revise" but you listed no issues, so the planner has nothing to fix. List every '
                    'issue (id, severity, target, text), or return verdict "pass" if the plan is fine.'))],
                schema=ReviewResult,
            )
        entry = ReviewRound(round=number, verdict=result.verdict, issues=result.issues)
        rt.trace.record("review_round", project_id=state["project_id"], round=number, verdict=result.verdict,
                        issues=[i.model_dump() for i in result.issues])
        return {
            "round": number,
            "review_log": [*state.get("review_log", []), entry.model_dump(mode="json")],
            "last_review": result.model_dump(mode="json"),
        }

    def after_review(state: PlanBuildState) -> str:
        if state["last_review"]["verdict"] == "pass" or not state["last_review"]["issues"]:
            return "finalize"
        return "planner_revise"

    def planner_revise(state: PlanBuildState) -> dict:
        issues = state["last_review"]["issues"]
        final = state["round"] >= MAX_REVIEW_ROUNDS
        ids = {i["id"] for i in issues}
        current = DraftPlan.model_validate(state["draft"])

        def check(revision: PlannerRevision) -> list[str]:
            missing = ids - {r.issue_id for r in revision.responses}
            errors = [f"Respond to every issue; missing: {', '.join(sorted(missing))}."] if missing else []
            return errors + merge_revision(current, revision)[1]

        ask = HumanMessage(content=(
            "Your draft was checked against the learner's goals. Respond to every issue (fixed or kept, with a reason). "
            "Return only what changed: each module you changed or added, complete; the ids of modules you removed; and "
            "the new module order only if it changed. Modules you leave out stay as they are."
            + (" This is the last round: your decision is final." if final else "") +
            "\n\nIssues:\n" + json.dumps(issues, ensure_ascii=False) +
            "\n\nYour current draft:\n" + json.dumps(state["draft"], ensure_ascii=False)
        ))
        revision = call_structured(
            rt, project_id=state["project_id"], role="planner", purpose="plan.revise", skills=planner_skills(state),
            context=_planner_context(rt, state), messages=[*planner_messages(state), ask], schema=PlannerRevision,
            validate=check,
        )
        revised, _ = merge_revision(current, revision)
        log = [dict(entry) for entry in state["review_log"]]
        log[-1]["planner_responses"] = [r.model_dump() for r in revision.responses]
        rt.trace.record("planner_responses", project_id=state["project_id"], round=state["round"], final=final,
                        responses=log[-1]["planner_responses"],
                        changed=[m.id for m in revision.changed_modules], removed=revision.removed_modules)
        return {
            "draft": revised.model_dump(mode="json"),
            "review_log": log,
            "fixed": False,
            "final": final,
            "notes": revised.notes or state.get("notes", ""),
        }

    def finalize(state: PlanBuildState) -> dict:
        content = schedule_draft(DraftPlan.model_validate(state["draft"]), profile_of(state))
        failed = set(state.get("failed_sources", [])) | toolbox.failed_sources
        return {"content": content.model_dump(mode="json"), "failed_sources": sorted(failed)}

    graph = StateGraph(PlanBuildState)
    for name, node in [("sources", sources), ("more_sources", more_sources), ("draft", draft), ("validate", validate),
                       ("fix", fix), ("fail", fail), ("review", review), ("planner_revise", planner_revise),
                       ("finalize", finalize)]:
        graph.add_node(name, node)
    graph.add_edge(START, "sources")
    graph.add_edge("sources", "more_sources")
    graph.add_edge("more_sources", "draft")
    graph.add_edge("draft", "validate")
    graph.add_conditional_edges("validate", after_validate, ["fix", "fail", "review", "finalize"])
    graph.add_edge("fix", "validate")
    graph.add_conditional_edges("review", after_review, ["finalize", "planner_revise"])
    graph.add_edge("planner_revise", "validate")
    graph.add_edge("finalize", END)
    graph.add_edge("fail", END)
    return graph.compile(checkpointer=checkpointer)


def run_plan_build(rt: Runtime, toolbox: ToolBox, *, project_id: str, profile: Profile, request: str = "",
                   keep: list[dict] | None = None, thread_id: str | None = None, resume: bool = False) -> dict[str, Any]:
    """Build a plan. With a thread_id every step is saved; resume=True continues a build that stopped at a model step."""
    saved = thread_id is not None and rt.checkpointer is not None
    graph = build_plan_graph(rt, toolbox, checkpointer=rt.checkpointer if saved else None)
    config: dict[str, Any] = {"recursion_limit": 40}
    if saved:
        config["configurable"] = {"thread_id": thread_id}
        stopped_at = set(graph.get_state(config).next) if resume else set()
        if stopped_at and stopped_at <= RESUMABLE:
            rt.trace.record("plan_build_resumed", project_id=project_id, step=sorted(stopped_at))
            return graph.invoke(None, config)
    return graph.invoke(
        {"project_id": project_id, "profile": profile.model_dump(mode="json"), "request": request, "keep": keep or []},
        config,
    )
