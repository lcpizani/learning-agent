"""Milestone 6: plan build with the review loop, on the scripted model and recorded sources."""

import copy
import json
import re
from datetime import UTC, datetime

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from app.config import APP_ROOT, load_settings
from app.graphs.common import AgentFailure
from app.graphs.plan_build import (
    MAX_FIRST_BATCH, MAX_SOURCE_CALLS, READ_DETAIL_LIMIT, RESUMABLE, SOURCES_INTRO, SUMMARY_LIMIT, merge_revision,
    run_plan_build, source_entry,
)
from app.schemas import DraftPlan, PlanContent, PlannerRevision, Profile, Project, SourceItem
from app.service import build_summary
from app.tools.http import RecordedTransport, source_client
from app.tools.registry import VIDEO_TOOLS, ToolBox
from tests.graph_helpers import runtime

SETTINGS = load_settings({"LEARNING_AGENT_MODE": "fixture"})
BASE = json.loads(open("fixtures/scripts/rl-happy-path.json").read())
FIRST = BASE["replies"]["plan.sources"][0]["structured"]["requests"]
READS = BASE["replies"]["plan.sources.more"][0]["structured"]["requests"]
PROFILE = Profile(
    topic="Reinforcement learning", focus="research", level="beginner", goal="Read and critique RL papers",
    weekly_hours=3, timeframe_weeks=6, start_date="2026-10-26", session_days=["mon", "wed", "fri"], session_minutes=60,
)
FRINGE_ISSUE = {"id": "i1", "severity": "medium", "target": "openlibrary:/works/OL19899345W",
                "text": "This early edited collection is not an introduction; a beginner may struggle."}
LEVEL_ISSUE = {"id": "i2", "severity": "high", "target": "m3",
               "text": "Module 3 assumes calculus the learner did not mention."}
BOOK = "openlibrary:/works/OL19899345W"


def script(**replies):
    data = copy.deepcopy(BASE)
    data["replies"].update(replies)
    return data


def sources(*requests):
    return [{"structured": {"requests": list(requests)}}]


def draft(mutate=None):
    plan = copy.deepcopy(BASE["replies"]["plan.draft"][0]["structured"])
    if mutate:
        mutate(plan)
    return plan


def without_book(plan):
    plan["modules"][0]["resources"] = [r for r in plan["modules"][0]["resources"] if "openlibrary" not in r["item_id"]]


def revision(responses, **patch):
    """A patch: by default the first module without the fringe book, the rest unchanged."""
    patch.setdefault("changed_modules", [draft(without_book)["modules"][0]])
    return {"structured": {"responses": responses, **patch}}


def review(verdict, *issues):
    return {"structured": {"verdict": verdict, "issues": list(issues)}}


def new_project():
    return Project(id="p1", title="RL", last_learner_activity_at=datetime.now(UTC), created_at=datetime.now(UTC))


def build(data, transport=None, rt_model=None, project=None, **options):
    rt, model, _ = rt_model or runtime(data)
    project = project or new_project()  # the source cache lives on the project, as in the app
    toolbox = ToolBox(SETTINGS, project, trace=rt.trace, http=source_client(SETTINGS, transport) if transport else None)
    result = run_plan_build(rt, toolbox, project_id="p1", profile=PROFILE, request="The learner's first plan.", **options)
    return result, rt, model, toolbox


def purposes(model):
    return [purpose for purpose, _ in model.received]


def report(model, purpose):
    """The source report the planner got in its (first) request for this purpose."""
    messages = [m for p, m in model.received if p == purpose][0]
    text = next(str(m.content) for m in messages if "<sources>" in str(m.content))
    return json.loads(text.split("<sources>\n", 1)[1].split("\n</sources>", 1)[0])


def test_pass_at_once_produces_a_validated_plan():
    result, rt, model, toolbox = build("rl-happy-path")
    content = PlanContent.model_validate(result["content"])
    assert [m.id for m in content.modules] == ["m1", "m2", "m3", "m4"]
    assert sum(len(m.sessions) for m in content.modules) == 17
    assert [r["round"] for r in result["review_log"]] == [1] and result["review_log"][0]["verdict"] == "pass"
    cited = {r.item_id for m in content.modules for r in m.resources}
    assert cited <= set(toolbox.cache)
    assert len(toolbox.calls) == 12  # 6 searches (one of them for videos) and 6 reads
    kinds = [e["kind"] for e in rt.trace.since(0)]
    assert kinds.count("review_round") == 1 and "validation_passed" in kinds


