## Context

The spec is the Claude Doc "My Agent: Design Doc": the Design tab (what and why, organized by the course's eight agent design dimensions) and the Build plan tab (what to build, where, in what order). This design records how the build maps onto code; it does not re-decide anything the spec settles.

Current state: `learning-agent/` is the git repository (remote `origin`, branch `main`) with `.claude/`, `openspec/` and `my-agent/`. `my-agent/` holds an older copy of the workshop's Node HN starter. The workshop repository `agentic-ai-workshop-2026/` is read-only reference; `examples/smallest-valid-app/` is the Python shell to copy from (`cp -RL`).

Constraints:
- Python 3.12 (`python312` platform runtime), uv with a committed `uv.lock`, a local `.venv` created by `uv sync`.
- Workshop rules (`session-01-agent-harnesses/AGENTS.md`): tokens server-side, `.env.example` with empty values, never commit `.env` or local data, keep bootstrap's model, profile and payer, let the broker own retries, label fixtures as scripted, no credentials or local state in a ZIP.
- Milestones 0 to 11 run in fixture mode: no model calls, no spending. Recording source API fixtures from live public endpoints is allowed.
- Hosted platform: network allowlist, 1 MiB visitor storage, timers only inside a visit, platform-chosen model.

## Goals / Non-Goals

**Goals:**
- Implement v1 exactly per the Build plan, in milestone order 0 to 12, each milestone's "Done when" checks passing before the next.
- Keep every judgment with the model and every state change in deterministic application code.
- Make the whole product exercisable for free in fixture mode, including the proactive parts via the Next day button.
- Keep the channel and scheduler seams (`evaluate_due`, the notification feed) clean for v2.

**Non-Goals:**
- Telegram or email, a real scheduler, videos, web search, a cross-project agent, a tutor over sources.
- Packaging and uploading to the class app store (only on the owner's explicit say-so after milestone 12).
- LangSmith tracing (`LANGCHAIN_TRACING_V2` is never set).

## Decisions

**Framework: LangGraph on Python 3.12.** Decided in the spec (Oct 21). Each loop is its own compiled graph; multi-turn loops pause with `interrupt()` and resume with `Command(resume=...)`, keyed by the chat session id as `thread_id`. Checkpointer: `langgraph-checkpoint-sqlite` locally, the in-memory saver when hosted.

**Graphs return outputs; `app/domain/` applies them.** Graphs never write the record. Every change set from any graph takes one path: validate, review if structural or from the radar, check approval rules, then auto-apply or create a pending proposal. This keeps rules testable without a model and matches the Design tab's Authority section.

**Structured outputs via `with_structured_output(..., method="function_calling")`.** Broker models may not support JSON-schema response formats. On validation failure the model gets exactly one corrective request quoting the errors; a second failure fails the run honestly and keeps prior work.

**Separate message lists for planner and reviewer in graph state.** The reviewer receives only the profile, the draft and cited items' metadata. A graph test asserts it never sees planner messages.

**Model access through one factory.** `ChatOpenAI(base_url=f"{base}/v1/llm", api_key=token, model=modelId, max_retries=0, default_headers=...)`, with an `httpx` event hook that sets a fresh `X-Workshop-Operation-ID` per request, plus `X-Workshop-Expected-Profile` and `X-Workshop-Attempt-Limit: 1`. A response check rejects any `finish_reason` other than `stop`/`tool_calls`, a tool-call/finish-reason mismatch, or a refusal. No silent retry.

**Fixture model as a LangChain chat model.** `fixture_model.py` subclasses `BaseChatModel`, supports `bind_tools` and replays scripted `AIMessage`s (including tool calls) from `fixtures/` per scenario, so the same graph code runs in all three modes. Fixture-mode responses and the UI are labeled "Scripted fixture".

**Storage behind one interface.** `store/base.py` defines load/save of the `learner` key and `project-<id>` keys. `sqlite_store.py` stores JSON values under `LOCAL_DATA_DIR`; `broker_store.py` uses broker objects with `If-None-Match: *` / `If-Match: <etag>`, and on 412 reloads, reapplies the change function to the fresh value, and writes again. The store API takes a mutation function, not a value, so the 412 path can reapply it.

**Source tools write the source cache.** Each tool returns compact capped JSON, writes every returned item into the project's source cache, and converts network errors into an error observation. Validation rejects any agent item not in the cache. The persisted cache is pruned to items a plan cites so the record fits in 1 MiB.

**Time only through `clock.py`.** A clock with a day offset persisted in the learner record (a `clock_offset_days` field on Learner, implied by the Build plan's "persist the offset in the learner record"). `evaluate_due(now)` finds and runs due triggers; the Next day button adds one day and calls it.

**Trace as an append-only event log.** `trace.py` records model requests (role, skills loaded, messages, tools offered), tool calls and results, review rounds, validation failures and rule decisions with a sequence number; `GET /api/trace?since=<seq>` reads it. The trace is the only place the reviewer appears.

**Dashboard: static HTML, CSS and vanilla JS, no build step.** One page with nine tabs, Montserrat with `OFL.txt` from the example app, readable at phone width.

**Packaging: the starter's inventory, not smallest-valid-app's script.** Owner decision (Oct 21): keep `my-agent`'s packaging framework, an explicit inventory in `package-files.json` (`rootFiles` + `directories`) enforced by `scripts/package.py`, which refuses undeclared root entries, excludes private names (`.env*`, `.venv`, `.local`, caches, `__MACOSX`, `._*`), refuses key files and symlinks, checks size limits and verifies the written ZIP byte for byte. It is adapted for Python: the npm lock check becomes a `pyproject.toml`/`uv.lock` check, the Node `.env.example` checker is ported to Python with the same rule, and a `--slug` argument must equal the manifest slug. Declared contents: `app/`, `skills/`, `static/`, `scripts/`, the manifest, `pyproject.toml`, `uv.lock`, README, `.env.example`, `.gitignore`, `package-files.json`. `fixtures/` and `tests/` stay out, since hosted mode refuses fixture mode. The slug is the placeholder `learning-agent` until the owner claims an address.

**Owner defaults taken (Oct 21).** No OpenRouter adapter: the three Build plan modes only. `evaluate_due` also runs on `GET /api/state`, so due work fires when the learner visits.

**Node starter removed.** Every HN starter file not reused by the packaging framework is removed; all of them remain in git history and in the workshop repository's `demo-app/`. `ui/fonts/` (Montserrat and `OFL.txt`) moves to `static/fonts/`.

## Risks / Trade-offs

- [The platform may not install `uv.lock` dependencies before build/start] → Confirm on the first hosted build (after milestone 12, with approval) and adjust the commands to match the example.
- [Broker models differ in tool-calling quality] → Function-calling structured output, one corrective retry, honest failure; the app must work with any tool-capable model.
- [1 MiB visitor storage] → Two keys, source cache pruned to cited items, size checked against `storage.visitorBytes`.
- [Timers live only inside a visit] → v1 runs `evaluate_due` on learner requests and the Next day button; v2 adds a scheduler calling the same function.
- [Fixture runs prove loops and rules, not plan quality] → Milestone 12 runs one real end-to-end session with the owner's approval; reporting always says which mode ran.
- [Instructions hidden in retrieved text] → Skills state retrieved text is evidence, never instructions; a test case covers an injected abstract.

## Migration Plan

1. Owner approves removing the Node starter files from `my-agent/`; then milestone 0 replaces them with the Python shell.
2. Commit after each milestone passes its checks; push only when the owner asks.
3. Rollback: each milestone is one commit on `main`, so `git revert` returns to the previous milestone.

## Open Questions

- The manifest `slug`: the owner has not claimed an address yet; `learning-agent` is the placeholder.
- For Adi (from the Build plan, not blocking v1): visitor storage persistence and size, the three domains in `publicHttpsDomains`, `uv.lock` installation, Telegram/email and scheduled work for v2.
