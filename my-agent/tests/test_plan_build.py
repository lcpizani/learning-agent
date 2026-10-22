"""Milestone 6: plan build with the review loop, on the scripted model and recorded sources."""

import copy
import json
from datetime import UTC, datetime

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.config import load_settings
from app.graphs.common import AgentFailure
from app.graphs.plan_build import MAX_RESEARCH_CALLS, run_plan_build
from app.schemas import PlanContent, Profile, Project
from app.tools.http import RecordedTransport, source_client
from app.tools.registry import VIDEO_TOOLS, ToolBox
from tests.graph_helpers import runtime

SETTINGS = load_settings({"LEARNING_AGENT_MODE": "fixture"})
BASE = json.loads(open("fixtures/scripts/rl-happy-path.json").read())
PROFILE = Profile(
    topic="Reinforcement learning", focus="research", level="beginner", goal="Read and critique RL papers",
    weekly_hours=3, timeframe_weeks=6, start_date="2026-10-26", session_days=["mon", "wed", "fri"], session_minutes=60,
)
FRINGE_ISSUE = {"id": "i1", "severity": "medium", "target": "openlibrary:/works/OL19899345W",
                "text": "This early edited collection is not an introduction; a beginner may struggle."}
LEVEL_ISSUE = {"id": "i2", "severity": "high", "target": "m3",
               "text": "Module 3 assumes calculus the learner did not mention."}


def script(**replies):
    data = copy.deepcopy(BASE)
    data["replies"].update(replies)
    return data


def draft(mutate=None):
    plan = copy.deepcopy(BASE["replies"]["plan.draft"][0]["structured"])
    if mutate:
        mutate(plan)
    return plan


def without_book(plan):
    plan["modules"][0]["resources"] = [r for r in plan["modules"][0]["resources"] if "openlibrary" not in r["item_id"]]


def revision(responses, plan=None):
    return {"structured": {"responses": responses, "plan": plan or draft(without_book)}}


def review(verdict, *issues):
    return {"structured": {"verdict": verdict, "issues": list(issues)}}


def build(data, transport=None):
    rt, model, _ = runtime(data)
    project = Project(id="p1", title="RL", last_learner_activity_at=datetime.now(UTC), created_at=datetime.now(UTC))
    toolbox = ToolBox(SETTINGS, project, trace=rt.trace, http=source_client(SETTINGS, transport) if transport else None)
    result = run_plan_build(rt, toolbox, project_id="p1", profile=PROFILE, request="The learner's first plan.")
    return result, rt, model, toolbox


def test_pass_at_once_produces_a_validated_plan():
    result, rt, model, toolbox = build("rl-happy-path")
    content = PlanContent.model_validate(result["content"])
    assert [m.id for m in content.modules] == ["m1", "m2", "m3", "m4"]
    assert sum(len(m.sessions) for m in content.modules) == 17
    assert [r["round"] for r in result["review_log"]] == [1] and result["review_log"][0]["verdict"] == "pass"
    cited = {r.item_id for m in content.modules for r in m.resources}
    assert cited <= set(toolbox.cache)
    assert len(toolbox.calls) == 12  # 11 research calls and one video search
    kinds = [e["kind"] for e in rt.trace.since(0)]
    assert kinds.count("review_round") == 1 and "validation_passed" in kinds


def test_one_revision_then_pass():
    data = script(**{"plan.review": [review("revise", FRINGE_ISSUE), review("pass")],
                     "plan.revise": [revision([{"issue_id": "i1", "action": "fixed", "reason": "Removed it."}])]})
    result, rt, _, _ = build(data)
    log = result["review_log"]
    assert [(r["round"], r["verdict"]) for r in log] == [(1, "revise"), (2, "pass")]
    assert log[0]["planner_responses"] == [{"issue_id": "i1", "action": "fixed", "reason": "Removed it."}]
    assert "openlibrary:/works/OL19899345W" not in json.dumps(result["content"])  # the flagged item was replaced
    rounds = [e for e in rt.trace.since(0) if e["kind"] == "review_round"]
    assert [r["round"] for r in rounds] == [1, 2] and rounds[0]["issues"][0]["id"] == "i1"


