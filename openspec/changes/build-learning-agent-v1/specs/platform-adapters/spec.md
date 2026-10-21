## ADDED Requirements

### Requirement: Bootstrap checks
The broker client SHALL call `GET {base}/v1/bootstrap` and reject the run unless `mode` is the expected `hosted` or `development`, `simulated` is false, `contractVersion` is `workshop.app.v1`, and, when hosted, `runId` equals `WORKSHOP_RUN_ID`. It SHALL read `inference.selection.modelId`, `inference.selection.profileId`, `storage.schema` and `storage.visitorBytes`.

#### Scenario: Each mismatch rejected
- **WHEN** a mocked bootstrap returns a wrong mode, `simulated: true`, a wrong contract version, or a wrong run id
- **THEN** each case is rejected with an error and no model request is made

### Requirement: Request headers
Every broker request SHALL carry `Authorization: Bearer <token>`, `Content-Type: application/json` and `X-Workshop-Contract-Version: workshop.app.v1`. Every model request SHALL also carry a fresh UUID in `X-Workshop-Operation-ID`, the bootstrap profile in `X-Workshop-Expected-Profile`, and `X-Workshop-Attempt-Limit: 1`.

#### Scenario: Fresh operation id
- **WHEN** two model requests are sent through the chat model factory to a mocked broker
- **THEN** each has a different operation id, attempt limit 1 and the bootstrap profile

### Requirement: Chat model factory
The factory SHALL build `ChatOpenAI(base_url=f"{base}/v1/llm", api_key=token, model=modelId, max_retries=0)` with the default headers, and structured outputs SHALL use `method="function_calling"`.

#### Scenario: Broker owns retries
- **WHEN** the mocked broker returns an error
- **THEN** the factory's model makes exactly one request and raises

### Requirement: Incomplete responses rejected
A model response SHALL fail honestly when its `finish_reason` is not `stop` or `tool_calls`, when tool calls and the finish reason disagree, or when it carries a refusal.

#### Scenario: Length cut-off
- **WHEN** the mocked broker returns `finish_reason: length`
- **THEN** the request fails with an error and is not retried

### Requirement: Visitor storage
The broker storage adapter SHALL read `GET {base}/v1/storage/objects/{key}` (404 means absent) and write with `PUT` and body `{"schema": "chat.v1", "value": ...}`, using `If-None-Match: *` to create and `If-Match: <etag>` to update. On 412 it SHALL reload, reapply the change to the fresh value and write again. It SHALL check that bootstrap's storage schema matches the manifest and that the total stays under `storage.visitorBytes`. Keys are `learner` and `project-<id>`. The SQLite adapter SHALL provide the same interface under `LOCAL_DATA_DIR`.

#### Scenario: 412 reload
- **WHEN** a mocked broker answers the first update with 412 and a newer value
- **THEN** the adapter reloads, reapplies the change to the newer value and writes it with the new etag

#### Scenario: Size limit
- **WHEN** a write would exceed `storage.visitorBytes`
- **THEN** the write is refused with an error and nothing is overwritten

### Requirement: Scripted fixture model
A fixture chat model SHALL replay scripted replies (text, tool calls and structured outputs) from `fixtures/` with no network access, and every fixture-mode reply SHALL be labeled scripted.

#### Scenario: Replay
- **WHEN** a graph runs in fixture mode with a named scenario
- **THEN** the fixture model returns that scenario's scripted messages in order and makes no network call
