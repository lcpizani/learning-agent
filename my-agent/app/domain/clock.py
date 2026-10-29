"""Time, read only through a clock with a day offset, and due triggers.

The Next day button adds one day to the offset (persisted in the learner record)
and calls evaluate_due. A v2 scheduler calls the same function on time.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.domain import lifecycle
from app.domain.changes import PENDING_STATUSES, all_sessions
from app.schemas import Learner, Module, Plan, Project

CADENCE_DAYS = {"weekly": 7, "monthly": 30}
TriggerKind = Literal["silence", "checkin", "mastery", "plan_end", "radar"]
INTERACTIVE = ("checkin", "mastery", "plan_end")


class Clock:
    def __init__(self, offset_days: int = 0, now_fn: Callable[[], datetime] | None = None):
        self.offset_days = offset_days
        self._now = now_fn or (lambda: datetime.now(UTC))

    def now(self) -> datetime:
        return self._now() + timedelta(days=self.offset_days)

    def real_now(self) -> datetime:
        return self._now()


def zone(name: str):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return UTC


def local_now(now: datetime, timezone: str) -> datetime:
    return now.astimezone(zone(timezone))


def local_today(now: datetime, timezone: str) -> date:
    return local_now(now, timezone).date()


@dataclass(frozen=True)
class DueTrigger:
    kind: TriggerKind
    project_id: str
    session_id: str | None = None
    module_id: str | None = None


def active_plan(project: Project) -> Plan | None:
    if not project.active_plan_id:
        return None
    plan = project.plans.get(project.active_plan_id)
    return plan if plan and plan.state == "active" and plan.versions else None


def checkin_due(session_date: date, now_local: datetime, checkin_hour: int) -> bool:
    day_after = session_date + timedelta(days=1)
    today = now_local.date()
    return today > day_after or (today == day_after and now_local.hour >= checkin_hour)


def _ready_for_mastery(module: Module) -> bool:
    """Every session studied: done (by a check-in, or early by the learner's checkbox) or skipped. A missed session
    holds the check: there is nothing to test yet, so it waits until the session is moved and done."""
    return bool(module.sessions) and all(s.status in ("done", "skipped") for s in module.sessions)


def completed_at(plan: Plan, module: Module) -> datetime:
    """When the module was finished: the latest check-in on its sessions, else its last session day."""
    ids = {s.id for s in module.sessions}
    times = [c.asked_at for c in plan.checkins if c.session_id in ids and c.outcome]
    if times:
        return max(times)
    last = max(s.date for s in module.sessions)
    return datetime.combine(last, datetime.min.time(), tzinfo=UTC)


def due_triggers(project: Project, learner: Learner, now: datetime) -> list[DueTrigger]:
    """Every trigger due for this project now, in the order they should run."""
    if lifecycle.is_silent(project, now):
        return [DueTrigger("silence", project.id)]
    if project.state in ("paused", "archived"):
        return []
    due: list[DueTrigger] = []
    plan = active_plan(project)
    now_local = local_now(now, learner.settings.timezone)
    today = now_local.date()
    # While a catch-up proposal waits for the learner, stale sessions get no check-ins or checks.
    catching_up = plan is not None and any(p.status == "pending" and p.trigger == "catch_up" for p in plan.proposals)
    if plan and project.state == "active" and project.tracking_on and not catching_up:
        content = plan.versions[-1].content
        asked = {c.session_id for c in plan.checkins}
        for module in content.modules:
            for session in sorted(module.sessions, key=lambda s: s.date):
                if (
                    session.status in PENDING_STATUSES
                    and session.id not in asked
                    and checkin_due(session.date, now_local, learner.settings.checkin_hour)
                ):
                    due.append(DueTrigger("checkin", project.id, session_id=session.id, module_id=module.id))
        for module in content.modules:
            if module.known or not _ready_for_mastery(module):
                continue
            finished = completed_at(plan, module)
            graded = [r for r in plan.mastery_results if r.module_id == module.id and r.graded_at >= finished]
            if not graded:
                due.append(DueTrigger("mastery", project.id, module_id=module.id))
        sessions = all_sessions(content)
        if (
            sessions
            and not plan.ending_prompted
            and all(s.status not in PENDING_STATUSES for s in sessions)
            and max(s.date for s in sessions) < today
            and not any(t.kind in ("checkin", "mastery") for t in due)
        ):
            due.append(DueTrigger("plan_end", project.id))
    if (
        plan
        and project.radar_on
        and project.state in ("active", "radar_only")
        and project.last_radar_at is not None
        and now - project.last_radar_at >= timedelta(days=CADENCE_DAYS[project.radar_cadence])
    ):
        due.append(DueTrigger("radar", project.id))
    return due


class TriggerRunner(Protocol):
    def run_trigger(self, trigger: DueTrigger, now: datetime) -> None: ...


def evaluate_due(now: datetime, learner: Learner, projects: list[Project], runner: TriggerRunner) -> list[DueTrigger]:
    """Find and run every due trigger. Interactive ones (a question in chat) run one at a time per project."""
    ran: list[DueTrigger] = []
    for project in projects:
        busy = project.session is not None and project.session.flow in ("checkin", "mastery", "ending", "intake", "rebuild")
        for trigger in due_triggers(project, learner, now):
            if trigger.kind in INTERACTIVE:
                if busy:
                    continue
                busy = True
            runner.run_trigger(trigger, now)
            ran.append(trigger)
            if trigger.kind == "silence":
                break
    return ran
