"""Plan changes: one pure function per operation, plus session scheduling.

`apply(content, ops, ctx)` never mutates its input. An invalid operation rejects
the whole change set. The planner can never remove or swap out a learner's own
item; learner edits use the same operations.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal

from app.schemas import (
    STRUCTURAL_OPERATIONS,
    WEEKDAYS,
    AddModule,
    AddResource,
    ExtendModule,
    ExtendPlan,
    MarkKnown,
    Module,
    MoveSession,
    Operation,
    PlanContent,
    PlanVersion,
    Profile,
    RemoveModule,
    RemoveResource,
    ResourceRef,
    RestoreVersion,
    Session,
    SourceItem,
    SwapResource,
)

Actor = Literal["planner", "learner"]
PENDING_STATUSES = {"scheduled", "moved"}


class ChangeError(ValueError):
    """The change set cannot be applied; nothing changed."""


@dataclass
class ApplyContext:
    profile: Profile
    actor: Actor
    versions: list[PlanVersion] = field(default_factory=list)
    today: date | None = None


def is_structural(ops: Iterable[Operation]) -> bool:
    return any(op.op in STRUCTURAL_OPERATIONS for op in ops)


# Scheduling


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def plan_end(profile: Profile, content: PlanContent) -> date:
    """Last day inside the plan's timeframe."""
    return profile.start_date + timedelta(days=content.timeframe_weeks * 7 - 1)


def sessions_per_week(profile: Profile) -> int:
    by_hours = math.floor(profile.weekly_hours * 60 / profile.session_minutes)
    return min(len(profile.session_days), by_hours)


def session_dates(profile: Profile, start: date, end: date) -> Iterator[date]:
    wanted = {WEEKDAYS.index(d) for d in profile.session_days}
    day = start
    while day <= end:
        if day.weekday() in wanted:
            yield day
        day += timedelta(days=1)


def all_sessions(content: PlanContent) -> list[Session]:
    return [s for m in content.modules for s in m.sessions]


def free_slots(content: PlanContent, profile: Profile, *, after: date | None = None,
               ignore: frozenset[str] = frozenset()) -> Iterator[date]:
    """Session days inside the timeframe with no session and room left in that week.

    Sessions in ignore do not take a day, so they can be placed again.
    """
    placed = [s for s in all_sessions(content) if s.status != "skipped" and s.id not in ignore]
    taken = {s.date for s in placed}
    per_week = Counter(week_start(s.date) for s in placed)
    capacity = sessions_per_week(profile)
    start = max(profile.start_date, after or profile.start_date)
    for day in session_dates(profile, start, plan_end(profile, content)):
        if day in taken or per_week[week_start(day)] >= capacity:
            continue
        per_week[week_start(day)] += 1
        taken.add(day)
        yield day


def next_session_id(module: Module) -> str:
    used = {s.id for s in module.sessions}
    n = len(module.sessions) + 1
    while f"{module.id}-s{n}" in used:
        n += 1
    return f"{module.id}-s{n}"


def add_sessions(content: PlanContent, profile: Profile, module: Module, count: int, minutes: int, after: date | None) -> None:
    slots = free_slots(content, profile, after=after)
    core = [r.item_id for r in module.resources if r.role == "core"] or [r.item_id for r in module.resources]
    for _ in range(count):
        day = next(slots, None)
        if day is None:
            raise ChangeError(
                f"The plan has no free session day left for module {module.id}; extend the plan first."
            )
        module.sessions.append(
            Session(id=next_session_id(module), date=day, minutes=minutes, resource_ids=core[:3])
        )


def latest_session_date(content: PlanContent) -> date | None:
    dates = [s.date for s in all_sessions(content)]
    return max(dates) if dates else None


# Operations


def _tomorrow(ctx: ApplyContext) -> date | None:
    # New sessions start after today, never in the past.
    return ctx.today + timedelta(days=1) if ctx.today else None


