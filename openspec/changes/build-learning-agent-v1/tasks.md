## 0. Project shell

- [x] 0.1 Remove the Node HN starter files from `my-agent/` (owner decision: keep only the packaging framework; files stay in git history); move Montserrat and `OFL.txt` to `static/fonts/`
- [x] 0.2 Use `smallest-valid-app` (read only) as the reference for the Python shell and broker calls
- [x] 0.3 Write `pyproject.toml` (Python 3.12, langgraph, langchain-core, langchain-openai, langgraph-checkpoint-sqlite, pydantic, fastapi, uvicorn, httpx, pytest) and run `uv lock` and `uv sync` to create `uv.lock` and `.venv`
- [x] 0.4 Write `workshop-app.json` per the Build plan (placeholder slug `learning-agent`)
- [x] 0.5 Write `.env.example` (all six variables empty), `.gitignore` (`.env`, local data, `.venv`, SQLite files) and `README.md`
- [x] 0.6 Implement `app/config.py` mode detection, refusing fixture and development modes when hosted variables are present
- [x] 0.7 Implement `app/main.py`: FastAPI on `0.0.0.0:$PORT`, `/healthz`, static files, placeholder `static/index.html` with the Scripted fixture badge
- [x] 0.8 Adapt the starter's `package-files.json` and `scripts/package.py` for Python (uv.lock check, ported `.env.example` check, `--slug` check)
- [x] 0.9 Tests: mode detection and healthz; check: app starts in fixture mode, `/healthz` returns 200, `scripts/package.py` writes a clean ZIP
- [x] 0.10 Commit milestone 0 (with this OpenSpec change)

## 1. Platform adapters

- [x] 1.1 `app/broker.py`: broker client with common headers and bootstrap checks (mode, simulated, contract version, run id; model, profile, storage schema and bytes)
- [x] 1.2 Chat model factory: `ChatOpenAI` at `{base}/v1/llm`, `max_retries=0`, httpx hook with a fresh operation id, expected profile and attempt limit 1
- [x] 1.3 Response check rejecting bad `finish_reason`, tool-call mismatch and refusals
- [x] 1.4 `app/store/base.py`, `sqlite_store.py`, `broker_store.py` (create with `If-None-Match: *`, update with `If-Match`, 412 reload and reapply, size check)
- [x] 1.5 `app/fixture_model.py`: scripted `BaseChatModel` with `bind_tools` and structured output support, replaying `fixtures/` scenarios
- [x] 1.6 Tests against a mocked broker: each bootstrap mismatch, request headers, incomplete responses, storage create/update/412/size; check: adapter tests pass
- [x] 1.7 Commit milestone 1

## 2. Domain core

- [x] 2.1 `app/schemas.py`: every record entity and structured output from the Build plan, plus the clock offset on Learner
- [x] 2.2 `domain/changes.py`: pure `apply` for all ten operations, whole-set rejection, learner items protected from the planner
- [x] 2.3 `domain/validate.py`: cache membership, retracted papers, acyclic prerequisites, weekly load, session days and timeframe
- [x] 2.4 `domain/versions.py`: accept, edit, dismiss with reason, learner edits, restore; immutable past versions
- [x] 2.5 `domain/rules.py`: three presets and custom rules; auto-apply only when every operation matches
- [x] 2.6 `domain/lifecycle.py`: four states and every transition from the Duration diagram, silence at 14 days, never in radar only
- [x] 2.7 `domain/clock.py` (offset clock, `evaluate_due` finding due triggers), `budget.py`, `notifications.py`, `scope.py`
- [x] 2.8 `app/trace.py`: append-only event log with sequence numbers
- [x] 2.9 Domain tests for every operation, versions and restore, each preset and custom rules, every lifecycle transition, clock triggers after Next day, budget exhaustion; check: domain tests pass
- [x] 2.10 Commit milestone 2

## 3. Tools

