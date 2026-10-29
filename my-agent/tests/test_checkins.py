"""Milestone 8: check-ins after Next day, approval rules in action, and the While you were away feed."""

import pytest

from tests.test_http import accepted, env, no_network  # noqa: F401  (fixtures)


def state(client):
    return client.get("/api/state").json()["project"]


def next_day(client, days=1):
    result = None
    for _ in range(days):
        result = client.post("/api/clock/next-day").json()
    return result


def say(client, project_id, message):
    assert client.post("/api/chat", json={"project_id": project_id, "message": message}).status_code == 200
    return state(client)


def set_preset(client, preset):
    client.put("/api/settings", json={"approval_rules": {"preset": preset, "custom": []}})


def first_checkin(client):
    """Saturday 10:00 -> Tuesday 10:00: the Monday session's check-in is due."""
    project_id = accepted(client)
    result = next_day(client, 3)
    assert result["ran"] == ["checkin"] and result["today"] == "2026-10-27"
    return project_id


def plan_version(client):
    return state(client)["plan"]["version"]


def session(project, session_id):
    return next(s for m in project["plan"]["content"]["modules"] for s in m["sessions"] if s["id"] == session_id)


def test_next_day_posts_a_checkin(env):
    client, service, _ = env
    project_id = accepted(client)
    assert next_day(client)["ran"] == []  # Sunday: nothing yet
    first_checkin_day = next_day(client, 2)
    assert first_checkin_day["ran"] == ["checkin"]
    project = state(client)
    assert project["session"]["flow"] == "checkin"
    question = project["session"]["messages"][-1]["text"]
    assert question == "How did your Foundations session on Monday, Oct 26 go? Did you get it done?"
    assert [n["type"] for n in project["notifications"]][-1] == "checkin"
    assert client.get("/api/state").json()["simulated_date"] == "2026-10-27"
    assert any(e["kind"] == "trigger" and e["session_id"] == "m1-s1" for e in service.trace.since(0))


def test_set_date_jumps_and_resets_the_clock(env):
    client, _, _ = env
    accepted(client)
    jump = client.post("/api/clock/set", json={"date": "2026-10-27"}).json()
    assert jump == {"offset_days": 3, "today": "2026-10-27", "ran": ["checkin"]}  # each day's triggers ran, as with Next day
    back = client.post("/api/clock/set", json={"date": None}).json()
    assert back == {"offset_days": 0, "today": "2026-10-24", "ran": []}
    assert client.get("/api/state").json()["simulated_date"] is None
    assert client.post("/api/clock/set", json={"date": "2028-01-01"}).status_code == 422
    assert client.post("/api/clock/set", json={"date": "0002-10-24"}).status_code == 422  # a half-typed year


def test_done_marks_the_session(env):
    client, _, _ = env
    project_id = first_checkin(client)
    project = say(client, project_id, "Yes, done!")
    assert session(project, "m1-s1")["status"] == "done"
    assert project["proposals"] == [] and project["session"]["flow"] == "chat"
    assert project["plan"]["checkins"][-1]["outcome"] == "done"


def test_miss_produces_a_proposal_when_rules_ask(env):
    client, _, _ = env
    project_id = first_checkin(client)
    set_preset(client, "ask_everything")
    project = say(client, project_id, "No, I missed it")
    assert session(project, "m1-s1")["status"] == "missed"
    [proposal] = project["proposals"]
    assert proposal["trigger"] == "checkin" and proposal["change_set"][0]["op"] == "move_session"
    assert project["plan"]["checkins"][-1]["proposal_id"] == proposal["id"]
    assert plan_version(client) == 1
    assert any(n["type"] == "proposal" for n in project["notifications"])


def test_miss_is_auto_applied_when_a_rule_covers_it(env):
    client, service, _ = env
    project_id = first_checkin(client)
    set_preset(client, "hands_off")
    project = say(client, project_id, "No, I missed it")
    assert project["proposals"] == []
    assert project["plan"]["version"] == 2
    history = client.get(f"/api/projects/{project_id}/history").json()
    assert history["versions"][0]["approval"] == "rule:hands_off" and history["versions"][0]["trigger"] == "checkin"
    assert any(n["type"] == "auto_applied" for n in project["notifications"])
    decision = [e for e in service.trace.since(0) if e["kind"] == "rule_decision"][-1]
    assert decision["auto"] and decision["rule"] == "hands_off"


def test_small_stuff_only_covers_a_one_day_move(env):
    client, _, _ = env
    project_id = first_checkin(client)
    set_preset(client, "small_stuff")
    project = say(client, project_id, "No, I missed it")
    assert len(project["proposals"]) == 1  # the next free slot is weeks away, so it needs the learner


def test_missed_session_then_dismissed_proposal(env):
    client, _, _ = env
    project_id = first_checkin(client)
    set_preset(client, "ask_everything")
    project = say(client, project_id, "No, I missed it")
    proposal = project["proposals"][0]
    assert client.post(f"/api/proposals/{proposal['id']}/dismiss", json={"reason": "already done"}).json() == {"ok": True}
    assert plan_version(client) == 1
    dismissed = client.get(f"/api/projects/{project_id}/history").json()["dismissed"]
    assert dismissed[0]["dismissal_reason"] == "already done"


