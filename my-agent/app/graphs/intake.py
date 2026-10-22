"""Intake: the scope gate, then one reading of the intake form.

    first message -> scope (ScopeDecision) -> the learner fills in the form
    form answers -> read (IntakeReading) -> Profile -> plan build

The form asks every question at once, so code always knows when the intake is
complete. The planner reads the answers as an interview transcript and judges
what needs judgment: breadth, subtopics and level. Schedule, focus and rules
come from the form as the learner gave them.

The scope gate covers every new project and derived plan.
"""

from __future__ import annotations

from datetime import date

from langchain_core.messages import HumanMessage

from app.graphs.common import Runtime, call_structured
from app.schemas import IntakeAnswers, IntakeReading, Profile, ScopeDecision

DAY_NAMES = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday",
             "sat": "Saturday", "sun": "Sunday"}
FOCUS_CHOICES = {
    "curiosity": "Explain it to a friend",
    "research": "Read and critique research papers",
    "industry": "Apply it at work",
    "conversation": "Hold my own in a discussion",
}
PRESET_CHOICES = {
    "ask_everything": "Ask me about every change",
    "small_stuff": "Small stuff is fine (moving a session by a day, adding an optional resource)",
    "hands_off": "Hands-off: everything except removing a module or extending the timeframe",
}
# The interview, in the planner's voice. The page shows these questions; the planner reads them with the answers.
QUESTIONS = {
    "topic": "What do you want to learn?",
    "interests": "Which parts interest you most? Leave it empty if you want the whole field.",
    "goal": "Why do you want to learn it?",
    "focus": "What would you like to be able to do at the end?",
    "prior_knowledge": "What do you already know about it?",
    "timeframe_weeks": "For how many weeks?",
    "session_days": "Which days can you study?",
    "session_minutes": "How long is each session?",
    "start_date": "When do you want to start?",
    "preset": "How hands-on do you want to be with your plan?",
    "notes": "Anything else I should know?",
}


def check_scope(rt: Runtime, *, project_id: str, message: str) -> ScopeDecision:
    decision = call_structured(
        rt, project_id=project_id, role="planner", purpose="intake.scope",
        skills=["planner-core", "scope"], context=_today(rt),
        messages=[HumanMessage(content=message)], schema=ScopeDecision,
    )
    rt.trace.record("scope_decision", project_id=project_id, **decision.model_dump())
    return decision


def transcript(answers: IntakeAnswers) -> str:
    """The form as an interview: each question, then the learner's answer."""
    shown = {
        "focus": FOCUS_CHOICES[answers.focus],
        "session_days": ", ".join(DAY_NAMES[d] for d in answers.session_days),
        "session_minutes": f"{answers.session_minutes} minutes ({answers.weekly_hours:g} hours a week)",
        "start_date": f"{answers.start_date.isoformat()} ({answers.start_date:%A})",
        "preset": PRESET_CHOICES[answers.preset],
        "timeframe_weeks": str(answers.timeframe_weeks),
    }
    lines = []
    for field, question in QUESTIONS.items():
        answer = shown.get(field, str(getattr(answers, field)).strip())
        lines.append(f"Q: {question}\nA: {answer or '(no answer)'}")
    return "\n\n".join(lines)


def read_answers(rt: Runtime, *, project_id: str, answers: IntakeAnswers,
                 derived_from: Profile | None = None) -> tuple[Profile, str]:
    """One planner call reads the whole form. Returns the profile and the planner's reply to the learner."""
    context = _today(rt)
    if derived_from is not None:
        context += ("\nThis is a derived plan, more focused than the parent plan below. Read the answers for what "
                    "changed; the parent's completed modules are kept as known.\n" + derived_from.model_dump_json())

    def check(reading: IntakeReading) -> list[str]:
        problems = []
        if not reading.reply.strip():
            problems.append("reply must not be empty.")
        if reading.breadth == "broad" and not reading.subtopics:
            problems.append("A broad topic needs the subtopics the plan covers.")
        return problems

    reading = call_structured(
        rt, project_id=project_id, role="planner", purpose="intake.derived" if derived_from else "intake.profile",
        skills=["planner-core", "planner-intake", "scope"], context=context,
        messages=[HumanMessage(content="My answers to your intake questions:\n\n" + transcript(answers))],
        schema=IntakeReading, validate=check,
    )
    profile = Profile(
        topic=reading.topic.strip() or answers.topic, breadth=reading.breadth, subtopics=reading.subtopics,
        focus=answers.focus, level=reading.level, prior_knowledge=reading.prior_knowledge, goal=reading.goal,
        weekly_hours=answers.weekly_hours, timeframe_weeks=answers.timeframe_weeks, start_date=answers.start_date,
        session_days=list(dict.fromkeys(answers.session_days)), session_minutes=answers.session_minutes,
    )
    return profile, reading.reply


def problems(answers: IntakeAnswers, today: date) -> list[str]:
    """What the form cannot accept, in the learner's terms."""
    found = []
    if answers.start_date < today:
        found.append(f"The start date has passed; pick {today:%A %d %B} or later.")
    if answers.weekly_hours > 40:
        found.append(f"That's {answers.weekly_hours:g} hours a week; keep it to 40 or fewer.")
    return found


def _today(rt: Runtime) -> str:
    today = rt.today()
    return f"Today is {today.isoformat()} ({today:%A}). Start dates must be today or later."
