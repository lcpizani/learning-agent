"""Validation of planner output and plan content. Code checks; the model never does.

A draft is valid when every agent item came from a tool (it is in the source
cache), no paper is retracted, prerequisites are acyclic and come first, the
weekly load fits weekly_hours, and every session lands on a session day from
start_date within the timeframe.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date

from app.domain.changes import ChangeError, plan_end, session_dates, week_start
from app.schemas import (
    DraftPlan,
    Module,
    PlanContent,
    Profile,
    ResourceRef,
    Session,
    SourceItem,
    WEEKDAYS,
)

Cache = dict[str, SourceItem]


def _cycle(edges: dict[str, list[str]]) -> list[str] | None:
    state: dict[str, int] = {}
    path: list[str] = []

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        path.append(node)
        for nxt in edges.get(node, []):
            if state.get(nxt) == 1:
                return path[path.index(nxt):] + [nxt]
            if state.get(nxt) is None and (found := visit(nxt)):
                return found
        state[node] = 2
        path.pop()
        return None

    for node in edges:
        if state.get(node) is None and (found := visit(node)):
            return found
    return None


def _item_errors(item_id: str, where: str, cache: Cache, *, learner_ok: bool) -> list[str]:
    item = cache.get(item_id)
    if item is None:
        if item_id.startswith("learner:") and learner_ok:
            return []
        return [f"{where} cites {item_id}, which no tool returned. Cite only items from your searches and reads."]
    if item.origin == "agent" and item.signals.get("retracted"):
        return [f"{where} cites {item_id} ({item.title}), a retracted paper. Replace it."]
    return []


def _prerequisite_errors(ids: list[str], prerequisites: dict[str, list[str]]) -> list[str]:
    errors = []
    position = {module_id: i for i, module_id in enumerate(ids)}
    for module_id, needs in prerequisites.items():
        for need in needs:
            if need not in position:
                errors.append(f"Module {module_id} lists prerequisite {need}, which is not a module.")
            elif need == module_id:
                errors.append(f"Module {module_id} lists itself as a prerequisite.")
            elif position[need] > position[module_id]:
                errors.append(f"Module {module_id} comes before its prerequisite {need}; order by prerequisites.")
    cycle = _cycle({m: [n for n in needs if n in position] for m, needs in prerequisites.items()})
    if cycle:
        errors.append("Prerequisites form a cycle: " + " -> ".join(cycle) + ".")
    return errors


def validate_draft(draft: DraftPlan, profile: Profile, cache: Cache) -> list[str]:
    errors: list[str] = []
    ids = [m.id for m in draft.modules]
    duplicates = [i for i, n in Counter(ids).items() if n > 1]
    if duplicates:
        errors.append(f"Module ids must be unique; repeated: {', '.join(duplicates)}.")
    for module in draft.modules:
        if not module.resources and not module.known:
            errors.append(f"Module {module.id} has no resources.")
        if module.session_count == 0 and not module.known:
            errors.append(f"Module {module.id} needs at least one session unless it is known.")
        if module.session_minutes > profile.session_minutes:
            errors.append(
                f"Module {module.id} uses {module.session_minutes}-minute sessions; the learner has {profile.session_minutes}."
            )
        for ref in module.resources:
            errors += _item_errors(ref.item_id, f"Module {module.id}", cache, learner_ok=True)
    errors += _prerequisite_errors(ids, {m.id: m.prerequisites for m in draft.modules})
    if not errors:
        try:
            content = schedule_draft(draft, profile)
        except ChangeError as error:
            errors.append(str(error))
        else:
            errors += validate_content(content, profile, cache)
    return errors


def validate_content(content: PlanContent, profile: Profile, cache: Cache, *, check_days: bool = True) -> list[str]:
    """Rules every plan version must satisfy."""
    errors: list[str] = []
    ids = [m.id for m in content.modules]
    for module in content.modules:
        for ref in module.resources:
            if ref.origin == "agent":
                errors += _item_errors(ref.item_id, f"Module {module.id}", cache, learner_ok=False)
    errors += _prerequisite_errors(ids, {m.id: m.prerequisites for m in content.modules})
    errors += load_errors(content, profile)
    if check_days:
        allowed = {WEEKDAYS.index(d) for d in profile.session_days}
        end = plan_end(profile, content)
        for module in content.modules:
            for session in module.sessions:
                if session.status == "skipped":
                    continue
                if session.date < profile.start_date or session.date > end:
                    errors.append(f"Session {session.id} on {session.date} falls outside the plan's timeframe.")
                elif session.date.weekday() not in allowed and session.status != "moved":
                    errors.append(f"Session {session.id} on {session.date} is not on one of the learner's session days.")
    return errors


def load_errors(content: PlanContent, profile: Profile) -> list[str]:
    limit = profile.weekly_hours * 60
    minutes: dict[date, int] = defaultdict(int)
    for module in content.modules:
        for session in module.sessions:
            if session.status != "skipped":
                minutes[week_start(session.date)] += session.minutes
    return [
        f"The week of {week:%b %d} has {total} minutes of sessions; the learner has {limit:.0f}."
        for week, total in sorted(minutes.items())
        if total > limit
    ]


def validate_change(after: PlanContent, profile: Profile, cache: Cache) -> list[str]:
    """A change set's result: items came from tools, nothing retracted, order and load hold."""
    return validate_content(after, profile, cache, check_days=False)