def _module(content: PlanContent, module_id: str) -> Module:
    for module in content.modules:
        if module.id == module_id:
            return module
    raise ChangeError(f"Module {module_id} does not exist.")


def _session(content: PlanContent, session_id: str) -> tuple[Module, Session]:
    for module in content.modules:
        for session in module.sessions:
            if session.id == session_id:
                return module, session
    raise ChangeError(f"Session {session_id} does not exist.")


def _resource(module: Module, item_id: str) -> ResourceRef:
    for ref in module.resources:
        if ref.item_id == item_id:
            return ref
    raise ChangeError(f"Module {module.id} has no resource {item_id}.")


def _protect(ref: ResourceRef, ctx: ApplyContext, action: str) -> None:
    if ref.origin == "learner" and ctx.actor == "planner":
        raise ChangeError(f"The planner cannot {action} the learner's own item {ref.item_id}.")


def _move_session(content: PlanContent, op: MoveSession, ctx: ApplyContext) -> None:
    _, session = _session(content, op.session_id)
    if session.status == "done":
        raise ChangeError(f"Session {session.id} is already done.")
    if op.new_date == session.date:
        raise ChangeError(f"Session {session.id} is already on {op.new_date}.")
    session.moved_from.append(session.date)
    session.date = op.new_date
    session.status = "moved"


def _add_resource(content: PlanContent, op: AddResource, ctx: ApplyContext) -> None:
    module = _module(content, op.module_id)
    if any(r.item_id == op.item_id for r in module.resources):
        raise ChangeError(f"Module {module.id} already has {op.item_id}.")
    learner_item = op.item_id.startswith("learner:")
    if learner_item and ctx.actor != "learner":
        raise ChangeError("Only the learner can add learner items.")
    if op.item is not None and not learner_item:
        raise ChangeError("Learner-added items need a learner: id.")
    module.resources.append(
        ResourceRef(item_id=op.item_id, origin="learner" if learner_item else "agent", role=op.role, note=op.note)
    )


def _remove_resource(content: PlanContent, op: RemoveResource, ctx: ApplyContext) -> None:
    module = _module(content, op.module_id)
    ref = _resource(module, op.item_id)
    _protect(ref, ctx, "remove")
    module.resources.remove(ref)
    for session in module.sessions:
        session.resource_ids = [i for i in session.resource_ids if i != op.item_id]


def _swap_resource(content: PlanContent, op: SwapResource, ctx: ApplyContext) -> None:
    module = _module(content, op.module_id)
    ref = _resource(module, op.old_item_id)
    _protect(ref, ctx, "swap out")
    if any(r.item_id == op.new_item_id for r in module.resources):
        raise ChangeError(f"Module {module.id} already has {op.new_item_id}.")
    if op.new_item_id.startswith("learner:") and ctx.actor != "learner":
        raise ChangeError("Only the learner can add learner items.")
    ref.item_id = op.new_item_id
    ref.origin = "learner" if op.new_item_id.startswith("learner:") else "agent"
    for session in module.sessions:
        session.resource_ids = [op.new_item_id if i == op.old_item_id else i for i in session.resource_ids]


def _mark_known(content: PlanContent, op: MarkKnown, ctx: ApplyContext) -> None:
    module = _module(content, op.module_id)
    if module.known:
        raise ChangeError(f"Module {module.id} is already marked known.")
    module.known = True
    for session in module.sessions:
        if session.status in PENDING_STATUSES:
            session.status = "skipped"


def _extend_module(content: PlanContent, op: ExtendModule, ctx: ApplyContext) -> None:
    module = _module(content, op.module_id)
    minutes = module.sessions[-1].minutes if module.sessions else ctx.profile.session_minutes
    module.known = False
    add_sessions(content, ctx.profile, module, op.sessions, minutes, after=_tomorrow(ctx))


