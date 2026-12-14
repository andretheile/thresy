"""The lap table (``coach analysis laps``) on synthetic activities with known laps."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pandas as pd
import pytest

from tests.analysis.synth import T0, Phase, lap, put_activity, records
from thresy.analysis import laps as lp
from thresy.analysis.data import get_activity, load_laps
from thresy.analysis.session_common import load_frame

PHASES = [
    Phase(300, speed=3.0, hr=(120, 150), grade=0.04, cad=170, power=260),  # 900 m, +36 m
    Phase(200, speed=3.5, hr=160, cad=180, power=300),  # 700 m flat
    Phase(40, speed=2.0, hr=(150, 140), cad=160, power=200),  # a short lap
]


def put(conn, activity_id: int = 701, **kw) -> None:
    starts = [0, 300, 500]
    laps = [
        lap(1, T0, 300, 897, trigger="manual", intensity="warmup", wkt_step=1),
        replace(
            lap(2, T0 + timedelta(seconds=300), 200, 700, trigger="manual", wkt_step=2),
            avg_hr=158.0,
            max_hr=161.0,
            ascent_m=2.0,
            avg_temp_c=12.5,
        ),
        lap(3, T0 + timedelta(seconds=starts[2]), 40, 80, trigger="session_end", intensity="rest"),
    ]
    put_activity(conn, activity_id, records(PHASES), laps, **kw)


def table(conn, activity_id: int = 701, sport: str = "run") -> dict:
    activity = get_activity(conn, activity_id)
    df = load_frame(conn, activity_id)
    laps = load_laps(conn, activity_id, df["ts"].iloc[0])
    return lp.lap_rows(activity, sport, df, laps)


@pytest.mark.db
def test_lap_rows_from_the_lap_and_the_records(conn) -> None:
    put(conn)
    out = table(conn)
    first, second, third = out["laps"]
    assert first["n"] == 1 and first["start_local"].strftime("%H:%M:%S") == "09:00:00"
    assert first["time_s"] == 300 and first["dist_m"] == 897
    assert first["pace_s_per_km"] == pytest.approx(300 / 0.897, abs=0.1)
    # the lap row has no heart rate: from the records (a ramp from 120 to 150)
    assert first["avg_hr"] == pytest.approx(135.1, abs=0.6)
    # last 60 s of the ramp: samples 240..299, 120 + 30 * k / 299
    assert first["hr_last60"] == pytest.approx(120 + 30 * 269.5 / 299, abs=0.5)
    assert first["ascent_m"] == pytest.approx(36, abs=2) and first["garmin_ascent_m"] is None
    assert first["cadence_spm"] == 170 and first["power_w"] == 260
    assert (first["intensity"], first["wkt_step"], first["trigger"]) == ("warmup", 1, "manual")
    # the lap row's own values win
    assert second["avg_hr"] == 158 and second["max_hr"] == 161 and second["temp_c"] == 12.5
    assert second["garmin_ascent_m"] == 2.0 and second["ascent_m"] == pytest.approx(0, abs=1.5)
    assert second["hr_last60"] == pytest.approx(160, abs=0.5)
    # a lap shorter than 60 s: hr_last60 is its whole mean
    assert third["hr_last60"] == pytest.approx(145, abs=1)
    assert third["intensity"] == "rest" and third["trigger"] == "session_end"
    s = out["summary"]
    assert s["n"] == 3 and s["time_s"] == 540 and s["dist_m"] == 1677
    assert s["with_workout_steps"] == 2 and s["manual"] == 2
    assert out["cadence_unit"] == "spm"


@pytest.mark.db
def test_lap_rows_of_a_ride_in_kmh_and_rpm(conn) -> None:
    recs = [
        replace(r, cadence_spm=None, cadence_rpm=90.0)
        for r in records([Phase(600, speed=9.0, cad=None, power=220)])
    ]
    laps = [
        replace(lap(1, T0, 300, 2700), avg_cadence_rpm=91.0),
        lap(2, T0 + timedelta(seconds=300), 300, 2700, trigger="session_end"),
    ]
    put_activity(conn, 702, recs, laps, type_key="road_biking")
    out = table(conn, 702, "ride")
    first, second = out["laps"]
    assert first["speed_kmh"] == pytest.approx(32.4) and "pace_s_per_km" not in first
    assert first["cadence_rpm"] == 91 and second["cadence_rpm"] == 90  # lap row, else records
    assert out["cadence_unit"] == "rpm"


def test_lap_rows_without_records() -> None:
    from tests.analysis.test_session_common import activity

    laps = pd.DataFrame(
        [{"lap_no": 1, "start_utc": T0, "duration_s": 600.0, "dist_m": 2000.0, "avg_hr": 150.0}]
    )
    out = lp.lap_rows(activity(), "run", pd.DataFrame(), laps)
    (row,) = out["laps"]
    assert row["pace_s_per_km"] == 300 and row["avg_hr"] == 150
    assert row["hr_last60"] is None and row["ascent_m"] is None