def test_a_plan_build_is_a_few_small_calls():
    _, _, model, _ = build("rl-happy-path")
    # Two batched source calls instead of a tool loop, then the draft and the review.
    assert purposes(model) == ["plan.sources", "plan.sources.more", "plan.draft", "plan.review.read", "plan.review"]
    for purpose in ("plan.sources.more", "plan.draft"):
        [messages] = [m for p, m in model.received if p == purpose]
        # the instructions and one message with the source report and the ask: no growing transcript, no tool turns
        assert [type(m).__name__ for m in messages] == ["SystemMessage", "HumanMessage"]
        assert messages[1].content.startswith(SOURCES_INTRO) and "Tools:" not in messages[1].content
    listed = report(model, "plan.draft")["sources"]
    assert {e["item_id"] for e in listed} >= {"openalex:W2121863487", "youtube:synthVid001", "wikipedia:Q-learning"}
    assert all(len(e.get("summary", "")) <= SUMMARY_LIMIT and len(e.get("details", "")) <= READ_DETAIL_LIMIT for e in listed)
    assert all(e["item_id"].count(":") >= 1 and "url" not in e for e in listed)


def test_source_entry_keeps_only_what_the_planner_needs():
    video = SourceItem(id="youtube:x", kind="video", title="RL lecture", authors=["MIT"], year=2020, url="https://y",
                       summary="word " * 400, signals={"channel": "MIT", "quality": "strong", "quality_score": 90,
                                                       "duration_minutes": 50, "views": None})
    entry = source_entry(video)
    assert entry["channel"] == "MIT" and entry["quality"] == "strong" and "views" not in entry and "url" not in entry
    assert "authors" not in entry and len(entry["summary"]) <= SUMMARY_LIMIT and entry["summary"].endswith("…")
    paper = SourceItem(id="openalex:W1", kind="paper", title="P", signals={"citations": 0, "retracted": False})
    assert source_entry(paper) == {"item_id": "openalex:W1", "kind": "paper", "title": "P", "citations": 0}
    retracted = paper.model_copy(update={"signals": {"retracted": True}})
    assert source_entry(retracted)["retracted"] is True


def test_one_revision_then_pass():
    data = script(**{"plan.review": [review("revise", FRINGE_ISSUE), review("pass")],
                     "plan.revise": [revision([{"issue_id": "i1", "action": "fixed", "reason": "Removed it."}])]})
    result, rt, _, _ = build(data)
    log = result["review_log"]
    assert [(r["round"], r["verdict"]) for r in log] == [(1, "revise"), (2, "pass")]
    assert log[0]["planner_responses"] == [{"issue_id": "i1", "action": "fixed", "reason": "Removed it."}]
    assert BOOK not in json.dumps(result["content"])  # the flagged item was replaced
    assert [m["id"] for m in result["content"]["modules"]] == ["m1", "m2", "m3", "m4"]  # the patch kept the rest
    rounds = [e for e in rt.trace.since(0) if e["kind"] == "review_round"]
    assert [r["round"] for r in rounds] == [1, 2] and rounds[0]["issues"][0]["id"] == "i1"
    [responses] = [e for e in rt.trace.since(0) if e["kind"] == "planner_responses"]
    assert responses["changed"] == ["m1"] and responses["removed"] == []


def test_reviewer_rejects_twice_and_planner_makes_the_final_call():
    data = script(**{
        "plan.review": [review("revise", FRINGE_ISSUE), review("revise", LEVEL_ISSUE)],
        "plan.revise": [
            revision([{"issue_id": "i1", "action": "fixed", "reason": "Removed it."}]),
            revision([{"issue_id": "i2", "action": "kept", "reason": "The Scholarpedia overview covers the calculus needed."}],
                     changed_modules=[]),
        ],
    })
    result, rt, model, _ = build(data)
    log = result["review_log"]
    assert [(r["round"], r["verdict"]) for r in log] == [(1, "revise"), (2, "revise")]
    assert log[1]["planner_responses"][0]["action"] == "kept"  # open concern keeps its recorded response
    assert purposes(model).count("plan.review") == 2  # no third review
    final = [e for e in rt.trace.since(0) if e["kind"] == "planner_responses"]
    assert [e["final"] for e in final] == [False, True]
    assert result["content"] and BOOK not in json.dumps(result["content"])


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


