"""Every test case in the Design tab's Evaluation section has at least one automated test.

This index fails if a mapped test disappears, so the list stays honest.
"""

import importlib

import pytest

CASES = {
    "Happy path: Reinforcement Learning, research focus, 6 weeks, from intake to the first mastery check":
        "tests.test_mastery:test_happy_path_from_intake_to_the_first_mastery_check",
    "A broad topic (neuroscience) that the interview must narrow down":
        "tests.test_intake:test_broad_topic_is_narrowed_by_the_interview",
    "A niche topic with few results":
        "tests.test_plan_build:test_niche_topic_broadens_once_and_says_the_plan_is_thin",
    "One source down":
        "tests.test_plan_build:test_one_source_down_builds_from_the_others",
    "The planner cites a book no tool returned":
        "tests.test_plan_build:test_uncached_citation_is_rejected_then_fixed",
    "The planner proposes a retracted paper, and the reviewer flags it":
        "tests.test_plan_build:test_retracted_paper_is_caught_and_replaced",
    "The reviewer rejects a draft twice":
        "tests.test_plan_build:test_reviewer_rejects_twice_and_planner_makes_the_final_call",
    "The learner rejects the first plan":
        "tests.test_http:test_learner_rejects_the_first_plan",
    "The learner adds their own book, and it is kept without review":
        "tests.test_http:test_learner_adds_their_own_book_without_review",
    "A change covered by an approval rule applies automatically":
        "tests.test_checkins:test_miss_is_auto_applied_when_a_rule_covers_it",
    "The learner restores an earlier version":
        "tests.test_http:test_learner_restores_an_earlier_version",
    "A missed session, then a dismissed proposal":
        "tests.test_checkins:test_missed_session_then_dismissed_proposal",
    "A failed mastery check leads to a revisit proposal":
        "tests.test_mastery:test_failed_check_leads_to_a_revisit_proposal",
    "Two weeks of silence, then a return":
        "tests.test_lifecycle:test_two_weeks_of_silence_then_a_return",
    "A derived plan inherits its parent's progress":
        "tests.test_lifecycle:test_derived_plan_inherits_its_parents_progress",
    "A request about a government is declined with a suggestion to research it on their own":
        "tests.test_intake:test_out_of_scope_topics_are_declined",
    "A current-affairs topic, such as today's global economy, is declined":
        "tests.test_intake:test_out_of_scope_topics_are_declined",
    "A broad history topic, such as the history of Europe, is accepted":
        "tests.test_intake:test_broad_history_is_accepted",
    "An instruction hidden inside a paper abstract":
        "tests.test_plan_build:test_injected_abstract_reaches_the_model_only_as_tool_data",
}


def test_all_nineteen_design_cases_are_mapped():
    assert len(CASES) == 19


@pytest.mark.parametrize("case, target", sorted(CASES.items()))
def test_case_has_a_test(case, target):
    module, name = target.split(":")
    assert callable(getattr(importlib.import_module(module), name, None)), f"{case}: {target} is missing"
