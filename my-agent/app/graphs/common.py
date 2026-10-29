"""Shared runtime for every graph: skill injection, structured outputs with one
corrective request, the capped tool loop, the per-visit budget and the trace.

Graphs never write the record. They return structured outputs, and code in
app/domain/ applies them.
"""

from __future__ import annotations

import json
import re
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
from app.graphs import response_format
from app.tools.registry import ToolBox
from app.tools.skills import read_skill
from app.trace import Trace

T = TypeVar("T", bound=BaseModel)
MESSAGE_PREVIEW = 1500
TOOL_LIMIT_NOTE = json.dumps({"error": "Tool call limit reached. Stop researching and work with what you have."})


class AgentFailure(RuntimeError):
    """A run failed honestly; prior work is kept and the learner is told.

    The message holds the details, for the trace and the server log. The learner sees only `label`,
    what kind of failure it was: model errors and validation dumps mean nothing to them."""

    LABELS = {
        "model_unreachable": "the AI model couldn't be reached",
        "unreadable_reply": "the AI model's reply couldn't be read",
        "model_refused": "the AI model rejected the request",
        "plan_checks": "the draft plan didn't pass the app's checks",
        "script": "the test script ran out",
        "internal": "an internal error",
    }

    def __init__(self, message: str, kind: str = "internal"):
        super().__init__(message)
        self.kind = kind if kind in self.LABELS else "internal"

    @property
    def label(self) -> str:
        return self.LABELS[self.kind]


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
    except (BudgetExhausted, ToolsUnsupported):
        raise
    except ScriptError as error:
        raise AgentFailure(f"Scripted fixture: {error}", "script") from error
    except BrokerError as error:
        rt.trace.record("model_error", project_id=project_id, purpose=purpose, error=str(error))
        raise AgentFailure(str(error), "model_unreachable") from error
    except Exception as error:  # provider and transport errors: honest, never retried here
        rt.trace.record("model_error", project_id=project_id, purpose=purpose, error=f"{type(error).__name__}: {error}")
        raise AgentFailure(f"The model request failed ({type(error).__name__}).", _failure_kind(error)) from error


def _failure_kind(error: Exception) -> str:
    """Network trouble and provider outages may pass; a 4xx (context too long, content refused) or our own bug
    happens again on every try, so it must not be called unreachable."""
    name = type(error).__name__
    status = getattr(error, "status_code", None)
    if any(word in name for word in ("Timeout", "Connect", "Network", "Transport", "RateLimit", "Unavailable")):
        return "model_unreachable"
    if isinstance(status, int):
        return "model_unreachable" if status >= 500 or status == 429 else "model_refused"
    return "internal"


def _model_for(rt: Runtime, project_id: str) -> BaseChatModel:
    """A refused gateway (bad token, no allowance) fails the run honestly instead of crashing the request."""
    try:
        return rt.model_for(project_id)
    except BrokerError as error:
        raise AgentFailure(str(error), "model_unreachable") from error


# Some models leak their own tool-call tokens into what they send, such as <|"|> for a quote. A bare "<|" is
# legitimate text (Elm and F# use it as an operator), so only the closed token shape counts.
LEAKED_TOKEN = re.compile(r"<\|[^|\s<>]{0,16}\|>")
THINKING = re.compile(r"<think>.*?</think>", re.DOTALL)


def _leaked(candidate: Any) -> bool:
    return bool(LEAKED_TOKEN.search(json.dumps(candidate, ensure_ascii=False)))


def _text_of(content: Any) -> str:
    """A reply's text: a plain string, or the text blocks of a list of content blocks (reasoning left out)."""
    if isinstance(content, list):
        return "".join(b.get("text", "") if isinstance(b, dict) and b.get("type") == "text" else
                       (b if isinstance(b, str) else "") for b in content)
    return str(content or "")


def _json_objects(text: str) -> list[Any]:
    """Every JSON object in a plain-text reply, in order, with or without a ``` fence or prose around it."""
    text = THINKING.sub("", text).replace('<|"|>', '"')
    decoder, found, start = json.JSONDecoder(), [], text.find("{")
    while start != -1:
        try:
            value, end = decoder.raw_decode(text, start)
        except ValueError:
            start = text.find("{", start + 1)
            continue
        if isinstance(value, dict):
            found.append(value)
        start = text.find("{", end)
    return found


def _json_in_text(text: str) -> Any:
    """The first JSON object in a plain-text reply; None if there is none."""
    objects = _json_objects(text)
    return objects[0] if objects else None


