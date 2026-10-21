## Why

Starting a new topic is hard: nobody says where to begin, what to skip, or whether you are falling behind, and a chatbot plan is one reply that never checks sources or follows up. The Learning Agent is the workshop portfolio project that fixes this. A planner agent researches real sources and proposes a plan, an internal reviewer checks it, and the learner decides. It must be on the class app store by 2026-10-27, 5 PM New York time, ahead of Demo Day on 2026-10-29.

The full spec is the Claude Doc "My Agent: Design Doc" (tabs "Learning Agent: Design Doc" and "Build plan"). This change implements v1 exactly as the Build plan describes, milestone by milestone.

## What Changes

- **BREAKING** for `my-agent/`: the older Node HN starter is replaced by a Python 3.12 service (only after the owner approves removing the Node files).
- A FastAPI app, managed with uv (`pyproject.toml`, committed `uv.lock`), that serves a static dashboard and runs two LangGraph agents: a planner and a reviewer.
- A platform layer: broker bootstrap with strict checks, a `ChatOpenAI` factory pointed at the workshop broker, SQLite and broker storage adapters, and a scripted fixture model.
- A deterministic domain core: Pydantic schemas, ten change operations, validation, immutable plan versions, approval-rule presets, lifecycle states, a clock with a day offset, a per-visit request budget and notifications.
- Eight read-only tools over OpenAlex, Open Library, Wikipedia, plan history and skills, with recorded fixtures.
- Markdown skills for every role, focus and the topic scope.
- Graphs: intake with a scope gate, plan build with a review loop of at most 2 rounds, check-in, mastery, radar, chat, journal and endings.
- A JSON API and a nine-view dashboard with a Next day button, a trace view and a Scripted fixture badge.
- Three modes: fixture (free, default for development and all tests), development gateway, and hosted.

## Capabilities

### New Capabilities
- `app-shell`: project layout, manifest, FastAPI app, `/healthz`, static serving, mode detection, packaging.
- `platform-adapters`: broker bootstrap, request headers, chat model factory, incomplete-response rejection, visitor storage, scripted fixture model.
- `plan-domain`: schemas, change operations, validation, versions and restore, approval rules, clock, budget, notifications.
- `source-tools`: the eight read-only tools, source cache writes, recorded fixtures and error observations.
- `agent-skills`: the Markdown skill files and how they are injected and loaded.
- `intake`: the scope gate and the one-question-per-turn intake interview.
- `plan-build-review`: research, draft, validation, the reviewer loop and the plan proposal.
- `dashboard-api`: the HTTP API and the dashboard views.
- `checkins`: day-after check-ins, the Next day trigger, rule-based auto-apply and the While you were away panel.
- `mastery-checks`: reviewer-written scripts, planner delivery, grading and revisit proposals.
- `journal-patterns`: session journal entries, learner patterns and What we've covered.
- `radar-and-lifecycle`: radar sweeps and the project lifecycle (silence, confident, radar only, archive, restart, extend, derive, multiple projects).
- `development-run`: the first paid end-to-end run through the development gateway, gated on owner approval.

### Modified Capabilities
None. `openspec/specs/` is empty.

## Impact

- Code: everything under `learning-agent/my-agent/` (new Python app; Node starter removed with approval).
- Dependencies: `langgraph`, `langchain-core`, `langchain-openai`, `langgraph-checkpoint-sqlite`, `pydantic` v2, `fastapi`, `uvicorn`, `httpx`, `pytest`.
- External systems: OpenAlex, Open Library and Wikipedia (free public APIs, recorded once into fixtures); the workshop broker and development gateway (paid, used only from milestone 12 with approval).
- Not in this change: Telegram or email, a real scheduler, videos, web search, a cross-project agent, a tutor, packaging and the hosted upload (only when the owner says so).