def _add_module(content: PlanContent, op: AddModule, ctx: ApplyContext) -> None:
    new = op.module
    if any(m.id == new.id for m in content.modules):
        raise ChangeError(f"Module {new.id} already exists.")
    for prerequisite in new.prerequisites:
        _module(content, prerequisite)
    if any(r.origin == "learner" for r in new.resources) and ctx.actor != "learner":
        raise ChangeError("Only the learner can add learner items.")
    if op.after_module_id is not None and op.before_module_id is not None:
        raise ChangeError("Give after_module_id or before_module_id, not both.")
    index = len(content.modules)
    if op.after_module_id is not None:
        index = content.modules.index(_module(content, op.after_module_id)) + 1
    elif op.before_module_id is not None:
        index = content.modules.index(_module(content, op.before_module_id))
        if op.before_module_id in new.prerequisites:
            raise ChangeError(f"Module {new.id} cannot come before its prerequisite {op.before_module_id}.")
    module = Module(
        id=new.id, title=new.title, goal=new.goal, order=0,
        prerequisites=list(new.prerequisites), resources=list(new.resources),
    )
    content.modules.insert(index, module)
    for order, m in enumerate(content.modules, start=1):
        m.order = order
    minutes = new.session_minutes or ctx.profile.session_minutes
    if op.before_module_id is None:
        add_sessions(content, ctx.profile, module, new.session_count, minutes, _tomorrow(ctx))
    else:
        _schedule_ahead(content, ctx.profile, module, content.modules[index + 1:], new.session_count, minutes, _tomorrow(ctx))


def _schedule_ahead(content: PlanContent, profile: Profile, module: Module, later: list[Module], count: int,
                    minutes: int, after: date | None) -> None:
    """Give a module inserted early the first free days, then place the later modules' upcoming sessions after it, in order."""
    upcoming = sorted(
        (s for m in later for s in m.sessions if s.status in PENDING_STATUSES and (after is None or s.date >= after)),
        key=lambda s: (s.date, s.id),
    )
    slots = free_slots(content, profile, after=after, ignore=frozenset(s.id for s in upcoming))
    core = [r.item_id for r in module.resources if r.role == "core"] or [r.item_id for r in module.resources]
    for _ in range(count):
        day = next(slots, None)
        if day is None:
            raise ChangeError(f"The plan has no free session day left for module {module.id}; extend the plan first.")
        module.sessions.append(Session(id=next_session_id(module), date=day, minutes=minutes, resource_ids=core[:3]))
    for session in upcoming:
        day = next(slots, None)
        if day is None:
            raise ChangeError("Moving the later sessions back runs past the plan's end; extend the plan first.")
        if day != session.date:
            session.moved_from.append(session.date)
            session.date = day
            session.status = "moved"


def _remove_module(content: PlanContent, op: RemoveModule, ctx: ApplyContext) -> None:
    module = _module(content, op.module_id)
    for ref in module.resources:
        _protect(ref, ctx, "remove")
    content.modules.remove(module)
    for order, m in enumerate(content.modules, start=1):
        m.order = order
        m.prerequisites = [p for p in m.prerequisites if p != module.id]


def _extend_plan(content: PlanContent, op: ExtendPlan, ctx: ApplyContext) -> None:
    content.timeframe_weeks += op.weeks


def _restore_version(content: PlanContent, op: RestoreVersion, ctx: ApplyContext) -> PlanContent:
    for version in ctx.versions:
        if version.number == op.version:
            return version.content.model_copy(deep=True)
    raise ChangeError(f"Version {op.version} does not exist.")


HANDLERS = {
    "move_session": _move_session,
    "add_resource": _add_resource,
    "remove_resource": _remove_resource,
    "swap_resource": _swap_resource,
    "mark_known": _mark_known,
    "extend_module": _extend_module,
    "add_module": _add_module,
    "remove_module": _remove_module,
    "extend_plan": _extend_plan,
}


