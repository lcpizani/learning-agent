# Learning Agent architecture

This document explains how the Learning Agent works inside: its parts, how a request moves through them, where the model is trusted and where code takes over, and how to extend it. It describes the code as of 2026-10-22. File references are relative to `my-agent/`.

For what the product does, read [what-this-agent-is.md](what-this-agent-is.md). For choices made on purpose, read [decisions.md](decisions.md).

## Contents

1. [Design principles](#1-design-principles)
2. [System overview](#2-system-overview)
3. [Run modes](#3-run-modes)
4. [Layers and modules](#4-layers-and-modules)
5. [The two agent roles](#5-the-two-agent-roles)
6. [Skills: the agents' instructions](#6-skills-the-agents-instructions)
7. [The shared agent runtime](#7-the-shared-agent-runtime)
8. [Source tools and the source cache](#8-source-tools-and-the-source-cache)
9. [Flows](#9-flows)
10. [The change pipeline](#10-the-change-pipeline)
11. [Time, triggers and the project lifecycle](#11-time-triggers-and-the-project-lifecycle)
12. [Data model](#12-data-model)
13. [Storage](#13-storage)
14. [The workshop broker and the model](#14-the-workshop-broker-and-the-model)
15. [Trace and logs](#15-trace-and-logs)
16. [HTTP API and dashboard](#16-http-api-and-dashboard)
17. [Safety and guardrails](#17-safety-and-guardrails)
18. [Testing and fixtures](#18-testing-and-fixtures)
19. [How to extend it](#19-how-to-extend-it)
20. [Known gaps](#20-known-gaps)

---

## 1. Design principles

Six rules shape the whole codebase. When you change something, keep them true.

1. **Models propose, code decides.** A model never writes the record. It returns a typed structured output (a draft plan, a change set, a verdict), and code in `app/domain/` validates it, applies it and stores it. If you find a model's words being acted on without a typed field, that is a bug.
2. **Every plan change goes through one path.** Check-ins, mastery checks, the radar, chat, extensions and catch-ups all build a list of operations and call `LearningService.route_change`. That path validates the change, reviews it when needed, checks the learner's approval rules, and then auto-applies it or creates a proposal.
3. **Nothing is lost.** Plan versions are never edited after they are written. Dismissing a proposal needs a reason. Archiving keeps the plan, its history and the journal. Restoring an old version creates a new version.
4. **Every source is real.** The planner may only cite items that a tool returned in this project (the source cache). Validation rejects anything else, and retracted papers are rejected outright.
5. **One voice for the learner.** The learner talks only to the planner. The reviewer works behind the scenes and never appears in the chat. Its work shows only in the developer trace.
6. **Fail honestly.** A failed model call, a missing source or a used-up allowance is reported to the learner in plain words. Prior work is kept, and a Retry button appears where it makes sense. Nothing retries silently.

## 2. System overview

```mermaid
flowchart LR
    subgraph Browser
        UI["Dashboard<br/>static/app.js"]
    end
    subgraph App["Learning Agent process (Python 3.12)"]
        API["FastAPI routes<br/>app/main.py"]
        SVC["LearningService<br/>app/service.py"]
        GR["Flows / graphs<br/>app/graphs/"]
        DOM["Domain rules<br/>app/domain/"]
        TOOLS["Source tools<br/>app/tools/"]
        TRACE["Trace<br/>app/trace.py"]
        STORE["Record store<br/>app/store/"]
    end
    subgraph External
        BROKER["Workshop broker or<br/>development gateway"]
        SRC["OpenAlex · Open Library ·<br/>Wikipedia · YouTube"]
    end
    UI -- "JSON over HTTP" --> API --> SVC
    SVC --> GR
    SVC --> DOM
    GR -- "model calls" --> BROKER
    GR --> TOOLS --> SRC
    SVC --> STORE
    STORE -. "hosted mode" .-> BROKER
    SVC --> TRACE
    GR --> TRACE
    UI -- "polls /api/trace" --> API
```

One process serves one learner (one hosted visitor). The service holds a single re-entrant lock, so operations run one at a time. Endpoints are plain `def`, so FastAPI runs them in worker threads. Graphs and model calls are synchronous.

## 3. Run modes

`app/config.py` picks the mode from environment variables. The same graphs and services run in all three modes; only the model, the sources and the storage change.

| | Fixture | Development | Hosted |
| --- | --- | --- | --- |
| Selected by | `LEARNING_AGENT_MODE=fixture` | `WORKSHOP_DEVELOPMENT_URL` (+ token) | `WORKSHOP_BROKER_URL`, `WORKSHOP_RUN_TOKEN`, `WORKSHOP_RUN_ID` |
| Model | `ScriptedChatModel` replaying `fixtures/scripts/*.json` | Real model through the class gateway | Real model through the hosted broker |
| Sources | Recorded responses in `fixtures/sources/*.json` | Live public APIs | Live public APIs |
| Records | SQLite `records.sqlite` | SQLite `records.sqlite` | Broker visitor storage |
| Graph checkpoints | SQLite `checkpoints.sqlite` | SQLite `checkpoints.sqlite` | In memory |
| Trace file | `logs/trace.jsonl` | `logs/trace.jsonl` | None (learner text stays out of platform logs) |
| Cost | Free | Spends the token's allowance | Spends the visitor's allowance |

Fixture and development modes are refused when any hosted variable is present, so a local setting can never change who pays in a hosted run.

Optional settings: `OPENALEX_MAILTO` (polite-pool contact for OpenAlex), `YOUTUBE_API_KEY` (turns on the video tools), `MAX_MODEL_REQUESTS_PER_VISIT` (default 60), `LOCAL_DATA_DIR` and `PORT`.

## 4. Layers and modules

```
app/
├── main.py            HTTP routes, /healthz, static files; builds the service on first use
├── service.py         LearningService: loads/saves records, runs flows, applies outputs, shapes the UI state
├── config.py          Mode detection and Settings
├── schemas.py         Every record entity and every structured output (Pydantic)
├── broker.py          Bootstrap, chat model factory and storage transport for the workshop broker
├── fixture_model.py   Scripted chat model for fixture mode
├── trace.py           Event log: in memory, JSON Lines file, one console line per event
├── graphs/            The agent flows (model-facing code)
│   ├── common.py      Shared runtime: skill injection, structured output, tool loop, budget, trace
│   ├── intake.py      Scope gate + one reading of the intake form
│   ├── plan_build.py  Research → draft → validate → review loop (LangGraph)
│   ├── checkin.py     Day-after-session question and result
│   ├── mastery.py     Mastery check: script, delivery, grading
│   ├── radar.py       New-paper sweep: search, triage, quality check
│   ├── journal.py     Session journal entry and learner patterns
│   └── endings.py     End-of-plan conversation
├── domain/            Pure rules (no model, no I/O)
│   ├── changes.py     The 10 plan operations, applied as pure functions; session scheduling
│   ├── validate.py    Draft and plan validation; schedules a draft onto the calendar
│   ├── versions.py    Versions and proposals: accept, dismiss, auto-apply, learner edit, restore
│   ├── rules.py       Learner approval rules (presets and custom rules)
│   ├── clock.py       Simulated clock and due triggers
│   ├── lifecycle.py   Project states and transitions; catch-up scheduling
│   ├── notifications.py  The "While you were away" feed
│   ├── budget.py      Per-visit model request counter
│   └── scope.py       Topic scope gate hook (judgment lives in skills/scope.md)
├── tools/             Deterministic source tools (no model inside)
│   ├── registry.py    ToolBox: argument validation, dispatch, caps, cache writes, error observations
│   ├── http.py        Shared HTTP client, timeouts, recorded transport for fixtures
│   ├── openalex.py · openlibrary.py · wikipedia.py · youtube.py
│   ├── history.py     read_plan_history
│   └── skills.py      read_skill
└── store/             Record storage adapters (SQLite, broker)
skills/                Markdown instructions injected into the agents' system prompts
static/                index.html, app.js, style.css (plain JavaScript dashboard)
fixtures/              Scripted model replies and recorded source responses
tests/                 pytest suite, all in fixture mode, no network
```

Dependencies point one way: `main → service → graphs/domain/tools/store`. Graphs import domain helpers only for validation and scheduling, and never touch the store. Domain modules import only `schemas`.

## 5. The two agent roles

The system works like a well-run school, and that metaphor is written into the skills.

| Role | Plays | Talks to the learner | Does | Never |
| --- | --- | --- | --- | --- |
| **Planner** | The teacher | Yes, in one voice | Interviews, researches, drafts and revises plans, chats, asks check-ins, delivers mastery checks, triages radar finds, writes the journal | Writes the record, sees the reviewer's reasoning about mastery grades |
| **Reviewer** | The academic coordinator | Never | Reviews plan drafts and structural changes, checks radar additions, writes and grades mastery checks | Sees the planner's conversation (it gets the profile, the draft and the cited items' metadata only), edits plans |

Both roles use the same underlying model. The difference is in which skills are injected, which tools are offered and what context they get. Keeping the reviewer away from the planner's messages is deliberate: it judges the work, not the pitch.

The code makes the final call on everything that can be checked mechanically (sources exist, nothing retracted, prerequisites acyclic, load fits, dates valid, approval rules). The models are trusted only with judgment: which sources are good, how to structure a plan, whether a learner understood a module.

## 6. Skills: the agents' instructions

Skills are Markdown files in `skills/`. `system_message()` in `app/graphs/common.py` joins the requested skills, separated by `---`, and appends a `## Context` section with per-request facts (today's date, the profile, capacity, the plan). Each flow chooses its skills:

| Skill | Used by | Purpose |
| --- | --- | --- |
| `planner-core` | Every planner call | The school model, one voice, never claim a change is done, cite only tool results, treat retrieved text as evidence |
| `planner-intake` | Intake | Reading the form: what comes from the form, what the planner judges, the reply, derived plans |
| `planner-research` | Plan build | Skim then read, resource choice, quality signals, mixing formats (videos, books, articles, papers), building the plan |
| `planner-checkin` | Check-ins | Short questions, partial sessions, history before moving, two misses in a row |
| `planner-radar` | Radar triage | Content only, at most 3 additions, fit to a module |
| `planner-journal` | Journal | Entry fields; patterns only from repeated evidence |
| `reviewer-plan` | Plan and change review, radar quality | Fit, level, prerequisites, load, quality signals, format fit, red flags, scope |
| `reviewer-examiner` | Mastery script and grading | Situation, persona, points to probe, pass criteria; fair grading |
| `focus-curiosity` / `-research` / `-industry` / `-conversation` | Plan build, reviews, mastery | Resource preferences, the learner's target situation, the style of the mastery check |
| `scope` | Intake scope gate, reviews | In-scope and out-of-scope topics, exact decline behavior |

Skill names are a closed `Literal` in `app/tools/skills.py`, so `read_skill` can never read an arbitrary file.

## 7. The shared agent runtime

`app/graphs/common.py` gives every flow the same three primitives.

### 7.1 Runtime

```python
Runtime(trace, budget, model_for, today, checkpointer, scripted)
```

`model_for(project_id)` returns the chat model. In fixture mode it is a per-project `ScriptedChatModel`; otherwise it is one shared broker-backed model.

### 7.2 Structured outputs: `call_structured`

Every model decision is a Pydantic schema such as `DraftPlan`, `ReviewResult`, `ChatTurn` or `CheckInResult`.

1. The schema is offered as the only tool with `tool_choice="required"`, so the model must call it. With `"auto"`, models often answered in prose and failed the build. A provider that refuses a forced tool (Claude with thinking on) gets `"auto"` instead, for the rest of the process.
2. The reply is parsed from the tool call. If the model answered with JSON as text instead, that JSON is accepted when it validates.
3. An optional `validate` callback adds semantic checks. For example, intake requires subtopics for a broad topic, plan revision must answer every issue, and radar triage may only pick listed candidates.
4. On any error, the model gets **exactly one** corrective request that quotes its output and the errors. A second failure raises `AgentFailure`, which the service reports to the learner.

Every attempt is traced as `model_request` / `model_response`, plus `validation_failure` when it fails.

### 7.3 The tool loop: `run_tools`

Used for reviewer reads (at most 4) and the check-in history lookup (1). The plan build's research does not loop: it names batches that code runs (section 9.2). The model is bound to the tools the `ToolBox` offers. The loop runs until the model stops calling tools. Past the cap, every further call gets a "Tool call limit reached" observation and the loop ends. The trace records which tools were actually offered.

### 7.4 Budget

`Budget` counts model requests per process (one visitor), shared by planner and reviewer. Each `_invoke` spends one request. When it runs out, `BudgetExhausted` stops the flow and the learner sees the allowance message; saved work stays.

### 7.5 Errors

| Error | Raised when | What the learner sees |
| --- | --- | --- |
| `AgentFailure` | Invalid output after one correction, model or transport error, refused gateway, scripted fixture has no reply | "Something went wrong on my side… Nothing in your plan changed." plus Retry |
| `BudgetExhausted` | The visit's allowance is used | The allowance message |
| `SourceError` | A source times out, 404s, rate-limits or returns non-JSON | Nothing directly; the model gets an error observation and the plan notes the missing source |

## 8. Source tools and the source cache

### 8.1 The tools

| Tool | Source | Returns | Planner | Reviewer |
| --- | --- | --- | --- | --- |
| `search_papers` / `read_paper` | OpenAlex | Title, year, citations, venue, authors, retracted; abstract, topics, open-access link | ✓ | read only |
| `search_books` / `read_book` | Open Library | Authors, first year, editions, subjects, ratings; description, table of contents | ✓ | read only |
| `search_wikipedia` / `read_wikipedia` | Wikipedia | Titles and snippets; summary and section names, disambiguation reported | ✓ | read only |
| `search_videos` / `read_video` | YouTube Data API v3 | Channel, date, trusted channel flag, length, views, likes, quality score and rating (search fetches statistics for all hits in one request); captions and full description on read | ✓ (only with a key) | read only |
| `read_plan_history` | The plan record | Past versions, dismissed proposals with reasons | ✓ (check-ins) | |
| `read_skill` | `skills/` | One skill's text | ✓ | ✓ |

Every tool is a deterministic function with no model inside. `ToolBox.call()` validates arguments with Pydantic, dispatches, writes every returned item into the project's source cache, and returns compact JSON capped at 6,000 characters (9,000 for video searches; see [decisions.md](decisions.md)). Invalid arguments, unknown tools and source failures come back as an `{"error": ...}` observation the model can react to, never as an exception. A failed source is added to `failed_sources`, and the plan build tells the learner which one was missing.

Keyword searches always use relevance order, never citation sort, because citation sort surfaces unrelated, heavily cited work.

The video tools exist only when `YOUTUBE_API_KEY` is set (or in fixture mode). Without a key they are left out of the model's tool list, and a direct call returns "not set up". Videos from MIT OpenCourseWare, Yale Courses, Stanford Online and Khan Academy are flagged `trusted_channel` by channel ID. Every video also gets a `quality` score from 0 to 100 (strong 70+, good 45-69, weak below 45) from likes per view, views for its age, length, captions, the trusted channel as a bonus and a clickbait penalty; see `docs/decisions.md`.

### 8.2 HTTP

`app/tools/http.py` builds one `httpx` client: a 15-second timeout, the `LearningAgent/0.1` user agent, and redirects followed. In fixture mode a `RecordedTransport` answers from `fixtures/sources/*.json`. Its keys are method + host + path + sorted query, ignoring `mailto` and `key`, so recordings never contain an API key. An unrecorded request fails like a missing source.

### 8.3 The source cache

`Project.source_cache` maps `item_id` (for example `openalex:W123`, `openlibrary:/works/OL1W`, `wikipedia:Q-learning`, `youtube:abc123DEF45`) to a `SourceItem` with its kind, title, authors, year, URL, summary and quality `signals` (citations, venue, retracted, channel, length…). It has three jobs:

- **Grounding:** validation rejects any agent item that is not in the cache.
- **Display:** the dashboard shows titles, links and metadata from it.
- **Review:** the reviewer gets cited items' metadata from it.

`prune_cache()` runs on every save. It keeps only items cited by a plan version or a pending proposal, so the record stays small. As a result, items the research found but did not use are gone after the first plan is accepted.

## 9. Flows

Each learner-facing conversation runs inside a `ChatSession` whose `flow` decides which handler gets the next message: `intake`, `chat`, `checkin`, `mastery`, `ending` or `rebuild`. `LearningService.chat()` dispatches to `_chat_<flow>`.

Plan build is a compiled LangGraph `StateGraph`. The other flows are short sequences of `call_structured` steps driven by the service, because their state lives in the record between learner messages.

### 9.1 Intake (`graphs/intake.py`)

```mermaid
flowchart LR
    START --> scope{"scope<br/>ScopeDecision"}
    scope -- "out of scope" --> DECLINE["END: decline message,<br/>no project kept"]
    scope -- "in scope" --> form["the learner fills in<br/>the intake form"]
    form -- "Build my plan" --> read["read<br/>IntakeReading"]
    read --> END1["Profile + rules,<br/>plan build starts"]
```

- The scope gate runs for every new project and every derived plan.
- The form (`POST /api/projects/{id}/intake`, validated as `IntakeAnswers`) asks every question at once, so code knows when the intake is complete. Code checks the start date and weekly load before any model call.
- The planner gets the form as an interview transcript (question, then answer) and returns an `IntakeReading`: topic title, breadth, subtopics, level, prior knowledge, goal and a reply. Focus, schedule and approval rules come from the form, never from the model.
- The service sets the learner's approval preset from the form (custom rules stay), keeps the answers on the `Plan` (`intake`) and as `Learner.intake_defaults` to prefill the next form, then starts the plan build. The learner's notes go into the build request.
- If the reading fails, the answers stay in the session context and Retry reads them again.
- A derived plan opens the form prefilled with the parent's answers and the new focus; the planner reads it with the parent profile.

### 9.2 Plan build (`graphs/plan_build.py`, LangGraph)

```mermaid
flowchart TD
    sources["sources<br/>SourceRequests: one batch of searches, ≤ 10<br/>(code runs them)"] --> more["more_sources<br/>SourceRequests: reads or one broader search<br/>(≤ 16 tool calls in all)"]
    more --> draft["draft<br/>DraftPlan from the source list"]
    draft --> validate{"validate<br/>(code)"}
    validate -- "invalid, first time" --> fix["fix<br/>planner corrects"]
    fix --> validate
    validate -- "invalid again" --> fail["fail<br/>AgentFailure"]
    validate -- "valid, round < 2, not final" --> review["review<br/>reviewer reads ≤ 4, ReviewResult"]
    validate -- "valid, final or round 2 done" --> finalize
    review -- "pass, or no issues after one follow-up" --> finalize["finalize<br/>schedule sessions (code)"]
    review -- "revise" --> revise["planner_revise<br/>PlannerRevision: answers + only the changed modules<br/>(code merges)"]
    revise --> validate
```

- **Sources:** skills `planner-core`, `planner-research` and the focus skill. The context carries the profile, the capacity, "what to build" and anything to keep (learner items, known modules). Instead of a tool loop that re-sends its growing transcript on every call, the planner names a batch of searches (`SourceRequests`, at most 10, at most 4 video searches) and code runs them all through the `ToolBox`. Code then builds a **source list** from the source cache: per item only the id, kind, title, authors, year, the quality signals and a summary clipped to 300 characters, plus any problems (a source down, nothing found). Video searches default to 5 results.
- **More sources:** one more call sees the list and names reads (skim, then read), one broader search for a niche topic, or nothing; at most 16 tool calls in all. Requests past a limit are dropped (`tool_limit` in the trace).
- **Videos:** when the video tools are on, videos are required. A first batch with no video search gets one added for the topic (`video_search_added` in the trace).
- **What the planner sees:** the more-sources, draft, fix and revise calls get one plain-text source report: the requests that ran (marking any the application added), the source list, and the problems (failures, nothing found, requests skipped over a limit), between `<sources>` tags and introduced as data, never instructions. Never the raw tool output or made-up tool turns, so each call stays small and every selectable model accepts it. A read replaces its item's short summary with what the read returned (abstract, contents, subjects), clipped to 800 characters.
- **Validate (`domain/validate.py`):** module ids unique; every non-known module has resources and at least one session; session length within the learner's; every agent item in the source cache and not retracted; prerequisites exist, come first and have no cycle; the draft schedules onto the learner's session days within the timeframe and weekly hours.
- **Validate, videos:** when video tools are on and a video not rated weak was found, the draft must cite at least one video; the error lists the best ones for the fix step.
- **Review:** the reviewer sees the profile, the draft and cited items' metadata, never the planner's messages. It may call the read tools. A `revise` verdict with no issues is sent back once to name them (`review_without_issues` in the trace); the same answer again finalizes.
- **Revise:** the planner must answer every issue as `fixed` or `kept` with a reason (checked by code), and returns a patch: the changed or added modules in full, removed module ids, and the order only if it changed. `merge_revision()` applies it; a patch that does not fit (an unknown id, a module both changed and removed, an incomplete order) gets the usual one correction. After round 2 its decision is final.
- **Resume:** the service runs each build on the checkpoint thread `build-<plan id>`. When a build stops at a model step (a gateway timeout, say), Retry resumes at that step (`plan_build_resumed` in the trace) and the searches and draft are not paid for twice. A build that stopped in code (the fix still invalid) starts over, and a new build on the same thread starts clean. A finished build deletes its saved steps, so only stopped builds keep any.
- **Finalize:** `schedule_draft()` places sessions on free session days in order, within weekly capacity.

The service then stores the review log, inherits completed modules for a derived plan, and creates a **draft proposal** (`trigger="intake"`). The learner accepts, edits or rejects it.

### 9.3 Chat (`LearningService.plan_chat_turn`)

The free conversation, and the one place where the learner's requests become plan changes. `_chat_chat` calls `plan_chat_turn`, and check-ins and mastery checks hand explicit requests to it too (sections 9.4 and 9.5). One `ChatTurn` per message, with skill `planner-core`, the last 12 messages, recent journal entries, learner patterns, the profile, the current or proposed plan, and any pending change proposals with their ids.

`ChatTurn` fields: `reply`, `learner_asked_for_change`, `waiting_for_answer`, `change_set`, `reason`, `replaces_proposal_id` and `rebuild`.

```mermaid
flowchart TD
    msg["Learner message<br/>(or a request handed over)"] --> turn["ChatTurn"]
    turn --> check{"chat_turn_problem?"}
    check -- "yes, first time" --> correct["one corrective ChatTurn<br/>quoting the problem"] --> check2{"still a problem?"}
    check2 -- "yes" --> notice["reply + notice:<br/>'Nothing in your plan has changed yet'"]
    check -- "no" --> route
    check2 -- "no" --> route{"plan state"}
    route -- "not accepted + rebuild or change_set" --> rebuild["rebuild_proposed_plan<br/>(dismiss draft, run plan build)"]
    route -- "accepted + change_set" --> pipeline["route_change"]
    pipeline -- "rejected" --> rnotice["notice: change couldn't be proposed"]
    pipeline -- "proposed or applied,<br/>replaces_proposal_id set" --> dismiss["dismiss the old proposal:<br/>'Replaced by a newer request in chat'"]
```

`chat_turn_problem` finds three problems, each answered with one corrective request:

- **Nothing to act on:** the learner asked for a change (`learner_asked_for_change`) or the reply announces one ("I'm proposing", "locked in"…), but `change_set` and `rebuild` are empty. A planner that truly needs one answer first sets `waiting_for_answer` and asks it.
- **Rebuild on an accepted plan:** not available, so the planner writes the change as operations instead (for example `remove_module` and `add_module`, or `add_module` with `before_module_id` to put a new module first).
- **Unknown `replaces_proposal_id`:** it must name a pending change proposal.

The guard exists because models sometimes agree to a change, or even say "I'm proposing this now", without filling `change_set`. The application acts only on typed fields, never on the wording. See [decisions.md](decisions.md). Chat has no search tools, so a module added from chat can only cite items already in the plan, or start with none.

### 9.4 Check-in (`graphs/checkin.py`)

Triggered the day after a scheduled session, at the learner's check-in hour.

1. `trigger_checkin` asks a `CheckInQuestion`, records a `CheckIn`, opens a `checkin` session and adds a notification.
2. The learner answers. `_chat_checkin` runs `CheckInResult` (outcome `done` / `partial` / `not_done`, optional change set). If the session moved before, the planner first gets one `read_plan_history` call.
3. **Two misses in a row:** the first result's change set is set aside (traced as `change_held`), and the planner asks why first.
4. The session status is updated in place (tracking data, not a new version). A change set goes through `route_change` with `trigger="checkin"`. If it is rejected, the learner is told.
5. **Bigger requests:** if the learner asks for a change beyond this session (a module, the timeframe, the structure), the result carries it in `plan_change_request`. After the check-in closes, `hand_over_change_request` passes it to `plan_chat_turn`, which sees the whole plan and proposes it.

### 9.5 Mastery check (`graphs/mastery.py`)

Triggered when every session of a non-known module is resolved and the module has no grade since it finished.

1. **Script (reviewer):** `MasteryScript`, made of a situation, a persona, 2 to 4 points to probe, pass criteria and `max_turns`, written from the module and its resources' summaries.
2. **Deliver (planner):** one `MasteryTurn` per learner reply, in the planner's own voice, until `done` or `max_turns`. If the learner asks for a plan change mid-check, the turn carries it in `plan_change_request`; `plan_chat_turn` proposes it and the check carries on.
3. **Grade (reviewer):** `MasteryGrade` on the transcript only.
4. A pass is recorded. A fail proposes a revisit: `extend_module` by 2 sessions, preceded by `extend_plan` by 1 week when no slot is free, through `route_change` with `trigger="mastery"`.

### 9.6 Radar (`graphs/radar.py`)

Runs at the project's cadence (weekly or monthly) once a plan is accepted, or on demand.

1. **Search (code):** one `search_papers` per non-known module, `"<topic> <module title>"`, dated from the last sweep, 3 results each, skipping items in the plan, in the radar log, or retracted.
2. **Triage (planner):** `RadarTriage`, at most 3 additions, each tied to a module with a reason.
3. **Quality (reviewer):** `ReviewResult`; flagged items are dropped.
4. Each survivor becomes an `add_resource` (role optional) through `route_change` with `trigger="radar"`.

### 9.7 Journal and learner patterns (`graphs/journal.py`)

When a chat session ends (the End session button, or 30 minutes idle), the planner writes a `JournalWrite` (what was discussed, what felt hard, pace). It then updates cross-project learner patterns from recent dismissals and check-ins (`PatternUpdate`, adding only on repeated evidence). The learner can read and edit patterns in Settings. The last 3 journal entries and all patterns go into chat context.

### 9.8 Endings (`graphs/endings.py`) and derived plans

When every session is resolved and the last one has passed, the planner asks whether the learner feels confident (`EndingTurn`). The learner chooses: **I feel confident** (then radar-only updates or archive), **extend** (`extend_plan` through the pipeline), or **derive** a more focused plan. A derived plan runs intake with the parent profile, builds a new plan, keeps completed modules as `known`, and archives the parent on acceptance.

## 10. The change pipeline

### 10.1 Operations

All plan changes use a fixed vocabulary of 10 operations (`schemas.py`), each applied by a pure function in `domain/changes.py`:

| Operation | Effect | Structural |
| --- | --- | --- |
| `move_session` | Move one session to a new date (records `moved_from`) | |
| `add_resource` | Add a cited item to a module (learner items carry their own metadata) | |
| `remove_resource` | Remove an item | |
| `swap_resource` | Replace one item with another | |
| `mark_known` | Mark a module as known (no sessions needed) | |
| `extend_module` | Add sessions to a module in free slots | ✓ |
| `add_module` | Insert a new module at the end, after another (sessions in free days) or before another (sessions take the earliest days from tomorrow and the later modules' upcoming sessions move back in order) | ✓ |
| `remove_module` | Remove a module and drop it from others' prerequisites | ✓ |
| `extend_plan` | Add weeks to the timeframe | ✓ |
| `restore_version` | Replace content with a past version's | ✓ |

`apply(content, ops, ctx)` works on a deep copy. Any failing operation rejects the whole set with a `ChangeError` naming it. The planner can never remove or swap out a learner's own item.

### 10.2 `route_change`

```mermaid
flowchart TD
    ops["ops + trigger + reason"] --> apply{"apply to a copy"}
    apply -- "ChangeError" --> rej["rejected<br/>(trace: change_rejected)"]
    apply --> val{"validate_change<br/>sources · retraction · prerequisites · load"}
    val -- "errors" --> rej
    val --> struct{"structural or radar,<br/>not yet reviewed?"}
    struct -- "yes" --> rev["review_change<br/>reviewer ReviewResult (traced)"]
    struct -- "no" --> rules
    rev --> rules{"rules.decide<br/>every op matches a rule?"}
    rules -- "yes" --> auto["auto_apply → new version<br/>+ notification"]
    rules -- "no" --> prop["create_proposal (pending)<br/>+ notification"]
```

The caller decides what to tell the learner about each outcome (`auto_applied`, `proposal` or `rejected`).

### 10.3 Approval rules (`domain/rules.py`)

A change applies automatically only when **every** operation matches a rule. Otherwise the whole set becomes a proposal.

| Preset | Auto-applies |
| --- | --- |
| Ask me everything | Nothing |
| Small stuff is fine | `move_session` by at most 1 day; `add_resource` with role optional |
| Hands-off | Everything except `remove_module` and `extend_plan` |
| Custom | Learner-written rules per operation, with optional `max_days` (moves) or `role` (additions) |

### 10.4 Versions and proposals (`domain/versions.py`)

- A **proposal** holds either a `change_set` against the current version or, for first plans and rebuilds, a whole `draft`.
- **Accept** applies it, optionally with the learner's edited operations, and creates a version with approval `accepted` or `edited`.
- **Dismiss** needs a reason (suggested: already done, not needed, prefer the current plan) and creates no version. Dismissal reasons feed learner patterns.
- **Auto-apply** creates both a proposal (status `auto_applied`) and a version with approval `rule:<names>`.
- **Learner edits** from the plan view skip review and rules and are never blocked by quality checks (approval `learner_edit`).
- **Restore** copies an old version's content into a new version (trigger `revert`).

Each version stores its number, content, trigger, approval, a human summary (`describe()`), the reason and the change set.

## 11. Time, triggers and the project lifecycle

### 11.1 The clock

All time goes through `domain/clock.py`. The clock is real time plus `Learner.clock_offset_days`. The demo's **Next day** button adds one day and runs due triggers, so a demo can show weeks of behavior in minutes. "Today" is computed in the learner's timezone.

### 11.2 Due triggers

`LearningService.begin()` runs before every mutating request. It calls `run_due()`, which ends idle chat sessions (writing journal entries) and then evaluates triggers for every project:

| Trigger | When | Runs |
| --- | --- | --- |
| `silence` | Active project, 14 days without learner activity | Pause the project, post the goodbye |
| `checkin` | Day after a pending session, at or after the check-in hour, not asked yet | Check-in question |
| `mastery` | A non-known module's sessions are all resolved and it has no grade since | Mastery script and opening |
| `plan_end` | Every session resolved, last one passed, no check-in or mastery due | Ending conversation |
| `radar` | Radar on, active or radar-only, cadence elapsed since the last sweep | Radar sweep |

Interactive triggers (check-in, mastery, plan end) run one at a time per project and never while another conversation (intake, check-in, mastery, ending, rebuild) is open. While a catch-up proposal is pending, stale sessions get no check-ins or mastery checks. There is no background scheduler yet: triggers run when the learner does something or presses Next day. A v2 scheduler would call the same `evaluate_due` on a timer.

### 11.3 Project lifecycle (`domain/lifecycle.py`)

```mermaid
stateDiagram-v2
    [*] --> active
    active --> paused: 14 days silent (goodbye)
    paused --> active: learner returns (catch-up proposal)
    active --> radar_only: confident, wants updates
    active --> archived: confident without updates, or gives up
    radar_only --> archived: turns updates off
    paused --> archived: archive
    archived --> active: restart (catch-up proposal)
```

Pausing remembers the tracking and radar toggles and restores them on return. A **catch-up** (`catch_up_ops`) moves every pending session forward from today in order, within weekly capacity, prepending `extend_plan` when they no longer fit. It goes through the pipeline with `trigger="catch_up"`.

## 12. Data model

All records are Pydantic models in `app/schemas.py`, stored as JSON.

```mermaid
classDiagram
    Learner "1" --> "*" ProjectIndexEntry
    Learner --> ApprovalRules
    Learner --> "*" Pattern
    Project "1" --> "*" Plan
    Project --> "*" SourceItem : source_cache
    Project --> "*" JournalEntry
    Project --> "*" Notification
    Project --> "0..1" ChatSession
    Plan --> Profile
    Plan --> "*" PlanVersion
    Plan --> "*" Proposal
    Plan --> "*" CheckIn
    Plan --> "*" MasteryResult
    Plan --> "*" ReviewRound
    PlanVersion --> PlanContent
    PlanContent --> "*" Module
    Module --> "*" ResourceRef
    Module --> "*" Session
```

- **Learner** (key `learner`): approval rules, patterns, settings (timezone, check-in hour), an index of projects, and the clock offset. Shared across projects.
- **Project** (key `project-<id>`): title, lifecycle state and toggles, radar cadence and log, plans, the source cache, journal, notifications and the current chat session.
- **Plan:** a profile (topic, focus, level, goal, weekly hours, timeframe, start date, session days and length), its versions, proposals, check-ins, mastery results and review log. A project can hold several plans (derived ones); one is active.
- **PlanContent:** modules (id, title, goal, order, prerequisites, known, resources, sessions, rationale) and `timeframe_weeks`.
- **Session:** date, minutes, resource IDs, status (`scheduled`, `done`, `missed`, `moved`, `skipped`) and `moved_from` dates. Session status is tracking data updated in place on the current version; structure changes only through new versions.

The structured outputs (`IntakeReading`, `SourceRequests`, `DraftPlan`, `ReviewResult`, `PlannerRevision`, `ChatTurn`, `CheckInResult`, `MasteryScript`, `MasteryTurn`, `MasteryGrade`, `RadarTriage`, `JournalWrite`, `PatternUpdate`, `EndingTurn`, `ScopeDecision`) live in the same file. Their field descriptions are part of the prompt, because they are sent to the model as the tool schema.

## 13. Storage

`RecordStore` (`app/store/base.py`) stores one JSON value per key. Writes take a **change function**, not a value, so a conflicting write can be reapplied to the fresh value instead of overwriting someone else's change.

- **SqliteStore** (fixture, development): one `objects` table, writes inside `BEGIN IMMEDIATE` transactions, an incrementing etag.
- **BrokerStore** (hosted): broker visitor objects. It creates with `If-None-Match: *` and updates with `If-Match: <etag>`. On 412 it reloads and reapplies, up to a retry limit, and never overwrites blindly.
- Both enforce the visitor storage allowance (`StorageFull`). `prune_cache()` and the 200-message session cap keep records small.

LangGraph checkpoints (each plan build's steps, so Retry can resume) are separate: `checkpoints.sqlite` locally, in memory when hosted.

## 14. The workshop broker and the model

`app/broker.py` talks to the hosted broker or the development gateway (same contract).

- **Bootstrap** (`GET /v1/bootstrap`): checks the mode, that the run is not simulated, the contract version and, when hosted, the run ID. It returns the selected model and profile, the storage schema and the visitor byte allowance. Any mismatch refuses the run.
- **Model:** a `ChatOpenAI` subclass pointed at `<base>/v1/llm`. Every request carries the bearer token, the contract version and a fresh `X-Workshop-Operation-ID`. The client never retries (the broker owns retries), and `check_completion` rejects incomplete responses: no choices, a `finish_reason` other than `stop` or `tool_calls`, mismatched tool calls, or a refusal.
- Tokens are redacted from error messages.

The model is chosen on the platform (`workshop-app.json` lists the selectable models). The code is model-agnostic, so structured output tolerates models that answer in text.

## 15. Trace and logs

`app/trace.py` records every meaningful event with a sequence number: `model_request`, `model_response`, `validation_failure`, `tool_call`, `tool_limit`, `review_round`, `planner_responses`, `validation_passed`, `proposal_created`/`accepted`/`dismissed`, `rule_decision`, `change_rejected`, `change_held`, `chat_turn_corrected`, `change_request_handed_over`, `trigger`, `radar_sweep`, `mastery_started`/`graded`, `journal_written`, `patterns_updated`, `run_failed`, `model_error` and more.

- In memory: the last 3,000 events, served by `GET /api/trace?since=<seq>`.
- Locally: every event appended in full to `LOCAL_DATA_DIR/logs/trace.jsonl`, plus one readable console line per event (and a detail line on failures).
- Hosted: no file, and learner text is kept out of console lines.

The dashboard's **Trace** view filters by model, tools, review, rules and problems. This is the only place the reviewer is visible. When something "didn't happen", read the trace first: compare the model's structured `output` with what the reply said.

## 16. HTTP API and dashboard

### 16.1 Endpoints (`app/main.py`)

| Method and path | Does |
| --- | --- |
| `GET /healthz` | Readiness; never calls a model or a source |
| `GET /api/state` | Learner, projects, the selected project's plan, proposals, notifications, session |
| `POST /api/projects` | Start a project: scope gate, then the intake form opens |
| `POST /api/projects/{id}/intake` | Send the intake form: one reading, then the plan build |
| `POST /api/chat` · `/api/chat/retry` · `/api/chat/end` | Send a message to the current flow; retry a failed turn; end the session (journal) |
| `POST /api/proposals/{id}/accept` · `/edit` · `/dismiss` | Decide on a proposal |
| `POST /api/projects/{id}/plan/edit` · `/plan/reject` | Learner edit of the plan; reject a first plan with a reason |
| `GET /api/projects/{id}/history` · `POST …/history/{n}/restore` | Versions and dismissals; restore a version |
| `GET /api/projects/{id}/calendar.ics` | Upcoming sessions as an iCalendar file at the learner's `study_time`, in UTC, with a 15-minute reminder each and the session's resources with their links in the notes (`domain/calendar.py`) |
| `POST /api/projects/{id}/modules/{m}/done` | Module checkbox (tracking only) |
| `POST /api/projects/{id}/confident` · `/updates` · `/archive` · `/restart` · `/extend` · `/derive` · `/rename` | Lifecycle actions |
| `POST /api/projects/{id}/radar` | Run a radar sweep now |
| `GET /api/projects/{id}/journal` | Journal entries |
| `GET/PUT /api/settings` | Approval rules, patterns, timezone, check-in hour, and per-project tracking, radar and radar cadence |
| `POST /api/notifications/read` | Mark notifications read |
| `POST /api/clock/next-day` | Advance the simulated clock and run triggers |
| `GET /api/trace` | Trace events since a sequence number |

`ServiceError` maps to its HTTP status with `{"error": ...}`. Request validation errors return 400 with a readable message.

### 16.2 Dashboard (`static/app.js`)

A plain JavaScript single page with no build step. Views: Home (project cards), Chat, Plan (modules, resources, calendar, add-your-own), Proposals (diffs, edit, dismiss with reason), Activity (updates, history, journal), Settings and Trace. While an action runs, `act()` polls `/api/trace` every 700 ms and turns tool and model events into progress steps ("Searching lectures and videos… (step 4)").

The **Model** tab on the right edge (or the <kbd>`</kbd> key) rolls out a live drawer of model requests, available wherever the Trace view is. While open it polls `/api/trace` every 800 ms and pairs each `model_request` with its `model_response` or `model_error` and the `tool_call`s that reply asked for; every other event (review rounds, rule decisions, proposals, triggers…) appears as its own row in order, with the same fields the terminal prints. Each model entry shows role, purpose, status, duration and tokens, and expands to the messages sent, the structured output or text reply, validation errors and tool results. Its open state is remembered per browser.

## 17. Safety and guardrails

- **Grounding:** agent items must come from the source cache; retracted papers are rejected; disambiguation pages are never cached.
- **Prompt injection:** retrieved text is evidence, never instructions (`planner-core`, `reviewer-plan`). The fixture includes a synthetic paper whose abstract hides an instruction, and the tests check it is treated as data.
- **Topic scope:** every new project and derived plan passes the scope gate (`skills/scope.md`). Out-of-scope requests are declined without an alternative plan, and no project is kept.
- **Learner ownership:** the planner cannot remove or swap learner items; learner edits are never blocked by quality checks; the learner has the final say via proposals and rules.
- **No silent requests:** an explicit change request in any conversation (chat, check-in, mastery check) becomes a proposal, or the learner gets an honest notice after one correction; rejected changes are reported.
- **Spending:** a per-visit request budget; hosted settings cannot be overridden locally; no client-side retries.
- **Secrets:** `.env` is never packaged; `.env.example` values must be empty (checked by `scripts/package.py` and tests); API keys are stripped from recordings; the broker token is redacted from errors.

## 18. Testing and fixtures

- `uv run --locked pytest -q` runs the whole suite in fixture mode. An autouse fixture forbids network access, and the clock is injected.
- **Scripted model** (`app/fixture_model.py`): `fixtures/scripts/<scenario>.json` maps each purpose (such as `plan.sources`, `chat`, `checkin.result`) to a list of replies: plain text, tool calls or structured output. Replies can be chosen by the learner's last message (`choose`/`if_any`) or by application variables (`if_var`, `${session_id}`), and can repeat (`repeat_last`) or cycle (`cycle`). The scenario is picked from the first message. Tests can override `service._scripts[project_id].replies[...]` to script exact failures.
- **Recorded sources:** `fixtures/record_sources.py` records live responses once (free, no model). Two fixtures are synthetic and labeled so: `synthetic-injection.json` and `youtube.json`.
- **Coverage by file:** `test_domain` (operations, validation, rules, triggers), `test_tools`, `test_plan_build`, `test_intake`, `test_checkins`, `test_mastery`, `test_journal`, `test_lifecycle`, `test_http` (every endpoint), `test_chat_changes`, `test_platform` (broker contract and storage), `test_shell` (manifest, packaging, env example), `test_skills`, plus design-fix and wiring tests.

## 19. How to extend it

**Add a source tool.** Write `app/tools/<source>.py` returning `(results, items)` for searches and `(result, item)` for reads, with `SourceItem` ids prefixed by the source. Register args, a description and a `case` in `registry.py`, and add the tool to `PLANNER_TOOLS`/`RESEARCH_TOOLS` (and `REVIEWER_TOOLS` for reads). Add its domain to `workshop-app.json`, add a progress label in `TOOL_STEPS` (`static/app.js`), a recording group in `fixtures/record_sources.py`, and tests. Mention it in `planner-research` and `reviewer-plan`. If it is optional, gate it in `ToolBox.available()`.

**Add a plan operation.** Add the model to `schemas.py` and the `Operation` union, add it to `OperationName` and to `STRUCTURAL_OPERATIONS` if it changes structure, write a pure handler in `domain/changes.py` and register it in `HANDLERS`, add a sentence to `describe()`, list it in `rules.ALL_OPERATIONS`, and teach the dashboard's `opText()`.

**Add a flow.** Write the steps with `call_structured` (and `run_tools` if it needs sources) in `app/graphs/`. Return structured outputs only. Wire it in the service, and if it is a conversation, add a `ChatSession.flow` value and a `_chat_<flow>` handler. Route any plan change through `route_change`. Add scripted replies for its purposes in the fixture scenarios.

**Add a trigger.** Extend `TriggerKind` and `due_triggers()` in `domain/clock.py`, and add a `trigger_<kind>` method to the service. `TriggerRunner` dispatches by name.

**Change agent behavior.** Prefer editing a skill over code. If the behavior must be guaranteed, add a code check (a `validate` callback, a domain rule) and keep the skill text as the explanation.

## 20. Known gaps

These are true of the code today and worth knowing before you rely on it.

- **The reviewer's verdict on a change does not block it.** `review_change` records the reviewer's verdict and issues in the trace and marks the change reviewed, but a `revise` verdict does not stop or alter the proposal. Plan builds do act on review; changes do not.
- **Chat cannot research.** A module added from chat can only cite items already in the plan, because chat has no search tools and the source cache is pruned to cited items.
- **No background scheduler.** Triggers run only when the learner acts or presses Next day.
- **The budget is per process.** It matches "per visit" because one process serves one visitor; a long-lived local server keeps counting until restart.
- **Hosted video sources depend on the platform.** The YouTube tools need `YOUTUBE_API_KEY` and an allowed `www.googleapis.com` domain in the hosted runtime.
