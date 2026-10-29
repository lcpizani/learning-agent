"""The response format checker: format slips are fixed in code, content mistakes are left for the validator."""

import json

import pytest
from pydantic import ValidationError

from app.graphs.response_format import describe, repair, without_trailing_commas
from app.schemas import ChatTurn, DraftPlan, RadarTriage, ScopeDecision, SourceRequests

TOOLS = ["read_video", "read_video", "read_video", "read_paper", "read_paper", "read_video", "read_video",
         "read_video", "read_paper"]


def fixed(schema, value):
    """The repaired value, validated: a fix that does not validate is not a fix."""
    out, fixes = repair(schema, value)
    return schema.model_validate(out), fixes


def problems(schema, value):
    out, _ = repair(schema, value)
    with pytest.raises(ValidationError) as caught:
        schema.model_validate(out)
    return describe(caught.value)


def test_the_hosted_reply_with_every_tool_name_in_extra_quotes_is_fixed():
    # The reply from a visit: nine requests, each tool name wrapped in a literal pair of quotes.
    sent = {"requests": [{"tool": f'"{tool}"', "args": {"item_id": f"v{i}"}} for i, tool in enumerate(TOOLS)]}
    result, fixes = fixed(SourceRequests, sent)
    assert [r.tool for r in result.requests] == TOOLS
    assert [r.args for r in result.requests] == [{"item_id": f"v{i}"} for i in range(9)]
    assert len(fixes) == 9 and fixes[0] == 'requests.0.tool: "\\"read_video\\"" read as "read_video"'


def test_a_valid_reply_comes_back_unchanged_with_no_fixes():
    plan = {"modules": [{"id": "m1", "title": "Basics", "goal": "Know the terms", "session_count": 2, "session_minutes": 45,
                         "resources": [{"item_id": "w1", "note": 'Read "Intro" first'}]}], "notes": ""}
    out, fixes = repair(DraftPlan, plan)
    assert out == plan and fixes == []


def test_the_value_passed_in_is_not_changed():
    sent = {"requests": [{"tool": '"read_video"', "args": {"item_id": "v1"}}]}
    before = json.dumps(sent)
    repair(SourceRequests, sent)
    assert json.dumps(sent) == before


@pytest.mark.parametrize("tool", ["'read_video'", "`read_video`", '\\"read_video\\"', '""read_video""', " read_video ",
                                  "Read Video", "READ-VIDEO", "readVideo", "ReadVideo"])
def test_quoting_case_and_spacing_slips_in_an_allowed_word(tool):
    result, _ = fixed(SourceRequests, {"requests": [{"tool": tool, "args": {}}]})
    assert result.requests[0].tool == "read_video"


def test_a_tool_that_does_not_exist_is_left_for_the_validator():
    # Close is not the same: read_videos might mean search_videos. The model says which.
    lines = problems(SourceRequests, {"requests": [{"tool": "read_videos", "args": {}}]})
    assert len(lines) == 1 and lines[0].startswith("requests.0.tool: Input should be 'search_papers'")
    assert lines[0].endswith('(sent "read_videos")')


def test_objects_and_lists_sent_as_json_strings_are_parsed():
    sent = {"requests": json.dumps([{"tool": "search_papers", "args": json.dumps({"query": "q-learning"})}])}
    result, _ = fixed(SourceRequests, sent)
    assert result.requests[0].args == {"query": "q-learning"}


def test_the_whole_answer_sent_as_a_json_string_is_parsed():
    result, _ = fixed(ScopeDecision, json.dumps({"in_scope": True, "reason": "ok", "message": ""}))
    assert result.in_scope is True


def test_one_object_where_a_list_belongs_becomes_a_list_of_one():
    result, _ = fixed(SourceRequests, {"requests": {"tool": "search_books", "args": {"query": "sutton"}}})
    assert len(result.requests) == 1 and result.requests[0].tool == "search_books"


def test_text_where_a_list_of_text_belongs_is_not_split_or_guessed():
    # "a, b" might be one subtopic or two; only the model knows.
    lines = problems(DraftPlan, {"modules": [{"id": "m1", "title": "t", "goal": "g", "session_count": 1,
                                              "session_minutes": 30, "prerequisites": "m0, m2"}]})
    assert lines[0].startswith("modules.0.prerequisites: Input should be a valid list")


def test_empty_text_where_a_list_belongs_is_an_empty_list():
    result, _ = fixed(RadarTriage, {"additions": ""})
    assert result.additions == []


def test_a_null_for_a_field_with_a_default_takes_the_default():
    result, fixes = fixed(ChatTurn, {"reply": "Hi", "change_set": None, "reason": None})
    assert result.change_set == [] and result.reason == ""
    assert "change_set: null left out, so the default applies" in fixes


def test_a_null_for_a_required_field_is_left_for_the_validator():
    lines = problems(ScopeDecision, {"in_scope": None, "reason": "r", "message": "m"})
    assert lines == ["in_scope: Input should be a valid boolean (sent null)"]


def test_field_name_slips_are_read_as_the_field():
    result, fixes = fixed(ChatTurn, {" Reply ": "Hi", '"reason"': "because", "replacesProposalId": "p1",
                                     "learner-asked-for-change": "\"true\""})
    assert (result.reply, result.reason, result.replaces_proposal_id, result.learner_asked_for_change) == ("Hi", "because", "p1", True)
    assert 'replaces_proposal_id: field name "replacesProposalId" read as "replaces_proposal_id"' in fixes


