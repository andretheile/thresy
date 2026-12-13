"""coach analysis taper: the three weeks before each race against the six before."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.analysis.load_data import act, race
from thresy.analysis import taper as tp

pytestmark = pytest.mark.db

RACE = date(2030, 4, 20)
TODAY = date(2030, 6, 1)


def before(n: int) -> date:
    return RACE - timedelta(days=n)


def test_windows() -> None:
    w = tp.windows(RACE)
    assert w["base"] == (before(63), before(22))
    assert w["taper"] == (before(21), before(1))
    assert w["final_week"] == (before(7), before(1))


def test_drops_side_by_side_with_results(conn) -> None:
    # base: six weeks of 60 km and load 600 per week (one run a week)
    for k in range(6):
        act(conn, 10 + k, before(25 + 7 * k), km=60, minutes=300, load=600)
    # taper: 3 weeks, 45 + 30 + 15 km and load 300 + 200 + 100
    act(conn, 20, before(18), km=45, minutes=225, load=300)
    act(conn, 21, before(11), km=30, minutes=150, load=200)
    act(conn, 22, before(4), km=15, minutes=75, load=100)
    act(conn, 23, RACE, km=10, load=400)  # the race itself is in no window
    act(conn, 24, before(64), km=500, load=5000)  # before the base
    first = race(
        conn,
        RACE,
        "Spring 10k",
        result={"time": "40:00", "time_s": 2400, "source": "official", "place": "12"},
    )
    race(conn, date(2030, 5, 20), "Cancelled", status="dns")
    race(conn, date(2030, 7, 1), "Ahead", status="planned")
    r = tp.taper(conn, TODAY)
    assert [x["race_id"] for x in r["races"]] == [first]  # dns and future ones left out
    (x,) = r["races"]
    assert x["base"]["per_week"] == {
        "distance_km": 60.0, "time_s": 300 * 60, "training_load": 600, "activities": 1.0,
    }  # fmt: skip
    assert x["taper"]["per_week"]["distance_km"] == 30.0  # 90 km / 3 weeks
    assert x["taper"]["per_week"]["training_load"] == 200
    assert x["taper_drop"] == {"distance_km_pct": 50.0, "time_s_pct": 50.0,
                               "training_load_pct": 66.7}  # fmt: skip
    assert x["final_week"]["per_week"]["training_load"] == 100
    assert x["final_week_drop"]["training_load_pct"] == round(500 / 600 * 100, 1)
    assert x["result"] == {"time": "40:00", "time_s": 2400, "source": "official",
                           "place": "12", "note": None}  # fmt: skip
    assert x["base"]["complete"] and x["taper"]["complete"]


def test_a_race_ahead_and_one_without_base(conn) -> None:
    ahead = date(2030, 6, 10)
    act(conn, 1, ahead - timedelta(days=30), km=50, load=500)
    act(conn, 2, ahead - timedelta(days=12), km=20, load=200)
    race(conn, ahead, "Coming up", status="planned")
    r = tp.taper(conn, TODAY, race=ahead)
    (x,) = r["races"]
    assert x["taper"]["complete"] is False and x["taper"]["days"] == 13  # 2030-05-20 .. 06-01
    assert x["taper"]["per_week"]["distance_km"] == round(20 / 13 * 7, 1)
    assert x["final_week"]["days"] == 0 and x["final_week"]["per_week"] is None
    assert x["final_week_drop"]["distance_km_pct"] is None
    assert x["result"] is None
    with pytest.raises(ValueError, match="no race"):
        tp.taper(conn, TODAY, race=date(2030, 1, 1))
    race(conn, date(2030, 5, 1), "No base")
    bare = tp.taper(conn, TODAY)
    assert bare["races"][0]["taper_drop"]["training_load_pct"] is None
