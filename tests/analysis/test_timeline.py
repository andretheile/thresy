"""The binned series of one activity (``coach analysis timeline``)."""

from __future__ import annotations

import pytest

from tests.analysis.synth import Phase, frame, records
from tests.analysis.test_session_common import activity
from thresy.analysis import timeline as tl
from thresy.analysis.data import AnalysisError
from thresy.analysis.session_common import parse_point

# 5 min at 4:00/km (HR 150, breathing 30), 5 min at 5:00/km (HR 140, breathing 24)
PHASES = [
    Phase(300, speed=1000 / 240, hr=150, resp=30, power=300),
    Phase(300, speed=1000 / 300, hr=140, resp=24, power=250),
]


def test_parse_bin() -> None:
    assert tl.parse_bin(None, None) == ("time", 60)
    assert tl.parse_bin(None, "distance") == ("distance", 250)
    assert tl.parse_bin("90", None) == ("time", 90)
    assert tl.parse_bin("2min", None) == ("time", 120)
    assert tl.parse_bin("250m", None) == ("distance", 250)
    assert tl.parse_bin("1.5km", None) == ("distance", 1500)
    assert tl.parse_bin("500", "distance") == ("distance", 500)
    with pytest.raises(AnalysisError, match="is a distance but --by is time"):
        tl.parse_bin("250m", "time")
    for bad in ("0s", "fast", "-5"):
        with pytest.raises(AnalysisError):
            tl.parse_bin(bad, None)
    with pytest.raises(AnalysisError, match="time or distance"):
        tl.parse_bin(None, "laps")


def test_bins_by_time_have_the_phase_values() -> None:
    out = tl.timeline(activity(), "run", frame(records(PHASES)))
    bins = out["bins"]
    assert len(bins) == 10 and out["bin_s"] == 60
    assert [b["timer_start_s"] for b in bins[:3]] == [0, 60, 120]
    assert sum(b["time_s"] for b in bins) == pytest.approx(599)
    assert bins[0]["pace_s_per_km"] == pytest.approx(240, abs=0.5)
    assert bins[-1]["pace_s_per_km"] == pytest.approx(300, abs=0.5)
    assert bins[0]["avg_hr"] == 150 and bins[-1]["avg_hr"] == 140
    assert bins[0]["resp_rate"] == 30 and bins[-1]["resp_rate"] == 24
    assert bins[0]["power_w"] == 300 and bins[0]["temp_c"] == 10.0 and bins[0]["alt_m"] == 100
    assert bins[0]["start_local"].strftime("%H:%M:%S") == "09:00:00"


def test_bins_by_distance_and_a_part() -> None:
    df = frame(records(PHASES))
    out = tl.timeline(
        activity(), "run", df, by="distance", bin_size=500,
        start=parse_point("0.5"), end=parse_point("3:00"),  # timer 3:00 = 750 m at 4:00/km
    )  # fmt: skip
    assert out["part"]["start_km"] == pytest.approx(0.5, abs=0.005)
    assert out["part"]["time_s"] == pytest.approx(60, abs=1)
    assert len(out["bins"]) == 1 and out["bins"][0]["dist_m"] == pytest.approx(250, abs=5)
    with pytest.raises(AnalysisError, match="fewer than two samples"):
        tl.timeline(activity(), "run", df, start=parse_point("0.5"), end=parse_point("2:00"))
    with pytest.raises(AnalysisError, match="--to must come after --from"):
        tl.timeline(activity(), "run", df, start=parse_point("2:00"), end=parse_point("1:00"))
    out = tl.timeline(activity(), "run", df, by="distance", bin_size=500, start=parse_point("0.25"))
    assert [b["from_start_km"] for b in out["bins"]][:3] == pytest.approx([0, 0.5, 1.0], abs=0.01)
    assert out["bins"][0]["dist_m"] == pytest.approx(500, abs=5)


def test_too_many_bins_and_no_records() -> None:
    df = frame(records([Phase(3600)]))
    with pytest.raises(AnalysisError, match="too many"):
        tl.timeline(activity(), "run", df, bin_size=1)
    with pytest.raises(AnalysisError, match="no per-second data"):
        tl.timeline(activity(), "run", frame(records([])))


def test_a_ride_in_kmh() -> None:
    out = tl.timeline(activity(), "ride", frame(records([Phase(600, speed=10.0)])), bin_size=300)
    assert out["bins"][0]["speed_kmh"] == 36.0
