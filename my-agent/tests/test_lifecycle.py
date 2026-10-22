"""Milestone 11: radar and the lifecycle: silence, confident, radar only, archive, restart, extend, derive, multiple projects."""

from datetime import timedelta

from app.schemas import CheckIn, MasteryResult
from tests.test_checkins import next_day, say, set_preset, state
from tests.test_http import accepted, env, finish_intake, no_network, start_project  # noqa: F401  (fixtures)


def post(client, path, body=None):
    response = client.post(path, json=body) if body is not None else client.post(path)
    return response


def complete_sessions(service, project_id, module_ids=None, *, passed=True):
    """Mark sessions done (with answered check-ins) as if the learner had done them."""
    project = service.load_project(project_id)
    plan = service.plan_of(project)
    content = plan.versions[-1].content
    for module in content.modules:
        if module_ids is None or module.id in module_ids:
            for s in module.sessions:
                s.status = "done"
                plan.checkins.append(CheckIn(id=f"c-{s.id}", session_id=s.id, asked_at=service.now(), outcome="done"))
            if passed:
                plan.mastery_results.append(MasteryResult(module_id=module.id, verdict="pass", feedback="ok",
                                                          graded_at=service.now() + timedelta(days=60)))
    service.save_project(project)


# Silence and return


def test_two_weeks_of_silence_then_a_return(env):
    client, service, _ = env
    project_id = accepted(client)
    for _ in range(14):
        next_day(client)
    project = state(client)
    assert project["state"] == "paused" and not project["tracking_on"] and not project["radar_on"]
    goodbye = [n for n in project["notifications"] if n["type"] == "goodbye"]
    assert len(goodbye) == 1 and "pausing check-ins" in goodbye[0]["text"]
    assert next_day(client)["ran"] == []  # nothing runs while paused, and no second goodbye
    project = say(client, project_id, "I'm back!")
    assert project["state"] == "active" and project["tracking_on"]
    catch_up = [p for p in project["proposals"] if p["trigger"] == "catch_up"]
    assert catch_up and all(op["op"] in ("move_session", "extend_plan") for op in catch_up[0]["change_set"])
    moved = [op for op in catch_up[0]["change_set"] if op["op"] == "move_session"]
    assert all(op["new_date"] >= client.get("/api/state").json()["today"] for op in moved)


def test_silence_never_pauses_radar_only(env):
    client, _, _ = env
    project_id = accepted(client)
    post(client, f"/api/projects/{project_id}/confident")
    assert post(client, f"/api/projects/{project_id}/updates", {"wants_updates": True}).json()["state"] == "radar_only"
    ran = [kind for _ in range(20) for kind in next_day(client)["ran"]]
    assert state(client)["state"] == "radar_only"
    assert "silence" not in ran and "checkin" not in ran and ran.count("radar") >= 2


# Confident, updates, archive, restart


def test_confident_and_no_updates_archives(env):
    client, _, _ = env
    project_id = accepted(client)
    assert post(client, f"/api/projects/{project_id}/updates", {"wants_updates": False}).status_code == 409
    assert post(client, f"/api/projects/{project_id}/confident").json()["state"] == "active"
    assert state(client)["awaiting"] == "updates_choice"
    assert post(client, f"/api/projects/{project_id}/updates", {"wants_updates": False}).json()["state"] == "archived"
    assert state(client)["plan"]["content"]  # nothing is deleted


def test_radar_only_turns_updates_off(env):
    client, _, _ = env
    project_id = accepted(client)
    post(client, f"/api/projects/{project_id}/confident")
    post(client, f"/api/projects/{project_id}/updates", {"wants_updates": True})
    client.put("/api/settings", json={"projects": {project_id: {"radar_on": False}}})
    assert state(client)["state"] == "archived"


def test_give_up_then_restart_with_a_catch_up(env):
    client, _, _ = env
    project_id = accepted(client)
    assert post(client, f"/api/projects/{project_id}/archive").json()["state"] == "archived"
    assert post(client, f"/api/projects/{project_id}/archive").status_code == 409
    next_day(client, 10)
    result = post(client, f"/api/projects/{project_id}/restart").json()
    assert result["state"] == "active" and result["catch_up"]["outcome"] in ("proposal", "auto_applied")
    assert post(client, f"/api/projects/{project_id}/restart").status_code == 409


# Plan end, extend, derive


def test_plan_end_asks_about_confidence_and_extend_is_reviewed(env):
    client, service, _ = env
    project_id = accepted(client)
    complete_sessions(service, project_id)
    service._now_fn.value += timedelta(days=45)  # past the plan's last session
    project = service.load_project(project_id)
    project.last_learner_activity_at = service.now() - timedelta(days=1)  # the learner has been around
    service.save_project(project)
    ran = client.post("/api/clock/next-day").json()["ran"]
    assert "plan_end" in ran
    project = state(client)
    assert project["awaiting"] == "ending_choice" and "confident" in project["session"]["messages"][-1]["text"]
    assert next_day(client)["ran"].count("plan_end") == 0  # asked once
    seq = service.trace.last_seq
    project = post(client, f"/api/projects/{project_id}/extend", {"weeks": 2}).json()
    proposal = state(client)["proposals"][-1]
    assert proposal["trigger"] == "extension" and proposal["change_set"] == [{"op": "extend_plan", "weeks": 2}]
    assert any(e["kind"] == "review_round" for e in service.trace.since(seq))  # structural: reviewed


