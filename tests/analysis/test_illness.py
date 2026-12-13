"""coach analysis illness-watch: resting HR up on consecutive days, HRV below its baseline,
night breathing rate up; a day matches when two fire (database)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.analysis.recovery_synth import D, alternating, before, put_day, put_history
from thresy.analysis import illness as il

pytestmark = pytest.mark.db

UTC_ZONE = ZoneInfo("UTC")
MORNING = datetime.combine(D, datetime.min.time(), tzinfo=UTC) + timedelta(hours=8)


def history(conn, *, resp: bool = True) -> None:
    put_history(
        conn,
        before(D - timedelta(days=2), 60),  # D-62 .. D-3
        hrv=alternating(58, 62, 60),
        rhr=alternating(49, 51, 60),
        sleep_min=[420] * 60,
        resp=alternating(13.9, 14.1, 60) if resp else None,
    )


def test_the_pattern_and_the_components_that_fired(conn) -> None:
    history(conn)
    # D-2: resting HR up for the first day only; D-1: all three; D: resting HR (provisional)
    put_day(conn, D - timedelta(days=2), hrv=60, rhr=56, sleep_min=420, resp=14.0)
    put_day(conn, D - timedelta(days=1), hrv=45, rhr=57, sleep_min=420, resp=15.5)
    put_day(conn, D, hrv=60, rhr=56, sleep_min=420, resp=14.0)
    r = il.watch(conn, D, 4, zone=UTC_ZONE, now=MORNING)
    days = {d["wake_date"]: d for d in r["daily"]}
    assert r["components"] == ["resting_hr", "hrv", "resp_rate"] and r["resp_rate_available"]
    first = days[D - timedelta(days=2)]
    assert first["resting_hr_up_days"] == 1 and first["fired"] == [] and not first["match"]
    assert first["resting_hr_delta_bpm"] == pytest.approx(6.0, abs=0.05)
    peak = days[D - timedelta(days=1)]
    assert peak["fired"] == ["resting_hr", "hrv", "resp_rate"] and peak["match"] is True
    assert peak["resp_rate_delta"] == pytest.approx(1.5, abs=0.05)
    assert peak["hrv_z"] < -1
    today = days[D]
    assert today["fired"] == ["resting_hr"] and today["match"] is False
    assert today["provisional"] is True and today["resting_hr_up_days"] == 3
    assert r["matches"] == [D - timedelta(days=1)] and r["latest"] == today
    assert days[D - timedelta(days=3)]["fired"] == []
    assert "not a diagnosis" in r["note"]


def test_without_breathing_rate_the_component_is_left_out(conn) -> None:
    history(conn, resp=False)
    put_day(conn, D - timedelta(days=1), hrv=45, rhr=57)
    put_day(conn, D, hrv=44, rhr=57)
    r = il.watch(conn, D, 2, zone=UTC_ZONE, now=MORNING)
    assert r["components"] == ["resting_hr", "hrv"] and r["resp_rate_available"] is False
    assert [d["fired"] for d in r["daily"]] == [["hrv"], ["resting_hr", "hrv"]]
    assert r["matches"] == [D]
    assert r["daily"][-1]["resp_rate"] is None


def test_a_gap_breaks_the_run_and_no_history_fires_nothing(conn) -> None:
    history(conn, resp=False)
    put_day(conn, D - timedelta(days=2), rhr=57)
    put_day(conn, D, rhr=57)  # D-1 without a value
    r = il.watch(conn, D, 3, zone=UTC_ZONE, now=MORNING)
    assert [d["resting_hr_up_days"] for d in r["daily"]] == [1, 0, 1]
    assert r["matches"] == [] and all(not d["fired"] for d in r["daily"])
    empty = il.watch(conn, D - timedelta(days=200), 3, zone=UTC_ZONE, now=MORNING)
    assert empty["matches"] == [] and empty["latest"]["resting_hr"] is None
