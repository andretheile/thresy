"""Pool swims length by length, swim trends and CSS on synthetic lengths."""

from __future__ import annotations

from datetime import date

import pytest

from tests.analysis.sport_synth import swim, swim_lengths
from thresy.analysis import swim_css, swim_trend
from thresy.analysis import swim_lengths as sl
from thresy.analysis import thresholds_estimate as te
from thresy.analysis.data import get_activity
from thresy.analysis.errors import AnalysisError
from thresy.analysis.session_common import activity_extras

DAY = date(2030, 5, 6)
TODAY = date(2030, 6, 15)


def session() -> list:
    """Warm-up 8 x 25 m freestyle, 4 x 25 m backstroke, a main set of 16 lengths that slows from
    22 to 25.75 s, 4 x 25 m breaststroke, with rests between."""
    main = [22.0 + 0.25 * k for k in range(16)]
    return swim_lengths(
        [
            ("freestyle", 8, 30.0, 18),
            ("rest", 30.0),
            ("backstroke", 4, 35.0, 20),
            ("rest", 45.0),
            ("freestyle", 16, main, 16),
            ("rest", 60.0),
            ("breaststroke", 4, 40.0, 10),
        ]
    )


@pytest.mark.db
def test_a_swim_length_by_length_with_sets_and_drift(conn) -> None:
    swim(conn, 1, DAY, session())
    activity = get_activity(conn, 1)
    out = sl.analyze(activity, activity_extras(conn, 1), sl.load_lengths(conn, 1))
    assert out["pool_length_m"] == 25.0
    t = out["totals"]
    assert t["active_lengths"] == 32 and t["rest_lengths"] == 3 and t["distance_m"] == 800
    assert t["rest_s"] == 135.0
    assert set(t["by_stroke"]) == {"freestyle", "backstroke", "breaststroke"}
    sets = out["sets"]
    assert [s["lengths"] for s in sets] == [8, 4, 16, 4]
    assert [s["stroke"] for s in sets] == ["freestyle", "backstroke", "freestyle", "breaststroke"]
    assert [s["rest_after_s"] for s in sets] == [30.0, 45.0, 60.0, None]
    assert sets[0]["avg_swolf"] == 48.0 and sets[0]["pace_s_per_100m"] == 120.0
    assert sets[2]["avg_swolf"] == pytest.approx(23.875 + 16, abs=0.05)
    first = out["lengths"][0]
    assert first["swolf"] == 48 and first["strokes"] == 18 and first["stroke_rate_rpm"] == 36.0
    assert out["lengths"][8]["kind"] == "rest" and out["lengths"][8]["set"] is None
    d = out["drift"]
    # freestyle: 24 lengths, the first 12 (8 x 30 s and 22-22.75 s), the last 12 (23-25.75 s)
    assert d["stroke"] == "freestyle" and d["lengths"] == 24
    assert d["first"]["pace_s_per_100m"] == pytest.approx(30.0 * 4, abs=0.1)
    assert d["second"]["pace_s_per_100m"] == pytest.approx((24.25 + 24.5) / 2 * 4, abs=0.1)
    text = sl.format_text(out, "swim 1")
    assert "SWOLF" in text and "breaststroke" in text and "/100m" in text


@pytest.mark.db
def test_a_swim_without_lengths_says_so(conn) -> None:
    swim(conn, 1, DAY, [])
    out = sl.analyze(get_activity(conn, 1), activity_extras(conn, 1), [])
    assert out["totals"] is None and "no pool lengths" in out["note"]
    assert "no pool lengths" in sl.format_text(out, "swim 1")


def month_swim(conn, activity_id: int, day: date, seconds: float, strokes: int) -> None:
    blocks = [
        ("freestyle", 3, 30.0, 18),  # too short for a steady set
        ("rest", 30.0),
        ("freestyle", 8, seconds, strokes),
        ("rest", 30.0),
        ("freestyle", 6, [20.0, 30.0, 20.0, 30.0, 20.0, 30.0], 15),  # uneven: not steady
        ("rest", 20.0),
        ("backstroke", 4, 35.0, 20),
    ]
    swim(conn, activity_id, day, swim_lengths(blocks))


