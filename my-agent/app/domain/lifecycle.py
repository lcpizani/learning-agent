"""Project lifecycle: active, paused, radar_only, archived (the Design tab's Duration diagram).

    active --silent 14 days: goodbye--> paused --learner returns: catch-up--> active
    active --confident, wants updates--> radar_only --turns updates off--> archived
    active --confident, no updates; or gives up--> archived --restart: catch-up--> active

Nothing is ever deleted: archiving keeps the plan, its history and the journal.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.schemas import Project

SILENCE = timedelta(days=14)
GOODBYE = (
    "I'm pausing check-ins and updates since we haven't heard from each other in two weeks. "
    "Here's where you left off: your plan, its history and your journal are all saved. "
    "Come back any time and I'll propose a catch-up plan."
)


class LifecycleError(ValueError):
    """That transition is not possible from the project's current state."""


def _require(project: Project, *states: str) -> None:
    if project.state not in states:
        raise LifecycleError(f"This project is {project.state.replace('_', ' ')}; that action needs it {' or '.join(states)}.")


def is_silent(project: Project, now: datetime) -> bool:
    # Silence never pauses a radar-only project, since no reply is expected there.
    return project.state == "active" and now - project.last_learner_activity_at >= SILENCE


def pause_for_silence(project: Project) -> None:
    _require(project, "active")
    project.paused_toggles = {"tracking_on": project.tracking_on, "radar_on": project.radar_on}
    project.state = "paused"
    project.tracking_on = project.radar_on = False
    project.awaiting = None


def record_activity(project: Project, now: datetime) -> bool:
    """Record a learner action. Returns True when it brings a paused project back (catch-up needed)."""
    project.last_learner_activity_at = now
    if project.state != "paused":
        return False
    toggles = project.paused_toggles or {"tracking_on": True, "radar_on": True}
    project.state = "active"
    project.tracking_on, project.radar_on = toggles["tracking_on"], toggles["radar_on"]
    project.paused_toggles = None
    return True


def ask_about_updates(project: Project) -> None:
    """I feel confident: ask whether the learner still wants updates."""
    _require(project, "active")
    project.awaiting = "updates_choice"


def choose_updates(project: Project, wants_updates: bool) -> None:
    _require(project, "active")
    project.awaiting = None
    if wants_updates:
        project.state = "radar_only"
        project.tracking_on, project.radar_on = False, True
    else:
        archive(project)


def archive(project: Project) -> None:
    """Give up, or confident with no updates. Everything is kept."""
    _require(project, "active", "paused", "radar_only")
    project.state = "archived"
    project.tracking_on = project.radar_on = False
    project.awaiting = None
    project.paused_toggles = None


def restart(project: Project, now: datetime) -> None:
    _require(project, "archived")
    project.state = "active"
    project.tracking_on = project.radar_on = True
    project.last_learner_activity_at = now


def set_toggles(project: Project, *, tracking_on: bool | None = None, radar_on: bool | None = None) -> None:
    if project.state == "radar_only":
        if tracking_on:
            raise LifecycleError("This project is radar only; restart tracking by extending the plan or building a more focused one.")
        if radar_on is False:
            archive(project)  # Turning updates off ends a radar-only project.
        return
    if project.state in ("paused", "archived"):
        raise LifecycleError(f"This project is {project.state}; nothing runs until it is active again.")
    if tracking_on is not None:
        project.tracking_on = tracking_on
    if radar_on is not None:
        project.radar_on = radar_on


def catch_up_ops(content, profile, today):
    """Move every pending session forward from today, in order, within the weekly capacity.

    Returns the move_session operations, preceded by extend_plan when the
    sessions no longer fit inside the timeframe.
    """
    from datetime import timedelta

    from app.domain.changes import PENDING_STATUSES, plan_end, session_dates, sessions_per_week, week_start
    from app.schemas import ExtendPlan, MoveSession

    pending = sorted(
        (s for m in content.modules for s in m.sessions if s.status in PENDING_STATUSES),
        key=lambda s: (s.date, s.id),
    )
    if not pending or pending[0].date >= today:
        return []
    capacity = sessions_per_week(profile)
    per_week: dict = {}
    taken = {s.date for m in content.modules for s in m.sessions if s.status == "done" and s.date >= today}
    slots = session_dates(profile, today, today + timedelta(days=7 * 60))
    ops = []
    last = today
    for session in pending:
        for day in slots:
            week = week_start(day)
            if day in taken or per_week.get(week, 0) >= capacity:
                continue
            per_week[week] = per_week.get(week, 0) + 1
            last = day
            if day != session.date:
                ops.append(MoveSession(session_id=session.id, new_date=day))
            break
    end = plan_end(profile, content)
    if last > end:
        extra = -(-((last - end).days) // 7)
        ops.insert(0, ExtendPlan(weeks=extra))
    return ops
