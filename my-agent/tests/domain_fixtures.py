"""Shared builders for domain tests: a 6-week RL plan, Mon/Wed/Fri, 60-minute sessions, 3 hours a week."""

from datetime import UTC, date, datetime

from app.domain import versions
from app.domain.validate import schedule_draft
from app.schemas import (
    DraftModule,
    DraftPlan,
    DraftResource,
    Learner,
    Plan,
    Profile,
    Project,
    SourceItem,
)

NOW = datetime(2026, 10, 24, 12, 0, tzinfo=UTC)  # a Saturday
START = date(2026, 10, 26)  # the Monday after


def profile(**overrides) -> Profile:
    data = dict(
        topic="Reinforcement learning", focus="research", level="beginner", goal="Read RL papers critically",
        weekly_hours=3, timeframe_weeks=6, start_date=START, session_days=["mon", "wed", "fri"], session_minutes=60,
    )
    data.update(overrides)
    return Profile(**data)


def item(item_id: str, kind="paper", retracted=False, title=None) -> SourceItem:
    return SourceItem(id=item_id, kind=kind, title=title or item_id, signals={"retracted": retracted}, fetched_at=NOW)


def cache() -> dict[str, SourceItem]:
    items = [
        item("openlibrary:/works/OL1W", "book", title="Reinforcement Learning: An Introduction"),
        item("wikipedia:Reinforcement learning", "article"),
        item("openalex:W1", title="Deep RL survey"),
        item("openalex:W2", title="Policy gradients"),
        item("openalex:W3", title="Spare optional paper"),
        item("openalex:WR", retracted=True, title="Retracted result"),
    ]
    return {i.id: i for i in items}


def draft(**overrides) -> DraftPlan:
    modules = [
        DraftModule(id="m1", title="Foundations", goal="MDPs and returns",
                    resources=[DraftResource(item_id="openlibrary:/works/OL1W"), DraftResource(item_id="wikipedia:Reinforcement learning")],
                    session_count=4, session_minutes=60),
        DraftModule(id="m2", title="Value methods", goal="Q-learning", prerequisites=["m1"],
                    resources=[DraftResource(item_id="openalex:W1")], session_count=4, session_minutes=60),
        DraftModule(id="m3", title="Policy methods", goal="Policy gradients", prerequisites=["m2"],
                    resources=[DraftResource(item_id="openalex:W2")], session_count=4, session_minutes=60),
    ]
    data = {"modules": modules}
    data.update(overrides)
    return DraftPlan(**data)


def accepted_plan() -> Plan:
    plan = Plan(id="plan-1", project_id="proj-1", profile=profile())
    proposal = versions.create_proposal(plan, trigger="intake", reason="First plan", now=NOW,
                                        draft=schedule_draft(draft(), plan.profile))
    versions.accept(plan, proposal.id, now=NOW)
    return plan


def project(plan: Plan | None = None, **overrides) -> Project:
    plan = plan or accepted_plan()
    data = dict(
        id="proj-1", title="Reinforcement learning", last_learner_activity_at=NOW, created_at=NOW,
        plan_ids=[plan.id], active_plan_id=plan.id, plans={plan.id: plan}, source_cache=cache(), last_radar_at=NOW,
    )
    data.update(overrides)
    return Project(**data)


def learner(**overrides) -> Learner:
    return Learner(**overrides)
