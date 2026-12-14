"""coach analysis quality: hard sessions from the plan or from Garmin, and their spacing."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.analysis.load_data import act, hr_zones, workout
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
    act(conn, 2, day(3), load=60, **hr_zones(15))
    workout(conn, day(3), "easy", "Easy")  # matched by its day's only run: harder than planned
    act(conn, 3, day(5), km=24, load=150)
    workout(conn, day(5), "long", "Long", status="done", activity_id=3)
    # not planned: Garmin's numbers decide
    act(conn, 4, day(9), load=60, **hr_zones(8, 4))
    act(conn, 5, day(10), load=60, anaerobic_te=2.1)
    act(conn, 6, day(12), km=30, load=250, aerobic_te=4.1, **hr_zones(3))  # big, not intense
    act(conn, 7, day(13), load=60)  # easy
    act(conn, 9, day(11), load=None, aerobic_te=3.8)  # steady: aerobic TE is no signal
    act(conn, 8, day(20), load=300, aerobic_te=4.5)  # before the period
    r = qu.quality(conn, D, today=D, days=14)
    by_id = {s["activity_id"]: s for s in r["sessions"]}
    assert (by_id[1]["type"], by_id[1]["source"], by_id[1]["reasons"]) == (
        "hard", "plan", ["plan:intervals"],
    )  # fmt: skip
    assert (by_id[2]["type"], by_id[2]["source"]) == ("easy", "plan")
    assert by_id[2]["harder_than_planned"] and by_id[2]["garmin_reasons"] == ["zones_4_5"]
    assert by_id[3]["type"] == "long" and not by_id[3]["harder_than_planned"]
    assert (by_id[4]["type"], by_id[4]["reasons"]) == ("hard", ["zones_4_5"])
    assert by_id[4]["z45_min"] == 12
    assert (by_id[5]["type"], by_id[5]["reasons"]) == ("hard", ["anaerobic_te"])
    assert (by_id[6]["type"], by_id[6]["reasons"]) == ("long", ["load_top_decile"])
    assert (by_id[7]["type"], by_id[7]["source"]) == ("easy", "none")
    assert (by_id[9]["type"], by_id[9]["reasons"], by_id[9]["garmin_reasons"]) == ("easy", [], [])
    assert 8 not in by_id
    # 28 loads in the year: 10..200, five times 60, 150, 250, 300 -> p90 = 190 + 0.3 * 10
    t = r["hard_load_threshold"]
    assert (t["training_load"], t["activities"], t["quantile"]) == (193.0, 28, 0.9)
    assert r["rules"]["min_load_history"] == 20
    assert r["rules"]["zones_4_5_min"] == 10 and "TEMPO" not in r["rules"]["hard_labels"]
    assert (r["hard"], r["long"], r["hard_7d"], r["long_7d"]) == (3, 2, 1, 1)
    key = [(s["date"], s["type"], s["days_since_previous"]) for s in r["key_sessions"]]
    assert key == [
        (day(12), "long", 8),  # the big run on D-20, before the period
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
    act(conn, 2, day(2), type_key="cycling", load=60, **hr_zones(20))
    r = qu.quality(conn, D, today=D)
    by_id = {s["activity_id"]: s for s in r["sessions"]}
    assert by_id[1]["type"] == "easy"  # one run with a load is no history
    assert by_id[2]["type"] == "hard" and by_id[2]["sport"] == "ride"
    runs = qu.quality(conn, D, today=D, sports=["run"])
    assert [s["activity_id"] for s in runs["sessions"]] == [1]
    assert runs["hard"] == 0 and runs["min_days_apart"] is None
    with pytest.raises(ValueError, match="--days"):
        qu.quality(conn, D, today=D, days=0)


def test_hard_sessions_of_7_days_against_the_year_before(conn) -> None:
    # 19 weeks with a hard run every Tuesday and Thursday, the last on D-11; then three in the
    # last 7 days
    first = day(7 * 20)
    n = 0
    for week in range(19):
        for offset in (1, 3):
            act(conn, 100 + n, first + timedelta(days=7 * week + offset), **hr_zones(12))
            n += 1
    for k, n_days in enumerate((1, 3, 5)):
        act(conn, 300 + k, day(n_days), **hr_zones(12))
    r = qu.quality(conn, D, today=D)
    h = r["own_history"]["hard_7d"]
    assert r["hard_7d"] == 3 and h["value"] == 3 and h["better"] == "higher"
    # the windows end from the first activity + 6 days to D-1; two hard runs in most of them
    first_activity = first + timedelta(days=1)
    assert h["n"] == (day(1) - (first_activity + timedelta(days=6))).days + 1
    assert h["rank"] == 1 and h["median"] == 2
    empty = qu.quality(conn, day(400), today=D)
    assert empty["own_history"]["hard_7d"]["n"] == 0
