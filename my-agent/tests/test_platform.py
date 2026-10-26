"""Milestone 1: broker, chat model factory, storage adapters and the scripted model, against a mocked broker."""

import json
import uuid

import httpx
import pytest
from pydantic import BaseModel

from app.broker import (
    BrokerClient,
    BrokerError,
    IncompleteResponse,
    check_bootstrap,
)
from app.config import load_settings
from app.fixture_model import Script, ScriptedChatModel, ScriptError, purpose
from app.store.base import StorageError, StorageFull
from app.store.broker_store import BrokerStore
from app.store.sqlite_store import SqliteStore

DEV = {"WORKSHOP_DEVELOPMENT_URL": "https://gw.test/api/development", "WORKSHOP_DEVELOPMENT_TOKEN": "dev-token"}
HOSTED = {"WORKSHOP_BROKER_URL": "https://broker.test", "WORKSHOP_RUN_TOKEN": "run-token", "WORKSHOP_RUN_ID": "run-1"}


def boot_body(**overrides):
    body = {
        "mode": "development",
        "simulated": False,
        "contractVersion": "workshop.app.v1",
        "inference": {"selection": {"modelId": "deepseek/deepseek-v4.1-flash", "profileId": "deepseek-auto"}},
        "storage": {"schema": "chat.v1", "visitorBytes": 1048576},
    }
    body.update(overrides)
    return body


