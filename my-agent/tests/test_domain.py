"""Milestone 2: change operations, validation, versions and restore, rules, lifecycle, clock, budget, notifications."""

from datetime import date, timedelta

import pytest
from pydantic import TypeAdapter

from app.domain import lifecycle, notifications, rules, versions
from app.domain.budget import Budget, BudgetExhausted
from app.domain.changes import ApplyContext, ChangeError, apply, describe, is_structural, learner_items
from app.domain.clock import Clock, due_triggers, evaluate_due
from app.domain.scope import DECLINE, decline_message
from app.domain.validate import schedule_draft, validate_change, validate_draft
from app.schemas import (
    AddModule,
    AddResource,
    ApprovalRules,
    CheckIn,
    CustomRule,
    DraftModule,
    DraftResource,
    ExtendModule,
    ExtendPlan,
    LearnerItem,
    MarkKnown,
    MasteryResult,
    MoveSession,
    NewModule,
    Operation,
    Project,
    RemoveModule,
    RemoveResource,
    RestoreVersion,
    ScopeDecision,
    SwapResource,
)
from tests.domain_fixtures import NOW, START, accepted_plan, cache, draft, learner, profile, project

OPS = TypeAdapter(list[Operation])


def content():
    return accepted_plan().versions[-1].content


def ctx(actor="planner", plan=None):
    plan = plan or accepted_plan()
    return ApplyContext(profile=plan.profile, actor=actor, versions=plan.versions, today=NOW.date())


def session(c, session_id):
    return next(s for m in c.modules for s in m.sessions if s.id == session_id)


def module(c, module_id):
    return next(m for m in c.modules if m.id == module_id)


def describe_ops(ops, content):
    return describe(ops, {}, content)


# Schemas


def test_project_record_round_trip():
    p = project()
    assert Project.model_validate_json(p.model_dump_json()) == p


def test_operations_parse_by_name():
    ops = OPS.validate_python([{"op": "move_session", "session_id": "m1-s1", "new_date": "2026-10-27"}, {"op": "extend_plan", "weeks": 2}])
    assert isinstance(ops[0], MoveSession) and isinstance(ops[1], ExtendPlan)
    assert is_structural(ops) and not is_structural(ops[:1])


# Scheduling and validation


def test_schedule_places_sessions_on_session_days_in_order():
    c = schedule_draft(draft(), profile())
    dates = [s.date for m in c.modules for s in m.sessions]
    assert dates == sorted(dates)
    assert dates[0] == START and all(d.weekday() in (0, 2, 4) for d in dates)
    assert len(dates) == 12 and dates[-1] < START + timedelta(weeks=6)


def test_valid_draft_has_no_errors():
    assert validate_draft(draft(), profile(), cache()) == []


def test_uncached_citation_is_rejected():
    bad = draft()
    bad.modules[0].resources.append(DraftResource(item_id="openlibrary:/works/OL999W"))
    errors = validate_draft(bad, profile(), cache())
    assert any("OL999W" in e and "no tool returned" in e for e in errors)


def test_retracted_paper_is_rejected():
    bad = draft()
    bad.modules[1].resources = [DraftResource(item_id="openalex:WR")]
    assert any("retracted" in e for e in validate_draft(bad, profile(), cache()))


def test_prerequisite_cycle_and_order_are_rejected():
    bad = draft()
    bad.modules[0].prerequisites = ["m3"]
    errors = validate_draft(bad, profile(), cache())
    assert any("cycle" in e for e in errors)
    assert any("comes before its prerequisite" in e for e in errors)


def test_plan_that_does_not_fit_the_timeframe_is_rejected():
    big = draft()
    big.modules[2].session_count = 20
    [error] = [e for e in validate_draft(big, profile(), cache()) if "do not fit" in e]
    assert "there is room for" in error and "remove at least" in error  # the model is told how many fit


def test_weekly_load_is_checked():
    c = content()
    s = session(c, "m1-s1")
    c2 = apply(c, [MoveSession(session_id="m1-s4", new_date=s.date + timedelta(days=1))], ctx())
    # 4 sessions of 60 minutes in one week exceed 3 hours.
    assert any("minutes of sessions" in e for e in validate_change(c2, profile(weekly_hours=3), cache()))


