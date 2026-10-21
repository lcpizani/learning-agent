"""Radar: sweep for new papers on the plan's topics at the learner's cadence.

    search (code: each module's topic since last_radar_at, skipping the radar log)
      -> triage (planner: RadarTriage, at most 3 additions) -> quality (reviewer: flagged items dropped)

Content only, never news. Each surviving addition becomes an add_resource
change set (role optional) that takes the shared change path.
"""

from __future__ import annotations

import json
from datetime import date

from langchain_core.messages import HumanMessage

from app.graphs.common import Runtime, call_structured
from app.schemas import Plan, PlanContent, RadarTriage, ReviewResult
from app.tools.registry import ToolBox

PER_MODULE = 3


def radar_query(topic: str, module_title: str) -> str:
    return f"{topic} {module_title.split(':')[0].strip()}"


def search(toolbox: ToolBox, plan: Plan, content: PlanContent, *, since: date, seen: set[str]) -> list[dict]:
    """Code-driven searches: small pages, dated, deduplicated against the radar log and the plan."""
    in_plan = {r.item_id for m in content.modules for r in m.resources}
    candidates: dict[str, dict] = {}
    for module in content.modules:
        if module.known:
            continue
        result = json.loads(toolbox.call("search_papers", {
            "query": radar_query(plan.profile.topic, module.title), "from_date": since.isoformat(), "limit": PER_MODULE,
        }))
        for hit in result.get("results", []):
            item_id = hit["item_id"]
            if item_id in seen or item_id in in_plan or hit.get("retracted"):
                continue
            candidates.setdefault(item_id, {**hit, "found_for": module.id})
    return list(candidates.values())


def triage(rt: Runtime, *, project_id: str, plan: Plan, content: PlanContent, candidates: list[dict]) -> RadarTriage:
    ids = {c["item_id"] for c in candidates}
    modules = {m.id for m in content.modules}

    def check(result: RadarTriage) -> list[str]:
        errors = [f"{a.item_id} was not among the candidates." for a in result.additions if a.item_id not in ids]
        errors += [f"Module {a.module_id} does not exist." for a in result.additions if a.module_id not in modules]
        return errors

    outline = [{"id": m.id, "title": m.title, "goal": m.goal} for m in content.modules if not m.known]
    return call_structured(
        rt, project_id=project_id, role="planner", purpose="radar.triage", skills=["planner-core", "planner-radar"],
        context=f"Today is {rt.today().isoformat()}. Plan topic: {plan.profile.topic}.",
        messages=[HumanMessage(content="New items since the last sweep:\n" + json.dumps(candidates, indent=1)
                               + "\n\nPlan modules:\n" + json.dumps(outline, indent=1))],
        schema=RadarTriage, validate=check,
    )


def quality(rt: Runtime, *, project_id: str, plan: Plan, additions: list[dict]) -> ReviewResult:
    return call_structured(
        rt, project_id=project_id, role="reviewer", purpose="radar.review",
        skills=["reviewer-plan", "scope", f"focus-{plan.profile.focus}"], context="",
        messages=[HumanMessage(content=(
            "Check the quality of these radar additions. Flag any item that does not belong in a serious plan; "
            "use the item_id as the issue target.\n\nProfile:\n" + plan.profile.model_dump_json()
            + "\n\nAdditions:\n" + json.dumps(additions, indent=1)))],
        schema=ReviewResult,
    )