def completion(finish="stop", content="Hello", tool_calls=None, refusal=None):
    message = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    if refusal:
        message["refusal"] = refusal
    return {
        "id": "c1", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


class FakeBroker:
    """Records every request and answers bootstrap, completions and storage."""

    def __init__(self, boot=None, completions=None):
        self.requests: list[httpx.Request] = []
        self.boot = boot or boot_body()
        self.completions = list(completions or [])
        self.objects: dict[str, dict] = {}
        self.conflict_once: dict[str, dict] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/v1/bootstrap"):
            return httpx.Response(200, json=self.boot)
        if path.endswith("/v1/llm/chat/completions"):
            body = self.completions.pop(0) if self.completions else completion()
            if isinstance(body, httpx.Response):
                return body
            return httpx.Response(200, json=body)
        if "/v1/storage/objects/" in path:
            key = path.rsplit("/", 1)[1]
            if request.method == "GET":
                if key not in self.objects:
                    return httpx.Response(404, json={"error": {"message": "not found"}})
                return httpx.Response(200, json={"object": {"key": key, **self.objects[key]}})
            if request.method == "PUT":
                if key in self.conflict_once:
                    # Another writer lands first, then this write gets 412.
                    self.objects[key] = self.conflict_once.pop(key)
                    return httpx.Response(412, json={"error": {"message": "precondition failed"}})
                current = self.objects.get(key)
                if request.headers.get("If-None-Match") == "*" and current:
                    return httpx.Response(412, json={"error": {"message": "exists"}})
                if "If-Match" in request.headers and (not current or request.headers["If-Match"] != current["etag"]):
                    return httpx.Response(412, json={"error": {"message": "stale"}})
                payload = json.loads(request.content)
                etag = str(uuid.uuid4())
                self.objects[key] = {"schema": payload["schema"], "value": payload["value"], "etag": etag}
                return httpx.Response(200, json={"object": {"key": key, **self.objects[key]}})
        return httpx.Response(404, json={"error": {"message": "unknown"}})

    def model_requests(self):
        return [r for r in self.requests if r.url.path.endswith("/chat/completions")]


def client(env=DEV, broker=None):
    broker = broker or FakeBroker()
    return BrokerClient(load_settings(env), transport=httpx.MockTransport(broker)), broker


# Bootstrap


def test_bootstrap_accepts_matching_run():
    c, broker = client()
    boot = c.bootstrap()
    assert (boot.model_id, boot.profile_id, boot.storage_schema, boot.visitor_bytes) == (
        "deepseek/deepseek-v4.1-flash", "deepseek-auto", "chat.v1", 1048576,
    )
    request = broker.requests[0]
    assert request.headers["Authorization"] == "Bearer dev-token"
    assert request.headers["X-Workshop-Contract-Version"] == "workshop.app.v1"
    assert request.headers["Content-Type"] == "application/json"


@pytest.mark.parametrize(
    "env, overrides, message",
    [
        (DEV, {"mode": "hosted"}, "mode"),
        (DEV, {"simulated": True}, "simulated"),
        (DEV, {"contractVersion": "workshop.app.v0"}, "contract"),
        (HOSTED, {"mode": "hosted", "runId": "someone-else"}, "run id"),
    ],
)
def test_bootstrap_rejects_each_mismatch(env, overrides, message):
    c, broker = client(env, FakeBroker(boot=boot_body(**overrides)))
    with pytest.raises(BrokerError, match=message):
        c.bootstrap()
    assert not broker.model_requests()


def test_hosted_bootstrap_with_matching_run_id():
    settings = load_settings(HOSTED)
    boot = check_bootstrap(boot_body(mode="hosted", runId="run-1"), settings)
    assert boot.mode == "hosted"


# Chat model factory


def _profiles(max_output):
    return {"selection": {"modelId": "deepseek/deepseek-v4.1-flash", "profileId": "deepseek-auto"},
            "profiles": [{"id": "glm-auto", "modelId": "z-ai/glm-5.3-flash", "maxOutputTokens": 999},
                         {"id": "deepseek-auto", "modelId": "deepseek/deepseek-v4.1-flash", "maxOutputTokens": max_output}]}


def test_output_cap_is_raised_but_never_above_the_advertised_capacity():
    c, broker = client(broker=FakeBroker(boot=boot_body(inference=_profiles(32768))))
    c.chat_model().invoke("hi")
    assert json.loads(broker.model_requests()[0].content)["max_completion_tokens"] == 16384
    c, broker = client(broker=FakeBroker(boot=boot_body(inference=_profiles(8000))))
    c.chat_model().invoke("hi")
    assert json.loads(broker.model_requests()[0].content)["max_completion_tokens"] == 8000


def test_output_cap_stays_at_4096_when_nothing_is_advertised():
    c, broker = client()
    c.chat_model().invoke("hi")
    assert json.loads(broker.model_requests()[0].content)["max_completion_tokens"] == 4096


def test_model_requests_carry_fresh_operation_ids_and_profile():
    c, broker = client()
    model = c.chat_model()
    assert model.invoke("hi").content == "Hello"
    model.invoke("again")
    first, second = broker.model_requests()
    for request in (first, second):
        assert request.url.path == "/api/development/v1/llm/chat/completions"
        assert request.headers["X-Workshop-Attempt-Limit"] == "1"
        assert request.headers["X-Workshop-Expected-Profile"] == "deepseek-auto"
        assert request.headers["X-Workshop-Contract-Version"] == "workshop.app.v1"
        assert request.headers["Authorization"] == "Bearer dev-token"
        uuid.UUID(request.headers["X-Workshop-Operation-ID"])
        assert json.loads(request.content)["model"] == "deepseek/deepseek-v4.1-flash"
    assert first.headers["X-Workshop-Operation-ID"] != second.headers["X-Workshop-Operation-ID"]


@pytest.mark.parametrize(
    "body",
    [
        completion(finish="length"),
        completion(finish="content_filter"),
        completion(finish="tool_calls", tool_calls=[]),
        completion(
            finish="stop",
            tool_calls=[{"id": "t", "type": "function", "function": {"name": "x", "arguments": "{}"}}],
        ),
        completion(refusal="I can't help with that."),
    ],
)
def test_incomplete_responses_fail_without_retry(body):
    c, broker = client(broker=FakeBroker(completions=[body]))
    with pytest.raises(IncompleteResponse):
        c.chat_model().invoke("hi")
    assert len(broker.model_requests()) == 1


def test_broker_error_is_not_retried():
    error = httpx.Response(503, json={"error": {"message": "busy"}})
    c, broker = client(broker=FakeBroker(completions=[error]))
    with pytest.raises(Exception):
        c.chat_model().invoke("hi")
    assert len(broker.model_requests()) == 1


def test_structured_output_uses_function_calling():
    class Answer(BaseModel):
        text: str

    call = {"id": "t1", "type": "function", "function": {"name": "Answer", "arguments": '{"text": "ok"}'}}
    c, broker = client(broker=FakeBroker(completions=[completion(finish="tool_calls", content=None, tool_calls=[call])]))
    result = c.chat_model().with_structured_output(Answer, method="function_calling").invoke("hi")
    assert result == Answer(text="ok")
    sent = json.loads(broker.model_requests()[0].content)
    assert sent["tools"][0]["function"]["name"] == "Answer"
    assert "response_format" not in sent


# Broker storage


def broker_store(broker, limit=1048576, schema="chat.v1"):
    c, _ = client(broker=broker)
    return BrokerStore(c.http, schema=schema, limit_bytes=limit)


def test_storage_create_then_update():
    broker = FakeBroker()
    store = broker_store(broker)
    assert store.load("learner") is None
    store.update("learner", lambda v: {"projects": []})
    puts = [r for r in broker.requests if r.method == "PUT"]
    assert puts[0].headers["If-None-Match"] == "*"
    assert json.loads(puts[0].content) == {"schema": "chat.v1", "value": {"projects": []}}
    store.update("learner", lambda v: {**v, "projects": ["p1"]})
    puts = [r for r in broker.requests if r.method == "PUT"]
    assert "If-Match" in puts[1].headers
    assert store.load("learner") == {"projects": ["p1"]}


def test_storage_412_reloads_and_reapplies():
    broker = FakeBroker()
    store = broker_store(broker)
    store.update("learner", lambda v: {"count": 1, "notes": []})
    broker.conflict_once["learner"] = {"schema": "chat.v1", "value": {"count": 5, "notes": ["theirs"]}, "etag": "other"}
    result = store.update("learner", lambda v: {**v, "notes": v["notes"] + ["mine"]})
    assert result == {"count": 5, "notes": ["theirs", "mine"]}
    assert store.load("learner") == {"count": 5, "notes": ["theirs", "mine"]}


def test_storage_refuses_writes_over_the_visitor_limit():
    broker = FakeBroker()
    store = broker_store(broker, limit=200)
    store.update("learner", lambda v: {"a": "x" * 50})
    with pytest.raises(StorageFull):
        store.update("project-1", lambda v: {"b": "y" * 200})
    assert "project-1" not in broker.objects
    assert broker.objects["learner"]["value"] == {"a": "x" * 50}


def test_storage_schema_must_match_manifest():
    with pytest.raises(StorageError, match="schema"):
        broker_store(FakeBroker(), schema="other.v1")


# SQLite storage


def test_sqlite_store_round_trip_and_limit(tmp_path):
    store = SqliteStore(tmp_path / "records.sqlite", limit_bytes=100)
    assert store.load("learner") is None
    store.update("learner", lambda v: {"n": 1})
    store.update("learner", lambda v: {"n": v["n"] + 1})
    assert store.load("learner") == {"n": 2}
    with pytest.raises(StorageFull):
        store.save("project-1", {"big": "z" * 200})
    assert store.load("project-1") is None


# Scripted fixture model


def test_scripted_model_replays_without_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("fixture mode made a network request")

    monkeypatch.setattr(httpx.Client, "send", forbidden)

    class Answer(BaseModel):
        text: str

    script = Script({
        "scenario": "unit",
        "replies": {
            "chat": [{"content": "First"}, {"content": "Second"}],
            "search": [{"tool_calls": [{"name": "search_books", "args": {"query": "rl"}}]}],
            "answer": [{"structured": {"text": "done"}}],
        },
    })
    model = ScriptedChatModel(script=script)
    with purpose("chat"):
        first = model.invoke("hi")
        assert model.invoke("hi").content == "Second"
    assert first.content == "First" and first.response_metadata["scripted"] is True
    assert first.response_metadata["label"] == "Scripted fixture"

    def search_books(query: str) -> str:
        """Search books."""
        return query

    with purpose("search"):
        message = model.bind_tools([search_books]).invoke("find")
    assert message.tool_calls[0]["name"] == "search_books"
    with purpose("answer"):
        assert model.with_structured_output(Answer, method="function_calling").invoke("x") == Answer(text="done")
    with purpose("chat"), pytest.raises(ScriptError, match="ran out"):
        model.invoke("third")


def test_storage_waits_out_a_busy_proxy_and_then_reads(monkeypatch):
    from app.store import broker_store
    from app.store.broker_store import BrokerStore
    waits, calls = [], []
    monkeypatch.setattr(broker_store.time, "sleep", waits.append)
    busy = {"error": {"message": "Sandbox proxy concurrency is exhausted."}}

    def handler(request):
        calls.append(request.method)
        if len(calls) < 3:
            return httpx.Response(503, json=busy)
        return httpx.Response(200, json={"object": {"key": "learner", "schema": "chat.v1", "value": {"a": 1}, "etag": "e1"}})

    store = BrokerStore(httpx.Client(base_url="https://b", transport=httpx.MockTransport(handler)), schema="chat.v1", limit_bytes=None)
    assert store.load("learner") == {"a": 1}
    assert calls == ["GET", "GET", "GET"] and waits == [0.5, 1]


def test_storage_gives_up_on_a_proxy_that_stays_busy_and_never_retries_real_errors(monkeypatch):
    from app.store import broker_store
    from app.store.base import StorageError
    from app.store.broker_store import BUSY_WAITS, BrokerStore
    monkeypatch.setattr(broker_store.time, "sleep", lambda _s: None)
    for status, message, tries in [(429, "Too many requests", len(BUSY_WAITS) + 1), (500, "Broken", 1)]:
        calls = []
        def handler(request, status=status, message=message):
            calls.append(1)
            return httpx.Response(status, json={"error": {"message": message}})
        store = BrokerStore(httpx.Client(base_url="https://b", transport=httpx.MockTransport(handler)), schema="chat.v1", limit_bytes=None)
        with pytest.raises(StorageError):
            store.load("learner")
        assert len(calls) == tries
