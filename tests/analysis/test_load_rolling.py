"""coach analysis load: windows, own history, acute:chronic, monotony, hard sessions."""

from __future__ import annotations

import statistics
from datetime import date, timedelta

import pytest

from tests.analysis.load_data import act, hr_zones, workout
from thresy.analysis import load_rolling as lr

pytestmark = pytest.mark.db

D = date(2030, 3, 31)  # a Sunday


def day(n: int) -> date:
    """``n`` days before D."""
    return D - timedelta(days=n)


def test_window_totals_per_sport_and_activities_without_load(conn) -> None:
    act(conn, 1, D, km=10, minutes=50, load=100, ascent=100)
    act(conn, 2, D, type_key="cycling", km=30, minutes=60, load=80, ascent=200)
    act(conn, 3, day(1), km=5, minutes=30, load=None, ascent=20)  # no load: counts as 0
    act(conn, 4, day(10), km=8, minutes=40, load=50, ascent=0)
    act(conn, 5, D + timedelta(days=1), km=99, load=999)  # after the end date: never counted
    r = lr.evaluate(conn, D, today=D)
    w7, w28 = r["windows"]
    assert (w7["days"], w7["from"], w7["to"]) == (7, day(6), D)
    assert w7["total"] == {
        "activities": 3,
        "distance_km": 45.0,
        "time_s": 140 * 60,
        "ascent_m": 320,
        "training_load": 180,
        "without_load": 1,
        "manual_sessions": 0,
        "srpe_load": None,  # nothing rated
        "without_rpe": 0,
    }
    run, ride = w7["per_sport"]  # most time first
    assert (run["sport"], run["activities"], run["distance_km"], run["training_load"]) == (
        "run", 2, 15.0, 100,
    )  # fmt: skip
    assert run["without_load"] == 1
    assert (ride["sport"], ride["time_s"], ride["training_load"]) == ("ride", 3600, 80)
    assert w28["total"]["activities"] == 4 and w28["total"]["training_load"] == 230
    assert r["first_activity"] == day(10) and r["sport"] == "all"

    only_rides = lr.evaluate(conn, D, today=D, sports=["ride"])
    assert only_rides["windows"][0]["total"]["distance_km"] == 30.0
    assert [s["sport"] for s in only_rides["windows"][0]["per_sport"]] == ["ride"]
    assert only_rides["first_activity"] == D and only_rides["sport"] == ["ride"]


def _steady_history(conn) -> None:
    """60 days with one run a day: load 10 and 1 km, the last 7 days load 20 and 2 km."""
    for n in range(60):
        recent = n < 7
        act(conn, 100 + n, day(n), km=2 if recent else 1, load=20 if recent else 10)


def test_own_history_of_the_windows(conn) -> None:
    _steady_history(conn)
    r = lr.evaluate(conn, D, today=D, windows=[7])
    (w,) = r["windows"]
    h = w["own_history"]["training_load"]
    # windows ending D-53 (the first that does not reach before the first run) to D-1: 47 of
    # them at 70, then 80, 90, ..., 130
    assert h["n"] == 53 and h["value"] == 140
    assert h["median"] == 70 and h["rank"] == 1 and h["better"] == "higher"
    assert h["max"] == 130 and h["max_to"] == day(1)
    assert (h["from"], h["to"]) == (day(53), day(1))
    km = w["own_history"]["distance_km"]
    assert km["value"] == 14.0 and km["median"] == 7.0 and km["max"] == 13.0

    # --since cuts the history: windows ending D-3 .. D-1 only
    short = lr.evaluate(conn, D, today=D, windows=[7], since=day(3))
    assert short["windows"][0]["own_history"]["training_load"]["n"] == 3
    assert short["since"] == day(3)


def test_windows_reaching_before_the_first_activity_are_left_out(conn) -> None:
    act(conn, 1, day(10), load=50)
    act(conn, 2, D, load=50)
    r = lr.evaluate(conn, D, today=D, windows=[7, 28])
    w7, w28 = r["windows"]
    assert w7["own_history"]["training_load"]["n"] == 4  # ending D-4 .. D-1
    assert w28["own_history"]["training_load"]["n"] == 0
    assert w28["own_history"]["training_load"]["rank"] is None
    assert w28["own_history"]["training_load"]["max"] is None
    assert r["acwr"]["chronic_complete"] is False and r["acwr"]["history_days"] == 11


def test_acute_chronic_ratios(conn) -> None:
    _steady_history(conn)
    a = lr.evaluate(conn, D, today=D)["acwr"]
    assert a["rolling"]["acute_mean"] == 20.0
    assert a["rolling"]["chronic_mean"] == 12.5  # (21 * 10 + 7 * 20) / 28
    assert a["rolling"]["ratio"] == 1.6
    # EWMA with lambda = 2 / (N + 1), from 0 the day before the first activity
    loads = [10.0] * 53 + [20.0] * 7
    ea = ec = 0.0
    for x in loads:
        ea = 0.25 * x + 0.75 * ea
        ec = 2 / 29 * x + (1 - 2 / 29) * ec
    assert a["ewma"]["acute_lambda"] == 0.25 and a["ewma"]["chronic_lambda"] == 0.069
    assert a["ewma"]["acute"] == pytest.approx(ea, abs=0.05)
    assert a["ewma"]["chronic"] == pytest.approx(ec, abs=0.05)
    assert a["ewma"]["ratio"] == round(ea / ec, 2)
    assert a["chronic_complete"] is True and a["history_days"] == 60


