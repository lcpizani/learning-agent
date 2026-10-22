## Learning Agent

Turn "I want to learn X" into a researched plan, then stay on track with
check-ins, mastery checks and updates until you feel confident. A planner
agent proposes, an internal reviewer checks, and the learner decides.

Python 3.12, LangGraph and FastAPI, with a static dashboard. The design and
build spec live in the "My Agent: Design Doc" Claude Doc; [docs/what-this-agent-is.md](docs/what-this-agent-is.md) explains the agent in one page.

### What it does

- **Intake:** a one-question-at-a-time interview, gated by the topic scope, that ends in a profile and proposed approval rules.
- **Plan build:** the planner searches and reads OpenAlex, Open Library and Wikipedia (at most 12 tool calls), drafts a plan, code validates it, and an internal reviewer checks it for up to 2 rounds. You accept, edit or reject it.
- **Proposals and versions:** every change is a proposal. Your approval rules (Ask me everything, Small stuff is fine, Hands-off, or custom) decide what applies on its own. Every version is kept and can be restored.
- **Tracking:** a check-in the day after each session, a mastery check at the end of each module (written and graded by the reviewer, delivered by the planner), and a prompt when the plan ends.
- **Radar:** new papers on your modules at your cadence, at most 3 per sweep.
- **Lifecycle:** two weeks of silence pauses with one goodbye; returning or restarting proposes a catch-up; confident, radar only, archive, extend and derive.
- **Journal and patterns:** each chat session ends with a journal entry; patterns from check-ins and dismissals are shown and editable in Settings.
- **Trace:** every model request, tool call, review round, validation failure and rule decision. The only place the reviewer appears.

In v1, check-ins and the radar fire when you next visit. The **Next day** button advances a simulated clock one day and runs whatever is due, which is how the proactive parts are demonstrated.

### Run it for free (scripted fixture)

Install [uv](https://docs.astral.sh/uv/), then from this folder:

```sh
uv sync
LEARNING_AGENT_MODE=fixture uv run --locked python -m app.main
```

Open `http://localhost:8080`. Fixture mode replays scripted model replies
and recorded source responses. It makes no model or network calls and is
labeled **Scripted fixture** in the header.

Try "I want to learn reinforcement learning", answer the questions, accept
the plan, then press **Next day** until a check-in arrives. Answer "No, I
missed it" to see a proposal, or "Yes" to keep going until the first mastery
check. "Teach me about the government of Iran" shows the scope decline.

The scripts live in `fixtures/scripts/` (one per scenario, picked from your
first message). The source responses in `fixtures/sources/` were recorded
once from the live public APIs with `fixtures/record_sources.py` (free, no
model calls); `synthetic-injection.json` is the one made-up fixture, for the
hidden-instruction test case.

### Run with real models (development gateway, spends allowance)

In the class app store, open **Account → Local development token**, choose
funding, a model and a session ceiling, and create a token. Copy
`.env.example` to `.env` and fill in the gateway URL and token. Never commit
or share `.env`.

```sh
uv run --locked --env-file .env python -m app.main
```

### Logs

The server terminal prints one line per model call, tool call and failure,
with token counts. A failed structured call also shows what the model sent
back instead. Every event, with the full prompts, is appended to
`.local/data/logs/trace.jsonl` (private, never packaged). The Trace tab shows
the same events in the browser.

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
