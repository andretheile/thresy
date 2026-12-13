"""Garmin feeds in sync passes: due logic, priority, cap, budget, errors, storage."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from tests.sync.helpers import StaticProvider, activity_at, fit_file, make_config, zipped
from thresy import store
from thresy.garmin import feeds as registry
from thresy.garmin.errors import (
    GarminAuthError,
    GarminError,
    GarminNetworkError,
    GarminNotFound,
    GarminRateLimited,
)
from thresy.garmin.fake import FakeGarminClient
from thresy.sync import feeds as sync_feeds
from thresy.sync import passes, state
from thresy.sync.passes import run_pass, sync_once

pytestmark = pytest.mark.db

TODAY = date(2030, 1, 2)
YESTERDAY = TODAY - timedelta(days=1)
SOME = ("training_status", "stress", "user_profile")


def at(hour: int, minute: int = 0, day: date = TODAY) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


def rows(conn, feed: str | None = None) -> list[dict]:
    sql = "SELECT feed, key, day, activity_id, raw, fetched_at, changed_at FROM garmin_payloads"
    if feed:
        return conn.execute(sql + " WHERE feed = %s ORDER BY key", (feed,)).fetchall()
    return conn.execute(sql + " ORDER BY feed, key").fetchall()


def feed_state(conn) -> dict:
    return state.get(conn, sync_feeds.STATE_KEY)


@pytest.fixture
def fake() -> FakeGarminClient:
    fake = FakeGarminClient()
    fake.set_feed("training_status", {"status": 4, "userName": "x", "load": [1, 2]})
    fake.set_feed("stress", {"avgStressLevel": 30})
    fake.set_feed("user_profile", {"userData": {"weight": 70000, "birthDate": "x"}})
    return fake


@pytest.fixture
def config(tmp_path):
    return make_config(tmp_path, feeds_include=SOME)


# Storing --------------------------------------------------------------------------------------


def test_first_pass_fetches_every_due_feed_and_stores_payloads_without_identity(
    conn, config, fake
) -> None:
    result = run_pass(conn, fake, config, now=at(6))
    # Day feeds of today in priority order, then the profile feed; yesterday's final fetch is
    # due from 12:00 (steps_final_after_h after the day ended).
    assert fake.feed_calls() == [
        ("training_status", ("2030-01-02",)),
        ("stress", ("2030-01-02",)),
        ("user_profile", ()),
    ]
    assert result.feed_requests == 3 and result.feeds_stored == 3
    assert "3 Garmin feed requests" in result.summary()
    status = rows(conn, "training_status")[0]
    assert status["key"] == "2030-01-02" and status["day"] == TODAY
    assert status["raw"] == {"status": 4, "load": [1, 2]}  # userName removed
    profile = rows(conn, "user_profile")[0]
    assert profile["key"] == "current" and profile["day"] is None
    assert profile["raw"] == {"userData": {"weight": 70000}}
    assert result.request_result().keys() == {"new_activities", "sleep_synced", "wake_date"}


def test_unchanged_payloads_move_fetched_at_only_and_empty_answers_never_overwrite(
    conn, config, fake
) -> None:
    run_pass(conn, fake, config, now=at(6))
    first = {r["feed"]: r for r in rows(conn)}
    fake.set_feed("stress", {"avgStressLevel": 35})  # changed
    fake.set_feed("training_status", None)  # Garmin answers empty
    run_pass(conn, fake, config, now=at(13))  # 7 h later: both refresh (6 h), not the profile
    later = {r["feed"]: r for r in rows(conn)}
    assert later["stress"]["raw"] == {"avgStressLevel": 35}
    assert later["stress"]["changed_at"] == later["stress"]["fetched_at"] == at(13)
    assert later["training_status"] == first["training_status"]  # kept, not overwritten
    assert later["user_profile"] == first["user_profile"]
    info = feed_state(conn)["feeds"]["training_status"]
    assert info["fetched"]["2030-01-02"] == state.iso(at(13))  # empty counts as fetched

    # (The pass at 13:00 also made yesterday's final fetches: key 2030-01-01.)
    assert [r["key"] for r in rows(conn, "stress")] == ["2030-01-01", "2030-01-02"]
    run_pass(conn, fake, config, now=at(19, 30))
    again = rows(conn, "stress")[-1]
    assert again["fetched_at"] == at(19, 30) and again["changed_at"] == at(13)


def test_upsert_garmin_payload_outcomes(conn) -> None:
    put = store.upsert_garmin_payload
    assert put(conn, "stress", "2030-01-02", None) == "empty"
    assert put(conn, "stress", "2030-01-02", {}) == "empty"
    assert put(conn, "stress", "2030-01-02", []) == "empty"
    assert put(conn, "stress", "2030-01-02", {"error": "x"}) == "empty"
    assert put(conn, "stress", "2030-01-02", {"a": 1}, day=TODAY, fetched_at=at(1)) == "inserted"
    assert put(conn, "stress", "2030-01-02", {"a": 1}, fetched_at=at(2)) == "unchanged"
    assert put(conn, "stress", "2030-01-02", {"a": 2}, fetched_at=at(3)) == "changed"
    row = rows(conn, "stress")[0]
    assert row["day"] == TODAY and row["fetched_at"] == at(3) and row["changed_at"] == at(3)


# Due logic ------------------------------------------------------------------------------------


def test_today_refreshes_after_refresh_h_and_yesterday_once_more_when_final(
    conn, config, fake
) -> None:
    run_pass(conn, fake, config, now=at(6))
    fake.calls.clear()
    run_pass(conn, fake, config, now=at(9))  # 3 h later: nothing due yet
    assert fake.feed_calls() == []

    # The next day after noon: yesterday's final fetch and today's first one.
    tomorrow = TODAY + timedelta(days=1)
    run_pass(conn, fake, config, now=at(12, 30, tomorrow))
    calls = fake.feed_calls()
    assert ("training_status", ("2030-01-02",)) in calls  # final fetch of the day before
    assert ("training_status", ("2030-01-03",)) in calls
    assert ("user_profile", ()) in calls  # 24 h passed
    fake.calls.clear()
    run_pass(conn, fake, config, now=at(13, 0, tomorrow))
    assert fake.feed_calls() == []  # the final fetch happens once


def test_yesterday_is_not_fetched_before_it_is_final(conn, config, fake) -> None:
    run_pass(conn, fake, config, now=at(6))
    fake.calls.clear()
    run_pass(conn, fake, config, now=at(8, 0, TODAY + timedelta(days=1)))
    assert ("training_status", ("2030-01-02",)) not in fake.feed_calls()


def test_cap_per_pass_keeps_priority_and_leaves_the_rest_for_the_next_pass(
    conn, tmp_path, fake
) -> None:
    config = make_config(tmp_path, feeds_per_pass=2, feeds_include=SOME)
    first = run_pass(conn, fake, config, now=at(6))
    assert [c[0] for c in fake.feed_calls()] == ["training_status", "stress"]
    assert first.feeds_due == 3 and "1 left for the next pass" in first.summary()
    fake.calls.clear()
    run_pass(conn, fake, config, now=at(6, 5))
    assert fake.feed_calls() == [("user_profile", ())]


def test_feeds_can_be_switched_off_or_excluded(conn, tmp_path, fake) -> None:
    run_pass(conn, fake, make_config(tmp_path, feeds_per_pass=0), now=at(6))
    assert fake.feed_calls() == []
    config = make_config(tmp_path, feeds_include=SOME, feeds_exclude=("stress",))
    run_pass(conn, fake, config, now=at(6))
    assert [c[0] for c in fake.feed_calls()] == ["training_status", "user_profile"]


def test_default_config_fetches_the_highest_priority_feeds_first(conn, tmp_path) -> None:
    fake = FakeGarminClient()
    result = run_pass(conn, fake, make_config(tmp_path), now=at(6))
    names = [c[0] for c in fake.feed_calls()]
    day_feeds = [f.name for f in registry.FEEDS if f.scope == "day"]
    assert names == day_feeds[:10] and result.feed_requests == 10
    assert rows(conn) == []  # the fake answers empty: nothing stored


def test_budget_stops_the_feeds_without_stopping_the_pass_early(conn, config, fake) -> None:
    def stop() -> bool:
        return len(fake.feed_calls()) >= 1

    outcome = sync_once(conn, config, StaticProvider(fake), now=at(6), should_stop=stop)
    assert outcome.ok and not outcome.result.stopped_early
    assert len(fake.feed_calls()) == 1
    assert state.get(conn, state.STATUS)["last_success_at"] == state.iso(at(6))
    fake.calls.clear()
    run_pass(conn, fake, config, now=at(6, 5))
    assert [c[0] for c in fake.feed_calls()] == ["stress", "user_profile"]


# Errors ---------------------------------------------------------------------------------------


def test_forbidden_feed_is_unavailable_for_seven_days_and_others_go_on(conn, config, fake) -> None:
    fake.fail_feed("training_status", GarminError("API call client error (403): API Error 403"))
    result = run_pass(conn, fake, config, now=at(6))
    assert [c[0] for c in fake.feed_calls()] == ["training_status", "stress", "user_profile"]
    assert "training_status 2030-01-02" in result.feeds_failed
    info = feed_state(conn)["feeds"]["training_status"]
    assert state.parse_time(info["unavailable_until"]) == at(6) + timedelta(days=7)
    assert info["error_kind"] == "forbidden" and "403" in info["last_error"]
    fake.calls.clear()
    run_pass(conn, fake, config, now=at(6, 0, TODAY + timedelta(days=6)))
    assert "training_status" not in [c[0] for c in fake.feed_calls()]
    fake.calls.clear()
    run_pass(conn, fake, config, now=at(6, 1, TODAY + timedelta(days=7)))
    assert "training_status" in [c[0] for c in fake.feed_calls()]
    assert "unavailable_until" not in feed_state(conn)["feeds"]["training_status"]


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (GarminNotFound("404"), "not_found"),
        (GarminError("API call client error (400): API Error 400"), "rejected"),
        (ValueError("startdate must be a date"), "method"),
        (KeyError("allMetrics"), "method"),
    ],
)
def test_other_failures_back_off_from_one_day_doubling(conn, config, fake, error, kind) -> None:
    fake.fail_feed("stress", error, error)
    run_pass(conn, fake, config, now=at(6))
    info = feed_state(conn)["feeds"]["stress"]
    assert info["error_kind"] == kind
    assert state.parse_time(info["unavailable_until"]) == at(6) + timedelta(days=1)
    run_pass(conn, fake, config, now=at(6, 1, TODAY + timedelta(days=1)))
    info = feed_state(conn)["feeds"]["stress"]
    assert state.parse_time(info["unavailable_until"]) == at(
        6, 1, TODAY + timedelta(days=1)
    ) + timedelta(days=2)


def test_network_errors_end_the_feeds_for_this_pass_only(conn, config, fake) -> None:
    fake.fail_feed("training_status", GarminNetworkError("network down"))
    outcome = sync_once(conn, config, StaticProvider(fake), now=at(6))
    assert outcome.ok and outcome.result.feed_requests == 1
    assert any("paused" in w for w in outcome.result.warnings)
    assert "unavailable_until" not in feed_state(conn)["feeds"]["training_status"]
    fake.calls.clear()
    run_pass(conn, fake, config, now=at(6, 5))
    assert [c[0] for c in fake.feed_calls()] == ["training_status", "stress", "user_profile"]


def test_rate_limits_and_auth_errors_end_the_pass(conn, config, fake) -> None:
    fake.fail_feed("stress", GarminRateLimited("429"))
    outcome = sync_once(conn, config, StaticProvider(fake), now=at(6))
    assert not outcome.ok and outcome.error_kind == "rate_limit"
    assert rows(conn, "training_status")  # stored before the rate limit
    fake.fail_feed("user_profile", GarminAuthError("401"))
    with pytest.raises(GarminAuthError):
        run_pass(conn, fake, config, now=at(23))


def test_unexpected_errors_in_the_step_are_warnings(conn, config, fake, monkeypatch) -> None:
    def broken(*_args, **_kwargs):
        raise RuntimeError("bug")

    monkeypatch.setattr(sync_feeds, "due_items", broken)
    outcome = sync_once(conn, config, StaticProvider(fake), now=at(6))
    assert outcome.ok and any("Garmin feeds not fetched" in w for w in outcome.result.warnings)


def test_too_large_payloads_are_not_stored_and_warned_about_once(conn, tmp_path, fake) -> None:
    config = make_config(tmp_path, feeds_include=("stress",), feeds_max_bytes=100)
    fake.set_feed("stress", {"values": list(range(100))})
    first = run_pass(conn, fake, config, now=at(6))
    assert rows(conn) == [] and len([w for w in first.warnings if "not stored" in w]) == 1
    second = run_pass(conn, fake, config, now=at(12, 30))
    assert not [w for w in second.warnings if "not stored" in w]
    assert feed_state(conn)["feeds"]["stress"]["fetched"]["2030-01-02"] == state.iso(at(12, 30))


# Activity feeds -------------------------------------------------------------------------------


ACT_FEEDS = ("typed_splits", "hr_time_in_zones", "power_time_in_zones", "exercise_sets")


def test_new_activities_get_their_applicable_activity_feeds_once(conn, tmp_path) -> None:
    config = make_config(tmp_path, feeds_include=ACT_FEEDS)
    fake = FakeGarminClient()
    start = at(5)
    fake.add_activity(activity_at(9001, start, avgPower=None), original=zipped(fit_file(start)))
    fake.add_activity(
        activity_at(9002, start + timedelta(minutes=30), type_key="strength_training"),
        original=zipped(fit_file(start)),
    )
    fake.set_feed("typed_splits", {"splits": [1]})
    fake.set_feed("hr_time_in_zones", [{"zone": 1, "secs": 60}])
    result = run_pass(conn, fake, config, now=at(6))
    assert sorted(result.new_activities) == [9001, 9002]
    calls = fake.feed_calls()
    # Newest activity first; power zones only with a power value, sets only for strength.
    assert calls[:3] == [
        ("typed_splits", (9002,)),
        ("hr_time_in_zones", (9002,)),
        ("power_time_in_zones", (9002,)),
    ]
    assert ("exercise_sets", (9002,)) in calls
    assert ("power_time_in_zones", (9001,)) not in calls
    assert ("exercise_sets", (9001,)) not in calls
    splits = rows(conn, "typed_splits")
    assert [(r["key"], r["activity_id"]) for r in splits] == [("9001", 9001), ("9002", 9002)]
    assert feed_state(conn)["activities"] == {}
    fake.calls.clear()
    run_pass(conn, fake, config, now=at(7))
    assert fake.feed_calls() == []


def test_activity_feeds_retry_failures_a_few_times_and_not_found_is_final(conn, tmp_path) -> None:
    config = make_config(tmp_path, feeds_include=("typed_splits", "weather"))
    fake = FakeGarminClient()
    fake.add_activity(activity_at(9001, at(5)), original=zipped(fit_file(at(5))))
    fake.fail_feed("typed_splits", *[GarminError("no data received")] * 5)
    fake.fail_feed("weather", GarminNotFound("404"))
    run_pass(conn, fake, config, now=at(6))
    pending = feed_state(conn)["activities"]["9001"]
    assert pending["pending"] == ["typed_splits"] and pending["attempts"]["typed_splits"] == 1
    for minute in (10, 20, 30):
        run_pass(conn, fake, config, now=at(6, minute))
    assert fake.feed_calls("typed_splits") == [(9001,)] * 3
    assert fake.feed_calls("weather") == [(9001,)]
    assert feed_state(conn)["activities"] == {}
    # An activity's failure does not make the feed unavailable for other activities.
    assert "unavailable_until" not in feed_state(conn)["feeds"].get("weather", {})


def test_activity_feeds_survive_a_pass_that_runs_out_of_requests(conn, tmp_path) -> None:
    config = make_config(tmp_path, feeds_include=ACT_FEEDS, feeds_per_pass=1)
    fake = FakeGarminClient()
    fake.add_activity(activity_at(9001, at(5)), original=zipped(fit_file(at(5))))
    run_pass(conn, fake, config, now=at(6))
    assert fake.feed_calls() == [("typed_splits", (9001,))]
    run_pass(conn, fake, config, now=at(6, 5))
    run_pass(conn, fake, config, now=at(6, 10))
    assert [c[0] for c in fake.feed_calls()] == [
        "typed_splits",
        "hr_time_in_zones",
        "power_time_in_zones",
    ]
    assert feed_state(conn)["activities"] == {}


# Segment efforts ------------------------------------------------------------------------------


def test_stored_fit_files_are_matched_against_segments(conn, tmp_path, monkeypatch) -> None:
    seen = []
    monkeypatch.setattr(passes.segments, "cache_efforts", lambda _conn, aid: seen.append(aid) or 2)
    config = make_config(tmp_path, feeds_per_pass=0)
    fake = FakeGarminClient()
    fake.add_activity(activity_at(9001, at(5)), original=zipped(fit_file(at(5))))
    result = run_pass(conn, fake, config, now=at(6))
    assert seen == [9001] and result.segment_efforts == 2
    assert "2 segment efforts cached" in result.summary()


def test_activity_feeds_are_queued_even_when_the_pass_fails_later(conn, tmp_path) -> None:
    config = make_config(tmp_path, feeds_include=("typed_splits",))
    fake = FakeGarminClient()
    fake.add_activity(activity_at(9001, at(5)), original=zipped(fit_file(at(5))))
    fake.fail("download_original", GarminRateLimited("429"))
    outcome = sync_once(conn, config, StaticProvider(fake), now=at(6))
    assert not outcome.ok and fake.feed_calls() == []
    assert feed_state(conn)["activities"]["9001"]["pending"] == ["typed_splits"]
    run_pass(conn, fake, config, now=at(7))  # 9001 is no longer new, its feeds still come
    assert fake.feed_calls() == [("typed_splits", (9001,))]


def test_switched_off_feeds_are_recorded_for_coach_sync_feeds(conn, tmp_path, fake) -> None:
    run_pass(conn, fake, make_config(tmp_path, feeds_include=SOME), now=at(6))
    assert feed_state(conn)["enabled"] == list(SOME)
    run_pass(conn, fake, make_config(tmp_path, feeds_per_pass=0), now=at(7))
    assert feed_state(conn)["enabled"] == []