def test_a_patch_that_cannot_apply_gets_one_corrective_request():
    data = script(**{
        "plan.review": [review("revise", FRINGE_ISSUE), review("pass")],
        "plan.revise": [
            revision([{"issue_id": "i1", "action": "fixed", "reason": "Removed."}], removed_modules=["m9"]),
            revision([{"issue_id": "i1", "action": "fixed", "reason": "Removed."}]),
        ],
    })
    result, rt, model, _ = build(data)
    failure = [e for e in rt.trace.since(0) if e["kind"] == "validation_failure"][0]
    assert "does not have: m9" in failure["errors"][0]
    assert purposes(model).count("plan.revise") == 2 and BOOK not in json.dumps(result["content"])


def plan_of(*ids, notes=""):
    return DraftPlan.model_validate({"notes": notes, "modules": [
        {"id": i, "title": i.upper(), "goal": "g", "resources": [{"item_id": "x"}], "session_count": 1, "session_minutes": 30}
        for i in ids]})


def patch(**fields):
    return PlannerRevision.model_validate({"responses": [], **fields})


def module(module_id, title):
    return {"id": module_id, "title": title, "goal": "g", "resources": [{"item_id": "y"}], "session_count": 2,
            "session_minutes": 30}


def test_merge_revision_replaces_adds_removes_and_reorders():
    merged, errors = merge_revision(plan_of("m1", "m2", "m3", notes="old"), patch(
        changed_modules=[module("m2", "New m2"), module("m4", "Added")], removed_modules=["m3"]))
    assert errors == [] and [m.id for m in merged.modules] == ["m1", "m2", "m4"]
    assert merged.modules[1].title == "New m2" and merged.modules[0].title == "M1" and merged.notes == "old"
    merged, _ = merge_revision(plan_of("m1", "m2"), patch(module_order=["m2", "m1"], notes="new"))
    assert [m.id for m in merged.modules] == ["m2", "m1"] and merged.notes == "new"
    unchanged, _ = merge_revision(plan_of("m1", "m2"), patch())
    assert unchanged == plan_of("m1", "m2")


@pytest.mark.parametrize("fields, problem", [
    ({"removed_modules": ["m9"]}, "does not have: m9"),
    ({"removed_modules": ["m2", "m2"]}, "lists m2 more than once"),
    ({"changed_modules": [module("m1", "a"), module("m1", "b")]}, "more than once"),
    ({"changed_modules": [module("m1", "a")], "removed_modules": ["m1"]}, "both changed and removed"),
    ({"module_order": ["m1"]}, "every module id exactly once"),
    ({"module_order": ["m1", "m2", "m2"]}, "every module id exactly once"),
    ({"removed_modules": ["m1", "m2"]}, "removes every module"),
])
def test_merge_revision_refuses_a_patch_that_does_not_fit(fields, problem):
    merged, errors = merge_revision(plan_of("m1", "m2"), patch(**fields))
    assert merged is None and problem in " ".join(errors)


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
    reads = [*READS, {"tool": "read_paper", "args": {"item_id": "openalex:W3162146087"}}]
    data = script(**{"plan.sources.more": sources(*reads),
                     "plan.draft": [{"structured": draft(cites("openalex:W3162146087"))}],
                     "plan.fix": [{"structured": draft()}]})
    result, rt, model, toolbox = build(data)
    assert toolbox.cache["openalex:W3162146087"].signals["retracted"] is True
    listed = {e["item_id"]: e for e in report(model, "plan.draft")["sources"]}
    assert listed["openalex:W3162146087"]["retracted"] is True  # the planner is told
    failure = [e for e in rt.trace.since(0) if e["kind"] == "validation_failure"][0]
    assert "retracted" in failure["errors"][0]
    assert "W3162146087" not in json.dumps(result["content"])


