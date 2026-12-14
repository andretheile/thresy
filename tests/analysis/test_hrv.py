"""coach analysis hrv: Garmin's band, the own baseline, streaks, the first 3 hours and the
nights back in band after races and hard days (database)."""

from __future__ import annotations

import math
import statistics
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from tests import synthetic
from tests.analysis.recovery_synth import (
    D,
    alternating,
    before,
    put_activity,
    put_day,
    put_history,
    put_planned,
    put_race,
)
from thresy import store
from thresy.analysis import hrv as hv
from thresy.analysis import night as nt
from thresy.analysis import readiness as rd

pytestmark = pytest.mark.db

UTC_ZONE = ZoneInfo("UTC")


def test_baseline_rolling_mean_cv_and_normal_range(conn) -> None:
    history = alternating(55, 65, 60)
    put_history(conn, before(D, 60), hrv=history)
    put_day(conn, D, hrv=40)
    r = hv.analyze(conn, D, 7, zone=UTC_ZONE)

    ln = [math.log(v) for v in history]
    mean, sd = statistics.fmean(ln), statistics.stdev(ln)
    lt = r["latest"]
    assert lt["hrv_ms"] == 40 and lt["band"] == "below"
    assert lt["z"] == pytest.approx((math.log(40) - mean) / sd, abs=0.01)
    assert lt["verdict"] == "low"
    assert lt["own_history"]["n"] == 60 and lt["own_history"]["rank"] == 61

    window = [math.log(v) for v in history[-6:]] + [math.log(40)]
    w = r["rolling7"]
    assert w["nights"] == 7
    assert w["mean_ms"] == pytest.approx(math.exp(statistics.fmean(window)), abs=0.05)
    assert w["z"] == pytest.approx((statistics.fmean(window) - mean) / sd, abs=0.01)
    assert w["normal_low_ms"] == pytest.approx(math.exp(mean - 0.5 * sd), abs=0.05)
    assert w["normal_high_ms"] == pytest.approx(math.exp(mean + 0.5 * sd), abs=0.05)
    assert w["verdict"] == "low"
    cv = statistics.stdev(window) / statistics.fmean(window) * 100
    assert w["cv_pct"] == pytest.approx(cv, abs=0.01)
    assert r["baseline"]["nights"] == 60
    assert r["baseline"]["ln_mean"] == pytest.approx(mean, abs=0.001)
    # the nights before have a baseline of their own, which excludes them
    first = r["nights"][0]
    assert first["wake_date"] == D - timedelta(days=6)
    assert first["baseline_nights"] == 54 and first["verdict"] == "normal"


def test_streaks_below_band_and_baseline(conn) -> None:
    put_history(conn, before(D, 60), hrv=alternating(58, 62, 60))
    for k, value in enumerate([45, 45, 60, 45, 46]):  # D-4 .. D, replacing the history's
        put_day(conn, D - timedelta(days=4 - k), hrv=value)
    r = hv.analyze(conn, D, 5, zone=UTC_ZONE)
    band = r["streaks"]["below_band"]
    assert [(x["from"], x["days"]) for x in band["runs"]] == [
        (D - timedelta(days=4), 2),
        (D - timedelta(days=1), 2),
    ]
    assert band["current"] == 2 and band["longest"] == 2
    assert r["summary"]["nights_below_band"] == 4
    assert r["streaks"]["below_baseline"]["current"] == 2
    assert [n["band"] for n in r["nights"]] == ["below", "below", "in", "below", "below"]


def test_a_missing_night_is_not_presented_as_last_night(conn) -> None:
    put_history(conn, before(D, 20), hrv=alternating(58, 62, 20))
    r = hv.analyze(conn, D, 7, zone=UTC_ZONE)
    assert r["latest"] is None
    assert r["latest_with_hrv"] == D - timedelta(days=1)
    assert r["nights"][-1]["hrv_ms"] is None
    # a night with too short a history has no baseline, but Garmin's band still applies
    short = hv.analyze(conn, D - timedelta(days=10), 3, zone=UTC_ZONE)
    assert short["latest"]["z"] is None and short["latest"]["band"] == "in"
    assert short["rolling7"]["z"] is None


