"""Milestone 9: mastery checks at a module's end; a fail becomes a revisit proposal."""

from tests.test_checkins import next_day, say, state
from tests.test_http import accepted, env, no_network  # noqa: F401  (fixtures)


def run_until_mastery(client, project_id, max_days=20):
    """Advance day by day, answering every check-in "Yes, done", until the mastery check opens."""
    for _ in range(max_days):
        project = state(client)
        flow = project["session"]["flow"]
        if flow == "mastery":
            return project
        if flow == "checkin":
            say(client, project_id, "Yes, done")
            continue
        next_day(client)
    raise AssertionError("the mastery check never started")


def test_happy_path_from_intake_to_the_first_mastery_check(env):
    client, service, _ = env
    project_id = accepted(client)  # RL, research focus, 6 weeks
    project = run_until_mastery(client, project_id)
    m1 = project["plan"]["content"]["modules"][0]
    assert all(s["status"] == "done" for s in m1["sessions"])
    opening = project["session"]["messages"][-1]["text"]
    assert "Foundations" in opening and "main claim" in opening
    project = say(client, project_id, "It claims faster learning from a new value-function method on Atari.")
    assert "weakness" in project["session"]["messages"][-1]["text"]
    project = say(client, project_id, "It only tests a few games and reports no variance across seeds.")
    result = project["plan"]["mastery_results"][-1]
    assert (result["module_id"], result["verdict"]) == ("m1", "pass")
    assert project["proposals"] == [] and project["session"]["flow"] == "chat"
    assert "You passed the check" in project["session"]["messages"][-1]["text"]
    kinds = [(e["kind"], e.get("purpose"), e.get("role")) for e in service.trace.since(0)]
    assert ("model_request", "mastery.script", "reviewer") in kinds
    assert ("model_request", "mastery.grade", "reviewer") in kinds
    assert ("model_request", "mastery.turn", "planner") in kinds


def test_a_missed_session_holds_the_mastery_check_until_it_is_done(env):
    # A visit: "I missed it" on a module's last session, and the mastery check opened right after.
    client, service, _ = env
    project_id = accepted(client)
    m1 = state(client)["plan"]["content"]["modules"][0]
    last = max(m1["sessions"], key=lambda s: s["date"])["id"]
    for _ in range(20):
        project = state(client)
        assert project["session"]["flow"] != "mastery", "the check opened before the module was studied"
        if project["session"]["flow"] == "checkin":
            asked = project["plan"]["checkins"][-1]["session_id"]
            project = say(client, project_id, "No, I missed it" if asked == last else "Yes, done")
            if asked == last:
                break
            continue
        next_day(client)
    else:
        raise AssertionError("the last session's check-in never came")
    assert next(s for s in project["plan"]["content"]["modules"][0]["sessions"] if s["id"] == last)["status"] == "missed"
    assert project["session"]["flow"] != "mastery"
    assert not any(e["kind"] == "mastery_started" for e in service.trace.since(0))
    # The move is accepted: the session is pending again, so the check still waits.
    [proposal] = project["proposals"]
    assert client.post(f"/api/proposals/{proposal['id']}/accept").status_code == 200
    next_day(client)
    project = state(client)
    assert next(s for s in project["plan"]["content"]["modules"][0]["sessions"] if s["id"] == last)["status"] == "moved"
    assert project["session"]["flow"] != "mastery"
    # Once the learner has done it (here, by ticking the module off), the check opens for m1.
    assert client.post(f"/api/projects/{project_id}/modules/m1/done", json={"done": True}).status_code == 200
    for _ in range(5):
        project = state(client)
        if project["session"]["flow"] == "mastery":
            break
        if project["session"]["flow"] == "checkin":
            say(client, project_id, "Yes, done")
        else:
            next_day(client)
    assert project["session"]["flow"] == "mastery" and project["session"]["context"]["module_id"] == "m1"


def test_failed_check_leads_to_a_revisit_proposal(env):
    client, service, _ = env
    project_id = accepted(client)
    run_until_mastery(client, project_id)
    say(client, project_id, "I'm not sure, I don't know")
    project = say(client, project_id, "No idea")
    assert project["plan"]["mastery_results"][-1]["verdict"] == "fail"
    [proposal] = project["proposals"]
    assert proposal["trigger"] == "mastery"
    assert [op["op"] for op in proposal["change_set"]][-1] == "extend_module"
    assert proposal["change_set"][-1]["module_id"] == "m1"
    assert any(e["kind"] == "review_round" and "Foundations" in e.get("change", "") for e in service.trace.since(0))
    accepted_version = client.post(f"/api/proposals/{proposal['id']}/accept").json()["version"]
    m1 = state(client)["plan"]["content"]["modules"][0]
    assert accepted_version >= 2 and len(m1["sessions"]) == 7


def test_one_voice_for_the_learner(env):
    client, service, _ = env
    project_id = accepted(client)
    run_until_mastery(client, project_id)
    say(client, project_id, "Claim: faster learning")
    project = say(client, project_id, "Weakness: few games")
    learner_view = " ".join(m["text"] for m in project["session"]["messages"]).lower()
    assert "reviewer" not in learner_view and "coordinator" not in learner_view
    model = service.model_for(project_id)
    grade_messages = [m for purpose, msgs in model.received if purpose == "mastery.grade" for m in msgs]
    assert any("Transcript:" in str(m.content) for m in grade_messages)
    assert not any("planner of the Learning Agent" in str(m.content) for m in grade_messages)


def test_tracking_off_skips_mastery(env):
    client, _, _ = env
    project_id = accepted(client)
    project = state(client)
    service_days = 0
    client.put("/api/settings", json={"projects": {project_id: {"tracking_on": False}}})
    for _ in range(15):
        next_day(client)
        service_days += 1
    assert state(client)["session"]["flow"] == "chat"
    assert state(client)["plan"]["mastery_results"] == []