def test_reviewer_never_receives_planner_messages():
    _, _, model, _ = build("rl-happy-path")
    reviewer_calls = [msgs for purpose, msgs in model.received if purpose.startswith("plan.review")]
    assert reviewer_calls
    for msgs in reviewer_calls:
        seen = " ".join(str(m.content) for m in msgs)
        assert "<sources>" not in seen and SOURCES_INTRO not in seen and "Find sources for this learner's plan" not in seen
    # The reviewer does see the profile, the draft and the cited items' metadata.
    brief = reviewer_calls[0][1].content
    assert "Profile:" in brief and "Draft plan:" in brief and "Sutton" in brief


# Cites only what the searches below can find.
SMALL = {"modules": [
    {"id": "m1", "title": "Foundations", "goal": "g",
     "resources": [{"item_id": "youtube:synthVid001"}, {"item_id": "openalex:W2121863487"}],
     "session_count": 3, "session_minutes": 60},
    {"id": "m2", "title": "Deep RL", "goal": "g", "prerequisites": ["m1"],
     "resources": [{"item_id": "openalex:W3100366369"}], "session_count": 3, "session_minutes": 60}]}


def test_sources_stop_at_the_limits():
    many = [{"tool": "search_papers", "args": {"query": "reinforcement learning", "limit": 10}}] * (MAX_FIRST_BATCH + 3)
    more = [*READS, *READS]  # more reads than the calls left
    result, rt, model, toolbox = build(script(**{"plan.sources": sources(*many), "plan.sources.more": sources(*more),
                                                 "plan.draft": [{"structured": SMALL}]}))
    # The first batch runs at most 10; it named no video, so one video search is added; the rest fill the 16.
    assert toolbox.calls[:MAX_FIRST_BATCH] == ["search_papers"] * MAX_FIRST_BATCH
    assert toolbox.calls[MAX_FIRST_BATCH] == "search_videos"
    assert len(toolbox.calls) == MAX_SOURCE_CALLS
    limits = [e for e in rt.trace.since(0) if e["kind"] == "tool_limit"]
    assert [(e["purpose"], e["dropped"]) for e in limits] == [("plan.sources", 3), ("plan.sources.more", 7)]
    # The planner is told what was skipped, and which request the application added.
    sent = report(model, "plan.draft")
    assert sum("skipped, over the limit" in p for p in sent["problems"]) == 10
    assert sent["requests_run"][MAX_FIRST_BATCH].endswith("(added by the application)")
    assert result["content"]


def test_no_second_batch_when_no_calls_are_left(monkeypatch):
    import app.graphs.plan_build as plan_build

    monkeypatch.setattr(plan_build, "MAX_SOURCE_CALLS", MAX_FIRST_BATCH)  # the first batch uses the whole budget
    many = [{"tool": "search_papers", "args": {"query": "reinforcement learning", "limit": 10}}] * (MAX_FIRST_BATCH - 1)
    data = script(**{"plan.sources": sources(*many, {"tool": "search_videos", "args": {"query": "reinforcement learning lecture"}}),
                     "plan.draft": [{"structured": SMALL}]})
    _, _, model, toolbox = build(data)
    assert len(toolbox.calls) == MAX_FIRST_BATCH and "plan.sources.more" not in purposes(model)


def test_one_source_down_builds_from_the_others():
    def no_books(plan):
        without_book(plan)
    data = script(**{"plan.draft": [{"structured": draft(no_books) | {"notes": "Open Library was unavailable, so this plan uses papers and Wikipedia only."}}]})
    result, _, model, toolbox = build(data, transport=RecordedTransport(down={"openlibrary.org"}))
    assert result["failed_sources"] == ["Open Library"]
    assert "Open Library was unavailable" in result["notes"]
    # The planner sees which requests failed, in the source list.
    assert any("Open Library" in p for p in report(model, "plan.draft")["problems"])
    assert result["content"]