def test_learner_items_need_no_source_check():
    d = draft()
    d.modules[0].resources.append(DraftResource(item_id="learner:abc"))
    assert validate_draft(d, profile(), cache()) == []


# Change operations


def test_move_session():
    c = content()
    old = session(c, "m1-s1").date
    after = apply(c, [MoveSession(session_id="m1-s1", new_date=old + timedelta(days=1))], ctx())
    moved = session(after, "m1-s1")
    assert moved.date == old + timedelta(days=1) and moved.status == "moved" and moved.moved_from == [old]
    assert session(c, "m1-s1").date == old  # pure: input unchanged


def test_add_remove_swap_resource():
    c = content()
    after = apply(c, [AddResource(module_id="m2", item_id="openalex:W3", role="optional")], ctx())
    assert any(r.item_id == "openalex:W3" for r in module(after, "m2").resources)
    after = apply(after, [SwapResource(module_id="m2", old_item_id="openalex:W3", new_item_id="openalex:W2")], ctx())
    assert [r.item_id for r in module(after, "m2").resources] == ["openalex:W1", "openalex:W2"]
    after = apply(after, [RemoveResource(module_id="m2", item_id="openalex:W2")], ctx())
    assert [r.item_id for r in module(after, "m2").resources] == ["openalex:W1"]


def test_mark_known_skips_pending_sessions():
    after = apply(content(), [MarkKnown(module_id="m1")], ctx())
    assert module(after, "m1").known and {s.status for s in module(after, "m1").sessions} == {"skipped"}


def test_extend_module_adds_sessions_in_free_slots():
    plan = accepted_plan()
    after = apply(plan.versions[-1].content, [ExtendPlan(weeks=1), ExtendModule(module_id="m1", sessions=2)], ctx(plan=plan))
    assert len(module(after, "m1").sessions) == 6
    new = module(after, "m1").sessions[-2:]
    assert all(s.date > NOW.date() for s in new)
    assert after.timeframe_weeks == 7


def test_extend_module_without_room_is_rejected():
    plan = accepted_plan()
    full = plan.profile.model_copy(update={"weekly_hours": 3})
    c = plan.versions[-1].content
    with pytest.raises(ChangeError, match="no free session day"):
        apply(c, [ExtendModule(module_id="m3", sessions=10)], ApplyContext(profile=full, actor="planner"))


def test_add_and_remove_module():
    plan = accepted_plan()
    c = apply(plan.versions[-1].content, [ExtendPlan(weeks=2)], ctx(plan=plan))
    after = apply(c, [AddModule(module=NewModule(id="m4", title="Model-based RL", goal="Planning", prerequisites=["m3"], session_count=2), after_module_id="m3")], ctx(plan=plan))
    assert [m.id for m in after.modules] == ["m1", "m2", "m3", "m4"] and len(module(after, "m4").sessions) == 2
    after = apply(after, [RemoveModule(module_id="m2")], ctx(plan=plan))
    assert [m.id for m in after.modules] == ["m1", "m3", "m4"]
    assert module(after, "m3").prerequisites == []



def test_add_module_before_another_moves_the_later_sessions_back():
    plan = accepted_plan()  # 12 sessions on Mon/Wed/Fri from Oct 26; today is Oct 24
    before = plan.versions[-1].content
    zero = NewModule(id="m0", title="Market basics", goal="From scratch", session_count=2)
    after = apply(before, [AddModule(module=zero, before_module_id="m1")], ctx(plan=plan))
    assert [m.id for m in after.modules] == ["m0", "m1", "m2", "m3"] and [m.order for m in after.modules] == [1, 2, 3, 4]
    assert [s.date for s in module(after, "m0").sessions] == [date(2026, 10, 26), date(2026, 10, 28)]
    first = module(after, "m1").sessions[0]
    assert (first.date, first.moved_from, first.status) == (date(2026, 10, 30), [date(2026, 10, 26)], "moved")
    m0_last = max(s.date for s in module(after, "m0").sessions)
    assert all(s.date > m0_last for m in after.modules[1:] for s in m.sessions)
    old_order = [s.id for m in before.modules for s in sorted(m.sessions, key=lambda s: s.date)]
    assert [s.id for s in sorted((s for m in after.modules[1:] for s in m.sessions), key=lambda s: s.date)] == old_order
    assert validate_change(after, plan.profile, cache()) == []
    assert "Add the module Market basics before Foundations" == describe_ops([AddModule(module=zero, before_module_id="m1")], before)


