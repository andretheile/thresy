"""One definition of a hard session: races, the plan, else Garmin's numbers (database)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.analysis.load_data import act, race, workout
from tests.analysis.load_data import hr_zones as zones
from thresy.analysis import hard

pytestmark = pytest.mark.db

D = date(2030, 3, 31)


def day(n: int) -> date:
    return D - timedelta(days=n)


def history(conn, n: int = 20, *, first_id: int = 500) -> None:
    """``n`` runs 100 days ago and earlier with loads 10, 20, ..., plus four rides of load 0."""
    for k in range(n):
        act(conn, first_id + k, day(100 + 5 * k), load=10 * (k + 1))
    for k in range(4):
        act(conn, first_id + n + k, day(101 + 5 * k), type_key="cycling", load=0.0)


def test_the_load_threshold_needs_enough_positive_loads(conn) -> None:
    history(conn, 19)
    t = hard.load_threshold(conn, D)
    assert t["activities"] == 19 and t["training_load"] is None  # rides with 0 left out
    act(conn, 1, day(1), type_key="cycling", load=200.0)
    t = hard.load_threshold(conn, D)
    assert t["activities"] == 20 and t["training_load"] == pytest.approx(181.0)
    assert (t["from"], t["to"]) == (D - timedelta(days=364), D)


def test_the_first_rule_that_applies_decides(conn) -> None:
    history(conn)
    act(conn, 1, day(1), load=181.0)  # at the threshold, unplanned, not intense: long
    act(conn, 2, day(2), load=300.0, **zones(12))  # planned easy: easy, whatever Garmin says
    workout(conn, day(2), "easy", "Easy", status="done", activity_id=2)
    act(conn, 3, day(3), km=25, load=150.0)  # planned long
    workout(conn, day(3), "long", "Long", status="done", activity_id=3)
    workout(conn, day(4), "threshold", "Treadmill", status="done")  # done without an activity
    workout(conn, day(5), "intervals", "Not done")  # missed: no session
    act(conn, 6, day(6), type_key="cycling", load=50.0, anaerobic_te=2.4)  # unplanned ride
    act(conn, 7, day(7), km=12, load=80.0)  # the race of the day: closest to 10 km
    act(conn, 8, day(7), km=3, load=20.0)  # warm-up
    race(conn, day(7), "Spring 10k", distance_km=10.0)
    race(conn, day(8), "Run without a watch")
    race(conn, day(9), "Not started", status="dns")
    sessions = hard.classify(conn, day(10), D, today=D, threshold=181.0)
    by = {(s["date"], s["activity_id"]): s for s in sessions}
    one = by[(day(1), 1)]
    assert (one["type"], one["source"], one["reasons"]) == ("long", "garmin", ["load_top_decile"])
    two = by[(day(2), 2)]
    assert (two["type"], two["source"], two["reasons"]) == ("easy", "plan", ["plan:easy"])
    assert two["how"] == "linked" and two["title"] == "Easy"
    assert two["garmin_reasons"] == ["zones_4_5", "load_top_decile"] and two["z45_min"] == 12
    assert two["harder_than_planned"] and not one["harder_than_planned"]
    assert by[(day(3), 3)]["type"] == "long"
    marked = by[(day(4), None)]
    assert (marked["type"], marked["how"], marked["kind"]) == ("hard", "marked", "threshold")
    assert all(s["date"] != day(5) for s in sessions)
    ride = by[(day(6), 6)]
    assert (ride["type"], ride["reasons"], ride["sport"]) == ("hard", ["anaerobic_te"], "ride")
    raced = by[(day(7), 7)]
    assert (raced["type"], raced["source"], raced["race"]) == ("hard", "race", "Spring 10k")
    assert by[(day(7), 8)]["type"] == "easy"
    alone = by[(day(8), None)]
    assert (alone["type"], alone["source"], alone["reasons"]) == ("hard", "race", ["race"])
    assert all(s["date"] != day(9) for s in sessions)
    # a sport filter keeps the sessions without an activity
    runs = hard.hard_sessions(conn, day(10), D, ["run"], today=D, threshold=181.0)
    assert [(s["date"], s["activity_id"]) for s in runs] == [
        (day(8), None),
        (day(7), 7),
        (day(4), None),
    ]
    # without the load rule, the run at the threshold is easy
    off = hard.classify(conn, day(1), day(1), threshold=None)
    assert off[0]["type"] == "easy" and off[0]["source"] == "none"


def test_the_intensity_signals(conn) -> None:
    act(conn, 1, day(1), **zones(9, 0.9))  # 9.9 min in zones 4-5: not yet
    act(conn, 2, day(2), **zones(6, 4))  # 10 min
    act(conn, 3, day(3), anaerobic_te=2.0)
    act(conn, 4, day(4), trainingEffectLabel="VO2MAX")
    act(conn, 5, day(5), trainingEffectLabel="TEMPO")  # left out: steady runs get it
    act(conn, 6, day(6), trainingEffectLabel="AEROBIC_BASE")
    act(conn, 7, day(7), aerobic_te=3.8, **zones(5))  # a steady run: aerobic TE is no signal
    by = {s["activity_id"]: s for s in hard.classify(conn, day(10), D, threshold=None)}
    assert {k: (s["type"], s["reasons"]) for k, s in by.items()} == {
        1: ("easy", []),
        2: ("hard", ["zones_4_5"]),
        3: ("hard", ["anaerobic_te"]),
        4: ("hard", ["garmin_label"]),
        5: ("easy", []),
        6: ("easy", []),
        7: ("easy", []),
    }
    assert (by[1]["z45_min"], by[4]["te_label"]) == (9.9, "VO2MAX")
    assert by[7]["aerobic_te"] == pytest.approx(3.8)
    assert hard.rules()["hard_labels"] == ["LACTATE_THRESHOLD", "VO2MAX", "ANAEROBIC_CAPACITY",
                                           "SPEED"]  # fmt: skip


def test_a_big_easy_run_is_long_and_strains(conn) -> None:
    """A long easy unplanned run at a top-decile load is long for quality and a hard day for
    recovery; with an intensity signal as well it is hard with both reasons."""
    history(conn)
    act(conn, 1, day(2), km=30, minutes=170, load=250.0, aerobic_te=4.1, **zones(3))
    act(conn, 2, day(4), km=25, minutes=130, load=260.0, **zones(25))
    by = {s["activity_id"]: s for s in hard.classify(conn, day(5), D)}
    assert (by[1]["type"], by[1]["reasons"]) == ("long", ["load_top_decile"])
    assert (by[2]["type"], by[2]["reasons"]) == ("hard", ["zones_4_5", "load_top_decile"])
    days = hard.hard_days(conn, day(5), D)
    assert (days[day(2)]["type"], days[day(2)]["reasons"]) == ("long", ["load_top_decile"])
    assert days[day(2)]["training_load"] == 250.0
    assert days[day(4)]["type"] == "hard"


def test_recovery_counts_strain_whatever_the_plan_said(conn) -> None:
    """A planned easy run with 15 min in zones 4-5 is easy for quality (harder than planned)
    and a hard day for recovery; a planned long run is a strain day; a planned easy run that
    stayed easy is none."""
    history(conn)
    act(conn, 1, day(1), load=90.0, **zones(15))
    workout(conn, day(1), "easy", "Easy", status="done", activity_id=1)
    act(conn, 2, day(2), km=24, load=150.0, **zones(2))
    workout(conn, day(2), "long", "Long", status="done", activity_id=2)
    act(conn, 3, day(3), load=60.0, **zones(1))
    workout(conn, day(3), "easy", "Easy", status="done", activity_id=3)
    by = {s["activity_id"]: s for s in hard.classify(conn, day(5), D)}
    assert (by[1]["type"], by[1]["harder_than_planned"]) == ("easy", True)
    assert by[1]["garmin_reasons"] == ["zones_4_5"]
    days = hard.hard_days(conn, day(5), D)
    assert list(days) == [day(2), day(1)]
    assert (days[day(1)]["type"], days[day(1)]["reasons"]) == ("hard", ["zones_4_5"])
    assert days[day(1)]["planned"] == []
    assert (days[day(2)]["type"], days[day(2)]["reasons"]) == ("long", ["plan:long"])
    assert days[day(2)]["planned"] == ["long"]


def test_hard_days_group_the_sessions(conn) -> None:
    history(conn)
    act(conn, 1, day(2), load=250.0, hour=7)
    act(conn, 2, day(2), load=60.0, hour=18, **zones(11))
    act(conn, 3, day(3), load=40.0)
    workout(conn, day(3), "hills", "Hills", status="done", activity_id=3)
    act(conn, 4, day(4), load=90.0)
    race(conn, day(4), "Parkrun", distance_km=5.0)
    days = hard.hard_days(conn, day(5), D)
    assert list(days) == [day(4), day(3), day(2)]  # 187 = p90 of the 24 loads of the year
    two = days[day(2)]
    assert two["reasons"] == ["load_top_decile", "zones_4_5"] and two["activity_ids"] == [1, 2]
    assert two["type"] == "hard"
    assert two["training_load"] == 250.0 and two["planned"] == [] and two["race"] is None
    assert days[day(3)]["reasons"] == ["plan:hills"] and days[day(3)]["planned"] == ["hills"]
    assert days[day(4)]["reasons"] == ["race"] and days[day(4)]["race"] == "Parkrun"
    assert hard.rules()["hard_kinds"] == list(hard.HARD_KINDS)
