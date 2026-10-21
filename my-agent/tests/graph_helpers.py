"""Build a scripted runtime for graph tests: no network, no spending."""

from datetime import date

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.domain.budget import Budget
from app.fixture_model import Script, ScriptedChatModel
from app.graphs.common import Runtime
from app.trace import Trace

TODAY = date(2026, 10, 24)  # a Saturday; next Monday is Oct 26


def runtime(scenario: str | dict, *, today: date = TODAY, limit: int = 60):
    script = Script(scenario) if isinstance(scenario, dict) else Script.load(scenario)
    model = ScriptedChatModel(script=script, today=lambda: today)
    rt = Runtime(trace=Trace(), budget=Budget(limit), model_for=lambda _pid: model, today=lambda: today,
                 checkpointer=InMemorySaver(), scripted=True)
    return rt, model, script


def run(graph, payload, thread="t1"):
    config = {"configurable": {"thread_id": thread}}
    return graph.invoke(payload, config)


def resume(graph, answer, thread="t1"):
    return graph.invoke(Command(resume=answer), {"configurable": {"thread_id": thread}})


def interrupted(result) -> str | None:
    pending = result.get("__interrupt__")
    return pending[0].value["reply"] if pending else None