def apply(content: PlanContent, ops: list[Operation], ctx: ApplyContext) -> PlanContent:
    """Apply every operation to a copy of content; any failure rejects them all."""
    if not ops:
        raise ChangeError("A change set needs at least one operation.")
    result = content.model_copy(deep=True)
    for index, op in enumerate(ops, start=1):
        try:
            if op.op == "restore_version":
                result = _restore_version(result, op, ctx)
            else:
                HANDLERS[op.op](result, op, ctx)
        except ChangeError as error:
            raise ChangeError(f"Operation {index} ({op.op}): {error}") from error
    return result


def learner_items(ops: list[Operation], now: datetime) -> list[SourceItem]:
    """Source cache entries for items the learner added; trusted as they are."""
    items = []
    for op in ops:
        if isinstance(op, AddResource) and op.item is not None:
            items.append(
                SourceItem(
                    id=op.item_id, kind=op.item.kind, title=op.item.title, authors=op.item.authors,
                    url=op.item.url, origin="learner", fetched_at=now,
                )
            )
    return items


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _join(names: list[str]) -> str:
    names = list(dict.fromkeys(names))
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def describe(ops: list[Operation], titles: dict[str, str] | None = None, content: PlanContent | None = None) -> str:
    """A short, plain summary of a change set: module titles instead of ids, moves grouped into one phrase.

    titles maps item ids to titles; content (the plan before the change) names modules and sessions.
    """
    titles = titles or {}
    modules = {m.id: m for m in content.modules} if content else {}
    sessions = {s.id: (m, s) for m in content.modules for s in m.sessions} if content else {}

    def item(item_id: str) -> str:
        return titles.get(item_id, item_id)

    def module(module_id: str) -> str:
        return modules[module_id].title if module_id in modules else module_id

    moves = [op for op in ops if op.op == "move_session"]
    parts: list[str] = []
    if len(moves) == 1:
        op = moves[0]
        if op.session_id in sessions:
            m, s = sessions[op.session_id]
            parts.append(f"move the {m.title.split(':')[0]} session from {s.date:%a %b %-d} to {op.new_date:%a %b %-d}")
        else:
            parts.append(f"move a session to {op.new_date:%a %b %-d}")
    elif moves:
        dates = sorted(op.new_date for op in moves)
        names = [sessions[op.session_id][0].title.split(":")[0] for op in moves if op.session_id in sessions]
        span = f"{dates[0]:%b %-d}" if dates[0] == dates[-1] else f"{dates[0]:%b %-d} – {dates[-1]:%b %-d}"
        named = list(dict.fromkeys(names))
        which = f" of {_join(named)}" if 0 < len(named) <= 2 else ""
        parts.append(f"reschedule {_plural(len(moves), 'session')}{which} to {span}")
    for op in ops:
        match op.op:
            case "add_resource":
                parts.append(f"add {op.item.title if op.item else item(op.item_id)} to {module(op.module_id)}")
            case "remove_resource":
                parts.append(f"remove {item(op.item_id)} from {module(op.module_id)}")
            case "swap_resource":
                parts.append(f"replace {item(op.old_item_id)} with {item(op.new_item_id)} in {module(op.module_id)}")
            case "mark_known":
                parts.append(f"mark {module(op.module_id)} as already known")
            case "extend_module":
                parts.append(f"add {_plural(op.sessions, 'session')} to {module(op.module_id)}")
            case "add_module":
                where = f" before {module(op.before_module_id)}" if op.before_module_id else ""
                parts.append(f"add the module {op.module.title}{where}")
            case "remove_module":
                parts.append(f"remove the module {module(op.module_id)}")
            case "extend_plan":
                parts.append(f"extend the plan by {_plural(op.weeks, 'week')}")
            case "restore_version":
                parts.append(f"restore version {op.version}")
    text = "; ".join(parts) if len(parts) > 2 else " and ".join(parts)
    return text[:1].upper() + text[1:]
