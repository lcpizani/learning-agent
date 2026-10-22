"""Milestone 5: the scope gate, then the planner's reading of the intake form, on the scripted model."""

from datetime import date

import pytest
from pydantic import ValidationError

from app.domain.budget import BudgetExhausted
from app.fixture_model import scenario_for
from app.graphs.common import AgentFailure
from app.graphs.intake import QUESTIONS, check_scope, problems, read_answers, transcript
from app.schemas import IntakeAnswers, Profile
from tests.graph_helpers import TODAY, runtime

RL_ANSWERS = {
    "topic": "I want to learn reinforcement learning", "interests": "", "goal": "To read research papers",
    "focus": "research", "prior_knowledge": "Probability and Python, no ML", "timeframe_weeks": 6,
    "session_days": ["mon", "wed", "fri"], "session_minutes": 60, "start_date": "2026-10-26", "preset": "small_stuff",
}


def answers(**changes):
    return IntakeAnswers.model_validate({**RL_ANSWERS, **changes})


def test_form_reading_produces_the_profile_in_one_call():
    rt, model, _ = runtime("rl-happy-path")
    assert check_scope(rt, project_id="p1", message="I want to learn reinforcement learning").in_scope
    profile, reply = read_answers(rt, project_id="p1", answers=answers())
    assert (profile.focus, profile.level, profile.weekly_hours, profile.timeframe_weeks) == ("research", "beginner", 3, 6)
    assert profile.start_date == date(2026, 10, 26) and profile.session_days == ["mon", "wed", "fri"]
    assert "researching your plan" in reply
    # The whole intake is two model calls: the scope gate and one reading of the form.
    assert model.calls == 2
    requests = [e for e in rt.trace.since(0) if e["kind"] == "model_request"]
    assert [r["purpose"] for r in requests] == ["intake.scope", "intake.profile"]
    assert requests[0]["skills"] == ["planner-core", "scope"]
    assert requests[1]["skills"] == ["planner-core", "planner-intake", "scope"]
    assert all(e["scripted"] for e in requests)


def test_the_form_reaches_the_planner_as_an_interview():
    rt, _, _ = runtime("rl-happy-path")
    read_answers(rt, project_id="p1", answers=answers(notes="I prefer videos"))
    sent = [e for e in rt.trace.since(0) if e["kind"] == "model_request"][-1]["messages"][-1]["content"]
    for question in QUESTIONS.values():
        assert question in sent
    assert "A: Read and critique research papers" in sent and "A: I prefer videos" in sent
    assert "3 hours a week" in sent and "Monday, Wednesday, Friday" in sent


def test_schedule_and_focus_come_from_the_form_not_the_model():
    rt, _, _ = runtime("rl-happy-path")  # the scripted reading never mentions the schedule
    profile, _ = read_answers(rt, project_id="p1", answers=answers(
        focus="industry", session_days=["sat", "sun", "sat"], session_minutes=90, timeframe_weeks=10))
    assert (profile.focus, profile.session_days, profile.session_minutes) == ("industry", ["sat", "sun"], 90)
    assert (profile.weekly_hours, profile.timeframe_weeks) == (3, 10)


def test_form_rules_are_checked_before_any_model_call():
    with pytest.raises(ValidationError):
        answers(session_days=[])
    with pytest.raises(ValidationError):
        answers(goal="")
    assert problems(answers(start_date="2026-10-23"), TODAY) == ["The start date has passed; pick Saturday 24 October or later."]
    six_long_days = answers(session_days=["mon", "tue", "wed", "thu", "fri", "sat"], session_minutes=480)
    assert "keep it to 40 or fewer" in problems(six_long_days, TODAY)[0]
    assert problems(answers(), TODAY) == []


