"""Journal: when a chat session ends, write one entry, then update learner patterns.

    write (JournalWrite from the session transcript) -> patterns (PatternUpdate from
    recent dismissals and check-ins, plus the patterns already known)
"""

from __future__ import annotations

import json

from langchain_core.messages import HumanMessage

from app.graphs.common import Runtime, call_structured
from app.schemas import JournalWrite, PatternUpdate

SKILLS = ["planner-core", "planner-journal"]


def write_entry(rt: Runtime, *, project_id: str, transcript: list[tuple[str, str]]) -> JournalWrite:
    text = "\n".join(f"{'Learner' if role == 'learner' else 'Planner'}: {line}" for role, line in transcript)
    return call_structured(
        rt, project_id=project_id, role="planner", purpose="journal.write", skills=SKILLS,
        context=f"Today is {rt.today().isoformat()}.",
        messages=[HumanMessage(content="Write the journal entry for this chat session.\n\n" + text)], schema=JournalWrite,
    )


def update_patterns(rt: Runtime, *, project_id: str, evidence: dict, patterns: list[dict]) -> PatternUpdate:
    known = {p["id"] for p in patterns}

    def known_ids(update: PatternUpdate) -> list[str]:
        unknown = [u.id for u in update.update if u.id not in known]
        return [f"Only update existing pattern ids; unknown: {', '.join(unknown)}."] if unknown else []

    return call_structured(
        rt, project_id=project_id, role="planner", purpose="journal.patterns", skills=SKILLS, context="",
        messages=[HumanMessage(content=(
            "Update the learner's patterns from this evidence. Add a pattern only when the evidence repeats.\n\n"
            "Current patterns:\n" + json.dumps(patterns, indent=1) + "\n\nRecent evidence:\n" + json.dumps(evidence, indent=1)
        ))],
        schema=PatternUpdate, validate=known_ids,
    )