def test_add_module_before_another_needs_room_or_an_extension():
    plan = accepted_plan()  # 18 slots in 6 weeks, 12 used
    big = NewModule(id="m0", title="Market basics", goal="From scratch", session_count=7)
    with pytest.raises(ChangeError, match="extend the plan first"):
        apply(plan.versions[-1].content, [AddModule(module=big, before_module_id="m1")], ctx(plan=plan))
    after = apply(plan.versions[-1].content, [ExtendPlan(weeks=1), AddModule(module=big, before_module_id="m1")], ctx(plan=plan))
    assert after.timeframe_weeks == 7 and len(module(after, "m0").sessions) == 7
    with pytest.raises(ChangeError, match="not both"):
        apply(plan.versions[-1].content, [AddModule(module=big, before_module_id="m1", after_module_id="m2")], ctx(plan=plan))
    needs_m2 = NewModule(id="m0", title="X", goal="Y", prerequisites=["m2"])
    with pytest.raises(ChangeError, match="before its prerequisite"):
        apply(plan.versions[-1].content, [AddModule(module=needs_m2, before_module_id="m2")], ctx(plan=plan))


def test_restore_version_operation():
    plan = accepted_plan()
    versions.learner_edit(plan, [MarkKnown(module_id="m1")], now=NOW)
    after = apply(plan.versions[-1].content, [RestoreVersion(version=1)], ctx(plan=plan))
    assert after == plan.versions[0].content


def test_invalid_operation_rejects_the_whole_change_set():
    c = content()
    good = MoveSession(session_id="m1-s1", new_date=session(c, "m1-s1").date + timedelta(days=1))
    with pytest.raises(ChangeError, match="Operation 2"):
        apply(c, [good, MoveSession(session_id="nope", new_date=START)], ctx())
    assert session(c, "m1-s1").status == "scheduled"


@pytest.mark.parametrize(
    "op",
    [
        RemoveResource(module_id="m1", item_id="learner:book"),
        SwapResource(module_id="m1", old_item_id="learner:book", new_item_id="openalex:W3"),
        RemoveModule(module_id="m1"),
    ],
)
def test_planner_cannot_remove_learner_items(op):
    plan = accepted_plan()
    versions.learner_edit(plan, [AddResource(module_id="m1", item_id="learner:book", item=LearnerItem(title="My book"))], now=NOW)
    c = plan.versions[-1].content
    with pytest.raises(ChangeError, match="learner's own item"):
        apply(c, [op], ctx("planner", plan))
    apply(c, [op], ctx("learner", plan))  # the learner may


def test_planner_cannot_add_learner_items():
    with pytest.raises(ChangeError):
        apply(content(), [AddResource(module_id="m1", item_id="learner:x", item=LearnerItem(title="x"))], ctx("planner"))


def test_learner_items_enter_the_cache_as_learner_origin():
    ops = [AddResource(module_id="m1", item_id="learner:abc", item=LearnerItem(title="My book", authors=["Me"], url="https://x"))]
    [entry] = learner_items(ops, NOW)
    assert entry.origin == "learner" and entry.title == "My book"


# Versions and restore


def test_first_plan_accept_creates_version_one():
    plan = accepted_plan()
    assert plan.state == "active"
    v = plan.versions[0]
    assert (v.number, v.trigger, v.approval) == (1, "intake", "accepted")


def test_restore_creates_a_new_version_and_keeps_history():
    plan = accepted_plan()
    versions.learner_edit(plan, [MarkKnown(module_id="m1")], now=NOW)
    p = versions.create_proposal(plan, trigger="checkin", reason="behind", now=NOW,
                                 change_set=[MoveSession(session_id="m2-s1", new_date=START + timedelta(days=30))])
    versions.accept(plan, p.id, now=NOW)
    snapshot = [v.model_copy(deep=True) for v in plan.versions]
    restored = versions.restore(plan, 1, now=NOW)
    assert restored.number == 4 and restored.approval == "restore" and restored.trigger == "revert"
    assert restored.content == plan.versions[0].content
    assert plan.versions[:3] == snapshot


