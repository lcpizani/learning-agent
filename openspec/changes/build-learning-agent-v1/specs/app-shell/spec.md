## ADDED Requirements

### Requirement: Python app layout
The app SHALL live in `learning-agent/my-agent/` as one Python 3.12 service managed by uv, with `pyproject.toml`, a committed `uv.lock`, `workshop-app.json`, `.env.example`, `.gitignore`, `README.md`, `package.py`, and the `app/`, `skills/`, `static/`, `fixtures/` and `tests/` folders laid out as in the Build plan.

#### Scenario: Locked install
- **WHEN** `uv sync` runs in `my-agent/`
- **THEN** a `.venv` with Python 3.12 is created from `uv.lock` and `uv run --locked python -m pytest` can run

### Requirement: Platform manifest
`workshop-app.json` SHALL match the Build plan's manifest: schema `workshop.app.v1`, title "Learning Agent", runtime `python312` with build `python3.12 -m compileall -q app` and start `python3.12 -m app.main`, port 8080, health path `/healthz`, selectable inference fields copied from smallest-valid-app, `publicHttpsDomains` of `api.openalex.org`, `openlibrary.org` and `en.wikipedia.org`, `publicWeb` false, storage `visitorMiB` 1 with schema `chat.v1`, and no integrations.

#### Scenario: Manifest declares source domains
- **WHEN** the manifest is loaded
- **THEN** its network allowlist contains exactly the three source domains and no class services

### Requirement: Health check
`GET /healthz` SHALL return 200 without any model call or external request.

#### Scenario: Healthz in fixture mode
- **WHEN** the app runs with `LEARNING_AGENT_MODE=fixture` and `/healthz` is requested
- **THEN** it returns 200 and no outbound HTTP request is made

### Requirement: Listener and static files
The app SHALL listen on `0.0.0.0:$PORT` (default 8080) and serve the static dashboard from `static/`.

#### Scenario: Root page
- **WHEN** `GET /` is requested
- **THEN** the dashboard HTML is returned

### Requirement: Mode detection
`config.py` SHALL select fixture mode when `LEARNING_AGENT_MODE=fixture`, development mode when `WORKSHOP_DEVELOPMENT_URL` is set, and hosted mode when `WORKSHOP_BROKER_URL` is set, and SHALL refuse fixture and development modes when hosted variables are present.

#### Scenario: Fixture refused when hosted
- **WHEN** `LEARNING_AGENT_MODE=fixture` and `WORKSHOP_BROKER_URL` are both set
- **THEN** startup fails with a clear error

### Requirement: Environment template
`.env.example` SHALL list `LEARNING_AGENT_MODE`, `WORKSHOP_DEVELOPMENT_URL`, `WORKSHOP_DEVELOPMENT_TOKEN`, `OPENALEX_MAILTO`, `LOCAL_DATA_DIR` and `MAX_MODEL_REQUESTS_PER_VISIT`, all with empty values; `.env` and local data SHALL be gitignored.

#### Scenario: Empty template
- **WHEN** `.env.example` is read
- **THEN** every variable has an empty value

### Requirement: Packaging
Packaging SHALL use the starter's framework: `package-files.json` declares every root file and directory in the ZIP, and `scripts/package.py` SHALL refuse undeclared root entries, a `--slug` that differs from the manifest, a `pyproject.toml`/`uv.lock` mismatch, and a `.env.example` with credential values, and SHALL write a ZIP containing no `.env` file, local data, `.venv`, cache or database file.

#### Scenario: Clean ZIP
- **WHEN** `uv run --locked python scripts/package.py build --slug learning-agent --output ../learning-agent.zip` runs with a `.env` and local data present
- **THEN** the ZIP is written, matches the declared inventory, and contains neither

#### Scenario: Undeclared root file
- **WHEN** a new file is added at the app root without declaring it
- **THEN** packaging fails naming that file
