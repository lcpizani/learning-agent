"""An explicit change request in any conversation becomes a proposal, and a change that fails is never silent."""

from app.schemas import ChatTurn
from app.service import CHANGE_NOT_PROPOSED, NOTHING_CHANGED, REPLACED_IN_CHAT, unbacked_claim
from tests.test_checkins import first_checkin, say, set_preset, state
from tests.test_http import accepted, env, no_network  # noqa: F401  (fixtures)
from tests.test_mastery import run_until_mastery

CLAIM = {"structured": {"reply": "Done. I'm proposing a new Module 0 and one more week; the application will post it.",
                        "change_set": [], "reason": ""}}
CARRIED = {"structured": {"reply": "Here it is: I'm proposing one more week so the new material fits.",
                          "learner_asked_for_change": True, "change_set": [{"op": "extend_plan", "weeks": 1}],
                          "reason": "Room for the basics"}}
MODULE_ZERO = {"structured": {
    "reply": "I'm proposing a new first module, Market basics, with one extra week so everything still fits.",
    "learner_asked_for_change": True, "reason": "Start from scratch",
    "change_set": [{"op": "extend_plan", "weeks": 1},
                   {"op": "add_module", "before_module_id": "m1",
                    "module": {"id": "m0", "title": "Market basics", "goal": "The plumbing first", "session_count": 2}}]}}


def script(service, project_id, purpose, replies):
    """Replace a purpose's scripted replies and start from the first one."""
    scripted = service._scripts[project_id]
    scripted.replies[purpose] = replies
    scripted._cursor.pop(purpose, None)


def events(service, kind):
    return [e for e in service.trace.since(0) if e["kind"] == kind]


def messages(project):
    return [(m["role"], m["text"]) for m in project["session"]["messages"]]


def pending_ops(project):
    return [[op["op"] for op in p["change_set"]] for p in project["proposals"]]


def test_claims_and_questions():
    def claim(reply, **fields):
        return unbacked_claim(ChatTurn(reply=reply, **fields))

    assert claim("Locked in. I've rebuilt your plan around the foundations.")
    assert claim("I’ve added a week to your plan.")
    assert claim("The application will post the updated plan for your approval.")
    assert claim("Sure, sounds good!", learner_asked_for_change=True)
    assert not claim("Should it come before Foundations?", learner_asked_for_change=True, waiting_for_answer=True)
    assert not claim("Want me to propose adding a module first?")
    assert not claim("The Bellman equation says a state's value is the reward now plus the discounted value next.")
    assert not claim("I'm proposing one more week.", change_set=[{"op": "extend_plan", "weeks": 1}])
    assert not claim("I'll rebuild it around that.", rebuild="More hands-on")


def test_a_claimed_change_without_a_change_set_gets_one_correction(env):
    client, service, _ = env
    project_id = accepted(client)
    set_preset(client, "ask_everything")
    script(service, project_id, "chat", [CLAIM, CARRIED])
    project = say(client, project_id, "Add a module from scratch before Foundations")
    assert [e["attempt"] for e in events(service, "chat_turn_corrected")] == [1]
    correction = [e for e in events(service, "model_request") if e["purpose"] == "chat"][-1]
    assert "change_set and rebuild are both empty" in str(correction["messages"])
    assert [p["trigger"] for p in project["proposals"]] == ["learner"]
    assert messages(project)[-1] == ("planner", CARRIED["structured"]["reply"])
    assert CLAIM["structured"]["reply"] not in [text for _, text in messages(project)]


def test_a_claim_still_unbacked_after_the_correction_tells_the_learner(env):
    client, service, _ = env
    project_id = accepted(client)
    script(service, project_id, "chat", [CLAIM])  # repeats: the planner never fills change_set
    project = say(client, project_id, "Add a module from scratch before Foundations")
    assert [e["attempt"] for e in events(service, "chat_turn_corrected")] == [1, 2]
    assert messages(project)[-1] == ("system", NOTHING_CHANGED)
    assert project["proposals"] == [] and not events(service, "rule_decision")


def test_an_explicit_request_is_carried_even_without_a_claim(env):
    client, service, _ = env
    project_id = accepted(client)
    set_preset(client, "ask_everything")
    agreeing = {"structured": {"reply": "Sure, that sounds like a good idea.", "learner_asked_for_change": True,
                               "change_set": [], "reason": ""}}
    script(service, project_id, "chat", [agreeing, CARRIED])
    project = say(client, project_id, "Please add one more week to my plan")
    assert pending_ops(project) == [["extend_plan"]]
    assert "the learner asked for a change" in events(service, "chat_turn_corrected")[0]["problem"]


def test_a_question_that_must_come_first_is_allowed(env):
    client, service, _ = env
    project_id = accepted(client)
    question = {"structured": {"reply": "Should the new module replace Foundations, or come before it?",
                               "learner_asked_for_change": True, "waiting_for_answer": True,
                               "change_set": [], "reason": ""}}
    script(service, project_id, "chat", [question])
    project = say(client, project_id, "Add a beginner module")
    assert not events(service, "chat_turn_corrected")
    assert messages(project)[-1] == ("planner", question["structured"]["reply"]) and project["proposals"] == []