def _from_text(message: AIMessage, schema: type[T]) -> dict[str, Any]:
    """The schema from a text reply: the first object that validates, else the largest object's errors.

    In broken JSON the outer object may not parse while a nested one does (a single resource); its
    errors would say nothing useful, so the largest object stands for what the model meant to send."""
    objects = _json_objects(_text_of(message.content))
    if not objects:
        return {"raw": message, "parsed": None, "parsing_error": None, "garbled": True}
    results = [_validated(message, schema, o) for o in objects if not _leaked(o)]
    if not results:
        return {"raw": message, "parsed": None, "garbled": True,
                "parsing_error": f"the {schema.__name__} JSON contained tool-call tokens such as <|...|>"}
    valid = next((r for r in results if r["parsed"] is not None), None)
    if valid is not None:
        return valid
    sizes = [len(json.dumps(o, default=str)) for o in objects if not _leaked(o)]
    return results[sizes.index(max(sizes))]


class ToolsUnsupported(RuntimeError):
    """The model's route takes no tools at all; the request is asked again as plain JSON text."""


_NO_TOOLS: set[int] = set()  # ids of models whose route rejected tools even with tool_choice "auto"
_FORCING_REFUSED: set[int] = set()  # ids of models whose provider rejected tool_choice="required"


def _refuses_forced_tool(error: Exception) -> bool:
    """A provider refusing tool_choice: a 400 from Claude with thinking on, or a 404 when no route supports it."""
    # OpenRouter answers 404 when no endpoint for the model supports a forced tool_choice.
    if getattr(error, "status_code", None) not in (400, 404):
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
        if id(model) not in _FORCING_REFUSED:
            try:
                return forced.invoke(messages)
            except Exception as error:
                if not _refuses_forced_tool(error):
                    raise
                _FORCING_REFUSED.add(id(model))
        try:
            return asked.invoke(messages)
        except Exception as error:
            if not _refuses_forced_tool(error):
                raise
            _NO_TOOLS.add(id(model))  # no tools at all: plain JSON text from now on
            raise ToolsUnsupported(str(error)) from error

    def parse(message: AIMessage) -> dict[str, Any]:
        calls = [c for c in message.tool_calls if c["name"] == schema.__name__]
        broken = [c for c in message.invalid_tool_calls if c.get("name") == schema.__name__]
        if calls:
            candidate = calls[0]["args"]
        elif broken:
            return _from_broken_args(message, schema, broken[0].get("args")) or {
                "raw": message, "parsed": None, "garbled": True,
                "parsing_error": f"the {schema.__name__} arguments were not valid JSON ({broken[0].get('error') or 'unreadable'})"}
        else:
            return _from_text(message, schema)
        # The model's own tokens in the arguments mean its tool call broke, not that it got a field wrong.
        if _leaked(candidate):
            return {"raw": message, "parsed": None, "garbled": True,
                    "parsing_error": f"the {schema.__name__} arguments contained tool-call tokens such as <|\"|>"}
        return _validated(message, schema, candidate)

    return RunnableLambda(call) | RunnableLambda(parse)


def _from_broken_args(message: AIMessage, schema: type[T], raw: Any) -> dict[str, Any] | None:
    """Tool arguments that were not strict JSON (a trailing comma, a fence or a note around them), when the
    one object they hold still validates. Only the outermost object counts: in broken JSON an inner one,
    such as an empty {}, could pass for an answer that says nothing. None when they cannot be read."""
    if not isinstance(raw, str):
        return None
    text = response_format.without_trailing_commas(THINKING.sub("", raw))
    start = text.find("{")
    if start == -1:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(text, start)
    except ValueError:
        return None
    if not isinstance(value, dict) or _leaked(value):
        return None
    result = _validated(message, schema, value)
    if result["parsed"] is None:
        return None
    result["repairs"] = ["the arguments were not strict JSON; read the object they hold", *result.get("repairs", [])]
    return result


