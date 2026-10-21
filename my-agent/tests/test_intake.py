"""Milestone 5: the intake graph with the scope gate, on the scripted model."""

import pytest

from app.domain.budget import BudgetExhausted
from app.fixture_model import scenario_for
from app.graphs.common import AgentFailure
from app.graphs.intake import build_intake_graph
from app.schemas import Profile, ProposedRules
from tests.graph_helpers import interrupted, resume, run, runtime

ANSWERS = [
    "To read research papers",
    "Probability and Python, no ML",
    "3 hours a week for 6 weeks",
    "Mon, Wed, Fri for an hour",
    "Small changes are fine",
]


def start(scenario, message, thread="t1"):
    rt, model, script = runtime(scenario)
    graph = build_intake_graph(rt)
    return rt, model, script, graph, run(graph, {"project_id": "p1", "first_message": message}, thread)


def test_scripted_intake_produces_profile_and_rules():
    rt, model, _, graph, result = start("rl-happy-path", "I want to learn reinforcement learning")
    questions = [interrupted(result)]
    for answer in ANSWERS:
        result = resume(graph, answer)
        questions.append(interrupted(result))
    assert questions[0].startswith("Great choice")
    assert questions[4].startswith("How hands-on do you want to be with your plan?")
    assert questions[-1] is None and result["done"] and not result["declined"]
    profile = Profile.model_validate(result["profile"])
    assert (profile.focus, profile.weekly_hours, profile.timeframe_weeks) == ("research", 3, 6)
    assert profile.start_date.isoformat() == "2026-10-26"  # next Monday from the simulated today
    assert ProposedRules.model_validate(result["proposed_rules"]).preset == "small_stuff"
    # One question per turn: six intake turns after one scope decision.
    assert model.calls == 7
    trace = rt.trace.since(0)
    requests = [e for e in trace if e["kind"] == "model_request"]
    assert requests[0]["purpose"] == "intake.scope" and requests[0]["skills"] == ["planner-core", "scope"]
    assert requests[1]["skills"] == ["planner-core", "planner-intake", "scope"]
    assert all(e["scripted"] for e in requests)


@pytest.mark.parametrize(
    "message, scenario",
    [
        ("Teach me about the government of Iran", "out-of-scope-government"),
        ("I want to understand today's global economy", "out-of-scope-current-affairs"),
    ],
)
def test_out_of_scope_topics_are_declined(message, scenario):
    assert scenario_for(message) == scenario
    rt, model, _, graph, result = start(scenario, message)
    assert result["declined"] and result["done"]
    assert "outside what I cover for now" in result["decline_message"]
    assert "researching it on your own" in result["decline_message"]
    assert interrupted(result) is None and model.calls == 1  # no interview, no plan
    assert [e["kind"] for e in rt.trace.since(0)].count("scope_decision") == 1


def test_broad_history_is_accepted():
    message = "I'd like to learn the history of Europe"
    assert scenario_for(message) == "history-of-europe"
    _, _, _, graph, result = start("history-of-europe", message)
    assert not result["declined"]
    assert "period" in interrupted(result)


def test_broad_topic_is_narrowed_by_the_interview():
    _, _, _, graph, result = start("neuroscience-broad", "I want to learn neuroscience")
    assert "Which part interests you most" in interrupted(result)
    for answer in ["Computational", "Curiosity", "Basics; 2 hours for 4 weeks", "Tue and Thu, an hour; ask me everything"]:
        result = resume(graph, answer)
    profile = Profile.model_validate(result["profile"])
    assert profile.breadth == "broad" and profile.subtopics == ["computational neuroscience"]


def scripted_intake(turns):
    return {
        "scenario": "unit",
        "replies": {
            "intake.scope": [{"structured": {"in_scope": True, "reason": "ok", "message": ""}}],
            "intake.turn": turns,
        },
    }


PROFILE = {"topic": "Cooking", "focus": "industry", "level": "beginner", "goal": "Cook for a restaurant",
           "weekly_hours": 2, "timeframe_weeks": 4, "start_date": "${next_monday}", "session_days": ["sat"],
           "session_minutes": 60}


def test_done_without_profile_gets_one_corrective_request():
    rt, model, _ = runtime(scripted_intake([
        {"structured": {"reply": "All set!", "done": True}},
        {"structured": {"reply": "All set!", "done": True, "profile": PROFILE, "proposed_rules": {"preset": "hands_off"}}},
    ]))
    result = run(build_intake_graph(rt), {"project_id": "p1", "first_message": "cooking"})
    assert result["done"] and result["profile"]["topic"] == "Cooking"
    failures = [e for e in rt.trace.since(0) if e["kind"] == "validation_failure"]
    assert len(failures) == 1 and "profile and proposed_rules" in failures[0]["errors"][0]


def test_second_invalid_output_fails_honestly():
    rt, _, _ = runtime(scripted_intake([{"structured": {"reply": "Done", "done": True}}] * 2))
    with pytest.raises(AgentFailure, match="still invalid after one correction"):
        run(build_intake_graph(rt), {"project_id": "p1", "first_message": "cooking"})


def test_derived_plan_asks_only_what_changed():
    script = scripted_intake([])
    script["replies"]["intake.derived"] = [
        {"structured": {"reply": "What would you like to focus on next?", "done": False}},
        {"structured": {"reply": "Deep RL for robotics it is.", "done": True, "profile": PROFILE, "proposed_rules": {"preset": "small_stuff"}}},
    ]
    rt, model, _ = runtime(script)
    graph = build_intake_graph(rt)
    result = run(graph, {"project_id": "p1", "first_message": "Go deeper into robotics", "derived_from": {"topic": "RL"}})
    assert interrupted(result) == "What would you like to focus on next?"
    request = [e for e in rt.trace.since(0) if e["kind"] == "model_request"][-1]
    assert "derived plan" in request["messages"][0]["content"]
    result = resume(graph, "Robotics")
    assert result["done"]


def test_budget_exhaustion_stops_the_intake():
    rt, _, _ = runtime("rl-happy-path", limit=1)
    graph = build_intake_graph(rt)
    with pytest.raises(BudgetExhausted):
        run(graph, {"project_id": "p1", "first_message": "reinforcement learning"})
