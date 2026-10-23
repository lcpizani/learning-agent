"""Backend behind the design review fixes: closed check-in notices, recent notifications, rename, retry."""

from tests.test_checkins import first_checkin, next_day, say, state
from tests.test_http import accepted, env, finish_intake, no_network, start_project  # noqa: F401  (fixtures)


def test_answered_checkin_leaves_the_feed_but_stays_in_recent(env):
    client, _, _ = env
    project_id = first_checkin(client)
    assert any(n["type"] == "checkin" for n in state(client)["notifications"])
    project = say(client, project_id, "Yes, done")
    assert not any(n["type"] == "checkin" for n in project["notifications"])
    recent = project["recent_notifications"]
    assert any(n["type"] == "checkin" and n["read"] for n in recent)
    assert recent[0]["created_at"] >= recent[-1]["created_at"]  # newest first


def test_silence_closes_the_open_checkin_notice(env):
    client, _, _ = env
    accepted(client)
    for _ in range(14):
        next_day(client)
    assert not any(n["type"] == "checkin" for n in state(client)["notifications"])


def test_plan_shows_when_it_was_last_updated(env):
    client, _, _ = env
    accepted(client)
    assert state(client)["plan"]["updated_at"].startswith("2026-10-24")


def test_rename_keeps_the_title(env):
    client, _, _ = env
    project_id = start_project(client)["project_id"]
    assert client.post(f"/api/projects/{project_id}/rename", json={"title": "  My RL   journey "}).json() == {"title": "My RL journey"}
    finish_intake(client, project_id)  # the profile's topic would normally become the title
    assert state(client)["title"] == "My RL journey"
    assert client.post(f"/api/projects/{project_id}/rename", json={"title": "   "}).status_code == 400
    assert client.post("/api/projects/missing/rename", json={"title": "x"}).status_code == 404


def test_retry_after_a_failed_plan_build(env):
    client, service, _ = env
    project_id = start_project(client)["project_id"]
    script = service._scripts[project_id]
    draft = script.replies["plan.draft"]
    script.replies["plan.draft"] = []  # the draft step fails honestly
    project = finish_intake(client, project_id)
    assert project["retry"] == "plan" and project["proposals"] == []
    assert "Retry" in project["session"]["messages"][-1]["text"]
    script.replies["plan.draft"] = draft
    searches = script.used("plan.sources") + script.used("plan.sources.more")
    seq = service.trace.last_seq
    assert client.post("/api/chat/retry", json={"project_id": project_id}).json() == {"ok": True}
    project = state(client)
    assert project["retry"] is None and [p["trigger"] for p in project["proposals"]] == ["intake"]
    # Retry resumes at the step that failed: the searches are not paid for twice.
    assert script.used("plan.sources") + script.used("plan.sources.more") == searches
    resumed = [e for e in service.trace.since(seq) if e["kind"] == "plan_build_resumed"]
    assert [e["step"] for e in resumed] == [["draft"]]
    assert not [e for e in service.trace.since(seq) if e["kind"] == "tool_call" and e["tool"].startswith("search_")]
    assert client.post("/api/chat/retry", json={"project_id": project_id}).status_code == 409


def test_retry_after_a_failed_chat_turn(env):
    client, service, _ = env
    project_id = accepted(client)
    script = service._scripts[project_id]
    chat = script.replies["chat"]
    script.replies["chat"] = []
    project = say(client, project_id, "Explain discounting")
    assert project["retry"] == "chat"
    learner_messages = [m for m in project["session"]["messages"] if m["role"] == "learner"]
    script.replies["chat"] = chat
    client.post("/api/chat/retry", json={"project_id": project_id})
    project = state(client)
    assert project["retry"] is None
    assert [m for m in project["session"]["messages"] if m["role"] == "learner"] == learner_messages  # not re-sent
    assert project["session"]["messages"][-1]["role"] == "planner"


def test_radar_notice_reads_naturally(env):
    client, _, _ = env
    project_id = accepted(client)
    client.post(f"/api/projects/{project_id}/radar")
    texts = [n["text"] for n in state(client)["notifications"] if n["type"] == "radar"]
    assert texts == ["Found 3 new items for your plan: 3 added by your rules."]


def test_rule_names_read_like_the_settings(env):
    client, _, _ = env
    project_id = first_checkin(client)
    client.put("/api/settings", json={"approval_rules": {"preset": "hands_off", "custom": []}})
    project = say(client, project_id, "No, I missed it")
    applied = [n["text"] for n in project["notifications"] if n["type"] == "auto_applied"]
    assert applied and "your “Hands-off” rule" in applied[-1] and "hands_off" not in applied[-1]


def test_catch_up_replaces_older_date_proposals(env):
    client, _, _ = env
    project_id = first_checkin(client)
    client.put("/api/settings", json={"approval_rules": {"preset": "ask_everything", "custom": []}})
    say(client, project_id, "No, I missed it")  # a pending move proposal
    assert [p["trigger"] for p in state(client)["proposals"]] == ["checkin"]
    for _ in range(14):
        next_day(client)
    project = say(client, project_id, "I'm back!")
    triggers = [p["trigger"] for p in project["proposals"]]
    assert "checkin" not in triggers and triggers.count("catch_up") == 1  # radar additions may also wait
    dismissed = client.get(f"/api/projects/{project_id}/history").json()["dismissed"]
    assert dismissed[-1]["dismissal_reason"] == "replaced by the catch-up plan"
