"""coach analysis quality: hard sessions from the plan or from Garmin, and their spacing."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.analysis.load_data import act, workout
from thresy.analysis import quality as qu

pytestmark = pytest.mark.db

D = date(2030, 3, 31)


def day(n: int) -> date:
    return D - timedelta(days=n)


def _history(conn) -> None:
    """20 runs 100-290 days ago with loads 10, 20, ..., 200."""
    for k in range(20):
        act(conn, 500 + k, day(100 + 10 * k), load=10 * (k + 1))


def test_hard_from_the_plan_and_from_garmin(conn) -> None:
    _history(conn)
    # planned and matched: the kind decides, whatever Garmin says
    act(conn, 1, day(1), load=60, aerobic_te=2.0)
    workout(conn, day(1), "intervals", "Reps", status="done", activity_id=1)
    act(conn, 2, day(3), load=60, aerobic_te=4.2)
    workout(conn, day(3), "easy", "Easy")  # matched by its day's only run
    act(conn, 3, day(5), km=24, load=150)
    workout(conn, day(5), "long", "Long", status="done", activity_id=3)
    # not planned: Garmin's numbers decide
    act(conn, 4, day(9), load=60, aerobic_te=3.6)
    act(conn, 5, day(10), load=60, anaerobic_te=2.1)
    act(conn, 6, day(12), load=250)
    act(conn, 7, day(13), load=60)  # easy
    act(conn, 8, day(20), load=300, aerobic_te=4.5)  # before the period
    r = qu.quality(conn, D, today=D, days=14)
    by_id = {s["activity_id"]: s for s in r["sessions"]}
    assert (by_id[1]["type"], by_id[1]["source"], by_id[1]["reasons"]) == (
        "hard", "plan", ["plan:intervals"],
    )  # fmt: skip
    assert (by_id[2]["type"], by_id[2]["source"]) == ("easy", "plan")
    assert by_id[3]["type"] == "long"
    assert (by_id[4]["type"], by_id[4]["reasons"]) == ("hard", ["aerobic_te"])
    assert (by_id[5]["type"], by_id[5]["reasons"]) == ("hard", ["anaerobic_te"])
    assert (by_id[6]["type"], by_id[6]["reasons"]) == ("hard", ["load_top_decile"])
    assert (by_id[7]["type"], by_id[7]["source"]) == ("easy", "none")
    assert 8 not in by_id
    # 28 loads in the year: 10..200, five times 60, 150, 250, 300 -> p90 = 190 + 0.3 * 10
    assert r["load_thresholds"]["run"] == {"n": 28, "p90": 193.0}
    assert (r["hard"], r["long"], r["hard_7d"], r["long_7d"]) == (4, 1, 1, 1)
    key = [(s["date"], s["type"], s["days_since_previous"]) for s in r["key_sessions"]]
    assert key == [
        (day(12), "hard", None),
        (day(10), "hard", 2),
        (day(9), "hard", 1),
        (day(5), "long", 4),
        (day(1), "hard", 4),
    ]
    assert r["min_days_apart"] == 1
    assert r["plan_first_date"] == day(5) and r["plan_covers_period"] is False


def test_a_done_hard_workout_without_activity_counts(conn) -> None:
    workout(conn, day(2), "threshold", "Treadmill, not recorded", status="done")
    workout(conn, day(20), "easy", "Old")
    r = qu.quality(conn, D, today=D)
    assert r["hard_7d"] == 1 and r["plan_covers_period"] is True
    (s,) = r["key_sessions"]
    assert s["activity_id"] is None and s["source"] == "plan" and s["kind"] == "threshold"


def test_load_rule_needs_enough_history_and_sport_filter(conn) -> None:
    act(conn, 1, day(1), load=500)
    act(conn, 2, day(2), type_key="cycling", load=60, aerobic_te=3.8)
    r = qu.quality(conn, D, today=D)
    by_id = {s["activity_id"]: s for s in r["sessions"]}
    assert by_id[1]["type"] == "easy"  # one run with a load is no history
    assert by_id[2]["type"] == "hard" and by_id[2]["sport"] == "ride"
    runs = qu.quality(conn, D, today=D, sports=["run"])
    assert [s["activity_id"] for s in runs["sessions"]] == [1]
    assert runs["hard"] == 0 and runs["min_days_apart"] is None
    with pytest.raises(ValueError, match="--days"):
        qu.quality(conn, D, today=D, days=0)
