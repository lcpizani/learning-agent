# What this agent is

The Learning Agent turns "I want to learn X" into a dated study plan built from real papers, books and articles, then keeps that plan honest as life happens. It interviews you, schedules sessions on a calendar, asks the next day whether you did them, tests whether you actually understood each module, and watches for new work worth adding. Every change it wants to make comes to you as a proposal unless you told it to handle that kind of change itself.

The same text, with a drawn diagram of the loop, is the "What this agent is" tab of the [Learning Agent design doc](https://claude.ai/artifact/So3jsJqxwgsaJwuMfBXzGS).

## How it works

```
Intake interview ──> Plan build ──> Calendar <──────────────────┐
                                       │ as the days pass       │
              ┌────────────────────────┼──────────────┐         │
              v                        v              v         │
          Check-in              Mastery check       Radar       │
              └────────────────────────┼──────────────┘         │
                                       │ plus your own requests │
                                       v   in chat              │
              Code and reviewer ──> Approval rules ──> New plan version
```

The top row runs once to build the plan. The middle row fires as the simulated or real days pass, and every change they suggest runs through the bottom row before it touches your calendar.

## What a learner gets

- **An intake interview.** It asks one question at a time: topic, focus (curiosity, research, industry or conversation), level, what you already know, your goal, weekly hours, timeframe and which days you study. It declines topics outside its scope, such as current affairs, and says why.
- **A plan built from real sources.** Modules with goals, prerequisites and resources found in OpenAlex (papers), Open Library (books), Wikipedia (articles) and YouTube (lectures and talks). Beginner modules start with something that teaches, not a research paper. Retracted papers never make it in.
- **A calendar.** Every module gets dated sessions on your study days, sized to your session length.
- **Day-after check-ins.** The day after a session it asks whether you did it. A miss leads to a proposed new date; two misses in a row make it ask what got in the way before it suggests anything.
- **Mastery checks.** At the end of a module it puts you in a realistic situation (for a research focus, explaining a paper's main claim and its weakness) and grades your answers. A fail proposes extra sessions on that module.
- **A radar.** Weekly or monthly, it searches for new work and proposes at most three additions worth your time.
- **A journal.** After each chat it writes down what you discussed, what was hard and how the pace felt, and it learns patterns that shape later plans.
- **A home dashboard.** One card per plan shows its state, the next session, progress and anything that needs your attention.

## The learner stays in charge

The agent never edits your plan behind your back. Every change, whether from a check-in, a mastery check, the radar or your own chat request, goes through one path: code validates it, a separate reviewer checks big changes, then your approval rules decide whether it applies on its own or waits as a proposal.

| Approval rule | What the agent may change without asking |
| --- | --- |
| Ask me everything | Nothing; every change is a proposal |
| Small stuff is fine | Moving a session by one day, and adding optional readings |
| Hands-off | Everything except removing a module or extending the whole plan |
| Custom | Rules you write per kind of change, with limits such as "moves up to 3 days" |

You can accept, edit or dismiss each proposal. Every accepted change creates a new plan version, past versions are never altered, and any of them can be restored. Plans are archived, never deleted.

## How it is built

For the full technical picture, see [architecture.md](architecture.md).

Two model roles share the work. The planner talks to you, researches and drafts. A separate reviewer critiques plans and grades mastery checks, and it never sees the planner's conversation, so it judges the work rather than the pitch. Rules, dates and validation live in plain code, not in the model.

| Part | What it is |
| --- | --- |
| Workflows | Seven LangGraph graphs: intake, plan build, check-in, mastery, journal, radar and endings. Long flows pause for your answer and resume where they stopped. |
| Plan build | Up to 12 research calls, a draft, code validation, then up to 2 review rounds where the planner fixes or defends each issue. |
| Sources | OpenAlex for papers, Open Library for books, Wikipedia for articles, YouTube for lectures (optional, needs `YOUTUBE_API_KEY`; at most 20 videos per search, see [decisions](decisions.md)). |
| Instructions | 13 Markdown skills, one per job and one per learning focus. |
| Plan changes | A fixed set of 10 operations (move a session, add a resource, extend a module and so on), applied by pure code. |
| App | Python 3.12 with FastAPI and a plain JavaScript dashboard. |
| Run modes | Fixture mode runs every flow with scripted model replies and recorded sources, at no cost. Development mode calls a real model through the class gateway. Hosted mode runs on the class platform, with the model key kept on the server. |
| Trace | A developer view that shows every model call, tool call, review round and rule decision. |

## Where it stands

Every flow works end to end in fixture mode: 231 automated tests pass, and a 43-check browser run passes on desktop and phone widths. A "Next day" button moves a simulated clock, so a demo can show check-ins, mastery checks and the radar in minutes.

- [ ] First run against a real model through the class gateway (milestone 12)
- [ ] Upload to the class platform by Oct 27
- [ ] Demo Day on Oct 29
- [ ] Later: check-ins by Telegram or email instead of only in the app
