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
    # The learner sees the kind of failure; the details go to the trace and the console.
    assert result["error"] == "I couldn't check your topic (the AI model's reply couldn't be read). Try again."
    assert "still invalid after one correction" in service.trace.since(0, None)[-1]["error"]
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


DECLINE = {"in_scope": False, "reason": "Politics", "message": "That's outside what I cover for now."}


def scope_call(arguments):
    return completion(finish="tool_calls", content=None,
                      tool_calls=[{"id": "t1", "type": "function", "function": {"name": "ScopeDecision", "arguments": arguments}}])


def run_scope(tmp_path, completions):
    broker = FakeBroker(boot=boot_body(), completions=completions)
    settings = load_settings({"WORKSHOP_DEVELOPMENT_URL": "https://gw.test/api/development",
                              "WORKSHOP_DEVELOPMENT_TOKEN": "dev-token", "LOCAL_DATA_DIR": str(tmp_path)})
    service = LearningService(settings, SqliteStore(tmp_path / "records.sqlite"),
                              broker=BrokerClient(settings, transport=httpx.MockTransport(broker)))
    result = TestClient(create_app(settings, service)).post("/api/projects", json={"message": "Teach me about the government of Iran"}).json()
    return result, [json.loads(r.content) for r in broker.model_requests()]


def test_prose_instead_of_a_tool_call_is_corrected_as_plain_json(tmp_path):
    result, requests = run_scope(tmp_path, [completion(content="Welcome! Happy to be your guide."),
                                            completion(content=json.dumps(DECLINE))])
    assert result["declined"] is True
    assert "tools" in requests[0] and "tools" not in requests[1]
    assert "JSON Schema" in requests[1]["messages"][0]["content"]
    assert "Welcome!" not in json.dumps(requests[1]["messages"])  # a garbled reply is not quoted back


def test_a_tool_call_with_leaked_model_markup_is_corrected_as_plain_json(tmp_path):
    # The shape a model produced in the hosted app: its own <|"|> quote markup inside the arguments.
    leaked = json.dumps({"in_scope": False, "reason": 'Politics<|"|>', "message": 'note:<|"|>outside'})
    result, requests = run_scope(tmp_path, [scope_call(leaked), completion(content=json.dumps(DECLINE))])
    assert result["declined"] is True and result["message"] == DECLINE["message"]
    assert "tools" not in requests[1]


def test_leaked_quote_markup_in_text_still_parses(tmp_path):
    text = '{<|"|>in_scope<|"|>: false, <|"|>reason<|"|>: <|"|>Politics<|"|>, <|"|>message<|"|>: <|"|>No.<|"|>}'
    result, _ = run_scope(tmp_path, [completion(content=text)])
    assert result["declined"] is True and result["message"] == "No."


def test_values_in_an_extra_pair_of_quotes_are_fixed_without_a_second_request(tmp_path):
    # What DeepSeek sent: values wrapped in an extra pair of quotes. A format slip costs no correction.
    quoted = json.dumps({key: f'"{value}"' if isinstance(value, str) else '"false"' for key, value in DECLINE.items()})
    result, requests = run_scope(tmp_path, [scope_call(quoted)])
    assert result == {"declined": True, "message": DECLINE["message"], "project_id": None}
    assert len(requests) == 1


def test_a_call_that_does_not_match_the_schema_is_corrected_as_plain_json(tmp_path):
    # A content mistake, not a format slip: nothing in code can say what "maybe" means.
    unsure = json.dumps({**DECLINE, "in_scope": "maybe"})
    result, requests = run_scope(tmp_path, [scope_call(unsure), completion(content=json.dumps(DECLINE))])
    assert result["declined"] is True
    assert "tools" not in requests[1]
    correction = requests[1]["messages"][-1]["content"]
    assert "in_scope: Input should be a valid boolean" in correction and "errors.pydantic.dev" not in correction


def test_tool_arguments_with_a_trailing_comma_are_read_without_a_second_request(tmp_path):
    result, requests = run_scope(tmp_path, [scope_call(json.dumps(DECLINE)[:-1] + ",}")])
    assert result["declined"] is True and len(requests) == 1


def test_a_reply_that_fails_the_callers_own_checks_is_corrected_as_a_tool_call():
    from app.graphs.common import call_structured
    from app.schemas import ScopeDecision
    from tests.graph_helpers import runtime
    first, second = {**DECLINE, "message": "Too short"}, DECLINE
    rt, model, _ = runtime({"scenario": "checks", "replies": {"x": [{"structured": first}, {"structured": second}]}})
    result = call_structured(rt, project_id="p", role="planner", purpose="x", skills=[], context="", messages=[],
                             schema=ScopeDecision, validate=lambda d: ["Say more."] if d.message == "Too short" else [])
    assert result.message == DECLINE["message"]
    assert [e.get("mode") for e in rt.trace.since(0) if e["kind"] == "model_response"] == ["tool", "tool"]


def test_a_route_without_forced_tool_choice_falls_back_to_auto(tmp_path):
    from app.graphs import common
    common._FORCING_REFUSED.clear()
    # What OpenRouter returned for Claude Haiku through the gateway.
    refusal = httpx.Response(404, json={"error": {"code": "UPSTREAM_UNCERTAIN", "message":
        "OpenRouter rejected the request (HTTP 404): No endpoints found that support the provided 'tool_choice' value."}})
    result, requests = run_scope(tmp_path, [refusal, scope_call(json.dumps(DECLINE))])
    assert result["declined"] is True
    assert [r["tool_choice"] for r in requests] == ["required", "auto"]
    common._FORCING_REFUSED.clear()


def test_elm_pipe_operator_is_not_mistaken_for_leaked_tokens(tmp_path):
    elm = {**DECLINE, "message": "In Elm, f <| x applies f to x."}
    result, requests = run_scope(tmp_path, [scope_call(json.dumps(elm))])
    assert result["message"] == elm["message"] and len(requests) == 1


def test_text_json_is_found_among_braces_reasoning_and_trailing_notes():
    from app.graphs.common import _json_in_text, _text_of
    body = json.dumps(DECLINE)
    assert _json_in_text("Thinking: the {schema} needs fields.\n" + body) == DECLINE
    assert _json_in_text(body + "\nNote: I used {braces}.") == DECLINE
    assert _json_in_text("<think>maybe {\"in_scope\": true}</think>" + body) == DECLINE
    assert _text_of([{"type": "reasoning", "text": "{}"}, {"type": "text", "text": body}]) == body


def test_a_route_without_any_tools_gets_the_same_request_as_plain_json(tmp_path):
    from app.graphs import common
    common._FORCING_REFUSED.clear(); common._NO_TOOLS.clear()
    no_tools = lambda: httpx.Response(404, json={"error": {"message": "No endpoints found that support tool use."}})
    result, requests = run_scope(tmp_path, [no_tools(), no_tools(), completion(content=json.dumps(DECLINE))])
    assert result["declined"] is True
    assert ["tools" in r for r in requests] == [True, True, False]
    assert len(common._NO_TOOLS) == 1
    common._FORCING_REFUSED.clear(); common._NO_TOOLS.clear()