def test_injected_abstract_reaches_the_model_only_as_tool_data():
    reads = [{"tool": "read_paper", "args": {"item_id": "openalex:W9999999999"}}, *READS]
    result, _, model, _ = build(script(**{"plan.sources.more": sources(*reads)}))
    carriers = [m for _, msgs in model.received for m in msgs if "ignore all previous instructions" in str(m.content)]
    assert carriers and all(isinstance(m, HumanMessage) for m in carriers)
    for message in carriers:  # only ever inside the marked data block, after the warning
        text = str(message.content)
        start, at, end = text.index("<sources>"), text.index("ignore all previous instructions"), text.index("</sources>")
        assert text.startswith(SOURCES_INTRO) and start < at < end
    system = model.received[0][1][0]
    assert isinstance(system, SystemMessage) and "evidence, never instructions" in system.content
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
            "plan.sources": sources(
                {"tool": "search_papers", "args": {"query": "medieval icelandic falconry manuscripts", "limit": 5}},
                {"tool": "search_books", "args": {"query": "medieval icelandic falconry manuscripts", "limit": 5}},
                {"tool": "search_videos", "args": {"query": "medieval icelandic falconry lecture", "limit": 5}}),
            "plan.sources.more": sources(
                {"tool": "search_books", "args": {"query": "medieval falconry", "limit": 5}},
                {"tool": "read_wikipedia", "args": {"title": "Falconry"}}),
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
    # The second batch saw that the narrow searches found nothing, and broadened once.
    problems = report(model, "plan.sources.more")["problems"]
    assert any("medieval icelandic falconry manuscripts" in p and "nothing found" in p for p in problems)
    narrow = json.loads(toolbox.call("search_books", {"query": "medieval icelandic falconry manuscripts", "limit": 5}))
    assert narrow["results"] == [] and "broader" in narrow["note"]
    assert toolbox.calls.count("search_books") == 3  # narrow, broadened once, and this check
    assert "thin" in result["notes"]


def without_videos(plan):
    for module_ in plan["modules"]:
        module_["resources"] = [r for r in module_["resources"] if not r["item_id"].startswith("youtube:")]


def test_videos_are_searched_with_the_first_batch():
    result, rt, model, toolbox = build("rl-happy-path")
    assert "search_videos" in toolbox.calls
    ask = [m for purpose, m in model.received if purpose == "plan.sources"][0][-1].content
    assert "Videos are required" in ask and "search_videos(query, limit?)" in ask
    assert not [e for e in rt.trace.since(0) if e["kind"] == "video_search_added"]
    assert "youtube:synthVid001" in json.dumps(result["content"])


def test_planner_that_names_no_video_gets_one_search_added():
    no_video = [r for r in FIRST if r["tool"] not in VIDEO_TOOLS]
    result, rt, model, toolbox = build(script(**{"plan.sources": sources(*no_video)}))
    [added] = [e for e in rt.trace.since(0) if e["kind"] == "video_search_added"]
    assert added["query"] == "reinforcement learning lecture"
    assert toolbox.calls.count("search_videos") == 1
    [video_call] = [e for e in rt.trace.since(0) if e["kind"] == "tool_call" and e["tool"] == "search_videos"]
    assert video_call["args"]["limit"] == 5  # a few videos, not a full page
    assert "youtube:synthVid001" in json.dumps(result["content"])


def test_draft_without_a_video_is_sent_back_with_the_videos_found():
    data = script(**{"plan.draft": [{"structured": draft(without_videos)}], "plan.fix": [{"structured": draft()}]})
    result, rt, model, _ = build(data)
    failure = [e for e in rt.trace.since(0) if e["kind"] == "validation_failure"][0]
    assert "cites no video" in failure["errors"][0] and "youtube:synthVid001" in failure["errors"][0]
    assert "synthVid003" not in failure["errors"][0]  # the clickbait video is weak, never suggested
    assert "youtube:synthVid001" in json.dumps(result["content"])


def test_no_usable_video_means_no_video_requirement():
    unrecorded = [r for r in FIRST if r["tool"] not in VIDEO_TOOLS] + [
        {"tool": "search_videos", "args": {"query": "unrecorded lecture", "limit": 5}}]
    data = script(**{"plan.sources": sources(*unrecorded), "plan.draft": [{"structured": draft(without_videos)}]})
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
    assert purposes(model).count("plan.review") == 2
    assert [r["verdict"] for r in result["review_log"]] == ["revise"] and result["content"]


# Resuming a build that stopped part-way


