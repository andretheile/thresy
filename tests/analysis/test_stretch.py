"""Chosen stretches side by side (``coach analysis stretch``)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from tests.analysis.synth import T0, Phase, put_activity, records
from thresy.analysis import stretch as st
from thresy.analysis.data import AnalysisError
from thresy.analysis.session_common import parse_range

# 1 km at 5:00/km on the flat (HR 140), then 1 km at 6:00/km up 5 % (HR 160)
PHASES = [
    Phase(300, speed=1000 / 300, hr=140, power=240),
    Phase(360, speed=1000 / 360, hr=160, power=300, grade=0.05),
]


@pytest.mark.db
def test_stretches_from_two_activities(conn) -> None:
    put_activity(conn, 901, records(PHASES), t0=T0)
    t2 = T0 - timedelta(days=14)
    put_activity(conn, 902, records(PHASES, t0=t2), t0=t2, type_key="trail_running")
    flat, climb, other = st.stretches(
        conn,
        [parse_range("901@0-1"), parse_range("901@09:05:00-09:11:00"), parse_range("902@1-2")],
    )
    assert flat["activity_id"] == 901 and flat["range"] == "901@0-1"
    assert flat["time_s"] == pytest.approx(300, abs=1)
    assert flat["avg_hr"] == pytest.approx(140, abs=0.2)  # the end sample is the first at 160
    assert flat["pace_s_per_km"] == pytest.approx(300, abs=1)
    assert flat["ascent_m"] == pytest.approx(0, abs=1)
    assert climb["start_local"].strftime("%H:%M:%S") == "09:05:00"
    assert climb["time_s"] == 359  # to the last sample, at 09:10:59
    assert climb["avg_hr"] == pytest.approx(160, abs=0.1)
    assert climb["ascent_m"] == pytest.approx(50, abs=3) and climb["power_w"] == 300
    assert other["activity_id"] == 902 and other["local_date"].isoformat() == "2030-02-18"
    assert other["pace_s_per_km"] == pytest.approx(360, abs=1)


@pytest.mark.db
def test_stretch_errors(conn) -> None:
    put_activity(conn, 901, records(PHASES), t0=T0)
    with pytest.raises(AnalysisError, match="TO must come after FROM"):
        st.stretches(conn, [parse_range("901@1.5-0.5")])
    with pytest.raises(AnalysisError, match="does not reach 3"):
        st.stretches(conn, [parse_range("901@1-3")])
    with pytest.raises(AnalysisError, match="no activity with id 999"):
        st.stretches(conn, [parse_range("999@1-2")])
    with pytest.raises(AnalysisError, match="at most"):
        st.stretches(conn, [parse_range("901@0-1")] * (st.MAX_STRETCHES + 1))