@pytest.mark.db
def test_swim_trend_by_month_with_direction(conn) -> None:
    # every two weeks from January to May: the main set gets faster and takes fewer strokes
    for k in range(10):
        day = date.fromordinal(date(2030, 1, 6).toordinal() + 14 * k)
        month_swim(conn, 100 + k, day, 26.0 - 0.2 * k, 17 - k // 3)
    swim(conn, 200, date(2030, 3, 3), swim_lengths([("freestyle", 6, 40.0, 25)]), pool_m=50.0)
    out = swim_trend.swim_trend(conn, since=date(2030, 1, 1), until=TODAY)
    assert out["pool_length_m"] == 25.0 and out["pools"] == {"25": 10, "50": 1}
    sets = out["sets"]
    assert [s["lengths"] for s in sets] == [8] * 10  # the main set of each swim
    assert sets[0]["swolf"] == 26.0 + 17 and sets[0]["dps_m"] == round(25 / 17, 2)
    assert [m["month"] for m in out["months"]] == [f"2030-0{m}" for m in range(1, 7)]
    assert out["months"][5]["sets"] == 0
    tr = out["trend"]
    assert tr["pace_s_per_100m"]["direction"] == "faster"
    assert tr["swolf"]["direction"] == "better"
    assert out["latest"]["activity_id"] == 109
    back = swim_trend.swim_trend(conn, since=date(2030, 1, 1), until=TODAY, stroke="backstroke")
    assert len(back["sets"]) == 10 and back["sets"][0]["swolf"] == 55.0
    text = swim_trend.format_text(out)
    assert "faster" in text and "SWOLF" in text


@pytest.mark.db
def test_swim_trend_without_sets(conn) -> None:
    out = swim_trend.swim_trend(conn, since=date(2030, 1, 1), until=TODAY)
    assert out["sets"] == [] and "no steady freestyle sets" in out["note"]
    assert "no steady" in swim_trend.format_text(out)


def test_css_from_times() -> None:
    out = swim_css.from_times(400.0, 190.0)
    assert out["pace_s_per_100m"] == 105.0 and out["css_mps"] == pytest.approx(200 / 210, abs=1e-3)
    assert out["notes"] == [] and out["ratio"] == pytest.approx(2.105, abs=1e-3)
    assert swim_css.from_times(400.0, 205.0)["notes"]  # 1.95: the 200 m was not all-out
    assert swim_css.from_times(500.0, 200.0)["notes"]  # 2.5: the 400 m was not all-out
    with pytest.raises(AnalysisError):
        swim_css.from_times(200.0, 210.0)
    assert swim_css.parse_time("6:40") == 400.0 and swim_css.parse_time("190") == 190.0
    with pytest.raises(AnalysisError):
        swim_css.parse_time("six minutes")


@pytest.mark.db
def test_css_test(conn) -> None:
    # the 400 m test and the 200 m test in one session, with a rest between
    test = swim_lengths([("freestyle", 16, 25.0, 16), ("rest", 300.0), ("freestyle", 8, 23.75, 17)])
    swim(conn, 1, DAY, test)
    out = swim_css.from_tests(conn, today=TODAY, test400=1, test200=1)
    assert out["evidence"][1]["time_s"] == 400.0 and out["evidence"][0]["time_s"] == 190.0
    assert out["pace_s_per_100m"] == 105.0 and out["confidence"] == "normal"
    assert out["same_session"] is True and out["valid_from"] == DAY
    # a 400 m only: its fastest 200 m lies inside it
    swim(conn, 2, DAY, swim_lengths([("freestyle", 16, 25.0, 16)]))
    inside = swim_css.from_tests(conn, today=TODAY, test400=2, test200=2)
    assert inside["confidence"] == "low" and "inside" in inside["notes"][-1]
    mixed = swim_css.from_tests(conn, today=TODAY, test400=1, t200=185.0)
    assert mixed["pace_s_per_100m"] == 107.5 and mixed["valid_from"] == DAY
    given = swim_css.from_tests(conn, today=TODAY, t400=400.0, t200=190.0)
    assert given["same_session"] is None and given["valid_from"] == TODAY
    swim(conn, 3, DAY, swim_lengths([("breaststroke", 16, 40.0, 10)]))
    missing = swim_css.from_tests(conn, today=TODAY, test400=3, test200=1)
    assert "no continuous 400 m of freestyle" in missing["note"]


@pytest.mark.db
def test_css_from_bests_matches_thresholds_estimate(conn) -> None:
    swim(conn, 1, date(2030, 5, 1), swim_lengths([("freestyle", 16, 25.0, 16)]))
    swim(conn, 2, date(2030, 5, 8), swim_lengths([("freestyle", 8, 23.75, 17)]))
    found = swim_css.from_bests(conn, date(2029, 6, 15), TODAY)
    assert found["pace_s_per_100m"] == 105.0 and found["confidence"] == "lower"
    assert found["same_session"] is False
    est = te.estimate(conn, today=TODAY, sport="swim", days=365)
    (css,) = est["suggestions"]
    assert css["value"] == 105.0 and css["confidence"] == "lower"
    assert css["evidence"][0]["from_length"] == 1
    direct = te.css_suggestion(conn, date(2029, 6, 15), TODAY, TODAY)
    assert {k: v for k, v in css.items() if k != "change"} == direct
    text = swim_css.format_text({"source": "bests", "from": date(2029, 6, 15), "css": direct})
    assert "1:45/100m" in text and "two sessions" in text and "--sport swim" in text
