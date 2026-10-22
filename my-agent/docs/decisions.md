# Decisions

Choices we made on purpose, with the reason and what would change them. Newest first.

## At most 20 videos per YouTube search

**Date:** 2026-10-22

**Decision:** `search_videos` returns at most 20 videos per search, and 20 is also the default, so a search returns a full page unless the planner asks for fewer.

**Why:**
- Plans were full of research papers, so the planner needs a wide choice of lectures to find the good ones (university and course channels) among the noise.
- Quota does not limit the size. A YouTube search costs 100 quota units whether it returns 5 videos or 50, out of 10,000 free units a day.
- The limit is context size. Every result goes into the planner's context, and 20 results already need about 7,600 characters. Video searches therefore get a 9,000-character response cap (other tools keep 6,000), and the description preview in search results is cut to 120 characters. `read_video` still returns the full description.

**What would change it:** if plans miss good lectures that a bigger page would have found, raise the limit. The API allows up to 50.

**How to change it:** set `MAX_RESULTS` in `app/tools/youtube.py`. The tool's argument limit, its default and the description the model sees all read from it. Also raise `OBSERVATION_LIMITS["search_videos"]` in `app/tools/registry.py` so the larger page fits; `test_a_full_page_of_videos_fits_in_one_observation` in `tests/test_tools.py` checks this.