def test_monotony_and_strain(conn) -> None:
    for n, load in enumerate([0, 30, 0, 30, 0, 30, 0]):  # D, D-1, ..., D-6
        if load:
            act(conn, 10 + n, day(n), load=load)
    act(conn, 99, day(20), load=10)
    m = lr.evaluate(conn, D, today=D)["monotony"]
    daily = [0.0, 30.0, 0.0, 30.0, 0.0, 30.0, 0.0]
    mono = statistics.mean(daily) / statistics.pstdev(daily)
    assert m["load"] == 90 and m["daily_load"] == daily[::-1]
    assert m["monotony"] == pytest.approx(0.87, abs=0.005) and m["monotony"] == round(mono, 2)
    assert m["strain"] == round(90 * mono)
    assert (m["from"], m["to"]) == (day(6), D)


def test_monotony_is_undefined_for_an_even_week(conn) -> None:
    _steady_history(conn)
    m = lr.evaluate(conn, D, today=D)["monotony"]
    assert m["sd"] == 0 and m["monotony"] is None and m["strain"] is None


def test_hard_sessions_from_the_plan(conn) -> None:
    act(conn, 1, day(2), load=120)
    act(conn, 2, day(4), load=150)
    act(conn, 3, day(1), km=25, load=200)
    act(conn, 4, day(3), load=40)
    workout(conn, day(2), "threshold", "3x10 min", status="done", activity_id=1)
    workout(conn, day(4), "intervals", "6x3 min")  # not marked: its day's only run counts
    workout(conn, day(1), "long", "Long run", status="done", activity_id=3)
    workout(conn, day(3), "easy", "Easy")
    workout(conn, day(5), "tempo", "Tempo", status="skipped")
    r = lr.evaluate(conn, D, today=D)
    hs = r["windows"][0]["hard_sessions"]
    assert hs["count"] == 2 and hs["long_runs"] == 1
    assert [(s["kind"], s["activity_id"], s["how"]) for s in hs["sessions"]] == [
        ("intervals", 2, "auto"),
        ("threshold", 1, "linked"),
    ]
    # the plan starts on D-5, after the 7-day window starts on D-6
    assert hs["plan_first_date"] == day(5) and hs["plan_covers_window"] is False
    assert "judged by Garmin" in hs["note"] and day(5).isoformat() in hs["note"]
    workout(conn, day(40), "easy", "Older plan")
    hs = lr.evaluate(conn, D, today=D)["windows"][0]["hard_sessions"]
    assert hs["plan_covers_window"] is True and hs["note"] is None


def test_without_a_plan_garmin_judges_the_hard_sessions(conn) -> None:
    act(conn, 1, D)
    act(conn, 2, day(1), **hr_zones(12))
    act(conn, 3, day(2), aerobic_te=3.8)  # aerobic TE is no signal
    hs = lr.evaluate(conn, D, today=D)["windows"][0]["hard_sessions"]
    assert hs["count"] == 1 and hs["long_runs"] == 0 and "no planned workouts" in hs["note"]
    (s,) = hs["sessions"]
    assert (s["activity_id"], s["source"], s["reasons"]) == (2, "garmin", ["zones_4_5"])
    assert s["garmin_reasons"] == ["zones_4_5"]


def test_no_activities_at_all(conn) -> None:
    r = lr.evaluate(conn, D, today=D)
    assert r["first_activity"] is None and r["acwr"] is None and r["monotony"] is None
    assert r["windows"][0]["total"]["activities"] == 0
    assert r["windows"][0]["own_history"] == {}


def test_bad_windows_and_since(conn) -> None:
    with pytest.raises(ValueError, match="--windows"):
        lr.evaluate(conn, D, today=D, windows=[0])
    with pytest.raises(ValueError, match="--since"):
        lr.evaluate(conn, D, today=D, since=D)


def test_plot_series(conn, tmp_path) -> None:
    _steady_history(conn)
    r = lr.evaluate(conn, D, today=D)
    s = r["_series"]
    assert len(s["dates"]) == 60 and s["dates"][-1] == D
    assert s["ratio_rolling"][-1] == r["acwr"]["rolling"]["ratio"]
    assert s["ratio_ewma"][-1] == r["acwr"]["ewma"]["ratio"]
    from thresy.analysis import load_plot

    path = load_plot.plot_load(r, lang="de", out_dir=tmp_path)
    assert path is not None and path.name == f"load-{D.isoformat()}.png" and path.is_file()
