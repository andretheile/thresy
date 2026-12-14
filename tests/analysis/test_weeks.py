"""coach analysis weeks: the sport extension; the default output stays as it was."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.analysis.load_data import act
from thresy.analysis import weeks as wk

pytestmark = pytest.mark.db

MONDAY = date(2030, 3, 4)
TODAY = MONDAY + timedelta(days=3)


def _data(conn) -> None:
    act(conn, 1, MONDAY, km=10, minutes=50)
    act(conn, 2, MONDAY + timedelta(days=1), type_key="cycling", km=60, minutes=120)
    act(conn, 3, MONDAY + timedelta(days=2), type_key="lap_swimming", km=2, minutes=45)
    act(conn, 4, MONDAY - timedelta(days=7), km=12, minutes=60)


def test_default_is_runs_with_the_old_keys(conn) -> None:
    _data(conn)
    r = wk.weeks(conn, TODAY, 2)
    assert list(r) == ["today", "runs_only", "weeks", "ytd", "ytd_last_year"]
    this = r["weeks"][-1]
    # the keys of 0.2.0 in their order; the logged sessions' keys (0.3.0) after them
    assert list(this) == ["week", "from", "to", "runs", "distance_km", "time_s", "ascent_m",
                          "longest_km", "manual_sessions", "srpe_load", "without_rpe"]  # fmt: skip
    assert (this["manual_sessions"], this["srpe_load"], this["without_rpe"]) == (0, None, 0)
    assert (this["runs"], this["distance_km"], this["longest_km"]) == (1, 10.0, 10.0)
    every = wk.weeks(conn, TODAY, 1, runs_only=False)["weeks"][-1]
    assert every["runs"] == 3 and "per_sport" not in every


def test_hours_per_sport(conn) -> None:
    _data(conn)
    r = wk.weeks(conn, TODAY, 2, by_sport=True)
    assert r["sport"] == "all" and r["runs_only"] is False
    this, last = r["weeks"][-1], r["weeks"][0]
    assert this["activities"] == this["runs"] == 3
    assert this["time_s"] == (50 + 120 + 45) * 60 and this["longest_km"] == 60.0
    assert [(s["sport"], s["activities"], s["time_s"]) for s in this["per_sport"]] == [
        ("ride", 1, 7200), ("run", 1, 3000), ("swim", 1, 2700),
    ]  # fmt: skip
    assert [s["sport"] for s in last["per_sport"]] == ["run"]
    assert r["ytd"]["per_sport"][0]["sport"] == "ride"
    rides = wk.weeks(conn, TODAY, 1, by_sport=True, sports=["ride", "swim"])
    assert rides["sport"] == ["ride", "swim"]
    assert rides["weeks"][-1]["distance_km"] == 62.0
