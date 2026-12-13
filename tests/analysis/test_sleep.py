"""coach analysis sleep: stage shares, timing consistency, social jet lag and sleep debt
(database)."""

from __future__ import annotations

import statistics
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.analysis.recovery_synth import D, before, put_day
from thresy.analysis import sleep as sl

pytestmark = pytest.mark.db

UTC_ZONE = ZoneInfo("UTC")


def at(day, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=UTC)


def test_stage_shares_and_the_nights_local_times(conn) -> None:
    # deep 60, light 240, REM 120, awake 30 minutes
    put_day(conn, D, levels=[(0, 60), (1, 240), (2, 120), (3, 30)], offset_min=60, score=77)
    r = sl.analyze(conn, D, 1, zone=UTC_ZONE)
    (n,) = r["nights"]
    assert n["sleep_s"] == 420 * 60 and n["score"] == 77
    assert n["deep_share"] == pytest.approx(60 / 420, abs=0.001)
    assert n["light_share"] == pytest.approx(240 / 420, abs=0.001)
    assert n["rem_share"] == pytest.approx(120 / 420, abs=0.001)
    assert n["awake_share"] == pytest.approx(30 / 450, abs=0.001)
    # the synthetic night starts at 22:00 UTC; the payload's offset puts it at 23:00 local
    assert n["start_local"] == datetime.combine(D - timedelta(days=1), time(23, 0))
    assert n["end_local"] == datetime.combine(D, time(6, 30))
    assert n["mid_local"] == "02:45"
    assert r["latest"]["sleep_s"] == 420 * 60 and r["summary"]["deep_share"] == pytest.approx(
        60 / 420, abs=0.001
    )


def test_timing_spread_and_social_jet_lag(conn) -> None:
    # two weeks: work-day nights 22:00-06:00, free-day nights (wake Sat/Sun) 00:00-09:00 UTC
    days = before(D + timedelta(days=1), 14)  # D-13 .. D
    starts, ends = [], []
    for day in days:
        free = day.weekday() >= 5
        start = at(day, 0) if free else at(day - timedelta(days=1), 22)
        end = at(day, 9) if free else at(day, 6)
        put_day(conn, day, sleep_min=int((end - start).total_seconds() / 60), start=start, end=end)
        starts.append((start - at(day - timedelta(days=1), 12)).total_seconds() / 60)
        ends.append((end - at(day - timedelta(days=1), 12)).total_seconds() / 60)
    r = sl.analyze(conn, D, 14, zone=UTC_ZONE)
    t = r["timing"]
    assert t["nights"] == 14
    assert t["start_sd_min"] == pytest.approx(statistics.stdev(starts), abs=0.05)
    assert t["end_sd_min"] == pytest.approx(statistics.stdev(ends), abs=0.05)
    assert t["work_days"]["nights"] == 10 and t["free_days"]["nights"] == 4
    assert t["work_days"]["start_local"] == "22:00" and t["work_days"]["end_local"] == "06:00"
    assert t["free_days"]["mid_local"] == "04:30" and t["work_days"]["mid_local"] == "02:00"
    assert t["start_shift_min"] == 120 and t["end_shift_min"] == 180
    assert t["mid_shift_min"] == 150 and t["social_jet_lag_min"] == 150
    # averaged across midnight: 10 nights at 22:00 and 4 at 00:00
    assert t["mean_start_local"] == "22:34"


def test_too_few_nights_give_no_spread_and_no_jet_lag(conn) -> None:
    for day in before(D + timedelta(days=1), 3):  # Saturday, Sunday, Monday
        put_day(conn, day, sleep_min=420)
    t = sl.analyze(conn, D, 3, zone=UTC_ZONE)["timing"]
    assert t["nights"] == 3 and t["start_sd_min"] is None
    # two free-day nights, but one work-day night only
    assert t["free_days"]["nights"] == 2 and t["work_days"]["nights"] == 1
    assert t["social_jet_lag_min"] is None and t["start_shift_min"] is None


def test_sleep_debt_against_the_own_median(conn) -> None:
    # 60 nights of 7 h before the 14-night window, then 7 h, a gap, and a week of 6 h
    for day in before(D - timedelta(days=13), 60):
        put_day(conn, day, sleep_min=420)
    for k in range(13, 6, -1):  # D-13 .. D-7
        if k != 10:
            put_day(conn, D - timedelta(days=k), sleep_min=420)
    for k in range(6, -1, -1):  # D-6 .. D
        put_day(conn, D - timedelta(days=k), sleep_min=360)
    r = sl.analyze(conn, D, 14, zone=UTC_ZONE)
    d = r["debt"]
    assert d["yardstick_s"] == 420 * 60 and d["yardstick_nights"] == 60
    assert d["yardstick_to"] == D - timedelta(days=14)
    assert d["last7"] == {
        "from": D - timedelta(days=6),
        "to": D,
        "nights": 7,
        "missing_nights": 0,
        "debt_s": 7 * 3600,
        "mean_deficit_s": 3600,
    }
    assert d["last14"]["debt_s"] == 7 * 3600 and d["last14"]["missing_nights"] == 1
    assert r["summary"]["days_without_sleep"] == 1
    assert r["latest"]["own_history"]["n"] == 72 and r["latest"]["own_history"]["rank"] == 67


def test_no_yardstick_without_enough_history_and_an_unsynced_night(conn) -> None:
    for day in before(D, 5):
        put_day(conn, day, sleep_min=420)
    r = sl.analyze(conn, D, 7, zone=UTC_ZONE)
    assert r["debt"]["yardstick_s"] is None and r["debt"]["last7"]["debt_s"] is None
    assert r["debt"]["last7"]["nights"] == 5
    assert r["latest"] is None and r["latest_synced"] == D - timedelta(days=1)
    empty = sl.analyze(conn, D - timedelta(days=30), 7, zone=UTC_ZONE)
    assert empty["nights"] == [] and empty["summary"]["mean_sleep_s"] is None
    assert empty["summary"]["median_sleep_s"] is None and empty["timing"]["nights"] == 0
