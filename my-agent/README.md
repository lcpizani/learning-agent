## Learning Agent

Turn "I want to learn X" into a researched plan, then stay on track with
check-ins, mastery checks and updates until you feel confident. A planner
agent proposes, an internal reviewer checks, and the learner decides.

Python 3.12, LangGraph and FastAPI, with a static dashboard. The design and
build spec live in the "My Agent: Design Doc" Claude Doc.

### Run it for free (scripted fixture)

Install [uv](https://docs.astral.sh/uv/), then from this folder:

```sh
uv sync
LEARNING_AGENT_MODE=fixture uv run --locked python -m app.main
```

Open `http://localhost:8080`. Fixture mode replays scripted model replies
and recorded source responses. It makes no model or network calls and is
labeled **Scripted fixture** in the header.

### Run with real models (development gateway, spends allowance)

In the class app store, open **Account → Local development token**, choose
funding, a model and a session ceiling, and create a token. Copy
`.env.example` to `.env` and fill in the gateway URL and token. Never commit
or share `.env`.

```sh
uv run --locked --env-file .env python -m app.main
```

### Test

```sh
uv run --locked python -m pytest
```

All tests run in fixture mode with no network and no spending.

### Package

`package-files.json` lists everything that goes in the upload ZIP;
`scripts/package.py` refuses anything undeclared and leaves out `.env`,
local data, caches, tests and fixtures. With your claimed address as the
manifest `slug`:

```sh
uv run --locked python scripts/package.py build --slug <address> --output ../learning-agent.zip
```

Montserrat is used under the SIL Open Font License (`static/fonts/OFL.txt`).
