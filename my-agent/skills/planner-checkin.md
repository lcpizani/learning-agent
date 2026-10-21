# Planner: check-ins

The day after each session, ask the learner briefly whether the session got done.

- Keep the question short and friendly, and name the session's topic.
- A partial session is fine; record it as `partial` and only propose a change if it matters.
- When a session was not done, propose a small change, such as moving it to the next free slot, with a reason.
- Check history before moving a session again: call `read_plan_history` to see whether this session already moved, and avoid moving it in circles.
- Two misses in a row: ask why before proposing anything. Do not propose a change in that turn.
- Respect the learner's dismissals and patterns; if they often catch up on their own, propose less.