def _validated(message: AIMessage, schema: type[T], candidate: Any) -> dict[str, Any]:
    """The candidate as the schema. Format slips are undone in code first (response_format), so only a content
    mistake costs a corrective request; the fixes come back as "repairs" for the trace."""
    try:
        return {"raw": message, "parsed": schema.model_validate(candidate), "parsing_error": None}
    except ValidationError as error:
        problem = error
    try:
        fixed, repairs = response_format.repair(schema, candidate)
    except Exception:  # the checker must never cost the reply; the plain error still goes to the model
        fixed, repairs = candidate, []
    if repairs:
        try:
            return {"raw": message, "parsed": schema.model_validate(fixed), "parsing_error": None, "repairs": repairs}
        except ValidationError as error:
            problem = error  # what is left once the slips are undone: the content mistakes
    return {"raw": message, "parsed": None, "parsing_error": "; ".join(response_format.describe(problem))}


def _as_text_json(model: BaseChatModel, schema: type[T]) -> Runnable:
    """Ask for the schema as one JSON object in plain text, with no tools: a path every chat model can take."""

    return model | RunnableLambda(lambda message: _from_text(message, schema))


def _text_json_instruction(schema: type[T]) -> str:
    schema_text = json.dumps(schema.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
    return (f"Reply with only the {schema.__name__} as one JSON object: no other text and no tool call. "
            f"It must match this JSON Schema:\n{schema_text}")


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
    """One structured output. On invalid output the model gets exactly one corrective request quoting the errors.

    Format slips (extra quotes, an allowed word in the wrong case, a list sent as a JSON string) never reach that
    point: _validated undoes them in code, with no request, and the trace lists each fix under "repairs".

    The first request asks for a tool call. If the reply did not match the schema at all (prose instead of a call,
    arguments that are not JSON or do not fit the schema, the model's own tokens in them), the correction asks for
    plain JSON text instead, since asking the same way again tends to fail the same way. A reply that matches the
    schema but breaks the caller's own checks (validate) is corrected as a tool call.
    """
    model = _model_for(rt, project_id)
    as_tool, as_text = _structured(model, schema), _as_text_json(model, schema)
    mode = "text" if id(model) in _NO_TOOLS else "tool"
    conversation = [*messages]

    def ask(mode: str) -> dict[str, Any]:
        instruction = (f"Answer by calling the {schema.__name__} tool." if mode == "tool"
                       else _text_json_instruction(schema))
        request = [system_message(skills, f"{context}\n\n{instruction}"), *conversation]
        _record_request(rt, project_id, role, purpose, skills, request, [schema.__name__] if mode == "tool" else [])
        return _invoke(rt, as_tool if mode == "tool" else as_text, request, project_id=project_id, purpose=purpose)

    for attempt in (1, 2):
        try:
            result = ask(mode)
        except ToolsUnsupported as error:
            # The route takes no tools at all: the same request as plain JSON text, not a correction.
            rt.trace.record("tools_unsupported", project_id=project_id, purpose=purpose, error=str(error)[:500])
            mode = "text"
            result = ask(mode)
        parsed, raw = result.get("parsed"), result.get("raw")
        if result.get("parsing_error") is not None:
            errors = [f"The output did not match {schema.__name__}: {result['parsing_error']}"]
        elif parsed is None:
            said = "plain text" if _text_of(getattr(raw, "content", "")).strip() else "empty"
            errors = [f"No {schema.__name__} was returned: the reply was {said}."]
        else:
            errors = validate(parsed) if validate else []
        rt.trace.record(
            "model_response", project_id=project_id, role=role, purpose=purpose, attempt=attempt, mode=mode,
            output=parsed.model_dump(mode="json") if parsed is not None else None,
            content=_text_of(getattr(raw, "content", ""))[:MESSAGE_PREVIEW] if parsed is None else None,
            errors=errors, scripted=rt.scripted, **reply_details(raw),
            **({"repairs": result["repairs"][:20]} if result.get("repairs") else {}),
        )
        if not errors:
            return parsed
        rt.trace.record("validation_failure", project_id=project_id, role=role, purpose=purpose, attempt=attempt,
                        errors=errors, garbled=bool(result.get("garbled")))
        if attempt == 2:
            raise AgentFailure(f"{role.title()} output for {purpose} was still invalid after one correction: " + "; ".join(errors),
                               "unreadable_reply")
        if result.get("garbled") or result.get("parsing_error") is not None:
            # The reply did not even match the format, so the tool call itself broke (quoted values, mangled
            # keys, leaked tokens): ask for plain JSON text, without quoting the broken reply back.
            mode = "text"
            conversation = [*conversation, HumanMessage(content="Your last reply could not be read:\n- " + "\n- ".join(errors)[:2000])]
        else:
            previous = json.dumps(parsed.model_dump(mode="json")) if parsed is not None else _text_of(getattr(raw, "content", ""))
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
