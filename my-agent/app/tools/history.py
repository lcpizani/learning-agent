"""read_plan_history: past versions and dismissed proposals from the project record."""

from __future__ import annotations

from app.schemas import Plan


def read_plan_history(plan: Plan | None, limit: int) -> dict:
    if plan is None:
        return {"versions": [], "dismissed_proposals": [], "note": "This plan has no history yet."}
    versions = [
        {
            "version": v.number,
            "date": v.created_at.date().isoformat(),
            "summary": v.summary,
            "trigger": v.trigger,
            "approval": v.approval,
            "reason": v.reason,
        }
        for v in reversed(plan.versions)
    ][:limit]
    dismissed = [
        {"proposal": p.id, "trigger": p.trigger, "reason": p.reason, "dismissal_reason": p.dismissal_reason}
        for p in reversed(plan.proposals)
        if p.status == "dismissed"
    ][:limit]
    moved = {
        s.id: [d.isoformat() for d in s.moved_from]
        for m in (plan.versions[-1].content.modules if plan.versions else [])
        for s in m.sessions
        if s.moved_from
    }
    return {"versions": versions, "dismissed_proposals": dismissed, "sessions_moved_before": moved}
