"""coach analysis consistency: training days, gaps, streaks, weekdays and times of day."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.analysis.load_data import act
from thresy.analysis import consistency as co

END = date(2030, 3, 31)  # a Sunday; 14 days from Monday 2030-03-18
START = END - timedelta(days=13)


def on(n: int) -> date:
    return START + timedelta(days=n)


def test_buckets() -> None:
    assert [co.bucket(h) for h in (4, 5, 10, 11, 13, 14, 17, 18, 21, 22, 23, 0)] == [
        "night", "morning", "morning", "midday", "midday", "afternoon", "afternoon",
        "evening", "evening", "night", "night", "night",
    ]  # fmt: skip


@pytest.mark.db
def test_days_gaps_streaks_and_patterns(conn) -> None:
    # training on days 0, 1, 2, 3 (a 4-day streak), 7, 8, 12, 13; rest 4-6 (3) and 9-11 (3)
    for k, n in enumerate([0, 1, 2, 3, 7, 8, 12, 13]):
        act(conn, 10 + k, on(n), hour=7, minute=30)
    act(conn, 30, on(1), type_key="cycling", hour=18)  # a second activity on day 1
    act(conn, 31, on(12), type_key="cycling", hour=12)
    act(conn, 40, START - timedelta(days=1))  # before the period
    r = co.consistency(conn, END, 14)
    t = r["total"]
    assert (t["days"], t["training_days"], t["rest_days"], t["activities"]) == (14, 8, 6, 10)
    assert t["training_days_per_week"] == 4.0
    assert t["longest_streak"] == {"days": 4, "from": on(0), "to": on(3)}
    assert t["longest_gap"] == {"days": 3, "from": on(9), "to": on(11)}  # the later of two
    assert t["current_streak_days"] == 2 and t["days_since_last"] == 0
    assert t["last_activity"] == END
    mon = t["weekdays"][0]
    assert (mon["weekday"], mon["training_days"], mon["of_days"], mon["activities"]) == (
        "Mon", 2, 2, 2,
    )  # fmt: skip
    tue, thu = t["weekdays"][1], t["weekdays"][3]
    assert (tue["training_days"], tue["activities"]) == (2, 3)  # the ride on day 1
    assert (thu["training_days"], thu["of_days"], thu["share_pct"]) == (1, 2, 50)
    times = {b["bucket"]: b["activities"] for b in t["time_of_day"]}
    assert times == {"morning": 8, "midday": 1, "afternoon": 0, "evening": 1, "night": 0}
    assert t["median_start_local"] == "07:30"
    run, ride = r["per_sport"]
    assert (run["sport"], run["training_days"], ride["sport"], ride["training_days"]) == (
        "run", 8, "ride", 2,
    )  # fmt: skip
    assert ride["longest_gap"]["days"] == 10  # days 2-11


@pytest.mark.db
def test_current_streak_when_today_is_still_empty(conn) -> None:
    for n in (10, 11, 12):
        act(conn, n, on(n))
    t = co.consistency(conn, END, 14)["total"]
    assert t["current_streak_days"] == 3 and t["days_since_last"] == 1  # today not over yet
    empty = co.consistency(conn, START - timedelta(days=30), 7)["total"]
    assert empty["training_days"] == 0 and empty["longest_gap"]["days"] == 7
    assert empty["longest_streak"]["days"] == 0 and empty["median_start_local"] is None
    with pytest.raises(ValueError, match="--days"):
        co.consistency(conn, END, 0)