@pytest.mark.parametrize(
    "message, scenario",
    [
        ("Teach me about the government of Iran", "out-of-scope-government"),
        ("I want to understand today's global economy", "out-of-scope-current-affairs"),
    ],
)
def test_out_of_scope_topics_are_declined(message, scenario):
    from app.domain.scope import decline_message

    assert scenario_for(message) == scenario
    rt, model, _ = runtime(scenario)
    decision = check_scope(rt, project_id="p1", message=message)
    assert not decision.in_scope
    text = decline_message(decision)
    assert "outside what I cover for now" in text and "researching it on your own" in text
    assert model.calls == 1  # no form, no plan
    assert [e["kind"] for e in rt.trace.since(0)].count("scope_decision") == 1


def test_broad_history_is_accepted():
    message = "I'd like to learn the history of Europe"
    assert scenario_for(message) == "history-of-europe"
    rt, _, _ = runtime("history-of-europe")
    assert check_scope(rt, project_id="p1", message=message).in_scope
    profile, reply = read_answers(rt, project_id="p1", answers=answers(topic=message, focus="curiosity"))
    assert profile.breadth == "broad" and len(profile.subtopics) == 4
    assert "broad overview" in reply


def test_broad_topic_is_narrowed_by_the_intake():
    rt, _, _ = runtime("neuroscience-broad")
    profile, reply = read_answers(rt, project_id="p1", answers=answers(
        topic="I want to learn neuroscience", interests="Computational", focus="curiosity",
        session_days=["tue", "thu"], timeframe_weeks=4, preset="ask_everything"))
    assert profile.breadth == "broad" and profile.subtopics == ["computational neuroscience"]
    assert "computational neuroscience" in reply


def unit_script(readings):
    return {"scenario": "unit", "replies": {"intake.profile": readings}}


READING = {"topic": "Cooking", "breadth": "specific", "subtopics": [], "level": "beginner",
           "prior_knowledge": "None", "goal": "Cook for a restaurant", "reply": "Researching your plan now."}


def test_broad_reading_without_subtopics_gets_one_corrective_request():
    rt, _, _ = runtime(unit_script([
        {"structured": {**READING, "breadth": "broad"}},
        {"structured": {**READING, "breadth": "broad", "subtopics": ["Knife skills"]}},
    ]))
    profile, _ = read_answers(rt, project_id="p1", answers=answers(topic="cooking"))
    assert profile.subtopics == ["Knife skills"]
    failures = [e for e in rt.trace.since(0) if e["kind"] == "validation_failure"]
    assert len(failures) == 1 and "subtopics" in failures[0]["errors"][0]


def test_second_invalid_output_fails_honestly():
    rt, _, _ = runtime(unit_script([{"structured": {**READING, "reply": " "}}] * 2))
    with pytest.raises(AgentFailure, match="still invalid after one correction"):
        read_answers(rt, project_id="p1", answers=answers(topic="cooking"))


def test_derived_plan_reads_the_form_with_the_parent_profile():
    script = unit_script([])
    script["replies"]["intake.derived"] = [{"structured": {**READING, "topic": "Deep RL for robotics"}}]
    rt, _, _ = runtime(script)
    parent = Profile(topic="RL", focus="research", level="beginner", goal="Read papers", weekly_hours=3,
                     timeframe_weeks=6, start_date=TODAY, session_days=["mon"], session_minutes=60)
    profile, _ = read_answers(rt, project_id="p1", answers=answers(interests="Go deeper into robotics"), derived_from=parent)
    assert profile.topic == "Deep RL for robotics"
    request = [e for e in rt.trace.since(0) if e["kind"] == "model_request"][-1]
    assert request["purpose"] == "intake.derived" and "derived plan" in request["messages"][0]["content"]


def test_transcript_marks_empty_answers():
    text = transcript(answers())
    assert f"Q: {QUESTIONS['interests']}\nA: (no answer)" in text


def test_budget_exhaustion_stops_the_intake():
    rt, _, _ = runtime("rl-happy-path", limit=1)
    check_scope(rt, project_id="p1", message="reinforcement learning")
    with pytest.raises(BudgetExhausted):
        read_answers(rt, project_id="p1", answers=answers())