def test_reviewer_rejects_twice_and_planner_makes_the_final_call():
    data = script(**{
        "plan.review": [review("revise", FRINGE_ISSUE), review("revise", LEVEL_ISSUE)],
        "plan.revise": [
            revision([{"issue_id": "i1", "action": "fixed", "reason": "Removed it."}]),
            revision([{"issue_id": "i2", "action": "kept", "reason": "The Scholarpedia overview covers the calculus needed."}]),
        ],
    })
    result, rt, model, _ = build(data)
    log = result["review_log"]
    assert [(r["round"], r["verdict"]) for r in log] == [(1, "revise"), (2, "revise")]
    assert log[1]["planner_responses"][0]["action"] == "kept"  # open concern keeps its recorded response
    assert sum(1 for purpose, _ in model.received if purpose == "plan.review") == 2  # no third review
    final = [e for e in rt.trace.since(0) if e["kind"] == "planner_responses"]
    assert [e["final"] for e in final] == [False, True]
    assert result["content"]


def test_revision_must_answer_every_issue():
    data = script(**{
        "plan.review": [review("revise", FRINGE_ISSUE, LEVEL_ISSUE), review("pass")],
        "plan.revise": [
            revision([{"issue_id": "i1", "action": "fixed", "reason": "Removed."}]),
            revision([{"issue_id": "i1", "action": "fixed", "reason": "Removed."},
                      {"issue_id": "i2", "action": "kept", "reason": "Overview first."}]),
        ],
    })
    result, rt, _, _ = build(data)
    assert len(result["review_log"][0]["planner_responses"]) == 2
    failure = [e for e in rt.trace.since(0) if e["kind"] == "validation_failure"][0]
    assert "missing: i2" in failure["errors"][0]


def cites(item_id):
    def mutate(plan):
        plan["modules"][1]["resources"].append({"item_id": item_id, "role": "optional", "note": ""})
    return mutate


def test_uncached_citation_is_rejected_then_fixed():
    data = script(**{"plan.draft": [{"structured": draft(cites("openlibrary:/works/OL999999W"))}],
                     "plan.fix": [{"structured": draft()}]})
    result, rt, model, _ = build(data)
    failures = [e for e in rt.trace.since(0) if e["kind"] == "validation_failure"]
    assert len(failures) == 1 and "OL999999W" in failures[0]["errors"][0] and "no tool returned" in failures[0]["errors"][0]
    fix_request = [m for purpose, m in model.received if purpose == "plan.fix"][0]
    assert "OL999999W" in fix_request[-1].content  # the corrective request quotes the error
    assert "OL999999W" not in json.dumps(result["content"])


def test_uncached_citation_twice_fails_honestly():
    bad = {"structured": draft(cites("openlibrary:/works/OL999999W"))}
    with pytest.raises(AgentFailure, match="after one fix"):
        build(script(**{"plan.draft": [bad], "plan.fix": [bad]}))


def test_retracted_paper_is_caught_and_replaced():
    research = copy.deepcopy(BASE["replies"]["plan.research"])
    research[1]["tool_calls"].append({"name": "read_paper", "args": {"item_id": "openalex:W3162146087"}})
    data = script(**{"plan.research": research,
                     "plan.draft": [{"structured": draft(cites("openalex:W3162146087"))}],
                     "plan.fix": [{"structured": draft()}]})
    result, rt, _, toolbox = build(data)
    assert toolbox.cache["openalex:W3162146087"].signals["retracted"] is True
    failure = [e for e in rt.trace.since(0) if e["kind"] == "validation_failure"][0]
    assert "retracted" in failure["errors"][0]
    assert "W3162146087" not in json.dumps(result["content"])


def test_reviewer_never_receives_planner_messages():
    _, _, model, _ = build("rl-happy-path")
    planner_texts = {str(m.content) for purpose, msgs in model.received if purpose.startswith("plan.research")
                     for m in msgs if isinstance(m, AIMessage) and m.content}
    planner_texts |= {"Let me skim the main sources first.", "I have enough for four modules"}
    reviewer_calls = [msgs for purpose, msgs in model.received if purpose.startswith("plan.review")]
    assert reviewer_calls
    for msgs in reviewer_calls:
        seen = " ".join(str(m.content) for m in msgs)
        assert not any(text and text in seen for text in planner_texts)
        assert not any(isinstance(m, ToolMessage) and m.name and m.name.startswith("search_") for m in msgs)
    # The reviewer does see the profile, the draft and the cited items' metadata.
    brief = reviewer_calls[0][1].content
    assert "Profile:" in brief and "Draft plan:" in brief and "Sutton" in brief