def test_an_unknown_field_is_never_dropped():
    # A change sent under the wrong name must not quietly turn into a reply with no change.
    lines = problems(ChatTurn, {"reply": "Moved it.", "changes": [{"op": "mark_known", "module_id": "m1"}]})
    assert lines == ['changes: Extra inputs are not permitted (sent [{"op": "mark_known", "module_id": "m1"}])']


def test_a_field_sent_twice_under_two_spellings_is_left_for_the_validator():
    lines = problems(ChatTurn, {"reply": "Hi", "Reply": "Hello"})
    assert lines == ['Reply: Extra inputs are not permitted (sent "Hello")']


@pytest.mark.parametrize("key", ["arguments", "ChatTurn", "properties"])
def test_the_answer_wrapped_in_one_extra_key_is_unwrapped(key):
    result, fixes = fixed(ChatTurn, {key: {"reply": "Hi"}})
    assert result.reply == "Hi" and fixes[0].startswith("unwrapped the answer")


def test_a_single_field_answer_is_not_mistaken_for_a_wrapper():
    result, fixes = fixed(ChatTurn, {"reply": "Hi"})
    assert result.reply == "Hi" and fixes == []


def test_operations_are_read_by_their_op_with_every_slip_fixed():
    sent = {"reply": "Done.", "change_set": [
        {"op": "Move Session", "session_id": '"s1"', "new_date": '"2026-11-02T00:00:00Z"'},
        {"Op": '"extend_plan"', "weeks": '"2"'},
        {"op": "add_resource", "moduleId": "m1", "item_id": 42, "item": {"title": "Notes", "kind": "Article"}},
    ]}
    result, _ = fixed(ChatTurn, sent)
    move, extend, add = result.change_set
    assert (move.op, move.session_id, str(move.new_date)) == ("move_session", "s1", "2026-11-02")
    assert (extend.op, extend.weeks) == ("extend_plan", 2)
    assert (add.module_id, add.item_id, add.item.kind) == ("m1", "42", "article")


def test_an_unknown_operation_is_left_for_the_validator():
    lines = problems(ChatTurn, {"reply": "Done.", "change_set": [{"op": "delete_everything"}]})
    assert len(lines) == 1 and "delete_everything" in lines[0]


def test_numbers_out_of_range_are_content_mistakes_not_slips():
    lines = problems(DraftPlan, {"modules": [{"id": "m1", "title": "t", "goal": "g", "session_count": '"25"', "session_minutes": 30}]})
    assert lines == ['modules.0.session_count: Input should be less than or equal to 20 (sent "25")']


def test_quotes_inside_text_stay():
    result, _ = fixed(ChatTurn, {"reply": 'Read "Intro" first', "reason": "\"it's short\"", "change_set": None})
    assert result.reply == 'Read "Intro" first' and result.reason == "it's short"


def test_the_same_problem_at_many_places_is_one_line_with_no_links():
    sent = {"requests": [{"tool": "fetch_url", "args": {}} for _ in range(9)]}
    lines = problems(SourceRequests, sent)
    assert len(lines) == 1
    assert lines[0].startswith("requests.0.tool, requests.1.tool, requests.2.tool and 6 more: Input should be")
    assert "errors.pydantic.dev" not in lines[0] and "For further information" not in lines[0]


def test_a_missing_field_does_not_quote_the_whole_answer():
    assert problems(ScopeDecision, {"in_scope": True, "message": ""}) == ["reason: Field required"]


def test_many_different_problems_are_capped():
    module = {"id": 1, "title": None, "goal": None, "session_count": 99, "session_minutes": 1, "known": "perhaps",
              "prerequisites": 5, "resources": 7, "rationale": []}
    out, _ = repair(DraftPlan, {"modules": [module], "notes": 3})
    with pytest.raises(ValidationError) as caught:
        DraftPlan.model_validate(out)
    everything, capped = describe(caught.value), describe(caught.value, limit=3)
    assert len(everything) > 3
    assert capped == everything[:3] + [f"and {len(everything) - 3} more problems"]


def test_trailing_commas_go_but_commas_in_strings_stay():
    assert json.loads(without_trailing_commas('{"a": [1, 2,], "b": "x,}",\n}')) == {"a": [1, 2], "b": "x,}"}
    assert without_trailing_commas('{"a": "say \\"hi,\\" ]"}') == '{"a": "say \\"hi,\\" ]"}'


def test_the_checker_handles_every_structured_output_schema():
    # Every field type the planner, reviewer and coach answer with goes through the walk without an error.
    from app import schemas
    outputs = [schemas.ScopeDecision, schemas.IntakeReading, schemas.DraftPlan, schemas.ReviewResult, schemas.SourceRequests,
               schemas.PlannerRevision, schemas.CheckInQuestion, schemas.CheckInResult, schemas.MasteryScript,
               schemas.MasteryTurn, schemas.MasteryGrade, schemas.RadarTriage, schemas.ChatTurn, schemas.JournalWrite,
               schemas.PatternUpdate, schemas.EndingTurn, schemas.ChangeSet]
    for schema in outputs:
        for slip in ('"x"', "", None, 7, [], {}, '{"a": 1}', "[1]"):
            out, _ = repair(schema, {name: slip for name in schema.model_fields})
            assert isinstance(out, dict) and set(out) <= set(schema.model_fields)
