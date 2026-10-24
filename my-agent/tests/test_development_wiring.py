"""Development mode wiring against a mocked gateway: bootstrap, model factory and a structured output.

No real gateway, model or source is contacted. This checks the path milestone 12 will use for real.
"""

import json

import httpx
from fastapi.testclient import TestClient

from app.broker import BrokerClient
from app.config import load_settings
from app.main import create_app
from app.service import LearningService
from app.store.sqlite_store import SqliteStore
from tests.test_platform import FakeBroker, boot_body, completion


def test_development_mode_runs_the_scope_gate_through_the_gateway(tmp_path):
    decline = {"in_scope": False, "reason": "Politics", "message": "That's outside what I cover for now. I'd suggest researching it on your own."}
    call = {"id": "t1", "type": "function", "function": {"name": "ScopeDecision", "arguments": json.dumps(decline)}}
    broker = FakeBroker(boot=boot_body(), completions=[completion(finish="tool_calls", content=None, tool_calls=[call])])
    settings = load_settings({"WORKSHOP_DEVELOPMENT_URL": "https://gw.test/api/development",
                              "WORKSHOP_DEVELOPMENT_TOKEN": "dev-token", "LOCAL_DATA_DIR": str(tmp_path)})
    service = LearningService(settings, SqliteStore(tmp_path / "records.sqlite"),
                              broker=BrokerClient(settings, transport=httpx.MockTransport(broker)))
    client = TestClient(create_app(settings, service))
    assert client.get("/api/state").json()["scripted"] is False
    result = client.post("/api/projects", json={"message": "Teach me about the government of Iran"}).json()
    assert result == {"declined": True, "message": decline["message"], "project_id": None}
    [request] = broker.model_requests()
    body = json.loads(request.content)
    assert body["model"] == "deepseek/deepseek-v4.1-flash" and body["tools"][0]["function"]["name"] == "ScopeDecision"
    assert body["tool_choice"] == "required"  # prose replies used to fail builds under "auto"
    assert "parallel_tool_calls" not in body
    assert "scope" in body["messages"][0]["content"].lower()
    assert request.headers["X-Workshop-Expected-Profile"] == "deepseek-auto"
    assert service.budget.used == 1


def test_a_refused_bootstrap_fails_the_run_without_crashing_the_page(tmp_path):
    refusal = {"error": {"message": "Development access requires its distinct member-bound capability"}}
    gateway = httpx.MockTransport(lambda request: httpx.Response(403, json=refusal))
    settings = load_settings({"WORKSHOP_DEVELOPMENT_URL": "https://gw.test/api/development",
                              "WORKSHOP_DEVELOPMENT_TOKEN": "not-a-token", "LOCAL_DATA_DIR": str(tmp_path)})
    service = LearningService(settings, SqliteStore(tmp_path / "records.sqlite"),
                              broker=BrokerClient(settings, transport=gateway))
    client = TestClient(create_app(settings, service), raise_server_exceptions=False)
    response = client.post("/api/projects", json={"message": "Teach me reinforcement learning"})
    assert response.status_code != 500
    assert "not-a-token" not in response.text
    assert client.get("/api/state").status_code == 200


def dev_service(tmp_path, completions, echo=None):
    broker = FakeBroker(boot=boot_body(), completions=completions)
    settings = load_settings({"WORKSHOP_DEVELOPMENT_URL": "https://gw.test/api/development",
                              "WORKSHOP_DEVELOPMENT_TOKEN": "dev-token", "LOCAL_DATA_DIR": str(tmp_path)})
    service = LearningService(settings, SqliteStore(tmp_path / "records.sqlite"),
                              broker=BrokerClient(settings, transport=httpx.MockTransport(broker)))
    if echo is not None:
        service.trace.echo = echo
    return service, TestClient(create_app(settings, service))


def test_json_written_as_text_is_accepted(tmp_path):
    decline = {"in_scope": False, "reason": "Politics", "message": "That's outside what I cover for now."}
    text = "Here is my decision:\n```json\n" + json.dumps(decline) + "\n```"
    service, client = dev_service(tmp_path, [completion(content=text)])
    result = client.post("/api/projects", json={"message": "Teach me about the government of Iran"}).json()
    assert result["declined"] is True and result["message"] == decline["message"]


def test_a_text_reply_is_logged_clearly(tmp_path):
    import io
    log = io.StringIO()
    texts = ["Sure, happy to help you learn that!", "Let's get started then."]
    service, client = dev_service(tmp_path, [completion(content=t) for t in texts], echo=log)
    result = client.post("/api/projects", json={"message": "Teach me reinforcement learning"}).json()
    assert "still invalid after one correction" in result["error"]
    printed = log.getvalue()
    assert "✗" in printed and "model replied with text instead: Sure, happy to help" in printed
    assert "the reply was plain text" in printed and "finish=stop" in printed and "1 in / 1 out tokens" in printed
    assert "dev-token" not in printed
    lines = (tmp_path / "logs" / "trace.jsonl").read_text().splitlines()
    responses = [json.loads(line) for line in lines if '"model_response"' in line]
    assert responses[0]["content"] == texts[0] and responses[0]["usage"] == {"input_tokens": 1, "output_tokens": 1}


def test_a_refused_forced_tool_falls_back_to_auto(tmp_path):
    from app.graphs import common
    common._FORCING_REFUSED.clear()
    decline = {"in_scope": False, "reason": "Politics", "message": "That's outside what I cover for now."}
    call = {"id": "t1", "type": "function", "function": {"name": "ScopeDecision", "arguments": json.dumps(decline)}}
    refusal = httpx.Response(400, json={"error": {"message": "Thinking may not be enabled when tool_choice forces tool use."}})
    broker = FakeBroker(boot=boot_body(), completions=[refusal, completion(finish="tool_calls", content=None, tool_calls=[call])])
    settings = load_settings({"WORKSHOP_DEVELOPMENT_URL": "https://gw.test/api/development",
                              "WORKSHOP_DEVELOPMENT_TOKEN": "dev-token", "LOCAL_DATA_DIR": str(tmp_path)})
    service = LearningService(settings, SqliteStore(tmp_path / "records.sqlite"),
                              broker=BrokerClient(settings, transport=httpx.MockTransport(broker)))
    client = TestClient(create_app(settings, service))
    result = client.post("/api/projects", json={"message": "Teach me about the government of Iran"}).json()
    assert result["declined"] is True and result["message"] == decline["message"]
    choices = [json.loads(r.content)["tool_choice"] for r in broker.model_requests()]
    assert choices == ["required", "auto"]
    assert service.budget.used == 1
    assert len(common._FORCING_REFUSED) == 1
    common._FORCING_REFUSED.clear()
