"""Scripted chat model for fixture mode.

Replays scripted replies from fixtures/scripts/<scenario>.json with no network
access. Every reply is labeled scripted. Graph code calls it exactly like a
real chat model (bind_tools, with_structured_output), so the same graphs run in
all three modes.

A script maps a purpose (set by the caller for each model request, such as
"intake.profile" or "plan.review") to a list of replies used in order:

    {"content": "text"}                          a plain reply
    {"tool_calls": [{"name": ..., "args": {}}]}  tool requests
    {"structured": {...}}                        the forced structured-output tool's arguments

A reply may also choose by the learner's last message, which lets a scripted
check-in react to "yes" or "I missed it" in the browser:

    {"choose": [{"if_any": ["no", "missed"], "reply": {...}}, {"reply": {...}}]}

An option can also require values with "if_var", such as {"two_in_a_row": "yes"}.

and may name values the application provides for that request, such as
${session_id} or ${next_free_slot}.

When a purpose's replies run out, the last one repeats if the script lists the
purpose in "repeat_last", the sequence starts over if it is listed in "cycle"
(so a rebuilt plan replays the same scripted research), and otherwise the run
fails honestly.
"""

from __future__ import annotations

import contextvars
import json
import re
import threading
from datetime import date, timedelta
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import ConfigDict, Field, PrivateAttr

from app.config import APP_ROOT

SCRIPTS_DIR = APP_ROOT / "fixtures" / "scripts"
SCRIPTED_LABEL = "Scripted fixture"

_purpose: contextvars.ContextVar[str | None] = contextvars.ContextVar("script_purpose", default=None)
_variables: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar("script_variables", default={})


class ScriptError(RuntimeError):
    """The script has no reply for this request."""


@contextmanager
def purpose(name: str) -> Iterator[None]:
    """Name the purpose of the model requests made inside this block."""
    token = _purpose.set(name)
    try:
        yield
    finally:
        _purpose.reset(token)


@contextmanager
def variables(**values: object) -> Iterator[None]:
    """Values a scripted reply may name as ${key}; real models never see them."""
    token = _variables.set({**_variables.get(), **{k: str(v) for k, v in values.items()}})
    try:
        yield
    finally:
        _variables.reset(token)


VARIABLE = re.compile(r"\$\{([a-z_]+)\}")


def fill_variables(value: Any, values: dict[str, str]) -> Any:
    if isinstance(value, str):
        return VARIABLE.sub(lambda m: values.get(m.group(1), m.group(0)), value)
    if isinstance(value, list):
        return [fill_variables(v, values) for v in value]
    if isinstance(value, dict):
        return {k: fill_variables(v, values) for k, v in value.items()}
    return value


def choose(reply: dict[str, Any], messages: list[BaseMessage]) -> dict[str, Any]:
    if "choose" not in reply:
        return reply
    values = _variables.get()
    # The learner's own words, when the application names them; otherwise the last human message.
    last = values.get("learner_message") or next((str(m.content) for m in reversed(messages) if m.type == "human"), "")
    last = last.lower()
    for option in reply["choose"]:
        words = option.get("if_any")
        wanted = option.get("if_var", {})
        if any(values.get(k) != v for k, v in wanted.items()):
            continue
        if words is None or any(re.search(rf"\b{re.escape(w.lower())}\b", last) for w in words):
            return option["reply"]
    raise ScriptError("No scripted option matched the learner's message.")


class Script:
    def __init__(self, data: dict[str, Any]):
        self.name: str = data["scenario"]
        self.match: list[str] = [m.lower() for m in data.get("match", [])]
        self.replies: dict[str, list[dict[str, Any]]] = data["replies"]
        self.repeat_last: set[str] = set(data.get("repeat_last", []))
        self.cycle: set[str] = set(data.get("cycle", []))
        self._cursor: dict[str, int] = {}
        self._lock = threading.Lock()

    @classmethod
    def load(cls, scenario: str, directory: Path = SCRIPTS_DIR) -> Script:
        path = directory / f"{scenario}.json"
        if not path.is_file():
            raise ScriptError(f"No scripted scenario named {scenario!r}.")
        return cls(json.loads(path.read_text()))

    def next(self, purpose_name: str) -> dict[str, Any]:
        with self._lock:
            replies = self.replies.get(purpose_name)
            if not replies:
                raise ScriptError(f"Scenario {self.name!r} has no scripted reply for {purpose_name!r}.")
            index = self._cursor.get(purpose_name, 0)
            if index >= len(replies) and purpose_name in self.cycle:
                index = 0
            elif index >= len(replies):
                if purpose_name not in self.repeat_last:
                    raise ScriptError(
                        f"Scenario {self.name!r} ran out of scripted replies for {purpose_name!r}."
                    )
                index = len(replies) - 1
            self._cursor[purpose_name] = index + 1
            return replies[index]

    def used(self, purpose_name: str) -> int:
        return self._cursor.get(purpose_name, 0)


