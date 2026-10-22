"""A chat reply that announces a plan change must carry it, and a change that fails is never silent."""

from app.schemas import ChatTurn
from app.service import CHANGE_NOT_PROPOSED, NOTHING_CHANGED, unbacked_claim
from tests.test_checkins import say, set_preset
from tests.test_http import accepted, env, no_network  # noqa: F401  (fixtures)

CLAIM = {"structured": {"reply": "Done. I'm proposing a new Module 0 and one more week; the application will post it.",
                        "change_set": [], "reason": ""}}
CARRIED = {"structured": {"reply": "Here it is: I'm proposing one more week so the new material fits.",
                          "change_set": [{"op": "extend_plan", "weeks": 1}], "reason": "Room for the basics"}}


def events(service, kind):
    return [e for e in service.trace.since(0) if e["kind"] == kind]


def messages(project):
    return [(m["role"], m["text"]) for m in project["session"]["messages"]]


def test_claims_and_questions():
    def claim(reply):
        return unbacked_claim(ChatTurn(reply=reply))

    assert claim("Locked in. I've rebuilt your plan around the foundations.")
    assert claim("I’ve added a week to your plan.")
    assert claim("The application will post the updated plan for your approval.")
    assert not claim("Want me to propose adding a module first?")
    assert not claim("The Bellman equation says a state's value is the reward now plus the discounted value next.")
    assert not unbacked_claim(ChatTurn(reply="I'm proposing one more week.", change_set=[{"op": "extend_plan", "weeks": 1}]))
    assert not unbacked_claim(ChatTurn(reply="I'll rebuild it around that.", rebuild="More hands-on"))


def test_a_claimed_change_without_a_change_set_gets_one_correction(env):
    client, service, _ = env
    project_id = accepted(client)
    set_preset(client, "ask_everything")
    service._scripts[project_id].replies["chat"] = [CLAIM, CARRIED]
    project = say(client, project_id, "Add a module from scratch before Foundations")
    assert [e["attempt"] for e in events(service, "unbacked_change_claim")] == [1]
    correction = [e for e in events(service, "model_request") if e["purpose"] == "chat"][-1]
    assert "change_set and rebuild are both empty" in str(correction["messages"])
    assert [p["trigger"] for p in project["proposals"]] == ["learner"]
    assert messages(project)[-1] == ("planner", CARRIED["structured"]["reply"])
    assert CLAIM["structured"]["reply"] not in [text for _, text in messages(project)]


def test_a_claim_still_unbacked_after_the_correction_tells_the_learner(env):
    client, service, _ = env
    project_id = accepted(client)
    service._scripts[project_id].replies["chat"] = [CLAIM]  # repeats: the planner never fills change_set
    project = say(client, project_id, "Add a module from scratch before Foundations")
    assert [e["attempt"] for e in events(service, "unbacked_change_claim")] == [1, 2]
    assert messages(project)[-1] == ("system", NOTHING_CHANGED)
    assert project["proposals"] == [] and not events(service, "rule_decision")


def test_a_rejected_chat_change_is_reported(env):
    client, service, _ = env
    project_id = accepted(client)
    service._scripts[project_id].replies["chat"] = [{"structured": {
        "reply": "I'm proposing to remove that module.", "change_set": [{"op": "remove_module", "module_id": "missing"}],
        "reason": "Not needed"}}]
    project = say(client, project_id, "Drop the last module")
    assert events(service, "change_rejected")
    assert messages(project)[-1] == ("system", CHANGE_NOT_PROPOSED)
    assert project["proposals"] == []
