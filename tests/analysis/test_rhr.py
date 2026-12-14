"""coach analysis rhr: z against the 60-day baseline, the 7-day baseline, elevated streaks,
and today's provisional value kept out of the baselines (database)."""

from __future__ import annotations

import statistics
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.analysis.recovery_synth import (
    D,
    alternating,
    before,
    put_day,
    put_history,
    stats_final,
)
from thresy.analysis import rhr as rh

pytestmark = pytest.mark.db

UTC_ZONE = ZoneInfo("UTC")
MORNING = datetime.combine(D, datetime.min.time(), tzinfo=UTC) + timedelta(hours=8)


def test_z_scores_streak_and_provisional_today(conn) -> None:
    history = alternating(49, 51, 60)
    put_history(conn, before(D, 60), rhr=history)
    put_day(conn, D - timedelta(days=1), rhr=55)  # replaces the history's last value
    put_day(conn, D, rhr=58)  # today: provisional
    r = rh.analyze(conn, D, 3, zone=UTC_ZONE, now=MORNING)

    final_before = [*history[:-1], 55.0]  # D-60 .. D-1
    mean, sd = statistics.fmean(final_before), statistics.stdev(final_before)
    lt = r["latest"]
    assert lt["wake_date"] == D and lt["resting_hr"] == 58 and lt["provisional"] is True
    assert lt["baseline_60_bpm"] == pytest.approx(mean, abs=0.05)
    assert lt["z"] == pytest.approx((58 - mean) / sd, abs=0.01)
    assert lt["verdict"] == "high" and lt["elevated"] is True
    assert lt["baseline_7_bpm"] == pytest.approx(statistics.fmean(final_before[-7:]), abs=0.05)
    assert lt["own_history"]["n"] == 60

    yesterday = r["daily"][1]
    y_mean = statistics.fmean(history[:-1])  # D-60 .. D-2 (the window D-61 .. D-2)
    assert yesterday["provisional"] is False
    assert yesterday["baseline_60_bpm"] == pytest.approx(y_mean, abs=0.05)
    assert yesterday["elevated"] is True and yesterday["delta_60_bpm"] == pytest.approx(
        55 - y_mean, abs=0.05
    )
    assert r["daily"][0]["elevated"] is False

    streak = r["streaks"]["elevated"]
    assert streak["current"] == 2 and streak["current_includes_provisional"] is True
    assert r["provisional_resting_hr"] == [D]
    # the 7-day trend leaves today's provisional value out
    assert r["trend"]["days"] == 6
    assert r["trend"]["mean_7_bpm"] == pytest.approx(statistics.fmean(final_before[-6:]), abs=0.05)


def test_a_final_value_enters_the_baselines(conn) -> None:
    put_history(conn, before(D, 60), rhr=alternating(49, 51, 60))
    put_day(conn, D, rhr=58)
    stats_final(conn, D)
    later = MORNING + timedelta(days=2)
    r = rh.analyze(conn, D + timedelta(days=1), 2, zone=UTC_ZONE, now=later)
    assert r["provisional_resting_hr"] == []
    assert r["latest"]["wake_date"] == D and r["latest"]["provisional"] is False
    assert r["trend"]["days"] == 6  # D-5 .. D+1, nothing on D+1 yet
    assert r["daily"][1]["resting_hr"] is None
    assert r["daily"][1]["baseline_60_bpm"] == pytest.approx(
        statistics.fmean([*alternating(49, 51, 60)[1:], 58]), abs=0.05
    )


def test_little_history_gives_no_z(conn) -> None:
    put_history(conn, before(D, 10), rhr=alternating(49, 51, 10))
    put_day(conn, D, rhr=60)
    r = rh.analyze(conn, D, 7, zone=UTC_ZONE, now=MORNING)
    assert r["latest"]["z"] is None and r["latest"]["verdict"] is None
    assert r["latest"]["baseline_7_bpm"] == pytest.approx((4 * 51 + 3 * 49) / 7, abs=0.05)
    assert r["streaks"]["elevated"]["current"] == 0


def test_empty_period(conn) -> None:
    r = rh.analyze(conn, D, 7, zone=UTC_ZONE, now=MORNING)
    assert r["latest"] is None and r["summary"]["days_with_value"] == 0
    assert r["summary"]["mean_bpm"] is None and r["trend"]["mean_7_bpm"] is None