def available_scenarios(directory: Path = SCRIPTS_DIR) -> list[Script]:
    return [Script.load(p.stem, directory) for p in sorted(directory.glob("*.json"))]


def scenario_for(text: str, default: str = "rl-happy-path", directory: Path = SCRIPTS_DIR) -> str:
    """Pick the scripted scenario whose match words appear in the learner's first message."""
    lowered = text.lower()
    best, best_len = default, 0
    for script in available_scenarios(directory):
        for word in script.match:
            if word in lowered and len(word) > best_len:
                best, best_len = script.name, len(word)
    return best


TEMPLATE = re.compile(r"\$\{(today|next_monday)([+-]\d+)?\}")


def fill_dates(value: Any, today: date) -> Any:
    """Scripted replies name dates relative to the simulated today: ${today}, ${today+3}, ${next_monday}."""
    if isinstance(value, str):
        def replace(match: re.Match) -> str:
            base = today if match.group(1) == "today" else today + timedelta(days=(7 - today.weekday()) % 7 or 7)
            return (base + timedelta(days=int(match.group(2) or 0))).isoformat()

        return TEMPLATE.sub(replace, value)
    if isinstance(value, list):
        return [fill_dates(v, today) for v in value]
    if isinstance(value, dict):
        return {k: fill_dates(v, today) for k, v in value.items()}
    return value


class ScriptedChatModel(BaseChatModel):
    """A chat model that replays a Script. No network, no spending."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    script: Script = Field(exclude=True)
    today: Any = Field(default=None, exclude=True)  # a callable returning the simulated date
    _calls: int = PrivateAttr(default=0)
    _received: list = PrivateAttr(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted-fixture"

    @property
    def calls(self) -> int:
        return self._calls

    @property
    def received(self) -> list[tuple[str, list[BaseMessage]]]:
        """(purpose, messages) for every request, so tests can see exactly what each call was given."""
        return self._received

    def bind_tools(self, tools: Sequence[Any], *, tool_choice: Any = None, **kwargs: Any):
        formatted = [convert_to_openai_tool(tool) for tool in tools]
        return self.bind(tools=formatted, tool_choice=tool_choice, **kwargs)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        name = _purpose.get()
        if not name:
            raise ScriptError("A scripted model request was made without a purpose.")
        self._received.append((name, list(messages)))
        reply = choose(self.script.next(name), messages)
        reply = fill_variables(reply, _variables.get())
        if self.today is not None:
            reply = fill_dates(reply, self.today())
        self._calls += 1
        offered = [t["function"]["name"] for t in kwargs.get("tools") or []]
        tool_calls = []
        if "structured" in reply and not offered:
            # Asked for plain JSON text (the fallback after a broken tool call): the same output, as text.
            reply = {key: value for key, value in reply.items() if key != "structured"} | {
                "content": json.dumps(reply["structured"])}
        if "structured" in reply:
            forced = kwargs.get("tool_choice")
            tool_name = _forced_name(forced) or (offered[0] if len(offered) == 1 else None)
            if not tool_name:
                raise ScriptError(f"{name}: a structured reply needs exactly one offered schema.")
            tool_calls.append({"name": tool_name, "args": reply["structured"]})
        for call in reply.get("tool_calls", []):
            if call["name"] not in offered:
                raise ScriptError(f"{name}: scripted tool {call['name']!r} was not offered.")
            tool_calls.append({"name": call["name"], "args": call.get("args", {})})
        message = AIMessage(
            content=reply.get("content", ""),
            tool_calls=[
                {"name": c["name"], "args": c["args"], "id": f"call_{self._calls}_{i}", "type": "tool_call"}
                for i, c in enumerate(tool_calls)
            ],
            response_metadata={
                "scripted": True,
                "label": SCRIPTED_LABEL,
                "scenario": self.script.name,
                "purpose": name,
                "finish_reason": "tool_calls" if tool_calls else "stop",
                "model_name": "scripted-fixture",
            },
        )
        return ChatResult(generations=[ChatGeneration(message=message)])


def _forced_name(tool_choice: Any) -> str | None:
    if isinstance(tool_choice, dict):
        return (tool_choice.get("function") or {}).get("name")
    if isinstance(tool_choice, str) and tool_choice not in {"any", "auto", "none", "required"}:
        return tool_choice
    return None
