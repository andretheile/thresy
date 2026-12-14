"""Drift within chosen blocks (``coach analysis drift``) on blocks with known halves."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from tests.analysis.synth import T0, Phase, frame, put_activity, records
from tests.analysis.test_session_common import activity
from thresy.analysis import drift as dr
from thresy.analysis.data import AnalysisError
from thresy.analysis.session_common import Track, parse_range

# 2 min skipped; 15 min at HR 145 and 250 W; 30 s standing (left out); 15 min at HR 155 and
# 260 W; always 3 m/s while moving. Breathing 30, then 33.
BLOCK = [
    Phase(120, speed=3.0, hr=140, resp=28, power=250),
    Phase(900, speed=3.0, hr=145, resp=30, power=250),
    Phase(30, speed=0.0, hr=140, resp=20, power=0, cad=0),
    Phase(900, speed=3.0, hr=155, resp=33, power=260),
]


def test_block_drift_halves_change_and_decoupling() -> None:
    df = frame(records(BLOCK))
    track = Track(df, activity(), "run")
    out = dr.block_drift(track, 0, len(df) - 1, skip_s=120)
    first, second = out["first"], out["second"]
    assert first["avg_hr"] == 145 and second["avg_hr"] == 155  # standing left out
    assert first["moving_s"] == pytest.approx(900) and second["moving_s"] == pytest.approx(899)
    assert first["pace_s_per_km"] == pytest.approx(333.3, abs=0.1) == second["pace_s_per_km"]
    assert first["resp_rate"] == 30 and second["resp_rate"] == 33
    ch = out["change"]
    assert ch["hr_bpm"] == 10 and ch["resp_rate"] == 3 and ch["power_w"] == 10
    assert ch["pace_change_s_per_km"] == pytest.approx(0, abs=0.1)
    assert out["pa_hr_pct"] == pytest.approx((1 - 145 / 155) * 100, abs=0.1)
    pw = (250 / 145 - 260 / 155) / (250 / 145) * 100
    assert out["pw_hr_pct"] == pytest.approx(pw, abs=0.1)
    assert out["decoupling_pct"] == out["pw_hr_pct"] and out["decoupling_basis"] == "Pw:HR"
    whole = out["whole"]
    assert whole["moving_s"] == pytest.approx(1919)
    assert whole["avg_hr"] == pytest.approx((120 * 140 + 900 * 145 + 899 * 155) / 1919, abs=0.1)


def test_block_drift_without_power_is_pa_hr_and_short_blocks_say_so() -> None:
    phases = [replace(p, power=None) for p in BLOCK]
    df = frame(records(phases))
    track = Track(df, activity(), "run")
    out = dr.block_drift(track, 0, len(df) - 1, skip_s=120)
    assert out["pw_hr_pct"] is None and out["decoupling_basis"] == "Pa:HR"
    assert out["decoupling_pct"] == out["pa_hr_pct"]
    short = dr.block_drift(track, 0, 100, skip_s=120)
    assert "first" not in short and "shorter than the skipped" in short["note"]
    halves = dr.block_drift(track, 0, 200, skip_s=120)
    assert "change" not in halves and "halves shorter" in halves["note"]


def test_a_ride_reports_speed_change() -> None:
    df = frame(records([Phase(600, speed=8.0, hr=130), Phase(600, speed=9.0, hr=135)]))
    out = dr.block_drift(Track(df, activity(), "ride"), 0, len(df) - 1, skip_s=0)
    assert out["change"]["speed_change_kmh"] == pytest.approx(3.6, abs=0.1)
    assert "pace_change_s_per_km" not in out["change"]


def test_sensor_events_inside_the_block() -> None:
    check = {
        "verdict": "suspect",
        "cadence_lock": [{"t_start": 0, "t_end": 50, "confidence": "high"}],
        "surges": [{"t_start": 300, "t_end": 500}],
        "spikes": [{"t": 900, "duration_s": 10}],
        "level_shifts": [],
        "jumps": [{"t": 2000}],
        "dropouts": [{"t": 450, "duration_s": 40}],
    }
    out = dr.sensor_in_window(check, 400, 1000)
    assert out["verdict"] == "suspect"
    assert [e["kind"] for e in out["events"]] == ["surge", "dropout", "spike"]
    assert out["flagged_in_block_s"] == 100 + 10  # surge 400-500 and the spike


@pytest.mark.db
def test_drift_blocks_of_two_days(conn) -> None:
    put_activity(conn, 801, records(BLOCK), t0=T0)
    t2 = T0 - timedelta(days=7)
    put_activity(conn, 802, records(BLOCK, t0=t2), t0=t2)
    specs = [parse_range("801@09:00:00-09:32:29"), parse_range("802@2:00-30:00")]
    first, second = dr.drift_blocks(conn, specs, skip_s=120, keep_frames=True)
    assert first["activity_id"] == 801 and second["activity_id"] == 802
    assert first["change"]["hr_bpm"] == 10
    assert first["sensor"]["verdict"] == "ok" and first["sensor"]["events"] == []
    assert second["start_local"].strftime("%H:%M:%S") == "09:02:00"
    assert len(first["_series"]["hr"]) == len(first["_series"]["minutes"])
    with pytest.raises(AnalysisError, match="TO must come after FROM"):
        dr.drift_blocks(conn, [parse_range("801@10:00-5:00")])
    with pytest.raises(AnalysisError, match="at least one block"):
        dr.drift_blocks(conn, [])
