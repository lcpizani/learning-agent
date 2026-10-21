"""Plan versions and proposals. Past versions are never changed.

Accepting, editing, auto-applying, learner edits and restores each create a new
version with its trigger and approval. A dismissal needs a reason and creates
no version.
"""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from app.domain.changes import ApplyContext, ChangeError, apply, describe
from app.schemas import Operation, Plan, PlanContent, PlanVersion, Proposal, Trigger

DISMISS_REASONS = ("already done", "not needed", "prefer the current plan")


class VersionError(ValueError):
    """The requested version or proposal action is not possible."""


def current(plan: Plan) -> PlanVersion | None:
    return plan.versions[-1] if plan.versions else None


def current_content(plan: Plan) -> PlanContent:
    version = current(plan)
    if version is None:
        raise VersionError("This plan has no accepted version yet.")
    return version.content


def context(plan: Plan, actor: str, today=None) -> ApplyContext:
    return ApplyContext(profile=plan.profile, actor=actor, versions=plan.versions, today=today)


def add_version(
    plan: Plan,
    content: PlanContent,
    *,
    trigger: Trigger,
    approval: str,
    summary: str,
    reason: str = "",
    change_set: list[Operation] | None = None,
    now: datetime,
) -> PlanVersion:
    version = PlanVersion(
        number=len(plan.versions) + 1,
        content=content.model_copy(deep=True),
        created_at=now,
        trigger=trigger,
        approval=approval,
        summary=summary,
        reason=reason,
        change_set=change_set,
    )
    plan.versions.append(version)
    return version


def create_proposal(
    plan: Plan,
    *,
    trigger: Trigger,
    reason: str,
    now: datetime,
    change_set: list[Operation] | None = None,
    draft: PlanContent | None = None,
    reviewed: bool = False,
) -> Proposal:
    if not change_set and draft is None:
        raise VersionError("A proposal needs a change set or a draft plan.")
    base = current(plan)
    proposal = Proposal(
        id=f"p-{uuid4().hex[:10]}",
        created_at=now,
        trigger=trigger,
        change_set=change_set or [],
        draft=draft,
        base_version=base.number if base else None,
        reason=reason,
        reviewed=reviewed,
    )
    plan.proposals.append(proposal)
    return proposal


def find_proposal(plan: Plan, proposal_id: str) -> Proposal:
    for proposal in plan.proposals:
        if proposal.id == proposal_id:
            return proposal
    raise VersionError(f"Proposal {proposal_id} does not exist.")


def pending(plan: Plan) -> list[Proposal]:
    return [p for p in plan.proposals if p.status == "pending"]


def _pending(plan: Plan, proposal_id: str) -> Proposal:
    proposal = find_proposal(plan, proposal_id)
    if proposal.status != "pending":
        raise VersionError(f"Proposal {proposal_id} is already {proposal.status}.")
    return proposal


def accept(plan: Plan, proposal_id: str, *, now: datetime, ops: list[Operation] | None = None, today=None,
           titles: dict[str, str] | None = None) -> PlanVersion:
    """Accept as is, or with the learner's edited operations."""
    proposal = _pending(plan, proposal_id)
    edited = ops is not None
    if proposal.draft is not None:
        content = proposal.draft
        if edited and ops:
            content = apply(content, ops, context(plan, "learner", today))
        summary = "First plan" if not plan.versions else "Rebuilt plan"
        change_set = ops if edited else None
    else:
        change_set = ops if edited else proposal.change_set
        if not change_set:
            raise VersionError("An edited proposal needs at least one operation.")
        before = current_content(plan)
        content = apply(before, change_set, context(plan, "planner" if not edited else "learner", today))
        summary = describe(change_set, titles, before)
    version = add_version(
        plan, content, trigger=proposal.trigger, approval="edited" if edited else "accepted",
        summary=summary, reason=proposal.reason, change_set=change_set, now=now,
    )
    proposal.status = "edited" if edited else "accepted"
    proposal.resulting_version = version.number
    if plan.state == "draft":
        plan.state = "active"
    return version


def dismiss(plan: Plan, proposal_id: str, reason: str) -> Proposal:
    reason = (reason or "").strip()
    if not reason:
        raise VersionError("Say why you are dismissing this proposal.")
    proposal = _pending(plan, proposal_id)
    proposal.status = "dismissed"
    proposal.dismissal_reason = reason
    return proposal


def auto_apply(
    plan: Plan, ops: list[Operation], *, rule: str, trigger: Trigger, reason: str, now: datetime, reviewed: bool = False, today=None,
    titles: dict[str, str] | None = None,
) -> tuple[Proposal, PlanVersion]:
    before = current_content(plan)
    content = apply(before, ops, context(plan, "planner", today))
    proposal = create_proposal(plan, trigger=trigger, reason=reason, now=now, change_set=ops, reviewed=reviewed)
    version = add_version(
        plan, content, trigger=trigger, approval=f"rule:{rule}", summary=describe(ops, titles, before),
        reason=reason, change_set=ops, now=now,
    )
    proposal.status = "auto_applied"
    proposal.resulting_version = version.number
    return proposal, version


def learner_edit(plan: Plan, ops: list[Operation], *, now: datetime, reason: str = "", today=None,
                 titles: dict[str, str] | None = None) -> PlanVersion:
    """Learner edits skip review and rules and are never blocked by quality checks."""
    before = current_content(plan)
    content = apply(before, ops, context(plan, "learner", today))
    return add_version(
        plan, content, trigger="learner", approval="learner_edit", summary=describe(ops, titles, before),
        reason=reason, change_set=ops, now=now,
    )


def restore(plan: Plan, number: int, *, now: datetime) -> PlanVersion:
    for version in plan.versions:
        if version.number == number:
            return add_version(
                plan, version.content, trigger="revert", approval="restore",
                summary=f"Restored version {number}", now=now,
            )
    raise VersionError(f"Version {number} does not exist.")


def history(plan: Plan) -> dict:
    return {
        "versions": [v.model_dump(mode="json", exclude={"content"}) for v in reversed(plan.versions)],
        "dismissed": [p.model_dump(mode="json") for p in plan.proposals if p.status == "dismissed"],
    }


__all__ = [
    "ChangeError", "DISMISS_REASONS", "VersionError", "accept", "add_version", "auto_apply", "create_proposal",
    "current", "current_content", "dismiss", "find_proposal", "history", "learner_edit", "pending", "restore",
]