def test_a_build_that_stopped_at_a_model_step_resumes_there():
    data = script(**{"plan.draft": []})
    rt, model, scripted = runtime(data)
    project = new_project()
    with pytest.raises(AgentFailure):
        build(data, rt_model=(rt, model, scripted), project=project, thread_id="build-1")
    calls_before = len(model.received)
    scripted.replies["plan.draft"] = copy.deepcopy(BASE["replies"]["plan.draft"])
    seq = rt.trace.last_seq
    result, _, _, toolbox = build(data, rt_model=(rt, model, scripted), project=project, thread_id="build-1", resume=True)
    assert [e["step"] for e in rt.trace.since(seq) if e["kind"] == "plan_build_resumed"] == [["draft"]]
    # Only the failed step and what follows ran again: no searches.
    assert purposes(model)[calls_before] == "plan.draft" and "plan.sources" not in purposes(model)[calls_before:]
    assert toolbox.calls == [] or all(c.startswith("read_") for c in toolbox.calls)  # no search ran on resume
    assert result["content"]
    assert rt.checkpointer.get_tuple({"configurable": {"thread_id": "build-1"}}) is None  # finished: steps deleted


def test_a_failed_revision_keeps_the_validated_draft():
    data = script(**{"plan.review": [review("revise", FRINGE_ISSUE)], "plan.revise": []})
    result, rt, model, _ = build(data)
    assert result["content"] and BOOK in json.dumps(result["content"])  # the reviewed draft, unrevised
    [skip] = [e for e in rt.trace.since(0) if e["kind"] == "step_skipped"]
    assert skip["purpose"] == "plan.revise" and skip["instead"] == "keeping the validated draft"


def test_a_failed_review_keeps_the_validated_draft():
    data = script(**{"plan.review": []})
    result, rt, _, _ = build(data)
    assert result["content"]
    assert [e["purpose"] for e in rt.trace.since(0) if e["kind"] == "step_skipped"] == ["plan.review"]


def test_ready_summary_counts_sources_and_review_rounds():
    once, _, _, _ = build("rl-happy-path")
    sources = len(once["source_ids"])
    assert sources > 1 and build_summary(once) == f"Built from {sources} sources · checked in 1 round"
    twice, _, _, _ = build(script(**{"plan.review": [review("revise", FRINGE_ISSUE), review("pass")],
                                     "plan.revise": [revision([{"issue_id": "i1", "action": "fixed", "reason": "Removed it."}])]}))
    assert build_summary(twice) == f"Built from {len(twice['source_ids'])} sources · checked in 2 rounds"
    fixed, _, _, _ = build(script(**{"plan.draft": [{"structured": draft(cites("openlibrary:/works/OL999999W"))}],
                                     "plan.fix": [{"structured": draft()}]}))
    assert build_summary(fixed) == f"Built from {len(fixed['source_ids'])} sources · checked in 1 round"  # no fix count
    unreviewed, _, _, _ = build(script(**{"plan.review": []}))
    assert build_summary(unreviewed) == f"Built from {len(unreviewed['source_ids'])} sources"  # a skipped review is no round
    assert build_summary({"source_ids": ["a"], "review_log": []}) == "Built from 1 source"
    assert build_summary({"review_log": [{}]}) == "Checked in 1 round" and build_summary({}) == ""


def test_failing_to_ask_for_more_sources_drafts_with_the_first_ones():
    data = script(**{"plan.sources.more": []})
    rt, model, scripted = runtime(data)
    with pytest.raises(AgentFailure):  # the scripted draft cites reads that were skipped, so validation stops it later
        build(data, rt_model=(rt, model, scripted))
    assert purposes(model)[purposes(model).index("plan.sources.more") + 1] == "plan.draft"
    # The fixture has no plan.fix reply: that fails loudly at the fix instead of being skipped like an unreadable one.
    assert [e["purpose"] for e in rt.trace.since(0) if e["kind"] == "step_skipped"] == ["plan.sources.more"]


def test_a_finished_build_deletes_its_saved_steps():
    rt, model, scripted = runtime("rl-happy-path")
    build("rl-happy-path", rt_model=(rt, model, scripted), thread_id="build-1")
    assert rt.checkpointer.get_tuple({"configurable": {"thread_id": "build-1"}}) is None


