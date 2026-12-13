"""coach analysis months: month and year totals per sport, year over year."""

from __future__ import annotations

from datetime import date

import pytest

from tests.analysis.load_data import act
from thresy.analysis import months as mo

pytestmark = pytest.mark.db

TODAY = date(2030, 3, 15)


def test_months_years_and_year_to_date(conn) -> None:
    act(conn, 1, date(2030, 3, 2), km=10, minutes=60, load=100)
    act(conn, 2, date(2030, 3, 10), type_key="cycling", km=40, minutes=120, load=150)
    act(conn, 3, date(2030, 2, 5), km=20, minutes=120, load=200, ascent=300)
    act(conn, 4, date(2029, 3, 5), km=8, minutes=48, load=80)
    act(conn, 5, date(2029, 3, 20), km=12, minutes=72, load=120)  # after "today" last year
    act(conn, 6, date(2029, 2, 10), km=10, minutes=60, load=None)
    act(conn, 7, date(2028, 3, 1), km=5, minutes=30, load=50)  # before the shown years
    r = mo.months(conn, TODAY, 2)
    assert [m["month"] for m in r["months"]][:2] == ["2029-01", "2029-02"]
    assert r["months"][-1]["month"] == "2030-03" and len(r["months"]) == 15

    march = r["months"][-1]
    assert march["partial"] is True and (march["from"], march["to"]) == (
        date(2030, 3, 1), TODAY,
    )  # fmt: skip
    assert march["total"]["activities"] == 2 and march["total"]["distance_km"] == 50.0
    assert [s["sport"] for s in march["per_sport"]] == ["ride", "run"]  # most time first
    # the current month against the same days of last year's: only the run of 2029-03-05
    ly = march["last_year"]
    assert (ly["from"], ly["to"]) == (date(2029, 3, 1), date(2029, 3, 15))
    assert ly["total"]["distance_km"] == 8.0
    assert march["change"]["distance_km_pct"] == round((50 - 8) / 8 * 100, 1)
    assert march["change"]["training_load_pct"] == round((250 - 80) / 80 * 100, 1)

    feb = r["months"][-2]
    assert feb["partial"] is False and feb["total"]["ascent_m"] == 300
    assert feb["last_year"]["total"]["without_load"] == 1
    assert feb["change"]["training_load_pct"] is None  # no load last February
    assert feb["change"]["distance_km_pct"] == 100.0

    march_2029 = r["months"][2]
    assert march_2029["total"]["distance_km"] == 20.0  # whole month
    assert march_2029["last_year"]["total"]["distance_km"] == 5.0

    y2029, y2030 = r["year_totals"]
    assert (y2029["year"], y2029["partial"], y2029["total"]["activities"]) == (2029, False, 3)
    assert (y2030["partial"], y2030["total"]["training_load"]) == (True, 450)
    assert r["ytd"]["total"]["activities"] == 3
    assert r["ytd_last_year"]["total"]["activities"] == 2  # 2029-02-10 and 2029-03-05
    assert r["ytd_change"]["distance_km_pct"] == round((70 - 18) / 18 * 100, 1)


def test_one_sport_and_one_year(conn) -> None:
    act(conn, 1, date(2030, 3, 2), km=10)
    act(conn, 2, date(2030, 3, 3), type_key="cycling", km=40)
    r = mo.months(conn, TODAY, 1, sports=["ride"])
    assert [m["month"] for m in r["months"]] == ["2030-01", "2030-02", "2030-03"]
    assert r["months"][-1]["total"]["distance_km"] == 40.0 and r["sport"] == ["ride"]
    assert r["months"][0]["total"]["activities"] == 0 and r["months"][0]["per_sport"] == []
    with pytest.raises(ValueError, match="--years"):
        mo.months(conn, TODAY, 0)


def test_december_and_leap_day(conn) -> None:
    act(conn, 1, date(2028, 2, 28), km=3)
    r = mo.months(conn, date(2029, 2, 28), 1)
    assert r["ytd_last_year"]["to"] == date(2028, 2, 28)
    leap = mo.months(conn, date(2028, 12, 31), 1)
    assert leap["months"][-1]["month"] == "2028-12" and len(leap["months"]) == 12
