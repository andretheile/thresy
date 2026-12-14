"""Positions, ranges and stretch statistics shared by the session evaluations."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta

import numpy as np
import pytest

from tests.analysis.synth import T0, Phase, frame, records
from thresy.analysis.data import Activity, AnalysisError
from thresy.analysis.output import speed_cell
from thresy.analysis.session_common import (
    Point,
    Track,
    cadence_column,
    index_range,
    parse_point,
    parse_range,
    point_t,
    sample_durations,
)


def activity(start_local: datetime | None = None, offset_h: int = 1) -> Activity:
    local = start_local or (T0 + timedelta(hours=offset_h)).replace(tzinfo=None)
    return Activity(
        id=1,
        start_utc=T0,
        start_local=local,
        local_date=local.date(),
        type="running",
        is_run=True,
        name="Synthetic",
        distance_m=None,
        duration_s=None,
        moving_s=None,
        avg_hr=None,
        max_hr=None,
        elev_gain_m=None,
        elev_loss_m=None,
        avg_cadence_spm=None,
        avg_power_w=None,
        has_records=True,
    )


def test_point_forms_are_told_apart_by_their_colons() -> None:
    assert parse_point("10:05:00") == Point("clock", 36300, "10:05:00")
    assert parse_point("12:30") == Point("timer", 750, "12:30")
    assert parse_point("75:00").value == 4500  # minutes may exceed 59
    assert parse_point("3.2") == Point("km", 3200, "3.2")
    assert parse_point("3.2km").value == 3200
    assert parse_point(" 5 km ").kind == "km"
    for bad in ("10:5", "25:00:00", "abc", "-1", "1:60"):
        with pytest.raises(AnalysisError):
            parse_point(bad)


def test_range_needs_an_id_and_one_dash() -> None:
    spec = parse_range("123@10:05:00-10:25:00")
    assert spec.ref == "123" and spec.start.kind == spec.end.kind == "clock"
    assert parse_range("last@3.2-5").end.value == 5000
    for bad in ("123", "@1-2", "123@1", "123@1-2-3"):
        with pytest.raises(AnalysisError, match="ID@FROM-TO"):
            parse_range(bad)


def test_point_t_by_timer_distance_and_clock() -> None:
    # 100 s at 3 m/s, a 60 s pause, 100 s at 3 m/s; local start 09:00:00
    df = frame(records([Phase(100, speed=3.0), Phase(60, paused=True), Phase(100, speed=3.0)]))
    act = activity()
    assert point_t(df, act, parse_point("1:30")) == pytest.approx(90)
    # timer 2:00 is 20 s after the pause ended (the pause is not timer time)
    assert point_t(df, act, parse_point("2:00")) == pytest.approx(180, abs=1)
    assert point_t(df, act, parse_point("0.15")) == pytest.approx(50)
    assert point_t(df, act, parse_point("09:02:00")) == pytest.approx(120)
    with pytest.raises(AnalysisError, match="does not reach 08:00:00"):
        point_t(df, act, parse_point("08:00:00"))
    with pytest.raises(AnalysisError, match=r"does not reach 2\.0"):
        point_t(df, act, parse_point("2.0"))


def test_clock_after_midnight_is_the_next_day() -> None:
    df = frame(records([Phase(1200, speed=3.0)]))
    act = activity(datetime(2030, 3, 4, 23, 50, 0))
    assert point_t(df, act, parse_point("00:05:00")) == pytest.approx(900)
    assert point_t(df, act, parse_point("23:55:00")) == pytest.approx(300)


def test_span_is_timer_time_and_moving_means() -> None:
    # 200 s at 2.5 m/s, HR 150; 50 s standing with HR 100 and power 0; 200 s at 2.5 m/s, HR 160
    phases = [
        Phase(200, speed=2.5, hr=150, power=300, cad=170, grade=0.05),
        Phase(50, speed=0.0, hr=100, power=0, cad=0),
        Phase(200, speed=2.5, hr=160, power=300, cad=170),
    ]
    df = frame(records(phases))
    track = Track(df, activity(), "run")
    span = track.span(0, len(df) - 1)
    assert span["time_s"] == pytest.approx(449)
    assert span["dist_m"] == pytest.approx(997.5)  # the distance at the last sample
    assert span["pace_s_per_km"] == pytest.approx(449 / 0.9975, abs=0.1)
    assert span["speed_text"].endswith("/km")
    assert span["avg_hr"] == pytest.approx((200 * 150 + 50 * 100 + 200 * 160) / 450, abs=0.2)
    assert span["max_hr"] == 160
    assert span["power_w"] == 300  # standing samples are not moving
    assert span["cadence_spm"] == 170
    assert span["ascent_m"] == pytest.approx(25, abs=2)  # 500 m at 5 %
    assert span["stopped_s"] == pytest.approx(50, abs=1)
    assert span["start_local"] == datetime(2030, 3, 4, 9, 0, 0)


def test_span_for_a_ride_in_kmh_and_rpm() -> None:
    recs = [replace(r, cadence_spm=None, cadence_rpm=88.0) for r in records([Phase(300, speed=10)])]
    df = frame(recs)
    df["cad_rpm"] = [r.cadence_rpm for r in recs]
    assert cadence_column(df, "ride") == ("cad_rpm", "cadence_rpm")
    span = Track(df, activity(), "ride").span(0, len(df) - 1)
    assert span["speed_kmh"] == 36.0 and span["speed_text"] == "36.0 km/h"
    assert span["cadence_rpm"] == 88.0 and "cadence_spm" not in span
    assert speed_cell(10.0, "ride") == "36.0"
    assert speed_cell(1000 / 275, "run") == "4:35"
    assert speed_cell(1.0, "swim") == "1:40"
    assert speed_cell(None, "run") == "-" and speed_cell(3.0, "strength") == "-"


def test_sample_durations_add_up_to_the_timer_time() -> None:
    df = frame(records([Phase(100), Phase(60, paused=True), Phase(100)]))
    d = sample_durations(df)
    assert d.sum() == pytest.approx(df["timer"].iloc[-1])
    assert d[99] == 0  # the gap after sample 99 is the pause
    assert np.all(d[:99] == 1)


def test_index_range_is_inclusive() -> None:
    df = frame(records([Phase(100)]))
    assert index_range(df, 10, 20) == (10, 20)
    assert index_range(df, 10.5, 20.5) == (11, 20)


def test_cadence_column_follows_the_data_for_unknown_sports() -> None:
    df = frame(records([Phase(10, cad=None)]))
    df["cad_rpm"] = 60.0
    assert cadence_column(df, "other") == ("cad_rpm", "cadence_rpm")
    assert cadence_column(frame(records([Phase(10)])), "run") == ("cad", "cadence_spm")


def test_activity_dates() -> None:
    assert activity().local_date == date(2030, 3, 4)
