"""Shared runtime for every graph: skill injection, structured outputs with one
corrective request, the capped tool loop, the per-visit budget and the trace.

Graphs never write the record. They return structured outputs, and code in
app/domain/ applies them.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel, ValidationError

from app.broker import BrokerError
from app.domain.budget import Budget, BudgetExhausted
from app.fixture_model import ScriptError, purpose as script_purpose
from app.tools.registry import ToolBox
from app.tools.skills import read_skill
from app.trace import Trace

T = TypeVar("T", bound=BaseModel)
MESSAGE_PREVIEW = 1500
TOOL_LIMIT_NOTE = json.dumps({"error": "Tool call limit reached. Stop researching and work with what you have."})


class AgentFailure(RuntimeError):
    """A run failed honestly; prior work is kept and the learner is told."""


@dataclass
class Runtime:
    trace: Trace
    budget: Budget
    model_for: Callable[[str], BaseChatModel]
    today: Callable[[], date]
    checkpointer: Any = None
    scripted: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def system_message(skills: Sequence[str], context: str = "") -> SystemMessage:
    parts = [read_skill(name).strip() for name in skills]
    if context:
        parts.append("## Context\n" + context.strip())
    return SystemMessage(content="\n\n---\n\n".join(parts))


def _preview(message: BaseMessage) -> dict[str, Any]:
    if isinstance(message, SystemMessage):
        # Skills are listed by name on the request; show the per-request context in full.
        context = str(message.content).partition("## Context\n")[2]
        return {"type": "system", "content": "[skills injected; see skills]" + (f"\n{context}" if context else "")}
    entry: dict[str, Any] = {"type": message.type, "content": str(message.content)[:MESSAGE_PREVIEW]}
    if isinstance(message, AIMessage) and message.tool_calls:
        entry["tool_calls"] = [{"name": c["name"], "args": c["args"]} for c in message.tool_calls]
    return entry


def _record_request(rt: Runtime, project_id: str, role: str, purpose: str, skills, messages, tools) -> None:
    rt.trace.record(
        "model_request", project_id=project_id, role=role, purpose=purpose, skills=list(skills),
        tools_offered=list(tools), messages=[_preview(m) for m in messages], scripted=rt.scripted,
    )


def _invoke(rt: Runtime, runnable, messages: list[BaseMessage], *, project_id: str, purpose: str):
    rt.budget.spend()
    try:
        with script_purpose(purpose):
            return runnable.invoke(messages)
    except BudgetExhausted:
        raise
    except ScriptError as error:
        raise AgentFailure(f"Scripted fixture: {error}") from error
    except BrokerError as error:
        rt.trace.record("model_error", project_id=project_id, purpose=purpose, error=str(error))
        raise AgentFailure(str(error)) from error
    except Exception as error:  # provider and transport errors: honest, never retried here
        rt.trace.record("model_error", project_id=project_id, purpose=purpose, error=f"{type(error).__name__}: {error}")
        raise AgentFailure(f"The model request failed ({type(error).__name__}).") from error


def _model_for(rt: Runtime, project_id: str) -> BaseChatModel:
    """A refused gateway (bad token, no allowance) fails the run honestly instead of crashing the request."""
    try:
        return rt.model_for(project_id)
    except BrokerError as error:
        raise AgentFailure(str(error)) from error


def _json_in_text(text: str) -> Any:
    """The JSON object in a plain-text reply, with or without a ``` fence; None if there is none."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except ValueError:
        return None


_FORCING_REFUSED: set[int] = set()  # ids of models whose provider rejected tool_choice="required"


def _refuses_forced_tool(error: Exception) -> bool:
    """A provider's 400 about tool_choice, as Claude with thinking on returns for a forced tool."""
    if getattr(error, "status_code", None) != 400:
        return False
    text = str(error).lower()
    return "tool_choice" in text or "tool choice" in text or "tool use" in text


def _structured(model: BaseChatModel, schema: type[T]) -> Runnable:
    """Offer the schema as the only tool, force a call to it, and parse the call here.

    With tool_choice "auto", models often answered in prose and spent the correction on a
    format slip. "required" forces a call to the one offered tool. Reasoning models such as
    Claude with thinking on refuse a forced tool; that refusal falls back to "auto" for the
    rest of the process. Some models answer with the JSON as text instead of a tool call;
    that is accepted when it validates. Otherwise the usual one correction follows.
    """
    forced = model.bind_tools([schema], tool_choice="required")
    asked = model.bind_tools([schema], tool_choice="auto")

    def call(messages: list[BaseMessage]) -> AIMessage:
        if id(model) in _FORCING_REFUSED:
            return asked.invoke(messages)
        try:
            return forced.invoke(messages)
        except Exception as error:
            if not _refuses_forced_tool(error):
                raise
            _FORCING_REFUSED.add(id(model))
            return asked.invoke(messages)

    def parse(message: AIMessage) -> dict[str, Any]:
        calls = [c for c in message.tool_calls if c["name"] == schema.__name__]
        broken = [c for c in message.invalid_tool_calls if c.get("name") == schema.__name__]
        if calls:
            candidate = calls[0]["args"]
        elif broken:
            return {"raw": message, "parsed": None,
                    "parsing_error": f"the {schema.__name__} arguments were not valid JSON ({broken[0].get('error') or 'unreadable'})"}
        else:
            candidate = _json_in_text(str(message.content))
            if candidate is None:
                return {"raw": message, "parsed": None, "parsing_error": None}
        try:
            return {"raw": message, "parsed": schema.model_validate(candidate), "parsing_error": None}
        except ValidationError as error:
            return {"raw": message, "parsed": None, "parsing_error": error}

    return RunnableLambda(call) | RunnableLambda(parse)


def reply_details(message: Any) -> dict[str, Any]:
    """What the model actually sent back, for the trace and the server log."""
    if not isinstance(message, AIMessage):
        return {}
    details: dict[str, Any] = {"finish_reason": message.response_metadata.get("finish_reason")}
    if message.usage_metadata:
        details["usage"] = {k: message.usage_metadata.get(k) for k in ("input_tokens", "output_tokens")}
    if message.invalid_tool_calls:
        details["invalid_tool_calls"] = [{"name": c.get("name"), "error": c.get("error"), "args": str(c.get("args"))[:500]}
                                         for c in message.invalid_tool_calls]
    return details


def call_structured(
    rt: Runtime,
    *,
    project_id: str,
    role: str,
    purpose: str,
    skills: Sequence[str],
    context: str,
    messages: Sequence[BaseMessage],
    schema: type[T],
    validate: Callable[[T], list[str]] | None = None,
) -> T:
    """One structured output. On invalid output the model gets exactly one corrective request quoting the errors."""
    model = _model_for(rt, project_id)
    runnable = _structured(model, schema)
    conversation = [system_message(skills, f"{context}\n\nAnswer by calling the {schema.__name__} tool."), *messages]
    for attempt in (1, 2):
        _record_request(rt, project_id, role, purpose, skills, conversation, [schema.__name__])
        result = _invoke(rt, runnable, conversation, project_id=project_id, purpose=purpose)
        parsed, raw = result.get("parsed"), result.get("raw")
        if result.get("parsing_error") is not None:
            errors = [f"The output did not match {schema.__name__}: {result['parsing_error']}"]
        elif parsed is None:
            said = "plain text" if str(getattr(raw, "content", "")).strip() else "empty"
            errors = [f"No {schema.__name__} was returned: the reply was {said}. Do not answer in text; "
                      f"call the {schema.__name__} tool, putting your message to the learner in its fields."]
        else:
            errors = validate(parsed) if validate else []
        rt.trace.record(
            "model_response", project_id=project_id, role=role, purpose=purpose, attempt=attempt,
            output=parsed.model_dump(mode="json") if parsed is not None else None,
            content=str(getattr(raw, "content", ""))[:MESSAGE_PREVIEW] if parsed is None else None,
            errors=errors, scripted=rt.scripted, **reply_details(raw),
        )
        if not errors:
            return parsed
        rt.trace.record("validation_failure", project_id=project_id, role=role, purpose=purpose, attempt=attempt, errors=errors)
        if attempt == 2:
            raise AgentFailure(f"{role.title()} output for {purpose} was still invalid after one correction: " + "; ".join(errors))
        previous = json.dumps(parsed.model_dump(mode="json")) if parsed is not None else str(getattr(raw, "content", ""))
        conversation = [
            *conversation,
            AIMessage(content=previous[:4000]),
            HumanMessage(content="Your output was invalid:\n- " + "\n- ".join(errors) + f"\nReturn a corrected {schema.__name__}."),
        ]
    raise AssertionError("unreachable")


def run_tools(
    rt: Runtime,
    *,
    project_id: str,
    role: str,
    purpose: str,
    skills: Sequence[str],
    context: str,
    messages: Sequence[BaseMessage],
    toolbox: ToolBox,
    tool_names: Sequence[str],
    max_calls: int,
) -> list[BaseMessage]:
    """Let the model search and read until it stops or reaches max_calls. Returns the new messages."""
    offered = toolbox.tools(tuple(tool_names))
    model = _model_for(rt, project_id).bind_tools(offered)
    system = system_message(skills, context)
    transcript: list[BaseMessage] = list(messages)
    added: list[BaseMessage] = []
    calls = 0
    while True:
        _record_request(rt, project_id, role, purpose, skills, [system, *transcript], [t.name for t in offered])
        response = _invoke(rt, model, [system, *transcript], project_id=project_id, purpose=purpose)
        rt.trace.record("model_response", project_id=project_id, role=role, purpose=purpose,
                        content=str(response.content)[:MESSAGE_PREVIEW],
                        tool_calls=[{"name": c["name"], "args": c["args"]} for c in response.tool_calls],
                        scripted=rt.scripted, **reply_details(response))
        transcript.append(response)
        added.append(response)
        if not response.tool_calls:
            return added
        limit_reached = False
        for tool_call in response.tool_calls:
            if calls >= max_calls:
                observation, limit_reached = TOOL_LIMIT_NOTE, True
                rt.trace.record("tool_limit", project_id=project_id, role=role, purpose=purpose, limit=max_calls)
            else:
                observation = toolbox.call(tool_call["name"], tool_call["args"])
                calls += 1
            message = ToolMessage(content=observation, tool_call_id=tool_call["id"], name=tool_call["name"])
            transcript.append(message)
            added.append(message)
        if limit_reached or calls >= max_calls:
            return added