def test_two_misses_in_a_row_ask_why_first(env):
    client, service, _ = env
    project_id = first_checkin(client)
    set_preset(client, "ask_everything")
    say(client, project_id, "No, I missed it")
    assert next_day(client, 2)["ran"] == ["checkin"]  # Thursday: Wednesday's session
    project = say(client, project_id, "No, missed again")
    assert "what got in the way" in project["session"]["messages"][-1]["text"]
    assert project["session"]["flow"] == "checkin" and len(project["proposals"]) == 1  # nothing new proposed yet
    project = say(client, project_id, "Work was busy this week")
    assert len(project["proposals"]) == 2 and project["proposals"][-1]["trigger"] == "checkin"
    assert session(project, "m1-s2")["status"] == "missed"


def test_history_is_checked_before_moving_a_session_again(env):
    client, service, _ = env
    project_id = accepted(client)
    project = state(client)
    s1 = session(project, "m1-s1")
    # The learner moved Monday's session to Tuesday before it happened.
    client.post(f"/api/projects/{project_id}/plan/edit",
                json={"ops": [{"op": "move_session", "session_id": "m1-s1", "new_date": "2026-10-27"}]})
    assert next_day(client, 4)["ran"] == ["checkin"]  # Wednesday 10:00: Tuesday's session is due
    assert s1["date"] == "2026-10-26"
    say(client, project_id, "No, I missed it")
    tools = [e["tool"] for e in service.trace.since(0) if e["kind"] == "tool_call"]
    assert tools[-1] == "read_plan_history"


def test_tracking_off_stops_checkins(env):
    client, _, _ = env
    project_id = accepted(client)
    client.put("/api/settings", json={"projects": {project_id: {"tracking_on": False}}})
    assert next_day(client, 3)["ran"] == []
    assert state(client)["session"]["flow"] == "chat"


def test_only_one_checkin_at_a_time(env):
    client, _, _ = env
    accepted(client)
    ran = [kind for _ in range(6) for kind in client.post("/api/clock/next-day").json()["ran"]]
    assert ran == ["checkin"]  # three sessions are due by Friday; one question is asked until it is answered


def test_notifications_are_marked_read(env):
    client, _, _ = env
    project_id = first_checkin(client)
    assert state(client)["notifications"]
    assert client.post("/api/notifications/read", json={"project_id": project_id}).json()["marked"] >= 1
    assert state(client)["notifications"] == []
    assert client.post("/api/notifications/read", json={"project_id": "missing"}).status_code == 404


def miss_replies(*new_dates):
    """Scripted check-in results that each move the missed Monday session to the given date."""
    return [{"structured": {"outcome": "not_done", "needs_change": True, "reason": "Missed.",
                            "change_set": [{"op": "move_session", "session_id": "m1-s1", "new_date": day}],
                            "reply": f"Shall I move it to {day}?"}} for day in new_dates]


def test_checkin_context_lists_the_free_days_and_sessions_ahead(env):
    client, service, _ = env
    first_checkin(client)
    request = [e for e in service.trace.since(0) if e["kind"] == "model_request" and e["purpose"] == "checkin.question"][-1]
    context = request["messages"][0]["content"]
    assert "Free days to move this session to" in context and "(2026-11" in context
    assert "Sessions already scheduled: Wednesday, October 28 (2026-10-28): m1-s2" in context


def test_a_move_that_cannot_apply_is_fixed_before_the_learner_sees_it(env):
    client, service, _ = env
    project_id = first_checkin(client)
    set_preset(client, "ask_everything")
    # Monday Nov 2 is in a week already full (3 sessions of the learner's 3): the move would break the weekly load.
    service._scripts[project_id].replies["checkin.result"] = miss_replies("2026-11-02", "${next_free_slot}")
    project = say(client, project_id, "No, I missed it")
    failures = [e for e in service.trace.since(0) if e["kind"] == "validation_failure" and e["purpose"] == "checkin.result"]
    assert len(failures) == 1 and "can't be made" in failures[0]["errors"][0] and "minutes of sessions" in failures[0]["errors"][0]
    texts = [m["text"] for m in project["session"]["messages"]]
    assert not any("2026-11-02" in t for t in texts)  # the learner never saw the move that could not apply
    assert not any("couldn't be proposed" in t for t in texts)
    [proposal] = project["proposals"]
    assert proposal["change_set"][0]["new_date"] != "2026-11-02"


def test_a_move_still_wrong_after_one_fix_changes_nothing_and_offers_retry(env):
    client, service, _ = env
    project_id = first_checkin(client)
    service._scripts[project_id].replies["checkin.result"] = miss_replies("2026-11-02", "2026-11-02")
    project = say(client, project_id, "No, I missed it")
    assert project["proposals"] == [] and project["plan"]["version"] == 1
    assert project["retry"] == "chat" and project["session"]["flow"] == "checkin"  # the check-in stays open
    assert not any("2026-11-02" in m["text"] for m in project["session"]["messages"])