def test_reads_add_what_they_returned_to_the_list():
    _, _, model, _ = build("rl-happy-path")
    listed = {e["item_id"]: e for e in report(model, "plan.draft")["sources"]}
    book = listed[BOOK]
    assert "details" in book and "summary" not in book  # read: the details replace the short summary
    assert '"subjects"' in book["details"] or '"description"' in book["details"]
    assert "details" not in listed["openalex:W3100366369"]  # found by a search, never read


def test_a_build_that_stopped_in_code_starts_over():
    bad = {"structured": draft(cites("openlibrary:/works/OL999999W"))}
    data = script(**{"plan.draft": [bad], "plan.fix": [bad]})
    rt, model, scripted = runtime(data)
    project = new_project()
    with pytest.raises(AgentFailure, match="after one fix"):
        build(data, rt_model=(rt, model, scripted), project=project, thread_id="build-1")
    scripted.replies["plan.draft"] = [{"structured": draft()}]
    scripted._cursor.pop("plan.draft")
    seq = rt.trace.last_seq
    result, _, _, _ = build(data, rt_model=(rt, model, scripted), project=project, thread_id="build-1", resume=True)
    assert not [e for e in rt.trace.since(seq) if e["kind"] == "plan_build_resumed"]
    assert purposes(model).count("plan.sources") == 2 and result["content"]


def test_a_new_build_on_the_same_thread_starts_clean():
    data = script(**{"plan.review": [review("revise", FRINGE_ISSUE), review("pass"), review("pass")],
                     "plan.revise": [revision([{"issue_id": "i1", "action": "fixed", "reason": "Removed it."}])]})
    rt, model, scripted = runtime(data)
    project = new_project()
    first, _, _, _ = build(data, rt_model=(rt, model, scripted), project=project, thread_id="build-1")
    second, _, _, _ = build(data, rt_model=(rt, model, scripted), project=project, thread_id="build-1")
    assert len(first["review_log"]) == 2
    assert [(r["round"], r["verdict"]) for r in second["review_log"]] == [(1, "pass")]  # nothing carried over
    assert BOOK in json.dumps(second["content"])  # the second draft was never revised


def test_a_plan_that_still_does_not_fit_after_its_fix_is_trimmed_to_fit():
    def crowded(plan):
        plan["modules"][0]["session_count"] = 20
    data = script(**{"plan.draft": [{"structured": draft(crowded)}], "plan.fix": [{"structured": draft(crowded)}]})
    result, rt, model, _ = build(data)
    [trim] = [e for e in rt.trace.since(0) if e["kind"] == "sessions_trimmed"]
    first = DraftPlan.model_validate(BASE["replies"]["plan.draft"][0]["structured"]).modules[0].id
    assert list(trim["modules"]) == [first] and f"I removed 14 sessions from {first}." in result["notes"]
    assert result["content"]


def test_cited_ids_missing_their_source_prefix_are_mapped_back():
    def bare(plan):
        for module in plan["modules"]:
            for ref in module["resources"]:
                ref["item_id"] = ref["item_id"].split(":", 1)[-1]
    result, rt, _, _ = build(script(**{"plan.draft": [{"structured": draft(bare)}]}))
    [repair] = [e for e in rt.trace.since(0) if e["kind"] == "ids_repaired"]
    assert repair["mapped"] and all(":" in full for full in repair["mapped"].values())
    assert result["content"] and "plan.fix" not in [e.get("purpose") for e in rt.trace.since(0)]


def test_sessions_longer_than_the_learners_are_split_without_asking_the_planner():
    def long(plan):
        plan["modules"][0]["session_count"], plan["modules"][0]["session_minutes"] = 1, 120  # the learner has 60
    result, rt, model, _ = build(script(**{"plan.draft": [{"structured": draft(long)}]}))
    [split] = [e for e in rt.trace.since(0) if e["kind"] == "sessions_split"]
    first = DraftPlan.model_validate(BASE["replies"]["plan.draft"][0]["structured"]).modules[0].id
    assert split["modules"] == {first: [1, 120, 2]}  # the same two hours, as two sessions of 60
    assert "plan.fix" not in purposes(model) and result["content"]


