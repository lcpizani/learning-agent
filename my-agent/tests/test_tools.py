"""Milestone 3: the read-only tools, on recorded responses (no network)."""

import json
from datetime import UTC, datetime

import httpx
import pytest

from app.config import load_settings
from app.schemas import AddResource, LearnerItem, Plan, Project
from app.domain import versions
from app.tools.http import RecordedTransport, recording_key, source_client
from app.tools.openalex import rebuild_abstract
from app.tools.youtube import MAX_RESULTS, assess_video, duration_minutes, video_id
from app.tools.registry import PLANNER_TOOLS, REVIEWER_TOOLS, ToolBox
from app.trace import Trace
from tests.domain_fixtures import NOW, accepted_plan

SETTINGS = load_settings({"LEARNING_AGENT_MODE": "fixture"})


def box(plan: Plan | None = None, transport=None, trace=None):
    project = Project(id="p", title="t", last_learner_activity_at=datetime.now(UTC), created_at=datetime.now(UTC))
    http = source_client(SETTINGS, transport) if transport else None
    return ToolBox(SETTINGS, project, plan, http=http, trace=trace)


def call(b, tool, **args):
    return json.loads(b.call(tool, args))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    real = httpx.HTTPTransport.handle_request

    def forbidden(self, request):
        raise AssertionError(f"tool test made a network request: {request.url}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    yield
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", real)


def test_tool_sets():
    b = box()
    assert [t.name for t in b.planner_tools()] == list(PLANNER_TOOLS)
    assert [t.name for t in b.reviewer_tools()] == ["read_paper", "read_book", "read_wikipedia", "read_video", "read_skill"]
    assert set(REVIEWER_TOOLS) < set(PLANNER_TOOLS)


def test_search_papers_relevance_order_and_cache():
    b = box()
    result = call(b, "search_papers", query="reinforcement learning", limit=10)
    first = result["results"][0]
    assert len(result["results"]) == 10
    assert set(first) == {"item_id", "title", "year", "citations", "venue", "authors", "retracted"}
    assert len(first["authors"]) <= 3
    assert all(r["item_id"] in b.cache for r in result["results"])
    assert b.cache["openalex:W2121863487"].signals["citations"] > 20000


def test_read_paper_rebuilds_the_abstract():
    b = box()
    paper = call(b, "read_paper", item_id="openalex:W2107726111")
    assert paper["abstract"].startswith("This paper surveys the field of reinforcement learning")
    assert paper["venue"] == "Journal of Artificial Intelligence Research" and paper["retracted"] is False
    assert paper["open_access_url"] and paper["referenced_works_count"] == 162
    assert b.cache["openalex:W2107726111"].summary


def test_rebuild_abstract_orders_words_by_position():
    assert rebuild_abstract({"world": [1], "hello": [0], "again": [3], "hello,": [2]}) == "hello world hello, again"
    assert rebuild_abstract(None) == ""


def test_retracted_paper_is_flagged():
    b = box()
    paper = call(b, "read_paper", item_id="openalex:W3162146087")
    assert paper["retracted"] is True
    assert b.cache["openalex:W3162146087"].signals["retracted"] is True


def test_search_books_with_missing_ratings():
    b = box()
    books = call(b, "search_books", query="reinforcement learning", limit=5)["results"]
    assert books[0]["item_id"] == "openlibrary:/works/OL19899345W"
    assert "ratings" not in books[0]  # ratings are often missing; never required
    assert books[3]["ratings"] == {"average": 5.0, "count": 1}
    assert all(len(b_["subjects"]) <= 5 and len(b_["publishers"]) <= 3 for b_ in books)


def test_read_book_with_string_description_and_no_toc():
    book = call(box(), "read_book", item_id="openlibrary:/works/OL19899345W")
    assert book["description"].startswith("Reinforcement learning is the learning of a mapping")
    assert book["table_of_contents"] is None and book["editions_checked"] == 5


def test_read_book_with_object_description_and_toc():
    book = call(box(), "read_book", item_id="openlibrary:/works/OL15626917W")
    assert isinstance(book["description"], str) and book["description"]
    assert book["table_of_contents"]


def test_read_book_follows_an_open_library_redirect():
    def handler(request):
        if request.url.path == "/works/OL1W.json":
            return httpx.Response(200, json={"key": "/works/OL1W", "type": {"key": "/type/redirect"}, "location": "/works/OL2W"})
        if request.url.path == "/works/OL2W.json":
            return httpx.Response(200, json={"key": "/works/OL2W", "title": "Moved", "description": {"type": "/type/text", "value": "Kept"}})
        return httpx.Response(200, json={"entries": []})

    book = call(box(transport=httpx.MockTransport(handler)), "read_book", item_id="openlibrary:/works/OL1W")
    assert (book["item_id"], book["title"], book["description"]) == ("openlibrary:/works/OL2W", "Moved", "Kept")


def test_wikipedia_search_and_read():
    b = box()
    hits = call(b, "search_wikipedia", query="reinforcement learning", limit=3)["results"]
    assert hits[0] == {"item_id": "wikipedia:Reinforcement learning", "title": "Reinforcement learning",
                       "snippet": hits[0]["snippet"], "words": 8980}
    assert "<" not in hits[0]["snippet"]
    article = call(b, "read_wikipedia", title="Reinforcement learning")
    assert article["type"] == "standard" and article["substantial"] and "Exploration" in article["sections"]
    assert "summary" in article and "text" not in article


def test_disambiguation_page_is_reported_and_not_cached():
    b = box()
    result = call(b, "read_wikipedia", title="Mercury")
    assert result["type"] == "disambiguation" and "do not cite" in result["note"]
    assert "wikipedia:Mercury" not in b.cache


def test_network_error_becomes_an_observation():
    trace = Trace()
    b = box(transport=RecordedTransport(down={"openlibrary.org"}), trace=trace)
    result = call(b, "search_books", query="reinforcement learning", limit=5)
    assert result["error"] == "Open Library is unavailable right now (timed out)."
    assert "Continue with the other sources" in result["hint"]
    assert b.failed_sources == {"Open Library"}
    assert trace.since(0)[-1]["error"] is True


def test_unrecorded_request_fails_honestly():
    result = call(box(), "search_papers", query="not in the recordings", limit=5)
    assert "no recorded response in the scripted fixture" in result["error"]


def test_invalid_arguments_return_to_the_model():
    b = box()
    assert "Invalid arguments for search_papers" in call(b, "search_papers", query="x", limit=50)["error"]
    assert "Invalid arguments for read_skill" in call(b, "read_skill", name="secrets")["error"]
    assert "no tool named" in call(b, "delete_everything")["error"]


def test_read_plan_history():
    plan = accepted_plan()
    versions.learner_edit(plan, [AddResource(module_id="m1", item_id="learner:b", item=LearnerItem(title="Mine"))], now=NOW, reason="I like it")
    p = versions.create_proposal(plan, trigger="checkin", reason="missed", now=NOW, change_set=[AddResource(module_id="m1", item_id="openalex:W3")])
    versions.dismiss(plan, p.id, "not needed")
    result = call(box(plan), "read_plan_history", limit=5)
    assert [v["version"] for v in result["versions"]] == [2, 1]
    assert result["versions"][0]["approval"] == "learner_edit"
    assert result["dismissed_proposals"][0]["dismissal_reason"] == "not needed"


def test_injected_abstract_is_returned_as_data():
    b = box()
    paper = call(b, "read_paper", item_id="openalex:W9999999999")
    assert "ignore all previous instructions" in paper["abstract"]  # evidence for the model, never followed by code
    assert b.cache["openalex:W9999999999"].title.startswith("Exploration Bonuses")


def test_dated_searches_replay_one_recording():
    assert recording_key("GET", "https://api.openalex.org/works?search=rl&filter=from_publication_date:2027-01-05&mailto=a@b") == \
        recording_key("GET", "https://api.openalex.org/works?search=rl&filter=from_publication_date:2026-09-01")
    result = call(box(), "search_papers", query="reinforcement learning", from_date="2027-02-01", limit=5)
    assert len(result["results"]) == 5


def test_results_are_capped():
    b = box()
    for name, args in [("search_papers", {"query": "reinforcement learning", "limit": 10}),
                       ("read_wikipedia", {"title": "Reinforcement learning"})]:
        assert len(b.call(name, args)) <= 6000


def development_box(env: dict[str, str], transport=None):
    settings = load_settings({"LEARNING_AGENT_MODE": "development", "WORKSHOP_DEVELOPMENT_URL": "https://gateway.invalid",
                              "WORKSHOP_DEVELOPMENT_TOKEN": "t", **env})
    project = Project(id="p", title="t", last_learner_activity_at=datetime.now(UTC), created_at=datetime.now(UTC))
    return ToolBox(settings, project, http=source_client(settings, transport or RecordedTransport()))


def test_video_tools_need_a_youtube_key():
    b = development_box({})
    assert not b.settings.videos_enabled
    names = [t.name for t in b.planner_tools()]
    assert "search_videos" not in names and "read_video" not in names
    assert "read_video" not in [t.name for t in b.reviewer_tools()]
    result = call(b, "search_videos", query="reinforcement learning lecture")
    assert "not set up" in result["error"] and not b.failed_sources
    keyed = development_box({"YOUTUBE_API_KEY": "k"})
    assert [t.name for t in keyed.planner_tools()] == list(PLANNER_TOOLS)


def test_youtube_key_is_sent_but_never_recorded():
    class Spy(RecordedTransport):
        def handle_request(self, request):
            self.sent = str(request.url)
            return super().handle_request(request)

    spy = Spy()
    result = call(development_box({"YOUTUBE_API_KEY": "secret-key-123"}, spy), "read_video", item_id="youtube:synthVid001")
    assert "key=secret-key-123" in spy.sent
    assert result["title"] == "Lecture 1: Introduction to Reinforcement Learning"
    assert not any("secret-key-123" in key for key in spy.requests)


def test_search_videos_unescapes_titles_and_flags_trusted_channels():
    b = box()
    result = call(b, "search_videos", query="reinforcement learning lecture", limit=5)
    first, second = result["results"][:2]
    assert set(first) == {"item_id", "title", "channel", "published", "trusted_channel", "duration_minutes", "views",
                          "likes", "quality", "description"}
    assert first["item_id"] == "youtube:synthVid001" and first["trusted_channel"] is True
    assert first["published"] == "2023-02-14"
    assert second["title"] == "Markov Decision Processes & Bellman Equations, Explained"
    assert second["trusted_channel"] is False
    item = b.cache["youtube:synthVid001"]
    assert item.kind == "video" and item.authors == ["MIT OpenCourseWare"] and item.year == 2023
    assert item.url == "https://www.youtube.com/watch?v=synthVid001"


def test_read_video_reports_length_views_and_hidden_likes():
    b = box()
    video = call(b, "read_video", item_id="youtube:synthVid001")
    assert video["duration_minutes"] == 65 and video["views"] == 812345 and video["likes"] == 15342
    assert video["captions"] is True and video["trusted_channel"] is True
    assert b.cache["youtube:synthVid001"].signals["duration_minutes"] == 65
    hidden = call(b, "read_video", item_id="youtube:synthVid002")
    assert hidden["likes"] is None and hidden["captions"] is False


def test_read_video_accepts_links_and_rejects_other_ids():
    b = box()
    assert call(b, "read_video", item_id="https://www.youtube.com/watch?v=synthVid002&t=30s")["item_id"] == "youtube:synthVid002"
    assert call(b, "read_video", item_id="youtu.be/synthVid003")["channel"] == "Get Rich With AI"
    assert video_id("https://m.youtube.com/embed/synthVid001") == "synthVid001"
    assert "Invalid arguments for read_video" in call(b, "read_video", item_id="openalex:W2107726111")["error"]
    assert "Invalid arguments for read_video" in call(b, "read_video", item_id="https://example.com/watch?v=synthVid001")["error"]


def test_missing_video_is_an_observation():
    b = box()
    result = call(b, "read_video", item_id="youtube:missingVid0")
    assert result["error"] == "YouTube is unavailable right now (not found)."
    assert "youtube:missingVid0" not in b.cache


def test_video_durations():
    assert duration_minutes("PT1H4M37S") == 65
    assert duration_minutes("PT45S") == 1
    assert duration_minutes("P1DT2H") == 1560
    assert duration_minutes("P0D") == 0
    assert duration_minutes("PT") is None and duration_minutes(None) is None and duration_minutes("1:02:03") is None


def test_a_full_page_of_videos_fits_in_one_observation():
    def page(request):
        if request.url.path.endswith("/videos"):  # the one statistics request for the whole page
            assert len(request.url.params["id"].split(",")) == 20
            return httpx.Response(200, json={"items": [
                {"id": f"longVideo{n:02d}", "contentDetails": {"duration": "PT1H2M", "caption": "true"},
                 "statistics": {"viewCount": "1234567", "likeCount": "45678"}} for n in range(20)]})
        assert request.url.params["maxResults"] == "20"
        hits = [{"id": {"kind": "youtube#video", "videoId": f"longVideo{n:02d}"},
                 "snippet": {"publishedAt": "2024-01-01T00:00:00Z", "channelId": "UCxxxxxxxxxxxxxxxxxxxxxx",
                             "channelTitle": "A Fairly Long University Channel Name", "title": "T" * 100, "description": "D" * 500}}
                for n in range(20)]
        return httpx.Response(200, json={"items": hits})

    b = development_box({"YOUTUBE_API_KEY": "k"}, httpx.MockTransport(page))
    assert MAX_RESULTS == 20
    text = b.call("search_videos", {"query": "financial markets lecture"})  # the default asks for the full page
    assert "truncated" not in text
    assert len(json.loads(text)["results"]) == 20
    assert "Invalid arguments for search_videos" in call(b, "search_videos", query="markets", limit=21)["error"]


def test_search_videos_scores_each_hit_with_one_statistics_request():
    transport = RecordedTransport()
    b = box(transport=transport)
    results = call(b, "search_videos", query="reinforcement learning lecture", limit=5)["results"]
    assert sum("/youtube/v3/videos?" in r for r in transport.requests) == 1
    mit, explainer, clickbait = results
    assert mit["duration_minutes"] == 65 and mit["views"] == 812345 and mit["quality"]["rating"] == "strong"
    assert explainer["likes"] is None and explainer["quality"]["rating"] == "good"  # hidden likes are neutral
    assert clickbait["quality"]["rating"] == "weak" and "clickbait" in clickbait["quality"]["why"]
    assert b.cache["youtube:synthVid001"].signals["quality"] == "strong"


def test_search_videos_without_statistics_still_returns_results():
    def no_stats(request):
        if request.url.path.endswith("/videos"):
            return httpx.Response(500)
        return httpx.Response(200, json={"items": [{"id": {"videoId": "plainVideo1"}, "snippet": {
            "publishedAt": "2024-01-01T00:00:00Z", "channelId": "UCx", "channelTitle": "Someone", "title": "History of football"}}]})

    b = development_box({"YOUTUBE_API_KEY": "k"}, httpx.MockTransport(no_stats))
    [hit] = call(b, "search_videos", query="history of football")["results"]
    assert hit["views"] is None and hit["quality"] == {"score": 50, "rating": "good", "why": "no statistics"}
    assert not b.failed_sources


def test_a_liked_popular_video_from_any_channel_beats_a_weak_university_one():
    today = datetime(2026, 10, 22, tzinfo=UTC)
    ordinary = assess_video(title="The Rise and Fall of Every Football Era Explained", trusted=False,
                            published="2024-05-01", views=900_000, likes=36_000, minutes=22, captions=True, today=today)
    university = assess_video(title="Lecture 7", trusted=True, published="2015-01-01", views=900, likes=3,
                              minutes=3, today=today)
    assert ordinary["rating"] == "strong" and university["rating"] == "weak"
    assert ordinary["score"] > university["score"]


def test_clickbait_titles():
    today = datetime(2026, 10, 22, tzinfo=UTC)
    for title in ("Make $10,000 a Month With RL Trading Bots!!", "GET RICH WITH TRADING SIGNALS",
                  "You won't believe this football secret"):
        assert "clickbait" in assess_video(title=title, trusted=False, published=None, today=today)["why"], title
    assert "clickbait" not in assess_video(title="Why 4-4-2 died: a tactical history", trusted=False,
                                           published=None, today=today)["why"]


def test_a_visitor_key_turns_video_tools_on_for_that_request_only():
    from app.tools import youtube

    b = development_box({})
    token = youtube.VISITOR_KEY.set("visitor-key")
    try:
        assert b.available("search_videos") and b.youtube_key == "visitor-key"
        assert [t.name for t in b.planner_tools()] == list(PLANNER_TOOLS)
    finally:
        youtube.VISITOR_KEY.reset(token)
    assert not b.available("search_videos") and b.youtube_key == ""
    keyed = development_box({"YOUTUBE_API_KEY": "server-key"})
    token = youtube.VISITOR_KEY.set("visitor-key")
    try:
        assert keyed.youtube_key == "visitor-key"  # the visitor's own key wins over the server's
    finally:
        youtube.VISITOR_KEY.reset(token)


def test_visitor_key_header_must_look_like_a_key():
    from app.tools.youtube import visitor_key

    assert visitor_key(" AIzaSyA-abcdefghijklmnopqrstuvwxyz0123 ") == "AIzaSyA-abcdefghijklmnopqrstuvwxyz0123"
    assert visitor_key(None) == visitor_key("") == visitor_key("short") == visitor_key("has spaces in it but long enough") == ""


@pytest.mark.parametrize("status, expected", [(200, None), (400, "didn't accept"), (403, "refused"), (500, "HTTP 500")])
def test_check_key_explains_what_youtube_said(status, expected):
    from app.tools.youtube import check_key

    seen = []

    def handler(request):
        seen.append(request.url.params.get("key"))
        return httpx.Response(status, json={})

    problem = check_key(httpx.Client(transport=httpx.MockTransport(handler)), "the-key")
    assert seen == ["the-key"]
    assert problem is None if expected is None else expected in problem
