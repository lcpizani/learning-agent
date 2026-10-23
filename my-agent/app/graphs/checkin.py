"""Check-in: the day after a scheduled session, ask whether it got done.

    question (CheckInQuestion) -> [learner answers in chat] -> history? -> result (CheckInResult)

The question and the result are two steps because the learner's answer
arrives in a later request; the chat session's flow carries the check-in.
Before moving a session that already moved, the planner may call
read_plan_history. Two misses in a row: ask why before proposing anything.
The context lists the free days and the sessions ahead, so a move lands on a
day with room; a change that still would not apply gets one correction before
the learner sees the reply.
"""

from __future__ import annotations

from collections.abc import Callable
from itertools import islice

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from app.domain.changes import all_sessions, free_slots
from app.domain.versions import current_content
from app.graphs.common import Runtime, call_structured, run_tools
from app.schemas import CheckInQuestion, CheckInResult, Module, Plan, Session
from app.tools.registry import ToolBox

SKILLS = ["planner-core", "planner-checkin"]
FREE_DAYS_SHOWN = 4
SESSIONS_SHOWN = 8


def _day(day) -> str:
    return f"{day:%A, %B %-d} ({day.isoformat()})"


def session_context(plan: Plan, module: Module, session: Session, *, today, previous_missed: bool, patterns: list[str]) -> str:
    lines = [
        f"Today is {today.isoformat()}.",
        f"Session {session.id} of module {module.id} ({module.title}) was on {session.date:%A, %B %-d} "
        f"({session.date.isoformat()}) for {session.minutes} minutes. Refer to dates in words, never as ISO dates, "
        "and to the module by its short name.",
        "Resources: " + ", ".join(session.resource_ids),
    ]
    if session.moved_from:
        lines.append(f"This session already moved before (from {', '.join(d.isoformat() for d in session.moved_from)}). "
                     "Check read_plan_history before moving it again.")
    if previous_missed:
        lines.append("The previous session was missed too: if this one was not done, that is two misses in a row. "
                     "Ask why before proposing anything, and propose no change in this turn.")
    content = current_content(plan)
    free = list(islice(free_slots(content, plan.profile, after=today, ignore=frozenset({session.id})), FREE_DAYS_SHOWN))
    lines.append("Free days to move this session to (session days with room left in that week): "
                 + ("; ".join(_day(d) for d in free) if free else "none left in the timeframe; propose no move."))
    ahead = sorted((s for s in all_sessions(content) if s.status in ("scheduled", "moved") and s.date >= today
                    and s.id != session.id), key=lambda s: s.date)[:SESSIONS_SHOWN]
    if ahead:
        lines.append("Sessions already scheduled: " + "; ".join(f"{_day(s.date)}: {s.id}" for s in ahead)
                     + ". A day can hold only one session, and each week only as many as the learner's session days.")
    if patterns:
        lines.append("Learner patterns: " + "; ".join(patterns))
    lines.append("Plan profile: " + plan.profile.model_dump_json())
    lines.append("If the learner explicitly asks for a plan change beyond this session (a module, the timeframe, "
                 "the structure), put their request in plan_change_request; the plan chat proposes it.")
    return "\n".join(lines)


def ask(rt: Runtime, *, project_id: str, context: str) -> CheckInQuestion:
    return call_structured(
        rt, project_id=project_id, role="planner", purpose="checkin.question", skills=SKILLS, context=context,
        messages=[HumanMessage(content="Write the check-in question for this session.")], schema=CheckInQuestion,
    )


def answer(rt: Runtime, toolbox: ToolBox, *, project_id: str, context: str, question: str, replies: list[str],
           moved_before: bool, validate: Callable[[CheckInResult], list[str]] | None = None) -> CheckInResult:
    messages: list[BaseMessage] = [AIMessage(content=question)]
    for i, reply in enumerate(replies):
        messages.append(HumanMessage(content=reply))
    if moved_before:
        messages += run_tools(
            rt, project_id=project_id, role="planner", purpose="checkin.history", skills=SKILLS, context=context,
            messages=messages, toolbox=toolbox, tool_names=("read_plan_history",), max_calls=1,
        )
    return call_structured(
        rt, project_id=project_id, role="planner", purpose="checkin.result", skills=SKILLS, context=context,
        messages=[*messages, HumanMessage(content="Return the CheckInResult for this session.")], schema=CheckInResult,
        validate=validate,
    )