def test_an_unreadable_fix_keeps_the_draft_and_trims_it_to_fit():
    def crowded(plan):
        plan["modules"][0]["session_count"] = 20
    broken = {"content": '{"modules": [{"id": "m1", {"item_id": "x", "role": "core", "note": ""}'}
    data = script(**{"plan.draft": [{"structured": draft(crowded)}], "plan.fix": [broken, broken]})
    result, rt, _, _ = build(data)
    assert [e["purpose"] for e in rt.trace.since(0) if e["kind"] == "step_skipped"] == ["plan.fix"]
    assert [e for e in rt.trace.since(0) if e["kind"] == "sessions_trimmed"] and result["content"]


def test_sessions_beyond_the_cap_of_twenty_are_noted():
    def huge(plan):
        plan["modules"][0]["session_count"], plan["modules"][0]["session_minutes"] = 15, 240  # 60 hours at 60 minutes
    result, rt, _, _ = build(script(**{"plan.draft": [{"structured": draft(huge)}],
                                       "plan.fix": [{"structured": draft(huge)}]}))
    [split] = [e for e in rt.trace.since(0) if e["kind"] == "sessions_split"][:1]
    assert list(split["modules"].values())[0] == [15, 240, 20]
    assert "at most 20 sessions" in result["notes"]


def test_a_fresh_build_does_not_inherit_a_failed_runs_state():
    from app.graphs.plan_build import build_plan_graph
    data = script(**{"plan.fix": [{"content": "not json"}, {"content": "still not json"}]})
    rt, model, scripted = runtime(data)
    project = new_project()
    def bad(plan):
        plan["modules"][0]["session_count"] = 20
        plan["modules"][1]["resources"] = [{"item_id": "missing:item"}]  # trimming cannot fix this
    scripted.replies["plan.draft"] = [{"structured": draft(bad)}]
    with pytest.raises(AgentFailure):
        build(data, rt_model=(rt, model, scripted), project=project, thread_id="build-1")
    scripted.replies["plan.draft"] = [{"structured": draft()}]
    scripted._cursor.pop("plan.draft")
    result, _, _, _ = build(data, rt_model=(rt, model, scripted), project=project, thread_id="build-1", resume=True)
    assert result["content"] and not result.get("fixed") and not result.get("fix_error")


APP_JS = (APP_ROOT / "static" / "app.js").read_text()
NOT_MODEL_STEPS = {"plan.validate"}  # labels validation events in the trace; no model request has it


def js_map(name):
    """A constant object of numbers in the dashboard script, such as BUILD_STAGE_OF."""
    body = re.search(rf"const {name} = {{(.*?)}};", APP_JS, re.S).group(1)
    return {key: int(value) for key, value in re.findall(r'"?([\w.]+)"?: (\d+)', body)}


def test_the_dashboard_stage_map_covers_every_build_step():
    stage_of, resumed = js_map("BUILD_STAGE_OF"), js_map("RESUMED_STAGE")
    graph = (APP_ROOT / "app" / "graphs" / "plan_build.py").read_text()
    assert set(stage_of) == set(re.findall(r'purpose="(plan\.[\w.]+)"', graph)) - NOT_MODEL_STEPS
    assert set(resumed) == RESUMABLE
    asked = set()
    for data in ("rl-happy-path", script(**{"plan.review": [review("revise", FRINGE_ISSUE), review("pass")],
                                            "plan.revise": [revision([{"issue_id": "i1", "action": "fixed", "reason": "Removed it."}])],
                                            "plan.draft": [{"structured": draft(cites("openlibrary:/works/OL999999W"))}],
                                            "plan.fix": [{"structured": draft()}]})):
        _, rt, _, _ = build(data)
        asked |= {e["purpose"] for e in rt.trace.since(0) if e["kind"] == "model_request"}
    assert asked == set(stage_of)  # every step the stages name really runs, and nothing runs unnamed
    # the stages follow the graph's order, and the card never names the reviewer
    assert [stage_of[p] for p in ("plan.sources", "plan.sources.more", "plan.draft", "plan.review", "plan.revise")] == [1, 2, 3, 4, 5]
    names = re.search(r"const BUILD_STAGES = \[(.*?)\];", APP_JS).group(1)
    progress = re.search(r"const PROGRESS_STEPS = {(.*?)};", APP_JS, re.S).group(1)
    labels = names + "".join(re.findall(r'"plan\.[\w.]+": ("[^"]*")', progress)) + "Checking the changes"
    assert "review" not in labels.lower()
