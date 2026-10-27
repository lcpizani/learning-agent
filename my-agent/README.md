## Learning Agent

Turn "I want to learn X" into a researched plan, then stay on track with
check-ins, mastery checks and updates until you feel confident. A planner
agent proposes, an internal reviewer checks, and the learner decides.

Python 3.12, LangGraph and FastAPI, with a static dashboard. The design and
build spec live in the "My Agent: Design Doc" Claude Doc; [docs/what-this-agent-is.md](docs/what-this-agent-is.md) explains the agent in one page.

### What it does

- **Intake:** an interview form with every question at once, gated by the topic scope. The planner reads the answers in one call and judges breadth, subtopics and level; schedule, focus and approval rules come from the form as given. The answers are kept on the plan and prefill the next form.
- **Plan build:** the planner names a batch of searches over OpenAlex, Open Library, Wikipedia and, when `YOUTUBE_API_KEY` is set, YouTube; the app runs them and shows the planner a compact source list; one more batch reads the best results (at most 16 tool calls, 4 video searches; every plan needs a video when a good one exists, judged by a quality score, not only by channel). It drafts a plan from that list, code validates it, and an internal reviewer checks it for up to 2 rounds; a revision returns only what changed. Every step is saved, so Retry continues where a build stopped. You accept, edit or reject it.
- **Proposals and versions:** every change is a proposal. Your approval rules (Ask me everything, Small stuff is fine, Hands-off, or custom) decide what applies on its own. Every version is kept and can be restored.
- **Tracking:** a check-in the day after each session, a mastery check at the end of each module (written and graded by the reviewer, delivered by the planner), and a prompt when the plan ends. The **Check-ins** tab shows the one waiting (answer it there), the ones coming up and the past ones.
- **Reminders:** the app can't send email (it runs only while you use it), so **Add to Apple Calendar** (on the Plan page, in Check-ins, and offered when you accept a plan) puts your upcoming sessions in your calendar: each session at your study time, with a reminder 15 minutes before and links to what to watch or read. When the plan changes, the Plan page offers to update it; events keep their IDs, so moved sessions update and skipped ones are cancelled; a session removed from the plan stays in the calendar until you delete it. Links in chat messages are clickable.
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
model calls). Two are made up: `synthetic-injection.json`, for the
hidden-instruction test case, and `youtube.json`, shaped like YouTube Data API
responses until it is recorded with a key
(`YOUTUBE_API_KEY=... uv run --locked python fixtures/record_sources.py youtube`).

### Run with real models (development gateway, spends allowance)

In the class app store, open **Account → Local development token**, choose
funding, a model and a session ceiling, and create a token. Copy
`.env.example` to `.env` and fill in the gateway URL and token. Never commit
or share `.env`.

Videos need a key. To turn them on, create a YouTube Data API v3 key
in Google Cloud and set `YOUTUBE_API_KEY` in `.env`. A search returns at most 20
videos with their length and statistics (see `docs/decisions.md`) and uses 101 of the free 10,000 daily quota units. Without a key the planner uses papers, books and
Wikipedia only.

Visitors can also bring their own key: **Settings → Video search** tests it
with one YouTube request (1 quota unit) and saves it in their browser only. The
browser sends it with each request in the `X-YouTube-Key` header; the server
uses it for that request and never stores or traces it. A visitor's key wins
over `YOUTUBE_API_KEY`. This is how the hosted app gets videos, since `.env`
never goes into the ZIP.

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
