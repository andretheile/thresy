"""Sessions side by side (``coach analysis compare``)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from tests.analysis.synth import T0, Phase, frame, put_activity, records
from thresy.analysis import compare as cm
from thresy.analysis.data import AnalysisError

# 10 min warm-up, 20 min at HR 150, 20 min at HR 160; 3 m/s and 250 W throughout
STEADY = [
    Phase(600, speed=3.0, hr=140, power=250),
    Phase(1200, speed=3.0, hr=150, power=250),
    Phase(1200, speed=3.0, hr=160, power=250),
]


def test_pw_hr_uses_the_halves_of_activity_drift() -> None:
    df = frame(records(STEADY))
    assert cm.pw_hr(df) == pytest.approx((1 - 150 / 160) * 100, abs=0.1)
    rising = frame(records([*STEADY[:2], replace(STEADY[2], power=275)]))
    ef1, ef2 = 250 / 150, 275 / 160
    assert cm.pw_hr(rising) == pytest.approx((ef1 - ef2) / ef1 * 100, abs=0.1)
    assert cm.pw_hr(frame(records([replace(p, power=None) for p in STEADY]))) is None
    assert cm.pw_hr(frame(records(STEADY[:2]))) is None  # too short after the warm-up


@pytest.mark.db
def test_compare_two_sessions_and_a_ride(conn) -> None:
    put_activity(conn, 1401, records(STEADY), t0=T0)
    t2 = T0 - timedelta(days=7)
    put_activity(conn, 1402, records(STEADY[:2], t0=t2), t0=t2)
    conn.execute(
        """UPDATE activities SET raw = raw || '{"minTemperature": 4.0, "maxTemperature": 12.0}'
           WHERE id = 1401"""
    )
    out = cm.compare(conn, ["1401", "1402"])
    a, b = out["sessions"]
    assert a["activity_id"] == 1401 and b["activity_id"] == 1402 and not out["mixed_sports"]
    assert a["totals"]["time_s"] == 2999 and a["totals"]["dist_m"] == pytest.approx(8997)
    assert a["totals"]["pace_s_per_km"] == pytest.approx(333.3, abs=0.5)
    assert a["decoupling"]["drift_bpm"] == 10
    assert a["decoupling"]["pa_hr_pct"] == pytest.approx(6.25, abs=0.06)
    assert a["decoupling"]["pw_hr_pct"] == pytest.approx(6.25, abs=0.06)
    assert b["decoupling"]["pa_hr_pct"] is None and "too short" in b["decoupling"]["note"]
    assert a["temperature"] == {"avg_c": 10.0, "min_c": 4.0, "max_c": 12.0}
    assert a["sensor"]["verdict"] == "ok" and a["cadence_unit"] == "spm"
    ride = [replace(r, cadence_spm=None, cadence_rpm=85.0) for r in records([Phase(1200, 8.0)])]
    put_activity(conn, 1403, ride, t0=T0 + timedelta(hours=5), type_key="road_biking")
    mixed = cm.compare(conn, ["1401", "1403"])
    assert mixed["mixed_sports"] and mixed["sports"] == ["ride", "run"]
    r = mixed["sessions"][1]
    assert r["totals"]["speed_kmh"] == 28.8 and r["totals"]["cadence_rpm"] == 85
    with pytest.raises(AnalysisError, match="at least two"):
        cm.compare(conn, ["1401"])
