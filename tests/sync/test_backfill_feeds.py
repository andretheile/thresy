"""History import of Garmin feeds: chunks, resuming, skipping, errors, activity feeds."""

from __future__ import annotations

from datetime import timedelta

import pytest

from tests.sync.helpers import make_config
from tests.sync.test_backfill import NOW, SINCE, TODAY, history
from thresy.garmin.errors import GarminError, GarminNetworkError, GarminNotFound
from thresy.sync import feeds as sync_feeds
from thresy.sync import state
from thresy.sync.backfill import backfill

pytestmark = pytest.mark.db

FEEDS = ("training_status", "stress", "body_battery")  # stress has no history method
ALL_CHUNKS = [
    ("2030-01-01", "2030-01-28"),
    ("2030-01-29", "2030-02-25"),
    ("2030-02-26", "2030-02-28"),
]


def stored(conn, feed: str) -> list[str]:
    rows = conn.execute(
        "SELECT key FROM garmin_payloads WHERE feed = %s ORDER BY key", (feed,)
    ).fetchall()
    return [r["key"] for r in rows]


@pytest.fixture
def config(tmp_path):
    return make_config(tmp_path, feeds_include=FEEDS)


@pytest.fixture
def fake():
    fake = history()
    fake.set_feed("training_status_history", {"weekly": [1, 2], "displayName": "x"})
    fake.set_feed("body_battery_history", [{"charged": 50}])
    return fake


def run(conn, fake, config, **kw):
    kw.setdefault("now", NOW)
    kw.setdefault("sleep", lambda _s: None)
    return backfill(conn, fake, config, since=SINCE, until=TODAY, **kw)


def test_history_is_fetched_in_chunks_feed_by_feed_and_stored_raw(conn, fake, config) -> None:
    events = []
    result = run(conn, fake, config, on_progress=lambda p, note: events.append((p, note)))
    assert result.finished and result.feed_chunks == 6 and result.feed_payloads == 6
    assert fake.feed_calls() == [("training_status_history", c) for c in ALL_CHUNKS] + [
        ("body_battery_history", c) for c in ALL_CHUNKS
    ]
    assert stored(conn, "training_status_history") == [f"{a}/{b}" for a, b in ALL_CHUNKS]
    row = conn.execute(
        "SELECT day, raw, fetched_at FROM garmin_payloads WHERE feed = 'training_status_history'"
        " ORDER BY day LIMIT 1"
    ).fetchone()
    assert row["day"] == SINCE and row["raw"] == {"weekly": [1, 2]} and row["fetched_at"] == NOW
    # Progress: activities, wellness, then one line per feed chunk, ending at 1.0.
    progress = [p for p, _ in events]
    assert progress == sorted(progress) and progress[-1] == 1.0
    feed_notes = [note for _, note in events if note.startswith("feeds ")]
    assert feed_notes[0] == "feeds training_status_history 2030-01" and len(feed_notes) == 6
    # The day feeds themselves (today's payloads) belong to the poller.
    assert stored(conn, "training_status") == [] and fake.feed_calls("stress") == []


def test_no_feeds_and_the_feed_settings_are_respected(conn, fake, tmp_path) -> None:
    run(conn, fake, make_config(tmp_path, feeds_include=FEEDS), feeds=False)
    assert fake.feed_calls() == []
    assert state.get(conn, state.BACKFILL)["params"]["feeds"] is False
    config = make_config(tmp_path, feeds_include=FEEDS, feeds_exclude=("body_battery",))
    run(conn, fake, config)
    assert {name for name, _ in fake.feed_calls()} == {"training_status_history"}


def test_interrupted_feed_history_resumes_and_complete_chunks_are_skipped(
    conn, fake, config
) -> None:
    def stop() -> bool:
        return len(fake.feed_calls()) >= 4

    first = run(conn, fake, config, should_stop=stop)
    assert first.stopped_early and len(fake.feed_calls()) == 4
    fake.calls.clear()
    second = run(conn, fake, config)
    assert second.resumed and second.finished
    assert fake.feed_calls() == [("body_battery_history", c) for c in ALL_CHUNKS[1:]]

    # Starting over: chunks fetched after their last day was final are skipped. The last one
    # ends yesterday, which is not final yet at NOW.
    fake.calls.clear()
    third = run(conn, fake, config, now=NOW + timedelta(hours=1))
    assert not third.resumed and third.feed_chunks_skipped == 4 and third.feed_chunks == 2
    assert {args for _, args in fake.feed_calls()} == {ALL_CHUNKS[-1]}