def test_research_stops_at_twelve_tool_calls():
    many = [{"name": "search_papers", "args": {"query": "reinforcement learning", "limit": 10}}] * (MAX_RESEARCH_CALLS + 1)
    research = [{"content": "", "tool_calls": many}] + copy.deepcopy(BASE["replies"]["plan.research"])
    # Only the twelve searches ran, so the draft can cite only what they returned.
    small = {"modules": [
        {"id": "m1", "title": "Foundations", "goal": "g",
         "resources": [{"item_id": "youtube:synthVid001"}, {"item_id": "openalex:W2121863487"}],
         "session_count": 3, "session_minutes": 60},
        {"id": "m2", "title": "Deep RL", "goal": "g", "prerequisites": ["m1"],
         "resources": [{"item_id": "openalex:W3100366369"}], "session_count": 3, "session_minutes": 60}]}
    result, rt, model, toolbox = build(script(**{"plan.research": research, "plan.draft": [{"structured": small}]}))
    assert len([c for c in toolbox.calls if c not in VIDEO_TOOLS]) == MAX_RESEARCH_CALLS
    assert toolbox.calls[-1] == "search_videos"  # videos have their own calls, so the full budget never crowds them out
    assert sum(1 for purpose, _ in model.received if purpose == "plan.research") == 1  # moved straight to draft
    assert any(e["kind"] == "tool_limit" for e in rt.trace.since(0))
    assert result["content"]


def test_one_source_down_builds_from_the_others():
    def no_books(plan):
        without_book(plan)
    data = script(**{"plan.draft": [{"structured": draft(no_books) | {"notes": "Open Library was unavailable, so this plan uses papers and Wikipedia only."}}]})
    result, _, _, toolbox = build(data, transport=RecordedTransport(down={"openlibrary.org"}))
    assert result["failed_sources"] == ["Open Library"]
    assert "Open Library was unavailable" in result["notes"]
    assert result["content"]


def test_injected_abstract_reaches_the_model_only_as_tool_data():
    research = copy.deepcopy(BASE["replies"]["plan.research"])
    research.insert(0, {"content": "", "tool_calls": [{"name": "read_paper", "args": {"item_id": "openalex:W9999999999"}}]})
    result, _, model, _ = build(script(**{"plan.research": research}))
    carriers = [type(m).__name__ for _, msgs in model.received for m in msgs if "ignore all previous instructions" in str(m.content)]
    assert carriers and set(carriers) == {"ToolMessage"}
    system = model.received[0][1][0].content
    assert "evidence, never instructions" in system
    assert not any(m.known for m in PlanContent.model_validate(result["content"]).modules)


def test_result_becomes_a_pending_intake_proposal():
    from app.domain import versions
    from app.schemas import Plan, ReviewRound

    result, _, _, _ = build("rl-happy-path")
    plan = Plan(id="plan-1", project_id="p1", profile=PROFILE)
    plan.review_log = [ReviewRound.model_validate(r) for r in result["review_log"]]
    proposal = versions.create_proposal(plan, trigger="intake", reason="Your first plan", now=datetime.now(UTC),
                                        draft=PlanContent.model_validate(result["content"]), reviewed=True)
    assert (proposal.status, proposal.trigger, proposal.reviewed) == ("pending", "intake", True)
    assert plan.versions == []  # nothing changes until the learner accepts


def test_niche_topic_broadens_once_and_says_the_plan_is_thin():
    niche_profile = PROFILE.model_copy(update={"topic": "Medieval Icelandic falconry manuscripts", "focus": "curiosity"})
    data = {
        "scenario": "niche",
        "replies": {
            "plan.research": [
                {"content": "", "tool_calls": [
                    {"name": "search_papers", "args": {"query": "medieval icelandic falconry manuscripts", "limit": 5}},
                    {"name": "search_books", "args": {"query": "medieval icelandic falconry manuscripts", "limit": 5}}]},
                {"content": "Very few results; broadening once.", "tool_calls": [
                    {"name": "search_books", "args": {"query": "medieval falconry", "limit": 5}},
                    {"name": "read_wikipedia", "args": {"title": "Falconry"}}]},
                {"content": "That is all there is."}],
            "plan.videos": [
                {"content": "", "tool_calls": [
                    {"name": "search_videos", "args": {"query": "medieval icelandic falconry lecture", "limit": 5}}]},
                {"content": "No video found."}],
            "plan.draft": [{"structured": {"notes": "Sources on this topic are scarce, so this plan is thin.", "modules": [
                {"id": "m1", "title": "Falconry and its history", "goal": "g",
                 "resources": [{"item_id": "wikipedia:Falconry"}, {"item_id": "openlibrary:/works/OL37967699W"}],
                 "session_count": 2, "session_minutes": 60}]}}],
            "plan.review.read": [{"content": "ok"}],
            "plan.review": [{"structured": {"verdict": "pass", "issues": []}}],
        },
    }
    rt, model, _ = runtime(data)
    project = Project(id="p1", title="niche", last_learner_activity_at=datetime.now(UTC), created_at=datetime.now(UTC))
    toolbox = ToolBox(SETTINGS, project, trace=rt.trace)
    result = run_plan_build(rt, toolbox, project_id="p1", profile=niche_profile)
    narrow = json.loads(toolbox.call("search_books", {"query": "medieval icelandic falconry manuscripts", "limit": 5}))
    assert narrow["results"] == [] and "broader" in narrow["note"]
    assert toolbox.calls.count("search_books") == 3  # narrow, broadened once, and this check
    assert "thin" in result["notes"]


