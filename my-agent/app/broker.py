"""Workshop broker: bootstrap, chat model factory and storage transport.

Every request carries the bearer token and the contract version. Every model
request also carries a fresh operation id, the bootstrap profile and an
attempt limit of 1: the broker owns retries, so nothing here retries.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx
from langchain_openai import ChatOpenAI

from app.config import Mode, Settings

CONTRACT_VERSION = "workshop.app.v1"
STORAGE_SCHEMA = "chat.v1"
# A plan draft has used up to ~4,000 output tokens, and reasoning tokens count toward
# the cap too, so 4,096 cut drafts off. Every profile advertises 32,768; 16,384 leaves
# room without reserving the full capacity on each request.
OUTPUT_TOKENS = 16384
FALLBACK_OUTPUT_TOKENS = 4096  # the original policy, for a broker that advertises no capacity
BROKER_TIMEOUT = httpx.Timeout(90.0, connect=15.0)


class BrokerError(RuntimeError):
    """The broker refused or the run does not match this runtime."""


class IncompleteResponse(BrokerError):
    """The model did not complete its response; it is never retried silently."""


@dataclass(frozen=True)
class Bootstrap:
    mode: str
    model_id: str
    profile_id: str
    storage_schema: str | None
    visitor_bytes: int | None
    max_output_tokens: int | None = None  # the selected profile's advertised capacity


def base_headers(settings: Settings) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.token}",
        "Content-Type": "application/json",
        "X-Workshop-Contract-Version": CONTRACT_VERSION,
    }


def redact(text: str, settings: Settings) -> str:
    return text.replace(settings.token, "[redacted]") if settings.token else text


def error_message(response: httpx.Response) -> str:
    try:
        return str(response.json()["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return f"HTTP {response.status_code}"


class BrokerClient:
    """Bootstrap and storage requests to the hosted broker or development gateway."""

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        if settings.mode is Mode.FIXTURE or not settings.base_url:
            raise BrokerError("The broker is not used in fixture mode.")
        self.settings = settings
        self.transport = transport
        self.http = httpx.Client(
            base_url=settings.base_url,
            headers=base_headers(settings),
            timeout=BROKER_TIMEOUT,
            transport=transport,
        )
        self._bootstrap: Bootstrap | None = None

    def bootstrap(self) -> Bootstrap:
        if self._bootstrap is None:
            response = self.http.get("/v1/bootstrap")
            if response.status_code != 200:
                raise BrokerError(redact(f"Bootstrap failed: {error_message(response)}", self.settings))
            self._bootstrap = check_bootstrap(response.json(), self.settings)
        return self._bootstrap

    def chat_model(self, *, max_tokens: int = OUTPUT_TOKENS) -> ChatOpenAI:
        boot = self.bootstrap()
        return make_chat_model(self.settings, boot, transport=self.transport, max_tokens=output_tokens(boot, max_tokens))


def output_tokens(boot: Bootstrap, requested: int) -> int:
    """The output cap to request: never above what the broker advertises, 4,096 when it advertises nothing."""
    return min(requested, boot.max_output_tokens or FALLBACK_OUTPUT_TOKENS)


def check_bootstrap(body: dict[str, Any], settings: Settings) -> Bootstrap:
    """Reject the run unless bootstrap matches this runtime exactly."""
    expected = "hosted" if settings.mode is Mode.HOSTED else "development"
    try:
        if body["mode"] != expected:
            raise BrokerError(f"Bootstrap mode is {body['mode']!r}; this runtime expects {expected!r}.")
        if body["simulated"] is not False:
            raise BrokerError("Bootstrap reports a simulated run.")
        if body["contractVersion"] != CONTRACT_VERSION:
            raise BrokerError(f"Bootstrap contract is {body['contractVersion']!r}, not {CONTRACT_VERSION}.")
        if settings.mode is Mode.HOSTED and body.get("runId") != settings.run_id:
            raise BrokerError("Bootstrap run id does not match WORKSHOP_RUN_ID.")
        selection = body["inference"]["selection"]
        profile = next((p for p in body["inference"].get("profiles") or []
                        if p.get("id") == selection["profileId"] and p.get("modelId") == selection["modelId"]), {})
        advertised = profile.get("maxOutputTokens")
        storage = body.get("storage") or {}
        return Bootstrap(
            mode=body["mode"],
            model_id=selection["modelId"],
            profile_id=selection["profileId"],
            storage_schema=storage.get("schema"),
            visitor_bytes=storage.get("visitorBytes"),
            max_output_tokens=advertised if isinstance(advertised, int) and advertised > 0 else None,
        )
    except (KeyError, TypeError) as error:
        raise BrokerError(f"Bootstrap response is missing {error}.") from error


def check_completion(response: dict[str, Any]) -> None:
    """Fail honestly on any incomplete or refused completion."""
    choices = response.get("choices") or []
    if not choices:
        raise IncompleteResponse("The model returned no choices.")
    choice = choices[0]
    message = choice.get("message") or {}
    finish = choice.get("finish_reason")
    if finish not in ("stop", "tool_calls"):
        raise IncompleteResponse(f"The model did not complete its response (finish_reason={finish!r}).")
    if (finish == "tool_calls") != bool(message.get("tool_calls")):
        raise IncompleteResponse("The model's tool calls do not match its finish reason.")
    if message.get("refusal"):
        raise IncompleteResponse("The model refused the request.")


class BrokerChatOpenAI(ChatOpenAI):
    """ChatOpenAI that rejects incomplete broker responses before parsing them."""

    def _create_chat_result(self, response, generation_info=None):
        body = response if isinstance(response, dict) else response.model_dump(warnings=False)
        check_completion(body)
        return super()._create_chat_result(response, generation_info)


def make_chat_model(
    settings: Settings,
    boot: Bootstrap,
    *,
    transport: httpx.BaseTransport | None = None,
    max_tokens: int = FALLBACK_OUTPUT_TOKENS,
) -> ChatOpenAI:
    def fresh_operation(request: httpx.Request) -> None:
        # One model request = one operation; the hook runs once per request.
        request.headers["X-Workshop-Operation-ID"] = str(uuid4())

    http_client = httpx.Client(
        timeout=BROKER_TIMEOUT,
        transport=transport,
        event_hooks={"request": [fresh_operation]},
    )
    return BrokerChatOpenAI(
        base_url=f"{settings.base_url}/v1/llm",
        api_key=settings.token,
        model=boot.model_id,
        max_retries=0,
        max_tokens=max_tokens,
        streaming=False,
        default_headers={
            "X-Workshop-Contract-Version": CONTRACT_VERSION,
            "X-Workshop-Expected-Profile": boot.profile_id,
            "X-Workshop-Attempt-Limit": "1",
        },
        http_client=http_client,
    )
