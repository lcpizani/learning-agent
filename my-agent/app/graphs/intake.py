"""Intake: the scope gate, then one question per turn until the profile is complete.

    START -> scope -> ask <-> wait (interrupt for each answer) -> END
    scope out of scope -> END with the decline message

The scope gate covers every new project and derived plan. A derived plan's
interview asks only what changed.
"""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import interrupt

from app.domain.scope import decline_message
from app.graphs.common import Runtime, call_structured
from app.schemas import IntakeTurn, ScopeDecision


class IntakeState(TypedDict, total=False):
    project_id: str
    first_message: str
    derived_from: dict[str, Any] | None  # the parent profile, for a derived plan
    planner_messages: Annotated[list[BaseMessage], add_messages]
    declined: bool
    decline_message: str
    reply: str
    profile: dict[str, Any] | None
    proposed_rules: dict[str, Any] | None
    done: bool


def _context(rt: Runtime, state: IntakeState) -> str:
    today = rt.today()
    lines = [f"Today is {today.isoformat()} ({today:%A}). Start dates must be today or later."]
    if state.get("derived_from"):
        lines.append(
            "This is a derived plan. The parent plan's profile is below; ask only what changed, "
            "and keep everything else.\n" + str(state["derived_from"])
        )
    return "\n".join(lines)


def build_intake_graph(rt: Runtime):
    def scope(state: IntakeState) -> dict:
        decision = call_structured(
            rt, project_id=state["project_id"], role="planner", purpose="intake.scope",
            skills=["planner-core", "scope"], context=_context(rt, state),
            messages=[HumanMessage(content=state["first_message"])], schema=ScopeDecision,
        )
        rt.trace.record("scope_decision", project_id=state["project_id"], **decision.model_dump())
        if not decision.in_scope:
            return {"declined": True, "decline_message": decline_message(decision), "done": True}
        return {"declined": False, "planner_messages": [HumanMessage(content=state["first_message"])]}

    def check_turn(turn: IntakeTurn) -> list[str]:
        if turn.done and (turn.profile is None or turn.proposed_rules is None):
            return ["done is true, so profile and proposed_rules must both be filled in with every required field."]
        if turn.done and turn.profile and turn.profile.start_date < rt.today():
            return [f"start_date {turn.profile.start_date} is in the past; today is {rt.today()}."]
        if not turn.reply.strip():
            return ["reply must not be empty."]
        return []

    def ask(state: IntakeState) -> dict:
        turn = call_structured(
            rt, project_id=state["project_id"], role="planner",
            purpose="intake.derived" if state.get("derived_from") else "intake.turn",
            skills=["planner-core", "planner-intake", "scope"], context=_context(rt, state),
            messages=state.get("planner_messages", []), schema=IntakeTurn, validate=check_turn,
        )
        update: dict[str, Any] = {"reply": turn.reply, "planner_messages": [AIMessage(content=turn.reply)], "done": turn.done}
        if turn.done:
            update["profile"] = turn.profile.model_dump(mode="json")
            update["proposed_rules"] = turn.proposed_rules.model_dump(mode="json")
        return update

    def wait(state: IntakeState) -> dict:
        answer = interrupt({"reply": state["reply"]})
        return {"planner_messages": [HumanMessage(content=str(answer))]}

    graph = StateGraph(IntakeState)
    graph.add_node("scope", scope)
    graph.add_node("ask", ask)
    graph.add_node("wait", wait)
    graph.add_edge(START, "scope")  # the scope gate covers every new project and derived plan
    graph.add_conditional_edges("scope", lambda s: END if s.get("declined") else "ask")
    graph.add_conditional_edges("ask", lambda s: END if s.get("done") else "wait")
    graph.add_edge("wait", "ask")
    return graph.compile(checkpointer=rt.checkpointer)
