"""Owner additions: the module done checkbox and the per-plan summaries behind the home dashboard."""

from tests.test_checkins import first_checkin, next_day, state
from tests.test_http import accepted, env, no_network, start_project  # noqa: F401  (fixtures)


def tick(client, project_id, module_id, done=True):
    return client.post(f"/api/projects/{project_id}/modules/{module_id}/done", json={"done": done})


def m(project, module_id):
    return next(x for x in project["plan"]["content"]["modules"] if x["id"] == module_id)


def test_ticking_a_module_marks_its_sessions_done_without_a_version(env):
    client, _, _ = env
    project_id = accepted(client)
    assert tick(client, project_id, "m1").json() == {"module_id": "m1", "done": True, "sessions_changed": 5}
    project = state(client)
    assert {s["status"] for s in m(project, "m1")["sessions"]} == {"done"}
    assert project["plan"]["version"] == 1  # tracking, not a plan change
    assert client.get(f"/api/projects/{project_id}/history").json()["versions"][0]["number"] == 1


def test_ticked_module_gets_no_checkins_and_its_mastery_check_is_due(env):
    client, _, _ = env
    project_id = accepted(client)
    tick(client, project_id, "m1")
    ran = next_day(client)["ran"]  # Sunday: module 1 is finished early
    assert ran == ["mastery"] and state(client)["session"]["flow"] == "mastery"
    assert "checkin" not in ran


def test_ticking_answers_an_open_checkin(env):
    client, _, _ = env
    project_id = first_checkin(client)  # asking about m1-s1
    tick(client, project_id, "m1")
    project = state(client)
    assert project["session"]["flow"] in ("chat", "mastery")
    checkin = next(c for c in project["plan"]["checkins"] if c["session_id"] == "m1-s1")
    assert checkin["outcome"] == "done" and "checkbox" in checkin["answer"]


def test_unticking_undoes_only_the_checkbox(env):
    client, _, _ = env
    project_id = first_checkin(client)
    client.post("/api/chat", json={"project_id": project_id, "message": "Yes, done"})  # m1-s1 done by check-in
    tick(client, project_id, "m1")
    assert tick(client, project_id, "m1", done=False).json()["sessions_changed"] == 4
    project = state(client)
    statuses = {s["id"]: s["status"] for s in m(project, "m1")["sessions"]}
    assert statuses["m1-s1"] == "done" and statuses["m1-s2"] == "scheduled"


def test_checkbox_errors(env):
    client, _, _ = env
    project_id = accepted(client)
    assert tick(client, project_id, "nope").status_code == 409
    client.post(f"/api/projects/{project_id}/plan/edit", json={"ops": [{"op": "mark_known", "module_id": "m2"}]})
    assert tick(client, project_id, "m2").status_code == 409
    assert tick(client, "missing", "m1").status_code == 404


def test_home_summaries(env):
    client, _, _ = env
    rl = accepted(client)
    start_project(client, "I want to learn neuroscience")
    tick(client, rl, "m1")
    cards = {p["title"]: p for p in client.get("/api/state").json()["projects"]}
    card = cards["Reinforcement learning"]
    assert card["state"] == "active"
    assert card["progress"] == {"sessions_done": 5, "sessions": 17, "modules_done": 1, "modules": 4}
    assert card["next_session"]["module"].startswith("Value-based") and card["next_session"]["date"] >= "2026-11-06"
    neuro = cards["Neuroscience"] if "Neuroscience" in cards else next(p for t, p in cards.items() if "neuroscience" in t.lower())
    assert neuro["progress"] is None and neuro["attention"]["intake"] is True
    next_day(client, 3)
    attention = {p["title"]: p["attention"] for p in client.get("/api/state").json()["projects"]}
    assert attention["Reinforcement learning"]["unread"] >= 1
