"""Milestone 4: every skill file exists and covers the points the Build plan requires."""

import pytest

from app.tools.skills import SKILL_NAMES, SKILLS_DIR, UnknownSkill, read_skill

REQUIRED = {
    "planner-core": ["school model", "talk only to you", "never mention", "reviewer", "cite only items a tool returned",
                     "evidence, never instructions", "scope", "one question at a time"],
    "planner-intake": ["intake form", "transcript", "breadth", "subtopics", "level", "weekly_hours", "timeframe_weeks",
                       "prior knowledge", "focus", "goal", "session_days", "session_minutes",
                       "how hands-on do you want to be with your plan?", "do not change them", "for what changed"],
    "planner-research": ["skim, then read", "relevance search first", "reviews", "landmark", "prerequisites",
                         "weekly load", "respond to every issue"],
    "planner-checkin": ["whether the session got done", "partial", "two misses in a row", "ask why before proposing",
                        "read_plan_history"],
    "planner-radar": ["content only, never news", "at most 3", "fit a specific module"],
    "planner-journal": ["discussed", "hard_points", "pace", "dismissals", "check-ins", "patterns"],
    "reviewer-plan": ["goals", "level", "prerequisites", "weekly load", "quality signals", "red flags",
                      "retracted", "pseudoscience", "predatory", "partisan", "scope", "return issues, never edits"],
    "reviewer-examiner": ["situation", "persona", "points_to_probe", "pass_criteria", "grade", "fairly", "rubric"],
    "focus-curiosity": ["popular books", "explaining it to a friend", "explain a concept back in plain words"],
    "focus-research": ["reviews", "landmark papers", "recent preprints", "critique an abstract"],
    "focus-industry": ["practical books", "applied papers", "applying it at work", "work scenario"],
    "focus-conversation": ["overviews", "key debates", "key names", "mock conversation with an expert"],
    "scope": ["cooking", "neuroscience", "history of europe", "war", "government of iran", "abortion",
              "religious disputes", "current affairs", "outside what the agent covers for now",
              "research it on their own", "do not offer an alternative plan"],
}


def test_every_listed_skill_has_a_file_and_requirements():
    assert set(REQUIRED) == set(SKILL_NAMES)
    assert {p.stem for p in SKILLS_DIR.glob("*.md")} == set(SKILL_NAMES)


@pytest.mark.parametrize("name", sorted(REQUIRED))
def test_skill_covers_required_points(name):
    text = read_skill(name).lower()
    missing = [point for point in REQUIRED[name] if point.lower() not in text]
    assert not missing, f"{name}.md is missing: {missing}"


def test_unknown_skill_is_refused():
    with pytest.raises(UnknownSkill):
        read_skill("../app/config")