def test_a_big_change_to_an_accepted_plan_becomes_operations(env):
    client, service, _ = env
    project_id = accepted(client)
    set_preset(client, "ask_everything")
    rebuild = {"structured": {"reply": "I'll rebuild your plan to start from scratch.", "learner_asked_for_change": True,
                              "change_set": [], "reason": "", "rebuild": "Start from scratch with market basics"}}
    script(service, project_id, "chat", [rebuild, MODULE_ZERO])
    project = say(client, project_id, "I want a Module 0 from scratch before everything else")
    assert "already accepted" in events(service, "chat_turn_corrected")[0]["problem"]
    assert not any("can't be rebuilt" in text for _, text in messages(project))
    [proposal] = project["proposals"]
    assert [op["op"] for op in proposal["change_set"]] == ["extend_plan", "add_module"]
    client.post(f"/api/proposals/{proposal['id']}/accept")
    modules = state(client)["plan"]["content"]["modules"]
    assert modules[0]["id"] == "m0" and len(modules[0]["sessions"]) == 2
    first_m0, first_m1 = modules[0]["sessions"][0]["date"], modules[1]["sessions"][0]["date"]
    assert first_m0 < first_m1


def test_a_pending_proposal_can_be_replaced_from_chat(env):
    client, service, _ = env
    project_id = accepted(client)
    set_preset(client, "ask_everything")
    script(service, project_id, "chat", [CARRIED])
    [first] = say(client, project_id, "Please add a week")["proposals"]
    chat_request = [e for e in events(service, "model_request") if e["purpose"] == "chat"]
    replace = {"structured": {"reply": "I'm proposing two weeks instead of one.", "learner_asked_for_change": True,
                              "change_set": [{"op": "extend_plan", "weeks": 2}], "reason": "Two weeks, not one",
                              "replaces_proposal_id": first["id"]}}
    script(service, project_id, "chat", [replace])
    project = say(client, project_id, "Actually make that two weeks")
    context = str([e for e in events(service, "model_request") if e["purpose"] == "chat"][-1]["messages"])
    assert "Pending proposals" in context and first["id"] in context and len(chat_request) == 1
    [second] = project["proposals"]
    assert second["id"] != first["id"] and second["change_set"] == [{"op": "extend_plan", "weeks": 2}]
    dismissed = client.get(f"/api/projects/{project_id}/history").json()["dismissed"]
    assert [d["dismissal_reason"] for d in dismissed] == [REPLACED_IN_CHAT]


def test_an_unknown_proposal_id_gets_a_correction(env):
    client, service, _ = env
    project_id = accepted(client)
    set_preset(client, "ask_everything")
    wrong = {"structured": {**CARRIED["structured"], "replaces_proposal_id": "p-missing"}}
    script(service, project_id, "chat", [wrong, CARRIED])
    project = say(client, project_id, "Please add a week")
    assert "p-missing is not a pending proposal" in events(service, "chat_turn_corrected")[0]["problem"]
    assert pending_ops(project) == [["extend_plan"]]


def test_a_rejected_chat_change_is_reported(env):
    client, service, _ = env
    project_id = accepted(client)
    script(service, project_id, "chat", [{"structured": {
        "reply": "I'm proposing to remove that module.", "change_set": [{"op": "remove_module", "module_id": "missing"}],
        "reason": "Not needed"}}])
    project = say(client, project_id, "Drop the last module")
    assert events(service, "change_rejected")
    assert messages(project)[-1] == ("system", CHANGE_NOT_PROPOSED)
    assert project["proposals"] == []


def test_a_change_asked_during_a_checkin_is_handed_to_the_plan_chat(env):
    client, service, _ = env
    project_id = first_checkin(client)
    set_preset(client, "ask_everything")
    script(service, project_id, "checkin.result", [{"structured": {
        "outcome": "done", "reply": "Great work on that session.", "plan_change_request": "Please add a week to my plan"}}])
    script(service, project_id, "chat", [CARRIED])
    project = say(client, project_id, "Yes, done. And please add a week to my plan")
    assert [e["flow"] for e in events(service, "change_request_handed_over")] == ["checkin"]
    assert pending_ops(project) == [["extend_plan"]] and project["proposals"][0]["trigger"] == "learner"
    assert project["session"]["flow"] == "chat"
    assert messages(project)[-1] == ("planner", CARRIED["structured"]["reply"])


def test_a_checkin_change_that_cannot_apply_is_never_offered(env):
    client, service, _ = env
    project_id = first_checkin(client)
    bad = {"structured": {
        "outcome": "not_done", "needs_change": True, "reply": "No problem, I'll move it.", "reason": "Missed",
        "change_set": [{"op": "move_session", "session_id": "missing-s1", "new_date": "2026-10-30"}]}}
    script(service, project_id, "checkin.result", [bad, bad])
    project = say(client, project_id, "No, I missed it")
    # The planner got one correction; still wrong, so the learner hears no promise and nothing changes.
    failures = [e for e in events(service, "validation_failure") if e["purpose"] == "checkin.result"]
    assert len(failures) == 2 and "missing-s1" in failures[0]["errors"][0]
    assert project["proposals"] == [] and project["retry"] == "chat"
    assert "No problem, I'll move it." not in [text for _, text in messages(project)]
    assert ("system", CHANGE_NOT_PROPOSED) not in messages(project)


def test_a_change_asked_during_a_mastery_check_keeps_the_check_going(env):
    client, service, _ = env
    project_id = accepted(client)
    run_until_mastery(client, project_id)
    set_preset(client, "ask_everything")
    script(service, project_id, "mastery.turn", [{"structured": {
        "reply": "Noted. Back to the check: what is the paper's main claim?", "done": False,
        "plan_change_request": "Add a week to my plan"}}])
    script(service, project_id, "chat", [CARRIED])
    project = say(client, project_id, "Before that, please add a week to my plan")
    assert [e["flow"] for e in events(service, "change_request_handed_over")] == ["mastery"]
    assert pending_ops(project) == [["extend_plan"]]
    assert project["session"]["flow"] == "mastery"