def test_a_job_from_before_feeds_still_resumes(conn, fake, config) -> None:
    old = {
        "params": {
            "since": SINCE.isoformat(),
            "until": (TODAY - timedelta(days=1)).isoformat(),
            "wellness": True,
            "fit": True,
        },
        "started_at": state.iso(NOW),
        "activities_done_through": (TODAY - timedelta(days=1)).isoformat(),
        "wellness_done_through": (TODAY - timedelta(days=1)).isoformat(),
    }
    state.put(conn, state.BACKFILL, old)
    result = run(conn, fake, config)
    assert result.resumed and result.finished and result.feed_chunks == 6
    assert fake.call_count("get_activities_by_date") == 0


def test_feed_errors(conn, fake, config) -> None:
    chunk = ALL_CHUNKS[0]
    fake.fail_feed(
        "training_status_history", GarminError("API call client error (403): x"), args=chunk
    )
    fake.fail_feed("body_battery_history", GarminNotFound("404"), args=chunk)
    result = run(conn, fake, config)
    assert result.finished
    # 403: the feed is skipped for the rest of the run; 404: only that chunk.
    assert fake.feed_calls("training_status_history") == [chunk]
    assert fake.feed_calls("body_battery_history") == ALL_CHUNKS
    assert any("training_status skipped" in w and "403" in w for w in result.warnings)
    assert any("body_battery_history 2030-01-01/2030-01-28" in w for w in result.warnings)


def test_network_errors_in_a_row_stop_the_backfill_resumably(conn, fake, config) -> None:
    fake.fail_feed("training_status_history", *[GarminNetworkError("down")] * 3)
    with pytest.raises(GarminNetworkError):
        run(conn, fake, config)
    job = state.get(conn, state.BACKFILL)
    assert job["feeds_done"] == {"training_status": ALL_CHUNKS[1][1]}
    fake.calls.clear()
    result = run(conn, fake, config)
    assert result.resumed and result.finished
    assert fake.feed_calls("body_battery_history") == ALL_CHUNKS
    # The two chunks that failed are fetched again when the backfill starts over.
    fake.calls.clear()
    run(conn, fake, config)
    assert fake.feed_calls("training_status_history") == [*ALL_CHUNKS[:2], ALL_CHUNKS[-1]]


def test_feeds_the_poller_found_unavailable_are_skipped(conn, fake, config) -> None:
    until = state.iso(NOW + timedelta(days=3))
    state.put(conn, sync_feeds.STATE_KEY, {"feeds": {"body_battery": {"unavailable_until": until}}})
    result = run(conn, fake, config)
    assert {name for name, _ in fake.feed_calls()} == {"training_status_history"}
    assert any("body_battery skipped" in w for w in result.warnings)


def test_activity_feeds_are_opt_in_and_their_cost_is_counted(conn, tmp_path) -> None:
    config = make_config(tmp_path, feeds_include=("typed_splits", "power_time_in_zones"))
    fake = history()
    fake.set_feed("typed_splits", {"splits": [1]})
    result = run(conn, fake, config)
    # Six runs with power: two feeds each.
    assert result.activity_feed_requests_skipped == 12 and fake.feed_calls() == []

    events = []
    result = run(conn, fake, config, activity_feeds=True, on_progress=lambda p, n: events.append(n))
    assert result.activity_feed_requests == 12 and result.activity_feed_payloads == 6
    assert result.activity_feed_requests_skipped == 0
    assert len(stored(conn, "typed_splits")) == 6 and stored(conn, "power_time_in_zones") == []
    assert events[-1].startswith("activity feeds 2030-")
    # Done activities are remembered; stored payloads are never requested again.
    fake.calls.clear()
    again = run(conn, fake, config, activity_feeds=True)
    assert again.activity_feed_requests == 6  # only the empty power zones, after a restart
    assert {name for name, _ in fake.feed_calls()} == {"power_time_in_zones"}


def test_activity_feeds_follow_the_stored_sport_family(conn, tmp_path) -> None:
    config = make_config(tmp_path, feeds_include=("exercise_sets", "typed_splits"))
    run(conn, history(), config, feeds=False, wellness=False, fit=False)
    conn.execute("UPDATE activities SET sport = 'strength' WHERE id = 8000")
    work = {
        row["id"]: [f.name for f in todo]
        for row, todo in sync_feeds.activity_feed_work(conn, config, SINCE, TODAY)
    }
    assert work[8000] == ["typed_splits", "exercise_sets"]
    assert work[8010] == ["typed_splits"]  # a run
