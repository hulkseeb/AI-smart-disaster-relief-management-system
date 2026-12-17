"""Feature 6: change detection, SSE stream and timeline merging (no database needed)."""
import asyncio

from app.services import live_service as live


def test_diff_names_only_changed_sources():
    old = {"alerts": (1.0, 5.0), "stock": (100.0,), "reports": (3.0,)}
    assert live.diff(old, {"alerts": (1.0, 6.0), "stock": (100.0,), "reports": (3.0,)}) == ["alerts"]
    assert live.diff(old, dict(old)) == []


def make_feed(sequence):
    feed = live.ChangeFeed(min_interval=0)
    it = iter(sequence)
    feed._fingerprint = lambda: next(it)
    return feed


def test_first_look_is_not_a_change_then_changes_increment_seq():
    feed = make_feed([{"a": (1,)}, {"a": (1,)}, {"a": (2,)}, {"a": (2,), "b": (1,)}])
    feed.refresh(); assert feed.seq == 0
    feed.refresh(); assert feed.seq == 0
    feed.refresh(); assert feed.seq == 1
    feed.refresh(); assert feed.seq == 2
    assert feed.since(0) == (2, ["a", "b"]) and feed.since(1) == (2, ["b"]) and feed.since(2) == (2, [])


def test_a_browser_that_was_away_too_long_is_told_to_refresh_everything():
    feed = live.ChangeFeed(min_interval=0, history=2)
    seq = iter({"a": (i,)} for i in range(6)); feed._fingerprint = lambda: next(seq)
    for _ in range(6):
        feed.refresh()
    assert feed.since(0)[1][0] == "all"


def test_refresh_is_rate_limited_so_many_browsers_cost_one_query_set():
    calls = []
    feed = live.ChangeFeed(min_interval=60); feed._fingerprint = lambda: calls.append(1) or {"a": (1,)}
    for _ in range(50):
        feed.refresh()
    assert len(calls) == 1


def test_timeline_merge_is_newest_first_and_limited():
    a = [{"key": "alert:1", "time": "2026-11-01 10:00:00"}, {"key": "alert:2", "time": "2026-11-03 10:00:00"}]
    b = [{"key": "delivery:9", "time": "2026-11-02 10:00:00"}, {"key": "bad", "time": None}]
    assert [e["key"] for e in live.merge_events([a, b], 3)] == ["alert:2", "delivery:9", "alert:1"]


def test_sse_message_format():
    assert live.sse("change", {"seq": 3}, 3) == 'id: 3\nevent: change\ndata: {"seq": 3}\n\n'


def test_stream_sends_hello_change_and_heartbeat():
    feed = make_feed([{"a": (1,)}] * 3 + [{"a": (2,)}] * 20)
    state = {"n": 0}

    async def disconnected():
        state["n"] += 1
        return state["n"] > 8

    async def run():
        return [chunk async for chunk in live.event_stream(disconnected, feed, poll_seconds=0.001, ping_every=3)]

    out = "".join(asyncio.run(run()))
    assert out.startswith("retry: 3000") and "event: hello" in out
    assert 'event: change' in out and '"reasons": ["a"]' in out and ": ping" in out