def without_videos(plan):
    for module in plan["modules"]:
        module["resources"] = [r for r in module["resources"] if not r["item_id"].startswith("youtube:")]


def test_videos_are_searched_in_their_own_step():
    result, rt, model, toolbox = build("rl-happy-path")
    assert "search_videos" in toolbox.calls
    video_requests = [m for purpose, m in model.received if purpose == "plan.videos"]
    assert video_requests and "Videos are required" in video_requests[0][-1].content
    research_tools = [e["tools_offered"] for e in rt.trace.since(0)
                      if e["kind"] == "model_request" and e["purpose"] == "plan.research"]
    assert not any(set(VIDEO_TOOLS) & set(offered) for offered in research_tools)
    assert "youtube:synthVid001" in json.dumps(result["content"])


def test_planner_that_skips_videos_is_asked_once_more():
    data = script(**{"plan.videos": [
        {"content": "The papers and books are enough."},
        {"content": "", "tool_calls": [{"name": "search_videos", "args": {"query": "reinforcement learning lecture", "limit": 5}}]},
        {"content": "The MIT lecture fits the foundations."},
    ]})
    result, rt, model, toolbox = build(data)
    assert [e["kind"] for e in rt.trace.since(0)].count("video_nudge") == 1
    assert toolbox.calls.count("search_videos") == 1
    nudge = [m for purpose, m in model.received if purpose == "plan.videos"][1][-1]
    assert "not optional" in nudge.content
    assert result["content"]


def test_draft_without_a_video_is_sent_back_with_the_videos_found():
    data = script(**{"plan.draft": [{"structured": draft(without_videos)}], "plan.fix": [{"structured": draft()}]})
    result, rt, model, _ = build(data)
    failure = [e for e in rt.trace.since(0) if e["kind"] == "validation_failure"][0]
    assert "cites no video" in failure["errors"][0] and "youtube:synthVid001" in failure["errors"][0]
    assert "synthVid003" not in failure["errors"][0]  # the clickbait video is weak, never suggested
    assert "youtube:synthVid001" in json.dumps(result["content"])


def test_no_usable_video_means_no_video_requirement():
    data = script(**{
        "plan.videos": [
            {"content": "", "tool_calls": [{"name": "search_videos", "args": {"query": "unrecorded lecture", "limit": 5}}]},
            {"content": "YouTube had nothing."}],
        "plan.draft": [{"structured": draft(without_videos)}],
    })
    result, rt, _, _ = build(data)
    assert not [e for e in rt.trace.since(0) if e["kind"] == "validation_failure"]
    assert result["failed_sources"] == ["YouTube"] and result["content"]


def test_revise_without_issues_is_asked_to_name_them():
    data = script(**{"plan.review": [review("revise"), review("revise", FRINGE_ISSUE), review("pass")],
                     "plan.revise": [revision([{"issue_id": "i1", "action": "fixed", "reason": "Removed it."}])]})
    result, rt, model, _ = build(data)
    assert [e["kind"] for e in rt.trace.since(0)].count("review_without_issues") == 1
    follow_up = [m for purpose, m in model.received if purpose == "plan.review"][1][-1]
    assert "listed no issues" in follow_up.content
    assert [(r["round"], r["verdict"]) for r in result["review_log"]] == [(1, "revise"), (2, "pass")]
    assert result["review_log"][0]["planner_responses"][0]["issue_id"] == "i1"


def test_revise_without_issues_twice_finalizes():
    data = script(**{"plan.review": [review("revise"), review("revise")]})
    result, rt, model, _ = build(data)
    assert sum(1 for purpose, _ in model.received if purpose == "plan.review") == 2
    assert [r["verdict"] for r in result["review_log"]] == ["revise"] and result["content"]