def test_nights_back_in_band_after_races_and_hard_days(conn) -> None:
    put_history(conn, before(D, 70), hrv=alternating(58, 62, 70))
    race = D - timedelta(days=6)
    for day, value in [(race + timedelta(days=1), 45), (race + timedelta(days=2), 44)]:
        put_day(conn, day, hrv=value)
    put_day(conn, D, hrv=60)
    put_race(conn, race)
    put_race(conn, D - timedelta(days=20), name="Not started", status="dns")
    put_race(conn, D - timedelta(days=21), name="Still planned", status="planned")
    # loads 10..200 most of a year ago, two of 50 and one of 300 lately: p90 of the 23 = 188
    for k in range(20):
        put_activity(conn, 900 + k, D - timedelta(days=300 - k), 10.0 * (k + 1))
    put_activity(conn, 950, D - timedelta(days=1), 300.0)
    # a planned interval session with an activity counts; a skipped one and an easy run not
    put_activity(conn, 951, D - timedelta(days=3), 50.0)
    put_planned(conn, D - timedelta(days=3), "intervals", "done")
    put_activity(conn, 952, D - timedelta(days=2), 50.0)
    put_planned(conn, D - timedelta(days=2), "threshold", "skipped")
    put_planned(conn, D - timedelta(days=2), "easy")
    put_planned(conn, D - timedelta(days=8), "hills")  # no activity that day

    r = hv.analyze(conn, D, 28, zone=UTC_ZONE)
    assert r["hard_load_threshold"]["training_load"] == pytest.approx(188.0)
    events = {e["date"]: e for e in r["recovery"]}
    assert sorted(events) == [race, D - timedelta(days=3), D - timedelta(days=1)]
    e = events[race]
    assert e["reasons"] == ["race"] and e["race"] == "Sample 10k"
    assert e["night_before_band"] == "in"
    assert (e["nights_below_band"], e["back_in_band"]) == (2, race + timedelta(days=3))
    assert (e["nights_below_baseline"], e["back_to_baseline"]) == (2, race + timedelta(days=3))
    planned = events[D - timedelta(days=3)]
    assert planned["reasons"] == ["plan:intervals"] and planned["planned"] == ["intervals"]
    assert planned["nights_below_band"] == 0
    hard = events[D - timedelta(days=1)]
    assert hard["reasons"] == ["load_top_decile"] and hard["training_load"] == 300.0
    assert (hard["nights_below_band"], hard["back_in_band"]) == (0, D)
    summary = r["recovery_summary"]
    assert summary["races"] == 1 and summary["races_median_nights_below_band"] == 2
    assert summary["hard_days"] == 2 and summary["hard_median_nights_below_band"] == 0
    # not back by the end of the period
    open_end = hv.analyze(conn, race + timedelta(days=2), 3, zone=UTC_ZONE)
    (only,) = open_end["recovery"]
    assert only["nights_below_band"] is None and only["back_in_band"] is None


def test_recovery_counts_strain_whatever_the_plan_said(conn) -> None:
    """A long easy unplanned run at a top-decile load and a planned easy run with 15 min in
    zones 4-5 are a long and a hard day for hrv and readiness; an easy planned run is not."""
    put_history(conn, before(D, 70), hrv=alternating(58, 62, 70))
    put_day(conn, D, hrv=60)
    # loads 10..200 most of a year ago, then 250 and two of 60: p90 of the 23 = 190
    for k in range(20):
        put_activity(conn, 900 + k, D - timedelta(days=300 - k), 10.0 * (k + 1))
    put_activity(
        conn, 950, D - timedelta(days=5), 250.0, hrTimeInZone_4=120.0, aerobicTrainingEffect=4.2
    )
    put_activity(conn, 951, D - timedelta(days=3), 60.0, hrTimeInZone_4=600.0, hrTimeInZone_5=300.0)
    put_planned(conn, D - timedelta(days=3), "easy", "done")
    put_activity(conn, 952, D - timedelta(days=2), 60.0, hrTimeInZone_4=120.0)
    put_planned(conn, D - timedelta(days=2), "easy", "done")
    r = hv.analyze(conn, D, 28, zone=UTC_ZONE)
    events = {e["date"]: e for e in r["recovery"]}
    assert sorted(events) == [D - timedelta(days=5), D - timedelta(days=3)]
    big = events[D - timedelta(days=5)]
    assert (big["type"], big["reasons"], big["training_load"]) == (
        "long", ["load_top_decile"], 250.0,
    )  # fmt: skip
    easy = events[D - timedelta(days=3)]
    assert (easy["type"], easy["reasons"], easy["planned"]) == ("hard", ["zones_4_5"], [])
    assert r["recovery_summary"]["hard_days"] == 2
    hard = rd.days_since_hard(conn, D)
    assert hard["days"] == 3 and hard["last_hard"]["reasons"] == ["zones_4_5"]
    assert hard["last_hard"]["type"] == "hard"
    assert hard["hard_days_365"] == 4  # with the loads 190 and 200 of the history


def test_without_enough_activities_only_plans_and_races_make_hard_days(conn) -> None:
    put_history(conn, before(D, 10), hrv=alternating(58, 62, 10))
    put_activity(conn, 1, D - timedelta(days=2), 500.0)
    r = hv.analyze(conn, D, 7, zone=UTC_ZONE)
    assert r["hard_load_threshold"]["training_load"] is None
    assert r["recovery"] == []


def test_first_hours_match_the_night_analysis(conn) -> None:
    # sleep from 22:00 UTC: light 60 min, awake 30, REM 60, deep 60, light 60
    sleep = synthetic.sleep(D, levels=[(1, 60), (3, 30), (2, 60), (0, 60), (1, 60)])
    hrv = synthetic.hrv(D, values=[50] * 6 + [80] * 30, night_avg=75)
    store.upsert_wellness(conn, D, sleep=sleep, hrv=hrv, stats=synthetic.stats(D))
    night = nt.night(conn, D, UTC_ZONE)["hrv"]
    early = hv.first_hours(conn, D, D)[D]
    assert early == {"avg_ms": night["avg_first_3h"], "n": night["n_first_3h"]}
    r = hv.analyze(conn, D, 1, zone=UTC_ZONE)
    assert r["latest"]["first_3h_ms"] == 80.0 and r["latest"]["first_3h_readings"] == 18
    assert hv.FIRST_HOURS == nt.FIRST_HOURS


def test_empty_database(conn) -> None:
    r = hv.analyze(conn, D, 7, zone=UTC_ZONE)
    assert r["latest"] is None and r["latest_with_hrv"] is None
    assert r["summary"]["nights_with_hrv"] == 0 and r["summary"]["mean_ms"] is None
    assert r["streaks"]["below_band"]["current"] == 0 and r["recovery"] == []
    assert len(r["nights"]) == 7
