"""Endings: when the plan's last session passes, the planner asks about confidence
and offers to extend the plan or derive a more focused one. The learner chooses."""

from __future__ import annotations

from langchain_core.messages import HumanMessage

from app.graphs.common import Runtime, call_structured
from app.schemas import EndingTurn, Plan


def ending_turn(rt: Runtime, *, project_id: str, plan: Plan, summary: str) -> EndingTurn:
    return call_structured(
        rt, project_id=project_id, role="planner", purpose="ending", skills=["planner-core"],
        context=f"Today is {rt.today().isoformat()}. The plan's last session has passed.\n{summary}",
        messages=[HumanMessage(content=(
            "Ask the learner whether they feel confident. If not, offer to extend this plan or derive a new, "
            "more focused plan. Never end or extend the plan yourself."))],
        schema=EndingTurn,
    )