def test_edit_applies_learner_operations():
    plan = accepted_plan()
    s = session(plan.versions[-1].content, "m2-s1")
    p = versions.create_proposal(plan, trigger="checkin", reason="missed", now=NOW,
                                 change_set=[MoveSession(session_id="m2-s1", new_date=s.date + timedelta(days=2))])
    v = versions.accept(plan, p.id, now=NOW, ops=[MoveSession(session_id="m2-s1", new_date=s.date + timedelta(days=1))])
    assert v.approval == "edited" and session(v.content, "m2-s1").date == s.date + timedelta(days=1)
    assert plan.proposals[-1].status == "edited" and plan.proposals[-1].resulting_version == 2


def test_dismiss_needs_a_reason_and_creates_no_version():
    plan = accepted_plan()
    p = versions.create_proposal(plan, trigger="checkin", reason="missed", now=NOW,
                                 change_set=[MarkKnown(module_id="m1")])
    with pytest.raises(versions.VersionError, match="why"):
        versions.dismiss(plan, p.id, "  ")
    versions.dismiss(plan, p.id, "already done")
    assert len(plan.versions) == 1 and plan.proposals[-1].dismissal_reason == "already done"
    assert versions.history(plan)["dismissed"][0]["dismissal_reason"] == "already done"
    with pytest.raises(versions.VersionError, match="already dismissed"):
        versions.accept(plan, p.id, now=NOW)


def test_auto_apply_records_the_rule():
    plan = accepted_plan()
    s = session(plan.versions[-1].content, "m1-s2")
    proposal, version = versions.auto_apply(
        plan, [MoveSession(session_id="m1-s2", new_date=s.date + timedelta(days=1))],
        rule="small_stuff", trigger="checkin", reason="missed", now=NOW,
    )
    assert version.approval == "rule:small_stuff" and proposal.status == "auto_applied"


# Approval rules


def move(days, session_id="m1-s2"):
    s = session(content(), session_id)
    return MoveSession(session_id=session_id, new_date=s.date + timedelta(days=days))


@pytest.mark.parametrize(
    "preset, ops, auto",
    [
        ("ask_everything", [move(1)], False),
        ("small_stuff", [move(1)], True),
        ("small_stuff", [move(-1)], True),
        ("small_stuff", [move(2)], False),
        ("small_stuff", [AddResource(module_id="m1", item_id="openalex:W3", role="optional")], True),
        ("small_stuff", [AddResource(module_id="m1", item_id="openalex:W3", role="core")], False),
        ("small_stuff", [move(1), AddResource(module_id="m1", item_id="openalex:W3", role="core")], False),
        ("hands_off", [move(5), MarkKnown(module_id="m1"), ExtendModule(module_id="m1", sessions=1)], True),
        ("hands_off", [RemoveModule(module_id="m2")], False),
        ("hands_off", [ExtendPlan(weeks=1)], False),
    ],
)
def test_presets(preset, ops, auto):
    decision = rules.decide(ops, ApprovalRules(preset=preset), content())
    assert decision.auto is auto
    if auto:
        assert decision.approval == f"rule:{preset}"


def test_custom_rules():
    custom = ApprovalRules(preset=None, custom=[CustomRule(name="moves within 3 days", operation="move_session", max_days=3)])
    assert rules.decide([move(3)], custom, content()).approval == "rule:moves within 3 days"
    assert not rules.decide([move(4)], custom, content()).auto
    assert not rules.decide([MarkKnown(module_id="m1")], custom, content()).auto


# Lifecycle


def test_silence_pauses_at_fourteen_days_only():
    p = project()
    assert not lifecycle.is_silent(p, NOW + timedelta(days=13, hours=23))
    assert lifecycle.is_silent(p, NOW + timedelta(days=14))


def test_silence_never_pauses_radar_only():
    p = project()
    lifecycle.choose_updates(p, True)
    assert p.state == "radar_only" and (p.tracking_on, p.radar_on) == (False, True)
    assert not lifecycle.is_silent(p, NOW + timedelta(days=60))


