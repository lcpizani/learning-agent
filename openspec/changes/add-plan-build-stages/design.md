## Context

The plan build (`app/graphs/plan_build.py`) is a LangGraph graph with a known shape:

```
sources -> more_sources -> draft -> validate -> review --pass--> finalize
                             |  ^        |
                    invalid: fix         revise (at most MAX_REVIEW_ROUNDS = 2)
                                         -> planner_revise -> validate -> review
```

Every model call records a `model_request` trace event with a `purpose` (`plan.sources`, `plan.sources.more`, `plan.draft`, `plan.fix`, `plan.review.read`, `plan.review`, `plan.revise`), and every tool call records a `tool_call` event. A Retry records `plan_build_resumed` with the step it resumes at, and a finished build records `proposal_created`.

The browser already reads the trace while a request runs: `act()` in `static/app.js` checks `/api/trace?since=` every 700 ms and turns each event into a label through `PROGRESS_STEPS` and `TOOL_STEPS`. The label goes into the bottom `#busy` bar with a step counter that has no total.

The build runs inside one HTTP request (the intake submit, a chat message that asks for a rebuild, or Retry). The client cannot know in advance whether a chat message will start a build.

## Goals / Non-Goals

**Goals:**
- Show the whole route of a plan build from its first moment, with the current stage, in the chat where the result lands.
- Use plain stage names a learner understands, each tied to a real step of the graph.
- Give no time estimate and no false precision.

**Non-Goals:**
- Time estimates, now or as a hint.
- A stage card for other flows (check-ins, mastery checks, radar, journal). They are short and keep the one-line busy label.
- Streaming progress from the server. The existing trace poll is enough.

## Decisions

### Stages come from the trace, not from the request

The card appears when the first trace event of a plan build arrives during an `act()`: a `model_request` whose purpose starts with `plan.`, or `plan_build_resumed`. It does not appear because of which button was pressed.
- *Why:* a chat message may or may not start a rebuild, and the intake submit first runs `intake.*` steps. Reading the trace covers every entry point with one rule.
- *Alternative:* a flag on each request ("this will build"). Rejected: the client would have to guess what chat messages do.

### The stage map

| Stage | Trace evidence |
|---|---|
| 1 Searching | purpose `plan.sources`; tool calls `search_*` before `plan.sources.more` |
| 2 Reading | purpose `plan.sources.more`; tool calls `read_*`, `search_*` after it |
| 3 Drafting | purpose `plan.draft`, `plan.fix` |
| 4 Checking | purpose `plan.review.read`, `plan.review` |
| 5 Improving | purpose `plan.revise` |
| 6 Ready | `proposal_created` |

The current stage is the highest stage seen so far, so the card never moves backwards. After a revise, the second validate and review keep it at Improving, with the live line saying "Checking the changes…".
- *Why:* a bar that moves backwards reads as a failure. Improving is the only loop and is bounded at 2 rounds.
- Improving is drawn from the start in a muted style, marked "if needed". When the review passes, Improving is shown as skipped and the card goes straight to Ready. The learner sees the whole route, check included, even when the check passes.

### Resume

On `plan_build_resumed`, the card marks every stage before the resumed step as done. `step` names graph nodes (`sources`, `more_sources`, `draft`, `fix`, `review`, `planner_revise`), and they map to stages 1, 2, 3, 3, 4 and 5.

### The live line

Under the stages, one line shows the latest event in words. It reuses `TOOL_STEPS` and `PROGRESS_STEPS`, adding the title or query from the event's arguments when it has one (for example "Reading *Reinforcement Learning: An Introduction*"). Text is inserted as text nodes, like everything else in `app.js`.

### Where it lives and what happens after

- The card is client state (`app.build`) rendered at the end of the chat log, styled as a planner message, while the build runs.
- When the build succeeds, `refresh()` brings the server's "Your plan is ready" message and the card is removed. `build_plan` adds a summary line to that message: the number of sources in the source list and the number of review rounds from `result["review_log"]`, as "Built from 23 sources · checked in 2 rounds". A review skipped after a failure adds no entry to the log, so it is not counted. The summary is part of the saved chat, so it survives a reload. The live card does not need to.
  - *Alternative:* keep the card in history as a collapsed widget. Rejected: the trace is an in-memory deque and the card would need new stored fields, while a line of text needs neither.
- When the build fails (an error toast, or the planner's "I couldn't finish the plan… press Retry" notice), the card stays with the current stage marked as stopped, next to the existing Retry button, until the learner retries or leaves the chat.
- The bottom `#busy` bar shows "Building your plan · Drafting (3 of 6)" during a build instead of the open-ended step counter, so the stage is visible from other views too.

### One voice: the reviewer is never named

v1 decided that the learner talks only to the planner, and that the trace is the only place the reviewer appears (`dashboard-api` spec, `docs/architecture.md`, `skills/planner-core.md`, and a test in `tests/test_http.py`). The card and the summary keep that rule: stages and the live line say "Checking" and "Improving", never "reviewer", and the summary says "checked", not "reviewed". The existing busy labels ("Checking the plan", "Improving the plan") already follow it.
- *Alternative:* name the reviewer in the card to show the architecture. Rejected: it would change a v1 principle, and the Trace view already shows the reviewer to anyone who wants it.

### The summary leaves out validation fixes

The ready message's summary names only the sources considered and the review rounds. It does not count validation fixes (`plan.fix`).
- *Why:* a fix is the code catching a format or scheduling slip before the learner ever sees the plan. Counting it would read as a fault in a plan that passed. The trace view still shows every fix for anyone who wants the detail.

### Accessibility

The card is a `role="status"` region. Only stage changes are announced (`aria-live="polite"` on the stage name), not every live-line update. Stages are an ordered list with `aria-current="step"` on the current one.

## Risks / Trade-offs

- [The trace poll misses events: the deque holds a fixed number, and polling is best effort] → The stage is the highest seen, so a missed event only delays a step. `proposal_created` or the refreshed state always ends the card.
- [A graph change (a new node or purpose) silently falls out of the map] → Unknown `plan.*` purposes keep the current stage. A test asserts that every purpose in `plan_build.py` is in the stage map.
- [Long Drafting with nothing moving looks stuck] → The live line keeps the last event, and the spinner keeps turning. A 502/504 timeout still shows its existing message, and the card shows the stage it stopped at.
- [Fixture mode is fast enough that stages flash by] → Acceptable. Each stage stays visible for at least one render, and the result is correct.
