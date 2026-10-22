"""Plan build with review, the core graph.

    research -> videos -> draft -> validate -> review --pass--> finalize
                           |  ^         |
                 invalid:  |  |         revise, round < 2
                 one fix   v  |         v
                          fix  <-  planner_revise
                                    revise at round 2 -> planner_revise -> validate -> finalize

- research: the planner, with its core, research and focus skills, searches and
  reads papers, books and Wikipedia (at most 12 tool calls). Skim, then read.
- videos: when video tools are on, a separate step with its own budget (at most
  4 calls) searches YouTube for the plan's modules. Videos are required, so a
  planner that answers without searching is asked once more.
- draft: a DraftPlan citing only item_ids from the source cache.
- validate (code): cached items, no retracted paper, acyclic prerequisites,
  weekly load, session days within the timeframe, and at least one video when
  the search found one that is not weak. One fix request on failure.
- review: the reviewer gets the profile, the draft and the cited items'
  metadata, never the planner's messages, and may call its read tools. A
  "revise" verdict without issues is sent back once to list them.
- planner_revise: the planner answers every issue. After 2 review rounds the
  latest plan goes forward with each open concern's recorded response.
- finalize (code): schedule sessions and return the content and review log.
  The application turns it into a pending proposal for the learner.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from app.domain.validate import schedule_draft, validate_draft
from app.graphs.common import AgentFailure, Runtime, call_structured, run_tools
from app.schemas import DraftPlan, PlannerRevision, Profile, ReviewResult, ReviewRound
from app.tools.registry import REVIEWER_TOOLS, VIDEO_TOOLS, ToolBox

MAX_RESEARCH_CALLS = 12
MAX_REVIEW_ROUNDS = 2
MAX_REVIEWER_READS = 4
MAX_VIDEO_CALLS = 4
RESEARCH_TOOLS = (
    "search_papers", "read_paper", "search_books", "read_book", "search_wikipedia", "read_wikipedia", "read_skill",
)
VIDEO_ASK = (
    "Now find videos. Videos are required in this plan: search YouTube for each module you have in mind "
    "(add 'lecture', 'explained' or 'documentary' to the words), and read only a video you are unsure of. "
    "Judge each by its quality rating and why, not by the channel alone: a well-liked, popular video from an "
    "ordinary channel is fine. Skip weak ones. Stop when every module has a video."
)
VIDEO_NUDGE = (
    "You have not searched for videos. They are not optional: call search_videos now, once for each main module."
)


class PlanBuildState(TypedDict, total=False):
    project_id: str
    profile: dict[str, Any]
    request: str  # what to build: the first plan, a rebuild with the learner's reason, a derived plan
    keep: list[dict[str, Any]]  # learner items and known modules to keep
    planner_messages: Annotated[list[BaseMessage], add_messages]
    reviewer_messages: Annotated[list[BaseMessage], add_messages]
    draft: dict[str, Any] | None
    errors: list[str]
    fixed: bool
    round: int
    review_log: list[dict[str, Any]]
    last_review: dict[str, Any] | None
    final: bool
    content: dict[str, Any] | None
    notes: str
    failed_sources: list[str]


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


def build_plan_graph(rt: Runtime, toolbox: ToolBox):
    def profile_of(state: PlanBuildState) -> Profile:
        return Profile.model_validate(state["profile"])

    def planner_skills(state: PlanBuildState) -> list[str]:
        return ["planner-core", "planner-research", _focus_skill(profile_of(state))]

    def research(state: PlanBuildState) -> dict:
        start = HumanMessage(content=(
            "Research sources for this learner's plan. Skim with searches, then read the few results that look right. "
            "Stop when you have enough for every module."
        ))
        added = run_tools(
            rt, project_id=state["project_id"], role="planner", purpose="plan.research",
            skills=planner_skills(state), context=_planner_context(rt, state), messages=[start],
            toolbox=toolbox, tool_names=RESEARCH_TOOLS, max_calls=MAX_RESEARCH_CALLS,
        )
        return {"planner_messages": [start, *added], "round": 0, "review_log": [], "fixed": False, "final": False}

    def videos(state: PlanBuildState) -> dict:
        if not toolbox.available("search_videos"):
            return {}
        ask = HumanMessage(content=VIDEO_ASK)
        before = len(toolbox.calls)
        common = dict(rt=rt, project_id=state["project_id"], role="planner", purpose="plan.videos",
                      skills=planner_skills(state), context=_planner_context(rt, state), toolbox=toolbox,
                      tool_names=VIDEO_TOOLS)
        added = run_tools(messages=[*state["planner_messages"], ask], max_calls=MAX_VIDEO_CALLS, **common)
        searched = "search_videos" in toolbox.calls[before:]
        if searched:
            return {"planner_messages": [ask, *added]}
        left = MAX_VIDEO_CALLS - (len(toolbox.calls) - before)
        if left <= 0:
            return {"planner_messages": [ask, *added]}
        rt.trace.record("video_nudge", project_id=state["project_id"])
        nudge = HumanMessage(content=VIDEO_NUDGE)
        more = run_tools(messages=[*state["planner_messages"], ask, *added, nudge],
                         max_calls=left, **common)
        return {"planner_messages": [ask, *added, nudge, *more]}

    def draft(state: PlanBuildState) -> dict:
        ask = HumanMessage(content="Now write the plan as a DraftPlan. Cite only item_ids your tools returned.")
        plan = call_structured(
            rt, project_id=state["project_id"], role="planner", purpose="plan.draft", skills=planner_skills(state),
            context=_planner_context(rt, state), messages=[*state["planner_messages"], ask], schema=DraftPlan,
        )
        return {"planner_messages": [ask], "draft": plan.model_dump(mode="json"), "fixed": False, "notes": plan.notes}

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
            messages=[*state["planner_messages"], HumanMessage(content="Your draft:\n" + json.dumps(state["draft"])), ask],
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
        brief = HumanMessage(content=(
            "Review this draft plan against the learner's profile.\n\nProfile:\n" + profile.model_dump_json(indent=1) +
            "\n\nDraft plan:\n" + json.dumps(state["draft"], indent=1) +
            "\n\nCited items (metadata from the tools):\n" + json.dumps(metadata, indent=1)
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
            "reviewer_messages": [brief, *reads],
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

        def every_issue(revision: PlannerRevision) -> list[str]:
            missing = ids - {r.issue_id for r in revision.responses}
            return [f"Respond to every issue; missing: {', '.join(sorted(missing))}."] if missing else []

        ask = HumanMessage(content=(
            "Your draft was checked against the learner's goals. Respond to every issue (fixed or kept, with a reason) "
            "and return the revised plan." + (" This is the last round: your decision is final." if final else "") +
            "\n\nIssues:\n" + json.dumps(issues, indent=1) + "\n\nYour current draft:\n" + json.dumps(state["draft"])
        ))
        revision = call_structured(
            rt, project_id=state["project_id"], role="planner", purpose="plan.revise", skills=planner_skills(state),
            context=_planner_context(rt, state), messages=[*state["planner_messages"], ask], schema=PlannerRevision,
            validate=every_issue,
        )
        log = [dict(entry) for entry in state["review_log"]]
        log[-1]["planner_responses"] = [r.model_dump() for r in revision.responses]
        rt.trace.record("planner_responses", project_id=state["project_id"], round=state["round"], final=final,
                        responses=log[-1]["planner_responses"])
        return {
            "planner_messages": [ask],
            "draft": revision.plan.model_dump(mode="json"),
            "review_log": log,
            "fixed": False,
            "final": final,
            "notes": revision.plan.notes or state.get("notes", ""),
        }

    def finalize(state: PlanBuildState) -> dict:
        content = schedule_draft(DraftPlan.model_validate(state["draft"]), profile_of(state))
        return {"content": content.model_dump(mode="json"), "failed_sources": sorted(toolbox.failed_sources)}

    graph = StateGraph(PlanBuildState)
    for name, node in [("research", research), ("videos", videos), ("draft", draft), ("validate", validate), ("fix", fix), ("fail", fail),
                       ("review", review), ("planner_revise", planner_revise), ("finalize", finalize)]:
        graph.add_node(name, node)
    graph.add_edge(START, "research")
    graph.add_edge("research", "videos")
    graph.add_edge("videos", "draft")
    graph.add_edge("draft", "validate")
    graph.add_conditional_edges("validate", after_validate, ["fix", "fail", "review", "finalize"])
    graph.add_edge("fix", "validate")
    graph.add_conditional_edges("review", after_review, ["finalize", "planner_revise"])
    graph.add_edge("planner_revise", "validate")
    graph.add_edge("finalize", END)
    graph.add_edge("fail", END)
    return graph.compile()


def run_plan_build(rt: Runtime, toolbox: ToolBox, *, project_id: str, profile: Profile, request: str = "",
                   keep: list[dict] | None = None) -> dict[str, Any]:
    graph = build_plan_graph(rt, toolbox)
    return graph.invoke(
        {"project_id": project_id, "profile": profile.model_dump(mode="json"), "request": request, "keep": keep or []},
        {"recursion_limit": 40},
    )
