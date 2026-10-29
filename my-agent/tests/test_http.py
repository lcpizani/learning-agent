"""HTTP API: each endpoint's happy path and its main error, in fixture mode (no network, no spending)."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import load_settings
from app.main import create_app
from app.service import LearningService
from app.store.sqlite_store import SqliteStore

INTAKE_FORM = {
    "topic": "Reinforcement learning", "interests": "", "goal": "To read research papers", "focus": "research",
    "prior_knowledge": "Probability and Python", "timeframe_weeks": 6, "session_days": ["mon", "wed", "fri"],
    "session_minutes": 60, "start_date": "2026-10-26", "preset": "small_stuff", "notes": "",
}
START = datetime(2026, 10, 24, 10, 0, tzinfo=UTC)  # Saturday morning


class FakeClock:
    def __init__(self, now):
        self.value = now

    def __call__(self):
        return self.value


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(self, request):
        raise AssertionError(f"network request in a fixture test: {request.url}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)


@pytest.fixture
def env(tmp_path):
    settings = load_settings({"LEARNING_AGENT_MODE": "fixture", "LOCAL_DATA_DIR": str(tmp_path)})
    clock = FakeClock(START)
    service = LearningService(settings, SqliteStore(tmp_path / "records.sqlite"), now_fn=clock)
    client = TestClient(create_app(settings, service))
    return client, service, clock


def start_project(client, message="I want to learn reinforcement learning"):
    response = client.post("/api/projects", json={"message": message})
    assert response.status_code == 200, response.text
    return response.json()


def finish_intake(client, project_id, **changes):
    response = client.post(f"/api/projects/{project_id}/intake", json={**INTAKE_FORM, **changes})
    assert response.status_code == 200, response.text
    return client.get("/api/state", params={"project_id": project_id}).json()["project"]


def accepted(client):
    project_id = start_project(client)["project_id"]
    project = finish_intake(client, project_id)
    proposal = project["proposals"][0]
    assert client.post(f"/api/proposals/{proposal['id']}/accept").status_code == 200
    return project_id


def test_healthz_and_page(env):
    client, _, _ = env
    assert client.get("/healthz").text == "ok"
    assert "Learning Agent" in client.get("/").text


def test_browsers_never_run_a_stale_script(env):
    client, _, _ = env
    # The page and its script must always match: a new page with an old cached script breaks navigation.
    assert client.get("/").headers["cache-control"] == "no-store"
    script = client.get("/static/app.js")
    assert script.headers["cache-control"] == "no-cache" and script.headers["etag"]
    unchanged = client.get("/static/app.js", headers={"If-None-Match": script.headers["etag"]})
    assert unchanged.status_code == 304  # still cheap: unchanged files are not sent again


def test_state_empty_and_scripted(env):
    client, _, _ = env
    state = client.get("/api/state").json()
    assert state["scripted"] and state["scripted_label"] == "Scripted fixture"
    assert state["project"] is None and state["simulated_date"] is None


def test_new_project_to_accepted_plan(env):
    client, service, _ = env
    started = start_project(client)
    project = client.get("/api/state").json()["project"]
    assert project["session"]["flow"] == "intake"
    assert project["session"]["messages"][-1]["text"].startswith("Great, let's set up your plan")
    form = project["intake"]
    assert not form["sent"] and form["answers"]["topic"] == "I want to learn reinforcement learning"
    assert form["answers"]["start_date"] == "2026-10-25"  # tomorrow by default
    project = finish_intake(client, started["project_id"])
    assert [p["trigger"] for p in project["proposals"]] == ["intake"]
    draft = project["proposals"][0]
    assert draft["after"]["modules"][0]["title"].startswith("Foundations") and draft["before"] is None
    assert client.post(f"/api/proposals/{draft['id']}/accept").json() == {"version": 1}
    state = client.get("/api/state").json()
    assert state["project"]["plan"]["version"] == 1 and state["project"]["proposals"] == []
    assert state["learner"]["approval_rules"]["preset"] == "small_stuff"
    items = state["project"]["items"]
    assert items["openalex:W2121863487"]["title"] == "Reinforcement Learning: An Introduction"
    # The reviewer never appears in what the learner sees.
    assert "review" not in str(state["project"]["session"]["messages"]).lower()


def test_new_project_errors(env):
    client, _, _ = env
    assert client.post("/api/projects", json={"message": ""}).status_code == 400


def test_out_of_scope_is_declined_and_kept_out(env):
    client, _, _ = env
    result = start_project(client, "Teach me about the government of Iran")
    assert result["declined"] and "research" in result["message"]
    assert client.get("/api/state").json()["projects"] == []


def test_intake_form_errors(env):
    client, _, _ = env
    project_id = start_project(client)["project_id"]
    url = f"/api/projects/{project_id}/intake"
    assert client.post(url, json={**INTAKE_FORM, "session_days": []}).status_code == 400
    assert client.post(url, json={**INTAKE_FORM, "focus": "fun"}).status_code == 400
    past = client.post(url, json={**INTAKE_FORM, "start_date": "2026-10-01"})
    assert past.status_code == 400 and "start date has passed" in past.json()["error"]
    assert client.post("/api/projects/missing/intake", json=INTAKE_FORM).status_code == 404
    # Typing in the chat during the intake points to the form instead of calling the model.
    client.post("/api/chat", json={"project_id": project_id, "message": "hello?"})
    project = client.get("/api/state").json()["project"]
    assert "Build my plan" in project["session"]["messages"][-1]["text"] and project["proposals"] == []
    finish_intake(client, project_id)
    assert client.post(url, json=INTAKE_FORM).status_code == 409  # answered once


def test_intake_answers_are_kept_and_prefill_the_next_form(env):
    client, service, _ = env
    project_id = start_project(client)["project_id"]
    project = finish_intake(client, project_id, notes="I prefer videos", session_minutes=90)
    assert project["plan"]["intake"]["notes"] == "I prefer videos" and project["plan"]["profile"]["weekly_hours"] == 4.5
    transcript = [m for m in project["session"]["messages"] if m["role"] == "learner"][-1]["text"]
    assert "Q: How long is each session?\nA: 90 minutes (4.5 hours a week)" in transcript
    research = [e for e in service.trace.since(0) if e["kind"] == "model_request" and e["purpose"] == "plan.sources"]
    assert "I prefer videos" in research[-1]["messages"][0]["content"]
    other = start_project(client, "I want to learn neuroscience")["project_id"]
    form = client.get("/api/state", params={"project_id": other}).json()["project"]["intake"]["answers"]
    assert (form["session_days"], form["session_minutes"], form["preset"]) == (["mon", "wed", "fri"], 90, "small_stuff")
    assert form["goal"] == "" and form["topic"] == "I want to learn neuroscience"  # a new field starts fresh


def test_failed_reading_keeps_the_answers_for_retry(env):
    client, service, _ = env
    project_id = start_project(client)["project_id"]
    script = service._scripts[project_id]
    good = script.replies["intake.profile"]
    script.replies["intake.profile"] = [{"structured": {"topic": "RL"}}] * 2 + good
    finish_intake(client, project_id)
    project = client.get("/api/state").json()["project"]
    assert project["retry"] == "intake" and project["proposals"] == []
    assert project["intake"]["sent"] and project["intake"]["answers"]["goal"] == "To read research papers"
    assert client.post("/api/chat/retry", json={"project_id": project_id}).status_code == 200
    project = client.get("/api/state").json()["project"]
    assert project["retry"] is None and [p["trigger"] for p in project["proposals"]] == ["intake"]


def test_chat_errors(env):
    client, _, _ = env
    assert client.post("/api/chat", json={"project_id": "missing", "message": "hi"}).status_code == 404
    project_id = start_project(client)["project_id"]
    assert client.post("/api/chat", json={"project_id": project_id, "message": ""}).status_code == 400


def test_learner_rejects_the_first_plan(env):
    client, service, _ = env
    project_id = start_project(client)["project_id"]
    finish_intake(client, project_id)
    assert client.post(f"/api/projects/{project_id}/plan/reject", json={"reason": ""}).status_code == 400
    # The scripted rebuild replays the same plan; what matters is the path.
    response = client.post(f"/api/projects/{project_id}/plan/reject", json={"reason": "Fewer papers, more videos"})
    assert response.status_code == 200
    project = client.get("/api/state").json()["project"]
    assert len(project["proposals"]) == 1
    history = client.get(f"/api/projects/{project_id}/history").json()
    assert history["dismissed"][0]["dismissal_reason"] == "Fewer papers, more videos"
    research = [e for e in service.trace.since(0) if e["kind"] == "model_request" and e["purpose"] == "plan.sources"]
    assert "Fewer papers, more videos" in research[-1]["messages"][0]["content"]


def test_learner_adds_their_own_book_without_review(env):
    client, service, _ = env
    project_id = accepted(client)
    seq = service.trace.last_seq
    op = {"op": "add_resource", "module_id": "m1", "item_id": "learner:mybook", "role": "core",
          "item": {"title": "Grokking Deep RL (my copy)", "authors": ["Me"], "url": "https://example.com/book", "kind": "book"}}
    assert client.post(f"/api/projects/{project_id}/plan/edit", json={"ops": [op]}).json() == {"version": 2}
    project = client.get("/api/state").json()["project"]
    refs = project["plan"]["content"]["modules"][0]["resources"]
    assert {"item_id": "learner:mybook", "origin": "learner", "role": "core", "note": ""} in refs
    assert project["items"]["learner:mybook"]["title"] == "Grokking Deep RL (my copy)"
    later = [e["kind"] for e in service.trace.since(seq)]
    assert "model_request" not in later  # no review, no model call
    # Only web links are kept: a script link would run when the learner clicks it.
    bad = {**op, "item_id": "learner:bad", "item": {**op["item"], "url": "javascript:alert(1)"}}
    response = client.post(f"/api/projects/{project_id}/plan/edit", json={"ops": [bad]})
    assert response.status_code == 400 and "http://" in response.json()["error"]


def test_plan_edit_errors(env):
    client, _, _ = env
    project_id = accepted(client)
    bad = client.post(f"/api/projects/{project_id}/plan/edit", json={"ops": [{"op": "move_session", "session_id": "nope", "new_date": "2026-11-01"}]})
    assert bad.status_code == 409 and "does not exist" in bad.json()["error"]
    assert client.post(f"/api/projects/{project_id}/plan/edit", json={"ops": [{"op": "fly"}]}).status_code == 400


def test_learner_restores_an_earlier_version(env):
    client, _, _ = env
    project_id = accepted(client)
    client.post(f"/api/projects/{project_id}/plan/edit", json={"ops": [{"op": "mark_known", "module_id": "m1"}]})
    assert client.post(f"/api/projects/{project_id}/history/1/restore").json() == {"version": 3}
    history = client.get(f"/api/projects/{project_id}/history").json()
    assert [(v["number"], v["approval"]) for v in history["versions"]] == [(3, "restore"), (2, "learner_edit"), (1, "accepted")]
    assert not client.get("/api/state").json()["project"]["plan"]["content"]["modules"][0]["known"]
    assert client.post(f"/api/projects/{project_id}/history/9/restore").status_code == 404


def test_proposal_accept_edit_dismiss(env):
    client, service, _ = env
    project_id = accepted(client)
    project = service.load_project(project_id)
    plan = service.plan_of(project)
    from app.domain import versions
    from app.schemas import MarkKnown, MoveSession

    s1 = plan.versions[-1].content.modules[1].sessions[0]
    a = versions.create_proposal(plan, trigger="checkin", reason="missed", now=service.now(),
                                 change_set=[MoveSession(session_id=s1.id, new_date=s1.date + timedelta(days=2))])
    b = versions.create_proposal(plan, trigger="checkin", reason="missed", now=service.now(), change_set=[MarkKnown(module_id="m4")])
    service.save_project(project)
    pending = {p["id"]: p for p in client.get("/api/state").json()["project"]["proposals"]}
    assert pending[a.id]["before"] != pending[a.id]["after"]
    new_date = (s1.date + timedelta(days=1)).isoformat()
    edited = client.post(f"/api/proposals/{a.id}/edit", json={"ops": [{"op": "move_session", "session_id": s1.id, "new_date": new_date}]})
    assert edited.json() == {"version": 2}
    assert client.post(f"/api/proposals/{b.id}/dismiss", json={"reason": ""}).status_code == 400
    assert client.post(f"/api/proposals/{b.id}/dismiss", json={"reason": "not needed"}).json() == {"ok": True}
    assert client.post(f"/api/proposals/{b.id}/accept").status_code == 409
    assert client.post("/api/proposals/missing/accept").status_code == 404


def test_settings_round_trip_and_errors(env):
    client, _, _ = env
    project_id = accepted(client)
    body = {"approval_rules": {"preset": None, "custom": [{"name": "nudges", "operation": "move_session", "max_days": 2}]},
            "settings": {"timezone": "America/New_York", "checkin_hour": 8},
            "projects": {project_id: {"radar_cadence": "monthly", "tracking_on": False}}}
    result = client.put("/api/settings", json=body).json()
    assert result["approval_rules"]["custom"][0]["name"] == "nudges" and result["settings"]["checkin_hour"] == 8
    assert result["projects"][project_id]["radar_cadence"] == "monthly" and not result["projects"][project_id]["tracking_on"]
    bad = client.put("/api/settings", json={"settings": {"timezone": "UTC", "checkin_hour": 30}})
    assert bad.status_code == 400


def test_trace_since(env):
    client, _, _ = env
    start_project(client)
    first = client.get("/api/trace").json()
    assert first["events"] and all(e["scripted"] for e in first["events"] if e["kind"] == "model_request")
    assert client.get("/api/trace", params={"since": first["last_seq"]}).json()["events"] == []


def test_history_needs_a_plan(env):
    client, _, _ = env
    project_id = start_project(client)["project_id"]
    assert client.get(f"/api/projects/{project_id}/history").status_code == 409


def test_asking_in_chat_rebuilds_a_plan_not_accepted_yet(env):
    client, service, _ = env
    project_id = start_project(client)["project_id"]
    project = finish_intake(client, project_id)
    first = project["proposals"][0]["id"]
    assert client.post("/api/chat", json={"project_id": project_id, "message": "Can you make it more hands-on, less theory?"}).status_code == 200
    project = client.get("/api/state", params={"project_id": project_id}).json()["project"]
    [proposal] = project["proposals"]
    assert proposal["id"] != first and proposal["draft"]["modules"]
    texts = [m["text"] for m in project["session"]["messages"][-3:]]
    assert any("rebuild the plan" in t for t in texts) and "Your plan is ready" in texts[-1]
    assert texts[-1].splitlines()[-1].startswith("Built from ")  # the build summary closes the ready message
    history = client.get(f"/api/projects/{project_id}/history").json()
    assert history["dismissed"][0]["dismissal_reason"].startswith("replaced by a rebuilt plan")
    request = [e for e in service.trace.since(0) if e["kind"] == "model_request" and e["purpose"] == "plan.draft"][-1]
    assert "More hands-on coding" in str(request["messages"])


def test_chat_context_shows_the_plan_not_accepted_yet(env):
    client, service, _ = env
    project_id = start_project(client)["project_id"]
    finish_intake(client, project_id)
    client.post("/api/chat", json={"project_id": project_id, "message": "What is the Bellman equation?"})
    chat = [e for e in service.trace.since(0) if e["kind"] == "model_request" and e["purpose"] == "chat"][-1]
    assert "Proposed plan, NOT accepted yet" in str(chat["messages"])


def test_an_unexpected_crash_says_only_what_kind_of_error(env, monkeypatch):
    client, service, _ = env
    bare = TestClient(client.app, raise_server_exceptions=False)
    monkeypatch.setattr(service, "state", lambda *_a, **_k: (_ for _ in ()).throw(KeyError("object")))
    response = bare.get("/api/state")
    assert response.status_code == 500
    assert response.json()["error"] == "The server hit an unexpected error (KeyError)."
    [crash] = [e for e in service.trace.since(0, None) if e["kind"] == "server_error"]
    assert crash["path"] == "/api/state" and crash["error"] == "KeyError: 'object'"  # the details stay in the trace


def test_a_crash_never_shows_the_visitors_youtube_key(env, monkeypatch):
    client, service, _ = env
    bare = TestClient(client.app, raise_server_exceptions=False)
    key = "AIzaSyA-abcdefghijklmnopqrstuvwxyz0123"
    boom = RuntimeError("GET https://www.googleapis.com/youtube/v3/search?q=x&key=" + key + " failed")
    monkeypatch.setattr(service, "state", lambda *_a, **_k: (_ for _ in ()).throw(boom))
    response = bare.get("/api/state", headers={"X-YouTube-Key": key})
    assert response.status_code == 500 and key not in response.text and "RuntimeError" in response.text
    assert all(key not in str(e) for e in service.trace.since(0, None))
