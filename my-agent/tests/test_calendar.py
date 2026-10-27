"""Reminders the learner's own calendar sends: the plan's sessions as an iCalendar file."""

from datetime import UTC, date, datetime, time

from fastapi.testclient import TestClient

from app.domain.calendar import _fold, _text, plan_calendar
from app.schemas import Module, PlanContent, ResourceRef, Session, SourceItem
from tests.test_checkins import state
from tests.test_http import accepted, env, no_network, start_project  # noqa: F401  (fixtures)

NOW = datetime(2026, 10, 24, 10, 0, tzinfo=UTC)


def content():
    sessions = [Session(id="s1", date=date(2026, 10, 23), minutes=60, status="done"),
                Session(id="s2", date=date(2026, 10, 26), minutes=60),
                Session(id="s3", date=date(2026, 10, 28), minutes=45, status="moved"),
                Session(id="s4", date=date(2026, 10, 30), minutes=60, status="missed")]
    return PlanContent(timeframe_weeks=2, modules=[
        Module(id="m1", title="Foundations; agents, rewards", goal="Explain the loop", order=1, sessions=sessions),
        Module(id="m0", title="Already known", goal="g", order=0, known=True,
               sessions=[Session(id="k1", date=date(2026, 10, 27), minutes=30)])])


def unfolded(text):
    return text.replace("\r\n ", "")


def test_upcoming_sessions_become_events_with_reminders():
    text = plan_calendar(plan_id="plan-1", title="RL", content=content(), today=date(2026, 10, 24),
                         timezone="Europe/Lisbon", study_time=time(18, 30), now=NOW, app_url="https://app.example/")
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")
    lines = unfolded(text).split("\r\n")
    # Sessions still to do, from today on: not the done or the missed one. A known module's comes as cancelled,
    # so a calendar that has it from an earlier file drops it.
    assert [l for l in lines if l.startswith("UID:")] == ["UID:s2.plan-1@learning-agent", "UID:s3.plan-1@learning-agent",
                                                          "UID:k1.plan-1@learning-agent"]
    assert lines.count("STATUS:CANCELLED") == 1 and lines.index("STATUS:CANCELLED") > lines.index("UID:k1.plan-1@learning-agent")
    # Lisbon leaves summer time on 25 October, so after that 18:30 there is 18:30 UTC.
    assert "DTSTART:20261026T183000Z" in lines and "DTEND:20261026T193000Z" in lines
    assert "DTSTART:20261028T183000Z" in lines and "DTEND:20261028T191500Z" in lines
    assert lines.count("TRIGGER:-PT15M") == 2 and lines.count("BEGIN:VALARM") == 2
    assert "SUMMARY:Study: Foundations\\; agents\\, rewards" in lines
    description = next(l for l in lines if l.startswith("DESCRIPTION:Session 2"))
    assert "check-in for this session comes the next day" in description and "https://app.example/" in description


def test_events_list_what_to_study_with_clickable_links():
    plan = content()
    plan.modules[0].resources = [ResourceRef(item_id="yt:abc"), ResourceRef(item_id="book:1"),
                                 ResourceRef(item_id="extra", role="optional")]
    plan.modules[0].sessions[2].resource_ids = ["book:1"]  # a session's own picks win over the module's
    items = {"yt:abc": SourceItem(id="yt:abc", kind="video", title="Lecture 1", url="https://www.youtube.com/watch?v=abc",
                                  signals={"duration_minutes": 52}),
             "book:1": SourceItem(id="book:1", kind="book", title="Sutton & Barto", url="javascript:alert(1)"),
             "extra": SourceItem(id="extra", kind="paper", title="Optional", url="https://example.org")}
    text = plan_calendar(plan_id="plan-1", title="RL", content=plan, today=date(2026, 10, 24), timezone="UTC",
                         study_time=time(18, 0), now=NOW, app_url="https://app.example/", items=items)
    first, second = unfolded(text).split("BEGIN:VEVENT")[1:3]
    # The module's core resources, with the video's length; never an optional one or a non-web link.
    assert "- Lecture 1 (52 min video): https://www.youtube.com/watch?v=abc\\n- Sutton & Barto\\n" in first
    assert "Optional" not in first and "javascript" not in first
    assert "Lecture 1" not in second and "- Sutton & Barto" in second
    assert "\r\nURL:https://app.example/\r\n" in first


def test_lines_are_folded_and_text_is_escaped():
    long = "DESCRIPTION:" + "é" * 80
    folded = _fold(long)
    assert all(len(part.encode()) <= 75 for part in folded.split("\r\n"))
    assert folded.replace("\r\n ", "") == long  # nothing lost, no character split
    assert _text("a,b;c\\d\ne") == "a\\,b\\;c\\\\d\\ne"


def test_calendar_download(env):
    client, _, _ = env
    started = start_project(client)
    assert client.get(f"/api/projects/{started['project_id']}/calendar.ics").status_code == 409  # no plan yet
    project_id = accepted(client)
    client.put("/api/settings", json={"settings": {"study_time": "07:15"}})
    response = client.get(f"/api/projects/{project_id}/calendar.ics")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/calendar")
    assert response.headers["content-disposition"] == 'attachment; filename="reinforcement-learning-sessions.ics"'
    body = unfolded(response.text)
    assert body.count("BEGIN:VEVENT") == 17 and "T071500Z" in body  # every session, at 07:15 UTC
    assert "Open your plan" not in body  # plain http on another host may be a proxy's internal address
    secure = TestClient(client.app, base_url="https://learn.example")
    assert "Open your plan: https://learn.example/" in unfolded(secure.get(f"/api/projects/{project_id}/calendar.ics").text)
    assert client.get("/api/projects/missing/calendar.ics").status_code == 404
    client.post(f"/api/projects/{project_id}/archive")  # nothing ahead: no calendar file
    assert client.get(f"/api/projects/{project_id}/calendar.ics").status_code == 409


def test_a_bare_carriage_return_cannot_start_a_new_line():
    assert _text("title\rX-INJECTED:1") == "title\\nX-INJECTED:1"


def test_settings_change_one_at_a_time(env):
    client, _, _ = env
    client.put("/api/settings", json={"settings": {"timezone": "Europe/Lisbon", "checkin_hour": 8}})
    client.put("/api/settings", json={"settings": {"study_time": "19:00"}})
    settings = client.get("/api/settings").json()["settings"]
    assert settings == {"timezone": "Europe/Lisbon", "checkin_hour": 8, "study_time": "19:00"}
    assert client.get("/api/state").json()["learner"]["settings"]["study_time"] == "19:00"
    assert client.put("/api/settings", json={"settings": {"study_time": "25:00"}}).status_code == 400


def test_a_waiting_check_in_shows_on_the_state(env):
    from tests.test_checkins import next_day

    client, _, _ = env
    accepted(client)
    for _ in range(6):
        if state(client)["session"]["flow"] == "checkin":
            break
        next_day(client)
    project = state(client)
    assert project["session"]["flow"] == "checkin" and project["plan"]["checkins"][-1]["answer"] is None
