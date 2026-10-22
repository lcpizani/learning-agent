"""Mastery check at the end of a module.

    script (reviewer: MasteryScript) -> turns (planner: MasteryTurn, one per learner reply, up to max_turns)
      -> grade (reviewer: MasteryGrade on the transcript)

The reviewer writes and grades; the planner delivers, so the learner hears one
voice. The planner never sees the reviewer's grading, and the reviewer never
sees the planner's messages beyond the transcript itself. A pass is recorded;
a fail becomes an extend_module change set (a revisit proposal).
"""

from __future__ import annotations

import json

from langchain_core.messages import AIMessage, HumanMessage

from app.graphs.common import Runtime, call_structured
from app.schemas import MasteryCheckSpec, MasteryGrade, MasteryScript, MasteryTurn, Module, Profile, SourceItem


def write_script(rt: Runtime, *, project_id: str, profile: Profile, module: Module,
                 items: dict[str, SourceItem]) -> MasteryCheckSpec:
    brief = {
        "profile": profile.model_dump(mode="json"),
        "module": {"id": module.id, "title": module.title, "goal": module.goal},
        "resources": [items[r.item_id].model_dump(mode="json", include={"title", "kind", "summary"})
                      for r in module.resources if r.item_id in items],
    }

    def same_module(script: MasteryScript) -> list[str]:
        return [] if script.module_id == module.id else [f"module_id must be {module.id}."]

    script = call_structured(
        rt, project_id=project_id, role="reviewer", purpose="mastery.script",
        skills=["reviewer-examiner", f"focus-{profile.focus}"], context="",
        messages=[HumanMessage(content="Write the mastery check for this module.\n" + json.dumps(brief, indent=1))],
        schema=MasteryScript, validate=same_module,
    )
    return MasteryCheckSpec.model_validate(script.model_dump())


def _delivery_context(spec: MasteryCheckSpec, turn: int) -> str:
    return (
        "You are running a mastery check in the chat, in your own voice as the learner's teacher. "
        "Never mention who wrote it. Play the situation and persona, probe each point, one question at a time, "
        f"and set done when you have enough or after {spec.max_turns} learner replies.\n"
        "If the learner explicitly asks to change their plan, put their request in plan_change_request and carry on "
        "with the check; the plan chat proposes the change.\n"
        f"This is learner reply {turn} of at most {spec.max_turns}.\n"
        "Script: " + spec.model_dump_json()
    )


def deliver(rt: Runtime, *, project_id: str, profile: Profile, spec: MasteryCheckSpec,
            transcript: list[tuple[str, str]]) -> MasteryTurn:
    messages = [HumanMessage(content=text) if role == "learner" else AIMessage(content=text) for role, text in transcript]
    if not messages:
        messages = [HumanMessage(content="Open the mastery check now.")]
    learner_turns = sum(1 for role, _ in transcript if role == "learner")
    return call_structured(
        rt, project_id=project_id, role="planner", purpose="mastery.turn",
        skills=["planner-core", f"focus-{profile.focus}"], context=_delivery_context(spec, learner_turns),
        messages=messages, schema=MasteryTurn,
    )


def grade(rt: Runtime, *, project_id: str, profile: Profile, spec: MasteryCheckSpec,
          transcript: list[tuple[str, str]]) -> MasteryGrade:
    text = "\n".join(f"{'Learner' if role == 'learner' else 'Teacher'}: {line}" for role, line in transcript)
    return call_structured(
        rt, project_id=project_id, role="reviewer", purpose="mastery.grade",
        skills=["reviewer-examiner", f"focus-{profile.focus}"], context="",
        messages=[HumanMessage(content="Grade this transcript against your rubric.\nRubric: " + spec.model_dump_json()
                               + "\n\nTranscript:\n" + text)],
        schema=MasteryGrade,
    )
