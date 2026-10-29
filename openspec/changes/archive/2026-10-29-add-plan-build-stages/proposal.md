## Why

Building a plan is the longest wait in the app, and today the learner sees only a bottom bar that reads "Drafting your plan… (step 3)", a count with no end. The workshop reviewer asked for an ETA bar once planning starts. A time estimate would be wrong as often as right (the model choice, a busy hosted proxy and 0 to 2 review rounds all change it), but the plan build is a fixed graph with a known route, so the app can show honestly where the build is and what comes next.

## What Changes

- While a plan builds, the chat shows a planner card with six named stages: Searching, Reading, Drafting, Checking, Improving (marked "if needed") and Ready. The current stage is highlighted, and a live line underneath says what the agent is doing right now, such as which source it is reading.
- No time estimate is shown, by choice.
- The card appears for every build that runs the plan-build graph: the first build after the interview, a rebuild requested in chat, and a Retry, which resumes at the stage where the build stopped.
- The stages never move backwards. When the reviewer sends the plan back, the card moves to Improving and stays there for the revised plan's checks.
- When the build ends, the card gives way to the existing "Your plan is ready" message, which gains a one-line summary such as "Built from 23 sources · checked in 2 rounds". When the build fails, the card shows the stage it stopped at next to the existing Retry.
- The card and the summary never name the reviewer. The learner hears one voice, the planner, and the trace stays the only place the reviewer appears, as v1 decided.
- The bottom busy bar shows the stage name and number ("Building your plan · Drafting (3 of 6)") during a build, so the learner sees progress from any view.

## Capabilities

### New Capabilities
- `plan-build-progress`: the stage card shown in chat while a plan builds, how trace events map to stages, the live activity line, resume and failure states, and the build summary on the ready message.

### Modified Capabilities
None. The v1 capabilities are still in the unarchived `build-learning-agent-v1` change and `openspec/specs/` is empty; this adds behavior next to the existing busy bar without changing its other requirements.

## Impact

- `my-agent/static/app.js`: a stage map from trace purposes and tool calls, the card in `renderChat`, and the busy bar label during builds. `act()` already reads the trace every 700 ms.
- `my-agent/static/style.css`: styles for the stage card, using the existing tokens.
- `my-agent/app/service.py`: `build_plan` adds the summary line to the ready message.
- No new endpoints, dependencies or stored fields. The trace already records each step's `purpose` and a `plan_build_resumed` event naming the step a Retry resumes at.
