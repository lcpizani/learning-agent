## 1. Stage model

- [x] 1.1 Add a stage map to `static/app.js` from `plan.*` purposes, `plan_build_resumed` steps and `proposal_created` to stages 1 to 6, with the six learner-facing names
- [x] 1.2 Track the running build in `app.build` (current stage, whether Improving ran, stopped flag, live line), reset at the start of each `act()`
- [x] 1.3 In the `act()` trace poll, start the build on the first `plan.*` request or `plan_build_resumed`, and raise the stage to the highest seen, never lower
- [x] 1.4 Build the live line from `TOOL_STEPS` and `PROGRESS_STEPS`, adding the title or query from the event's arguments when present

## 2. Stage card and busy bar

- [x] 2.1 Render the stage card at the end of the chat log in `renderChat` while `app.build` is set: an ordered list of stages with done, current, upcoming, skipped and stopped states, and the live line
- [x] 2.2 Style the card in `static/style.css` with the existing tokens (`--accent`, `--accent-soft`, `--surface-2`, `--ink-2`), as a planner message, readable at phone width
- [x] 2.3 Add the status role, `aria-current="step"` and a polite live region that announces only stage changes
- [x] 2.4 Show "Building your plan · <Stage> (n of 6)" in the `#busy` bar during a build
- [x] 2.5 On success, clear the card once `refresh()` returns; on failure, keep it with the current stage marked stopped until the next `act()` or a view change

## 3. Ready message summary

- [x] 3.1 In `build_plan` (`app/service.py`), add "Built from N sources · checked in R round(s)" (never naming the reviewer) to the ready message, from the build's source list and `review_log`
- [x] 3.2 Test the summary line for 1 and 2 review rounds in the fixture model

## 4. Checks

- [x] 4.1 Add a test that every `purpose=` used in `app/graphs/plan_build.py` and every resumable step is covered by the client stage map
- [x] 4.2 Run a fixture build end to end and confirm the card moves through every stage, skips Improving when the review passes, and is replaced by the ready message
- [x] 4.3 Force a failure during drafting, press Retry, and confirm the card resumes at Drafting with earlier stages done