def test_pause_and_return_restores_toggles():
    p = project(radar_on=False)
    lifecycle.pause_for_silence(p)
    assert p.state == "paused" and (p.tracking_on, p.radar_on) == (False, False)
    assert lifecycle.record_activity(p, NOW + timedelta(days=20)) is True
    assert p.state == "active" and (p.tracking_on, p.radar_on) == (True, False)
    assert lifecycle.record_activity(p, NOW + timedelta(days=21)) is False


def test_confident_paths():
    yes, no = project(), project()
    lifecycle.ask_about_updates(yes)
    assert yes.awaiting == "updates_choice"
    lifecycle.choose_updates(yes, True)
    lifecycle.choose_updates(no, False)
    assert (yes.state, no.state) == ("radar_only", "archived")
    lifecycle.set_toggles(yes, radar_on=False)  # turns updates off
    assert yes.state == "archived"


def test_give_up_and_restart():
    p = project()
    lifecycle.archive(p)
    assert p.state == "archived" and p.plans  # nothing deleted
    with pytest.raises(lifecycle.LifecycleError):
        lifecycle.ask_about_updates(p)
    lifecycle.restart(p, NOW)
    assert p.state == "active" and p.tracking_on and p.radar_on


def test_toggles():
    p = project()
    lifecycle.set_toggles(p, tracking_on=False)
    assert not p.tracking_on and p.radar_on
    lifecycle.pause_for_silence(p)
    with pytest.raises(lifecycle.LifecycleError):
        lifecycle.set_toggles(p, tracking_on=True)


# Clock and triggers


def test_clock_offset():
    clock = Clock(offset_days=2, now_fn=lambda: NOW)
    assert clock.now() == NOW + timedelta(days=2) and clock.real_now() == NOW


def kinds(triggers):
    return [t.kind for t in triggers]


def test_checkin_due_the_day_after_a_session():
    p = project()
    first = START  # m1-s1 on Monday Oct 26
    assert due_triggers(p, learner(), NOW) == []
    at_8 = NOW.replace(day=27, hour=8)
    assert kinds(due_triggers(p, learner(), at_8)) == []
    at_9 = NOW.replace(day=27, hour=9)
    [trigger] = due_triggers(p, learner(), at_9)
    assert (trigger.kind, trigger.session_id) == ("checkin", "m1-s1")
    assert first == START


def test_checkin_not_repeated_once_asked():
    p = project()
    plan = p.plans["plan-1"]
    plan.checkins.append(CheckIn(id="c1", session_id="m1-s1", asked_at=NOW))
    assert due_triggers(p, learner(), NOW.replace(day=27, hour=10)) == []


def test_tracking_off_stops_checkins():
    p = project(tracking_on=False, radar_on=False)
    assert due_triggers(p, learner(), NOW + timedelta(days=10)) == []


def mark_done(p, through: date):
    content = p.plans["plan-1"].versions[-1].content
    for m in content.modules:
        for s in m.sessions:
            if s.date <= through:
                s.status = "done"
                p.plans["plan-1"].checkins.append(CheckIn(id=f"c-{s.id}", session_id=s.id, asked_at=NOW, outcome="done"))


def test_mastery_due_when_a_module_ends():
    p = project()
    m1_last = max(s.date for s in module(p.plans["plan-1"].versions[-1].content, "m1").sessions)
    mark_done(p, m1_last)
    after = NOW.replace(day=m1_last.day + 1, month=m1_last.month, hour=10)
    assert [t for t in due_triggers(p, learner(), after) if t.kind == "mastery"][0].module_id == "m1"
    p.plans["plan-1"].mastery_results.append(MasteryResult(module_id="m1", verdict="pass", feedback="ok", graded_at=after))
    assert not [t for t in due_triggers(p, learner(), after) if t.kind == "mastery"]


def test_plan_end_after_last_session():
    p = project()
    end = START + timedelta(weeks=6)
    mark_done(p, end)
    for m in ("m1", "m2", "m3"):
        p.plans["plan-1"].mastery_results.append(MasteryResult(module_id=m, verdict="pass", feedback="", graded_at=NOW + timedelta(days=60)))
    later = NOW + timedelta(days=50)
    p.last_learner_activity_at = later - timedelta(days=1)
    assert "plan_end" in kinds(due_triggers(p, learner(), later))
    p.plans["plan-1"].ending_prompted = True
    assert "plan_end" not in kinds(due_triggers(p, learner(), later))


