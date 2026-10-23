# Decisions

Choices we made on purpose, with the reason and what would change them. Newest first.

## An explicit change request always becomes a proposal

**Date:** 2026-10-22

**Decision:** when the learner explicitly asks to change their plan, in any conversation, the planner must propose it in that same turn. Chat turns carry a typed `learner_asked_for_change` flag; check-ins and mastery checks hand the request to the plan chat (`plan_change_request`). If a turn carries no change, the planner gets one correction, and if it still carries none the learner sees "Nothing in your plan has changed yet". Big changes to an accepted plan are written as operations, not refused, and `add_module` can now place a module before another.

**Why:**
- Learners were told "I'm proposing this now" and then nothing appeared, because the model agreed in words but filled no change. The application only acts on typed fields.
- A check-in agent only sees one session, and a mastery check could not change the plan at all, so requests there were lost.
- Proposals are safe to make: the learner still accepts, edits or dismisses each one, and their approval rules still apply. Acting on a best reading costs one dismissal at worst; ignoring a request costs trust.

**What would change it:** if learners get proposals they did not want (dismissed with "not needed"), tighten when `learner_asked_for_change` is set, or ask before proposing more often via `waiting_for_answer`.

## Videos are required, and judged by quality rather than channel

**Date:** 2026-10-22

**Decision:** every plan build has a separate video step after the text research, with its own budget of 4 tool calls. The draft must cite at least one video whenever the search found one that is not rated weak. Each video gets a 0-100 quality score with a strong, good or weak rating and the reasons. A university or course channel is a bonus in that score, not a requirement.

**Why:**
- In real runs the planner never called `search_videos`. The prompt said "when you have it", and the 12 research calls went to papers, so plans had no videos even after a learner rejected one for having too few. The planner even said it had found videos when it had not searched for any.
- Asking in the prompt is not enough with small models, so code enforces it: the video step always runs, a planner that answers without searching is asked once more, and validation sends a video-less draft back to the fix step with the best videos found.
- Trusted channels alone are too narrow: many good explainers and documentaries come from ordinary channels. The score (`assess_video` in `app/tools/youtube.py`) weighs likes per view, views for the video's age, a length that can teach in a session (8 to 120 minutes), and captions, adds 10 for a trusted channel, and takes 30 off a clickbait title. Hidden statistics are neutral.
- A search fetches the length and statistics of all its hits in one extra `videos` request (1 quota unit), so the planner can judge results without spending calls on reads.

**What would change it:** if weak videos get into plans, raise the "good" threshold (45) or weight the trusted channel more. If plans that cannot have a useful video get stuck in the fix step, relax the rule to the foundation modules only.

## At most 20 videos per YouTube search

**Date:** 2026-10-22

**Decision:** `search_videos` returns at most 20 videos per search, and 20 is also the default, so a search returns a full page unless the planner asks for fewer.

**Why:**
- Plans were full of research papers, so the planner needs a wide choice of lectures to find the good ones (university and course channels) among the noise.
- Quota does not limit the size. A YouTube search costs 100 quota units whether it returns 5 videos or 50, out of 10,000 free units a day.
- The limit is context size. Every result goes into the planner's context, and 20 results with their statistics and quality need up to about 11,400 characters. Video searches therefore get a 14,000-character response cap (other tools keep 6,000), and the description preview in search results is cut to 120 characters. `read_video` still returns the full description.

**What would change it:** if plans miss good lectures that a bigger page would have found, raise the limit. The API allows up to 50.

**Update (2026-10-23):** the plan build now carries every search result in a source list that later calls repeat, so it asks for 5 videos per search when the planner names no limit (`DEFAULT_LIMITS` in `app/graphs/plan_build.py`). The tool's own default stays 20, and the planner can still ask for more.

**How to change it:** set `MAX_RESULTS` in `app/tools/youtube.py`. The tool's argument limit, its default and the description the model sees all read from it. Also raise `OBSERVATION_LIMITS["search_videos"]` in `app/tools/registry.py` so the larger page fits; `test_a_full_page_of_videos_fits_in_one_observation` in `tests/test_tools.py` checks this.
