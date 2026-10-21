"""Milestone 10: journal entries at session end, learner patterns, What we've covered."""

from datetime import timedelta

from app.schemas import JournalEntry
from tests.test_checkins import first_checkin, next_day, say, set_preset, state
from tests.test_http import accepted, env, no_network  # noqa: F401  (fixtures)


def test_ending_a_chat_writes_an_entry(env):
    client, service, _ = env
    project_id = accepted(client)
    assert client.get(f"/api/projects/{project_id}/journal").json() == {"entries": []}
    say(client, project_id, "Can you explain the Bellman equation?")
    result = client.post("/api/chat/end", json={"project_id": project_id}).json()
    entry = result["journal_entry"]
    assert "Bellman" in entry["discussed"] and entry["hard_points"] and entry["pace"]
    assert client.get(f"/api/projects/{project_id}/journal").json()["entries"][0]["discussed"] == entry["discussed"]
    project = state(client)
    assert [m["role"] for m in project["session"]["messages"]] == ["system"]  # a fresh, empty chat
    # Nothing to write when the learner has not said anything since.
    assert client.post("/api/chat/end", json={"project_id": project_id}).json() == {"journal_entry": None}


def test_thirty_idle_minutes_end_the_session(env):
    client, _, clock = env
    project_id = accepted(client)
    say(client, project_id, "What is a discount factor?")
    clock.value += timedelta(minutes=29)
    client.get("/api/state")
    assert client.get(f"/api/projects/{project_id}/journal").json()["entries"] == []
    clock.value += timedelta(minutes=2)
    client.get("/api/state")
    assert len(client.get(f"/api/projects/{project_id}/journal").json()["entries"]) == 1


def test_chat_loads_the_last_three_entries(env):
    client, service, _ = env
    project_id = accepted(client)
    project = service.load_project(project_id)
    for day in range(5):
        project.journal.append(JournalEntry(date=f"2026-10-0{day + 1}", discussed=f"topic {day}", written_at=service.now()))
    service.save_project(project)
    say(client, project_id, "Where were we?")
    request = [e for e in service.trace.since(0) if e["kind"] == "model_request" and e["purpose"] == "chat"][-1]
    context = request["messages"][0]["content"]
    assert "topic 2" in context and "topic 4" in context and "topic 1" not in context


def test_end_session_waits_for_an_open_checkin(env):
    client, _, _ = env
    project_id = first_checkin(client)
    assert client.post("/api/chat/end", json={"project_id": project_id}).status_code == 409


def test_patterns_from_dismissals_appear_in_settings_and_are_editable(env):
    client, service, _ = env
    project_id = first_checkin(client)
    set_preset(client, "ask_everything")
    for _ in range(2):  # two missed sessions, both moves dismissed as "already done"
        project = say(client, project_id, "No, I missed it") if state(client)["session"]["flow"] == "checkin" else state(client)
        if state(client)["session"]["flow"] == "checkin":  # the second miss in a row asks why first
            project = say(client, project_id, "I was travelling")
        proposal = project["proposals"][-1]
        client.post(f"/api/proposals/{proposal['id']}/dismiss", json={"reason": "already done"})
        next_day(client, 2)
    say(client, project_id, "Yes, done")  # answer the open check-in
    say(client, project_id, "Thanks, see you next time")
    client.post("/api/chat/end", json={"project_id": project_id})
    patterns = client.get("/api/settings").json()["patterns"]
    assert patterns and "catches up" in patterns[0]["text"] and patterns[0]["source"] == "journal"
    edited = client.put("/api/settings", json={"patterns": [{"id": patterns[0]["id"], "text": "Catches up on weekends"}]}).json()
    assert [p["text"] for p in edited["patterns"]] == ["Catches up on weekends"]
    assert edited["patterns"][0]["id"] == patterns[0]["id"]
    cleared = client.put("/api/settings", json={"patterns": [{"id": patterns[0]["id"], "text": ""}]}).json()
    assert cleared["patterns"] == []