def repair_ids(draft: DraftPlan, cache: Cache) -> tuple[DraftPlan, dict[str, str]]:
    """Cited ids missing their source prefix ("h0e2HAPTGF4" for "youtube:h0e2HAPTGF4"), mapped back when exactly
    one item the tools returned matches. Returns the draft and what was mapped."""
    by_bare: dict[str, list[str]] = defaultdict(list)
    for item_id in cache:
        by_bare[item_id.split(":", 1)[-1]].append(item_id)
    fixed, mapped = draft.model_copy(deep=True), {}
    for module in fixed.modules:
        for ref in module.resources:
            matches = by_bare.get(ref.item_id, []) if ref.item_id not in cache else []
            if len(matches) == 1:
                mapped[ref.item_id] = ref.item_id = matches[0]
    return fixed, mapped


def split_long_sessions(draft: DraftPlan, profile: Profile) -> tuple[DraftPlan, dict[str, list[int]]]:
    """Sessions longer than the learner's become more sessions of the learner's length, with the same total time.
    Models often write one long block (240 minutes) where the learner has 120; the fix is arithmetic, not a rewrite.
    Returns the draft and, per module split, [old count, old minutes, new count]."""
    limit, split = profile.session_minutes, {}
    if not any(m.session_minutes > limit for m in draft.modules):
        return draft, split
    draft = draft.model_copy(deep=True)
    for module in draft.modules:
        if module.session_minutes > limit:
            count = min(20, -(-module.session_count * module.session_minutes // limit))  # ceiling, within the schema's cap
            split[module.id] = [module.session_count, module.session_minutes, count]
            module.session_count, module.session_minutes = count, limit
    return draft, split


def trim_to_fit(draft: DraftPlan, profile: Profile) -> tuple[DraftPlan | None, list[str]]:
    """Sessions no longer than the learner's, then fewer sessions until the draft fits the schedule: one at a time
    from the module with the most, each module keeping at least one. Returns the trimmed draft (None if even that
    does not fit) and the module ids trimmed."""
    trimmed, cut = draft.model_copy(deep=True), []
    for module in trimmed.modules:  # no session can be longer than the learner's
        module.session_minutes = min(module.session_minutes, profile.session_minutes)
    while True:
        try:
            schedule_draft(trimmed, profile)
            return trimmed, cut
        except ChangeError:
            open_modules = [m for m in trimmed.modules if not m.known and m.session_count > 1]
            if not open_modules:
                return None, cut
            module = max(open_modules, key=lambda m: m.session_count)
            module.session_count -= 1
            cut.append(module.id)


def session_room(profile: Profile, end: date, minutes: int) -> int:
    """How many sessions of this length fit between the start and end, within the weekly load."""
    limit = profile.weekly_hours * 60
    week_minutes: dict[date, int] = defaultdict(int)
    room = 0
    for day in session_dates(profile, profile.start_date, end):
        if week_minutes[week_start(day)] + minutes <= limit:
            week_minutes[week_start(day)] += minutes
            room += 1
    return room


def schedule_draft(draft: DraftPlan, profile: Profile) -> PlanContent:
    """Place each module's sessions on session days, in order, within the weekly load."""
    content = PlanContent(timeframe_weeks=profile.timeframe_weeks)
    end = plan_end(profile, content)
    limit = profile.weekly_hours * 60
    slots = iter(session_dates(profile, profile.start_date, end))
    week_minutes: dict[date, int] = defaultdict(int)
    needed = sum(m.session_count for m in draft.modules if not m.known)

    def next_slot(minutes: int) -> date:
        for day in slots:
            if week_minutes[week_start(day)] + minutes <= limit:
                week_minutes[week_start(day)] += minutes
                return day
        longest = max((m.session_minutes for m in draft.modules if not m.known), default=minutes)
        room = session_room(profile, end, longest)
        raise ChangeError(
            f"The plan's {needed} sessions do not fit in {profile.timeframe_weeks} weeks on "
            f"{', '.join(profile.session_days)} at {profile.weekly_hours:g} hours a week. "
            + (f"At {longest} minutes a session there is room for {room} sessions in all, so remove at least "
               f"{needed - room} (lower session_count) or shorten sessions." if needed > room else
               "Sessions of different lengths leave gaps; give the modules the same, shorter session_minutes.")
        )

    for order, draft_module in enumerate(draft.modules, start=1):
        refs = [ResourceRef(item_id=r.item_id, origin="learner" if r.item_id.startswith("learner:") else "agent",
                            role=r.role, note=r.note) for r in draft_module.resources]
        module = Module(
            id=draft_module.id, title=draft_module.title, goal=draft_module.goal, order=order,
            prerequisites=list(draft_module.prerequisites), known=draft_module.known,
            resources=refs, rationale=draft_module.rationale,
        )
        core = [r.item_id for r in refs if r.role == "core"] or [r.item_id for r in refs]
        if not draft_module.known:
            for n in range(1, draft_module.session_count + 1):
                module.sessions.append(
                    Session(
                        id=f"{module.id}-s{n}",
                        date=next_slot(draft_module.session_minutes),
                        minutes=draft_module.session_minutes,
                        resource_ids=[core[(n - 1) % len(core)]] if core else [],
                    )
                )
        content.modules.append(module)
    return content