def test_radar_by_cadence():
    p = project(tracking_on=False)
    assert "radar" not in kinds(due_triggers(p, learner(), NOW + timedelta(days=6)))
    assert "radar" in kinds(due_triggers(p, learner(), NOW + timedelta(days=7)))
    p.radar_cadence = "monthly"
    assert "radar" not in kinds(due_triggers(p, learner(), NOW + timedelta(days=29)))
    p.radar_on = False
    assert "radar" not in kinds(due_triggers(p, learner(), NOW + timedelta(days=40)))


class Recorder:
    def __init__(self, projects):
        self.ran = []
        self.projects = {p.id: p for p in projects}

    def run_trigger(self, trigger, now):
        self.ran.append(trigger)
        if trigger.kind == "silence":
            lifecycle.pause_for_silence(self.projects[trigger.project_id])


def test_next_day_runs_due_triggers_after_offset():
    p = project()
    clock = Clock(now_fn=lambda: NOW.replace(hour=10))
    runner = Recorder([p])
    for _ in range(3):  # Sat -> Sun -> Mon -> Tue
        clock.offset_days += 1
        evaluate_due(clock.now(), learner(), [p], runner)
    assert [(t.kind, t.session_id) for t in runner.ran] == [("checkin", "m1-s1")]


def test_only_one_interactive_trigger_at_a_time():
    p = project()
    runner = Recorder([p])
    evaluate_due(NOW + timedelta(days=8), learner(), [p], runner)
    # Several sessions are due a check-in; only the first is asked. Radar is not interactive.
    assert kinds(runner.ran) == ["checkin", "radar"]


def test_silence_runs_first_and_alone():
    p = project()
    runner = Recorder([p])
    evaluate_due(NOW + timedelta(days=14), learner(), [p], runner)
    assert kinds(runner.ran) == ["silence"] and p.state == "paused"
    assert evaluate_due(NOW + timedelta(days=15), learner(), [p], runner) == []


# Budget, notifications, scope


def test_budget_exhaustion():
    budget = Budget(2)
    budget.spend()
    budget.spend()
    with pytest.raises(BudgetExhausted, match="progress so far is saved"):
        budget.spend()
    assert budget.remaining == 0


def test_notifications_until_read():
    p = project()
    first = notifications.notify(p, "auto_applied", "Moved a session", NOW)
    notifications.notify(p, "proposal", "New proposal", NOW)
    assert len(notifications.unread(p)) == 2
    assert notifications.mark_read(p, [first.id]) == 1
    assert [n.type for n in notifications.unread(p)] == ["proposal"]
    notifications.mark_read(p)
    assert notifications.unread(p) == []


def test_decline_message_never_empty():
    assert decline_message(ScopeDecision(in_scope=False, reason="politics", message="")) == DECLINE
    assert decline_message(ScopeDecision(in_scope=False, reason="r", message="Custom")) == "Custom"


def test_draft_module_known_needs_no_sessions():
    d = draft()
    d.modules.insert(0, DraftModule(id="m0", title="Basics", goal="g", known=True, session_count=0, session_minutes=60))
    d.modules[1].prerequisites = ["m0"]
    assert validate_draft(d, profile(), cache()) == []


def test_summaries_read_plainly():
    from app.domain.changes import describe
    from app.domain.lifecycle import catch_up_ops

    plan = accepted_plan()
    c = plan.versions[-1].content
    ops = catch_up_ops(c, plan.profile, date(2026, 11, 20))
    text = describe(ops, {}, c)
    assert text.startswith("Reschedule 12 sessions to Nov 20 – Dec 16")
    assert text.endswith("extend the plan by 2 weeks") and "m2-s1" not in text
    assert describe([MoveSession(session_id="m1-s2", new_date=date(2026, 10, 29))], {}, c) == \
        "Move the Foundations session from Wed Oct 28 to Thu Oct 29"
    assert describe([ExtendPlan(weeks=1)]) == "Extend the plan by 1 week"