- [x] 3.1 Record API fixtures once from the live public endpoints (RL happy path, neuroscience, niche topic, retracted paper, disambiguation page, book with object description, injected abstract)
- [x] 3.2 `tools/openalex.py`: `search_papers` and `read_paper` (abstract rebuilt, relevance order, optional date filter)
- [x] 3.3 `tools/openlibrary.py`: `search_books` and `read_book` (string or object description, redirects, optional TOC and ratings)
- [x] 3.4 `tools/wikipedia.py`: `search_wikipedia` and `read_wikipedia` (summary, sections, disambiguation reported)
- [x] 3.5 `tools/history.py` and `tools/skills.py` (`read_skill` limited to an enum)
- [x] 3.6 `tools/registry.py`: planner and reviewer tool sets, source cache writes, error observations, fixture or live transport
- [x] 3.7 Tool tests on recorded responses, including network errors as observations; check: tool tests pass
- [x] 3.8 Commit milestone 3

## 4. Skills

- [x] 4.1 Write the six planner skills
- [x] 4.2 Write `reviewer-plan.md` and `reviewer-examiner.md`
- [x] 4.3 Write the four focus skills and `scope.md`
- [x] 4.4 Test that each file exists and covers its required points; check: skills test passes
- [x] 4.5 Commit milestone 4

## 5. Intake graph

- [x] 5.1 `graphs/common.py`: skill injection, structured output with one corrective request, budget counting, trace events, checkpointer per mode
- [x] 5.2 `graphs/intake.py`: `ScopeDecision` gate, then one `IntakeReading` of the intake form; derived plans open the form prefilled
- [x] 5.3 Fixture scenarios: RL happy path, neuroscience narrowed, Iran government declined, global economy declined, history of Europe accepted
- [x] 5.4 Check: a scripted intake produces a profile and proposed rules; an out-of-scope topic is declined
- [x] 5.5 Commit milestone 5

## 6. Plan build graph

- [x] 6.1 `graphs/plan_build.py`: research in two batches (≤16 tool calls), draft, validate with one fix request, review, planner_revise as a patch, finalize to a pending proposal; resumable on Retry
- [x] 6.2 Reviewer isolation: separate message lists; the reviewer gets profile, draft and cited metadata only
- [x] 6.3 Rejection path: ask why, rebuild with the reason
- [x] 6.4 Degraded paths: one source down, niche topic broadened once
- [x] 6.5 Graph tests: 0, 1 and 2 review rounds; uncached citation rejected; retracted paper flagged; reviewer never sees planner messages; injected abstract ignored; trace shows each round
- [x] 6.6 Check: a scripted run produces a validated plan proposal after up to 2 review rounds and the trace shows each round
- [x] 6.7 Commit milestone 6

## 7. Dashboard

- [x] 7.1 API: state, projects, chat, plan edit, history and restore, proposals accept/edit/dismiss, plan reject, settings, trace; `evaluate_due` and activity on every mutating endpoint
- [x] 7.2 Static page with header (title, state, Next day, simulated date, Scripted fixture badge) and the Projects, Chat, Plan and calendar, Proposals, History, Settings and Trace views
- [x] 7.3 Montserrat with `OFL.txt`, calm look, readable at phone width
- [x] 7.4 HTTP tests for each endpoint's happy path and main error; learner-added book kept without review; restore an earlier version
- [x] 7.5 Check: in the browser, fixture mode, a learner goes from a new project to an accepted plan
- [x] 7.6 Commit milestone 7

## 8. Check-ins and rules in action

- [x] 8.1 `graphs/checkin.py`: question, interrupt, `CheckInResult`; history check before re-moving; two misses ask why
- [x] 8.2 Shared change path: validate, review if structural or radar, rules, auto-apply or proposal, notifications
- [x] 8.3 `POST /api/clock/next-day`, notifications read endpoint, While you were away view
- [x] 8.4 Tests: check-in to proposal; rule auto-apply; miss then dismissed proposal; two misses
- [x] 8.5 Check: Next day posts a check-in; a miss produces a proposal or an auto-applied change per the rules
- [x] 8.6 Commit milestone 8