def test_derived_plan_inherits_its_parents_progress(env):
    client, service, _ = env
    project_id = accepted(client)
    client.put("/api/settings", json={"approval_rules": {"preset": "hands_off", "custom": []}})
    complete_sessions(service, project_id, {"m1", "m2"})
    parent_id = state(client)["plan"]["id"]
    assert post(client, f"/api/projects/{project_id}/derive", {"message": ""}).status_code == 400
    assert post(client, f"/api/projects/{project_id}/derive", {"message": "Go deeper into robotics"}).json()["ok"]
    project = state(client)
    assert project["session"]["flow"] == "intake" and "more focused plan" in project["session"]["messages"][-1]["text"]
    prefill = project["intake"]["answers"]  # the parent's answers carry over, with the new focus
    assert prefill["interests"] == "Go deeper into robotics" and prefill["session_days"] == ["mon", "wed", "fri"]
    assert prefill["goal"] == "To read research papers" and prefill["preset"] == "hands_off"
    project = finish_intake(client, project_id, **{k: v for k, v in prefill.items() if k != "start_date"})
    [draft] = [p for p in project["proposals"] if p["draft"]]
    titles = [(m["title"], m["known"]) for m in draft["after"]["modules"]]
    assert titles[:2] == [("Foundations: agents, rewards and MDPs", True), ("Value-based methods: Q-learning to DQN", True)]
    client.post(f"/api/proposals/{draft['id']}/accept")
    project = state(client)
    assert project["plan"]["id"] != parent_id and project["plan"]["parent_plan_id"] == parent_id
    assert {r["module_id"] for r in project["plan"]["mastery_results"]} >= {"m1", "m2"}
    assert service.load_project(project_id).plans[parent_id].state == "archived"
    assert client.get("/api/settings").json()["approval_rules"]["preset"] == "hands_off"  # rules kept


# Radar


def test_radar_adds_up_to_three_items_and_dedupes(env):
    client, service, _ = env
    project_id = accepted(client)  # small_stuff: optional additions apply on their own
    result = post(client, f"/api/projects/{project_id}/radar").json()
    assert result["added"] == 3 and result["proposed"] == 0
    project = state(client)
    assert project["plan"]["version"] == 4
    added = [r for m in project["plan"]["content"]["modules"] for r in m["resources"] if r["item_id"].startswith("openalex:W72")]
    assert len(added) == 3 and all(r["role"] == "optional" for r in added)
    assert any(n["type"] == "radar" for n in project["notifications"])
    assert post(client, f"/api/projects/{project_id}/radar").json() == {"added": 0, "proposed": 0}
    sweeps = [e for e in service.trace.since(0) if e["kind"] == "radar_sweep"]
    assert sweeps[-1]["candidates"] == 0


def test_radar_drops_items_the_reviewer_flags(env):
    client, service, _ = env
    project_id = accepted(client)
    script = service._scripts[project_id]
    script.replies["radar.review"] = [{"structured": {"verdict": "revise", "issues": [
        {"id": "q1", "severity": "medium", "target": "openalex:W7214080680", "text": "Generic overview from an unknown venue."}]}}]
    script._cursor.pop("radar.review", None)
    result = post(client, f"/api/projects/{project_id}/radar").json()
    assert result["added"] == 2 and result["flagged"] == ["openalex:W7214080680"]


def test_radar_runs_by_cadence_and_stops_when_off(env):
    client, _, _ = env
    project_id = accepted(client)
    client.put("/api/settings", json={"projects": {project_id: {"tracking_on": False}}})
    ran = [kind for _ in range(8) for kind in next_day(client)["ran"]]
    assert ran == ["radar"]
    client.put("/api/settings", json={"projects": {project_id: {"radar_on": False}}})  # also counts as activity
    assert [kind for _ in range(8) for kind in next_day(client)["ran"]] == []


# Multiple projects


def test_multiple_projects_are_independent(env):
    client, _, _ = env
    rl = accepted(client)
    neuro = start_project(client, "I want to learn neuroscience")["project_id"]
    projects = client.get("/api/state").json()["projects"]
    assert {p["id"] for p in projects} == {rl, neuro}
    post(client, f"/api/projects/{rl}/archive")
    states = {p["id"]: p["state"] for p in client.get("/api/state").json()["projects"]}
    assert states == {rl: "archived", neuro: "active"}
    neuro_view = client.get("/api/state", params={"project_id": neuro}).json()["project"]
    assert neuro_view["session"]["flow"] == "intake" and neuro_view["intake"]["answers"]["topic"] == "I want to learn neuroscience"


def test_no_stale_checkins_while_a_catch_up_waits(env):
    client, _, _ = env
    project_id = accepted(client)
    for _ in range(14):
        next_day(client)
    project = say(client, project_id, "I'm back!")
    assert any(p["trigger"] == "catch_up" for p in project["proposals"])
    assert next_day(client)["ran"] == [] and state(client)["session"]["flow"] == "chat"


def test_summaries_name_items_by_title(env):
    client, _, _ = env
    project_id = accepted(client)
    post(client, f"/api/projects/{project_id}/radar")
    texts = [n["text"] for n in state(client)["notifications"]]
    assert any("Mathematical Foundations" in t for t in texts)
    assert not any("openalex:" in t for t in texts)
