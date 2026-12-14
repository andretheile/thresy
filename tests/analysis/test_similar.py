"""Comparable sessions and the rank among them (``coach analysis similar``)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pytest

from tests import synthetic
from tests.analysis.synth import T0, hill_out_and_back, put_activity, records
from thresy import store
from thresy.analysis import similar as sm
from thresy.analysis.data import get_activity

D = date(2030, 3, 4)


def put(conn, activity_id: int, days_ago: int, km: float, gain: float | None, **extra) -> None:
    day = D - timedelta(days=days_ago)
    payload = synthetic.activity(
        activity_id,
        start_local=f"{day} 09:00:00",
        start_gmt=f"{day} 08:00:00",
        distance=km * 1000,
        elevationGain=gain,
        **extra,
    )
    store.upsert_activity(conn, payload, source="test")


@pytest.mark.db
def test_candidates_by_distance_and_ascent_and_the_rank(conn) -> None:
    put(conn, 1, 0, 10.0, 150, averageSpeed=3.0, averageHR=150.0, avgGradeAdjustedSpeed=3.1)
    put(conn, 2, 5, 10.5, 160, averageSpeed=3.2, averageHR=155.0, avgGradeAdjustedSpeed=3.3)
    put(conn, 3, 9, 12.0, 180, averageSpeed=3.0)  # 20 % longer
    put(conn, 4, 12, 9.0, 90, averageSpeed=3.0)  # 10 m/km against 15: outside ±4.5
    put(conn, 5, 15, 9.5, 120, averageSpeed=2.9, averageHR=145.0)  # 12.6 m/km
    put(conn, 6, 20, 10.0, 150, type_key="road_biking")  # another sport
    put(conn, 7, 30, 10.2, None)  # no elevation gain: never within an ascent window
    out = sm.similar(conn, get_activity(conn, 1))
    assert [c["id"] for c in out["similar"]] == [2, 5] and out["count"] == 2
    assert out["filters"]["distance_km"] == [8.5, 11.5]
    assert out["filters"]["ascent_m_per_km"] == [10.5, 19.5]
    # grade-adjusted pace: only candidate 2 has it (3.3 m/s, faster than 3.1)
    assert out["pace_basis"] == "grade_adjusted"
    pace = out["own_history"]["pace_s_per_km"]
    assert pace["value"] == pytest.approx(1000 / 3.1, abs=0.1) and pace["n"] == 1
    assert pace["rank"] == 2
    hr = out["own_history"]["avg_hr"]
    assert hr["n"] == 2 and hr["rank"] == 2  # 145 is lower
    ef = out["own_history"]["ef_m_per_beat"]
    assert ef["value"] == pytest.approx(3.0 * 60 / 150, abs=0.001) and ef["better"] == "higher"
    assert out["this"]["id"] == 1 and out["this"]["ascent_m_per_km"] == 15
    assert [c["id"] for c in sm.similar(conn, get_activity(conn, 1), limit=1)["similar"]] == [2]
    wide = sm.similar(conn, get_activity(conn, 1), dist_tol=0.25, gain_tol=0.5)
    assert {c["id"] for c in wide["similar"]} == {2, 3, 4, 5}
    since = sm.similar(conn, get_activity(conn, 1), since=D - timedelta(days=10))
    assert [c["id"] for c in since["similar"]] == [2]


@pytest.mark.db
def test_flat_courses_get_the_minimum_ascent_window(conn) -> None:
    put(conn, 11, 0, 10.0, 15)  # 1.5 m/km
    put(conn, 12, 3, 10.0, 30)  # 3.0 m/km: within the 2 m/km floor
    put(conn, 13, 6, 10.0, 40)  # 4.0 m/km: outside
    put(conn, 14, 9, 10.0, None)
    out = sm.similar(conn, get_activity(conn, 11))
    assert [c["id"] for c in out["similar"]] == [12]
    assert out["pace_basis"] == "average"
    # an activity without elevation gain is matched on distance alone
    assert {c["id"] for c in sm.similar(conn, get_activity(conn, 14))["similar"]} == {11, 12, 13}


@pytest.mark.db
def test_same_route_reads_the_candidates_positions(conn) -> None:
    put_activity(conn, 21, records(hill_out_and_back()), t0=T0)
    t2, t3 = T0 - timedelta(days=7), T0 - timedelta(days=14)
    put_activity(conn, 22, records(hill_out_and_back(), t0=t2), t0=t2)
    elsewhere = [replace(p, east_m=2000) for p in hill_out_and_back()]
    put_activity(conn, 23, records(elsewhere, t0=t3), t0=t3)
    every = sm.similar(conn, get_activity(conn, 21))
    assert {c["id"] for c in every["similar"]} == {22, 23}
    same = sm.similar(conn, get_activity(conn, 21), same_route=True)
    assert [c["id"] for c in same["similar"]] == [22] and same["similar"][0]["coverage"] > 0.95
    assert same["filters"]["same_route"] is True