## 9. Mastery checks

- [x] 9.1 `graphs/mastery.py`: reviewer script, planner delivery turn by turn up to `max_turns`, reviewer grade
- [x] 9.2 Pass records a result; fail records it and produces an `extend_module` revisit proposal
- [x] 9.3 Tests: module end triggers the check; failed check leads to a revisit proposal; happy path from intake to the first mastery check
- [x] 9.4 Check: a module's end triggers a scripted check; a fail produces a revisit proposal
- [x] 9.5 Commit milestone 9

## 10. Journal and patterns

- [x] 10.1 `graphs/journal.py`: `JournalWrite` at End session or 30 minutes idle, then `PatternUpdate`
- [x] 10.2 Chat graph context: plan, profile, upcoming sessions, last 3 journal entries; `ChatTurn` with optional change set
- [x] 10.3 `POST /api/chat/end`, `GET /api/projects/{id}/journal`, What we've covered view, editable patterns in Settings
- [x] 10.4 Tests: journal written at session end; last 3 entries loaded; pattern edit saved
- [x] 10.5 Check: ending a chat writes an entry; patterns appear in settings and are editable
- [x] 10.6 Commit milestone 10

## 11. Radar and lifecycle endings

- [x] 11.1 `graphs/radar.py`: dated searches since `last_radar_at`, radar log dedupe, `RadarTriage` ≤3, reviewer quality check, What's new button
- [x] 11.2 `graphs/endings.py`: `EndingTurn` when the last session passes; extend or derive
- [x] 11.3 Lifecycle endpoints: confident, updates, archive, restart, extend, derive; silence goodbye and catch-up on return; multiple projects in Projects view
- [x] 11.4 Tests: every Duration transition; two weeks of silence then a return; derived plan inherits progress; radar dedupe; every Design-tab test case has an automated test
- [x] 11.5 Check: each Duration transition works in the browser and in tests
- [x] 11.6 Commit milestone 11

## 12. Development run (paid; owner approval required)

- [ ] 12.1 Ask the owner for explicit approval before any real model call
- [ ] 12.2 Owner creates the development token and fills `my-agent/.env` (never pasted into chat)
- [ ] 12.3 Run one complete session through the development gateway with live sources: intake, plan proposal, accept, Next day, check-in
- [ ] 12.4 Report what ran in development mode, with any failures pasted as they are; owner books the call with Adi
- [ ] 12.5 Commit milestone 12

## 13. Owner additions (Oct 21)

- [x] 13.1 Module done checkbox: endpoint, tracking without a new version, undo, mastery due on completion
- [x] 13.2 Per-project summaries in GET /api/state (state, next session, progress, attention)
- [x] 13.3 Home dashboard of all plans; clicking a plan opens its dashboard
- [x] 13.4 Tests and a browser check; commit

## 14. Design review fixes (owner request, Oct 21)

- [x] 14.1 Plain-language change summaries and proposal cards (module titles, grouped moves, "See all N changes")
- [x] 14.2 Demo group for Next day; toasts instead of a sticky banner; step-by-step progress while working; typing indicator
- [x] 14.3 Calendar statuses in plain words, past empty weeks hidden, today marked, legend
- [x] 14.4 Answered or superseded check-ins leave the feed; catch-up replaces older date-only proposals
- [x] 14.5 Friendly dates and short module names in check-ins; plain notice labels grouped by day, with an Earlier section
- [x] 14.6 Remove with Undo; "Finished" checkbox, with "Skip: I already know this" in a module menu; learner-only tags
- [x] 14.7 Tabs: Plan, Chat, Proposals, Activity (Updates, History, What we've covered), Settings, Trace behind a developer toggle
- [x] 14.8 Chat day dividers and flow labels; Retry after a failed step; settings save as you change them
- [x] 14.9 Home cards with a title link and a menu (Rename); decline under the input; compact phone header; no overflow at 375 px
- [x] 14.10 Tests (231) and a 43-check browser suite; commit
