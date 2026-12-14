"""coach analysis adherence: planned against done, and its agreement with coach plan."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.analysis.load_data import act, workout
from thresy.analysis import adherence as ad
from thresy.tools import plan

pytestmark = pytest.mark.db

MONDAY = date(2030, 3, 4)
TODAY = MONDAY + timedelta(days=9)  # Wednesday of the following week


def on(n: int) -> date:
    return MONDAY + timedelta(days=n)


def _week(conn) -> dict[str, int]:
    """A week of every case; returns the workout ids by name."""
    ids = {}
    act(conn, 1, on(0), km=10, minutes=55)
    ids["linked"] = workout(conn, on(0), "easy", "Easy", status="done", activity_id=1,
                            distance_km=10, duration_min=60)  # fmt: skip
    act(conn, 2, on(1), km=12, minutes=60)
    ids["auto"] = workout(conn, on(1), "intervals", "6x3 min", distance_km=12)
    ids["missed"] = workout(conn, on(2), "tempo", "Tempo", distance_km=11)
    ids["skipped"] = workout(conn, on(3), "long", "Long", status="skipped", distance_km=25)
    act(conn, 3, on(4), km=6, hour=7)
    act(conn, 4, on(4), km=7, hour=18)
    ids["unclear"] = workout(conn, on(4), "easy", "Easy", distance_km=8)
    act(conn, 5, on(5), type_key="strength_training", km=0, minutes=40)
    ids["strength"] = workout(conn, on(5), "strength", "Gym")
    act(conn, 6, on(6), km=5)
    ids["rest"] = workout(conn, on(6), "rest", "Rest day")
    ids["moved"] = workout(conn, on(2), "hills", "Hills", status="moved")
    act(conn, 7, on(2), type_key="cycling", km=40, minutes=90)  # an extra ride
    ids["marked"] = workout(conn, on(3), "fartlek", "Fartlek", status="done")  # no activity
    return ids


def test_states_and_counts_of_a_week(conn) -> None:
    ids = _week(conn)
    result = ad.adherence(conn, on(6), n_weeks=1)
    (week,) = result["weeks"]
    state = {w["id"]: (w["state"], w["how"], w["activity_id"]) for w in week["workouts"]}
    assert state[ids["linked"]] == ("done", "linked", 1)
    assert state[ids["auto"]] == ("done", "auto", 2)
    assert state[ids["missed"]] == ("missed", None, None)
    assert state[ids["skipped"]] == ("skipped", None, None)
    assert state[ids["unclear"]] == ("unclear", None, None)
    assert state[ids["strength"]] == ("done", "auto", 5)
    assert state[ids["marked"]] == ("done", None, None)
    assert ids["rest"] not in state and ids["moved"] not in state  # not counted
    unclear = next(w for w in week["workouts"] if w["id"] == ids["unclear"])
    assert unclear["candidates"] == [3, 4]
    assert week["planned"] == 7
    assert (week["done"], week["skipped"], week["missed"], week["unclear"], week["open"]) == (
        4, 1, 1, 1, 0,
    )  # fmt: skip
    assert week["done_without_activity"] == 1
    assert week["planned_km"] == 10 + 12 + 11 + 25 + 8 and week["with_planned_km"] == 5
    assert week["planned_time_s"] == 3600 and week["with_planned_time"] == 1
    assert week["done_km"] == 22.0  # 10 linked + 12 auto (+ 0 for the gym)
    assert week["done_pct"] == round(4 / 7 * 100)
    # extras: both runs of the unclear day, the run on the rest day, the ride
    extra = week["extra"]
    assert sorted(extra["ids"]) == [3, 4, 6, 7] and extra["count"] == 4
    assert [s["sport"] for s in extra["per_sport"]] == ["run", "ride"]  # most time first
    kinds = {k["kind"]: k for k in week["per_kind"]}
    assert set(kinds) == {"easy", "intervals", "tempo", "long", "strength", "fartlek"}
    assert kinds["easy"]["planned"] == 2 and kinds["easy"]["done"] == 1
    assert kinds["easy"]["unclear"] == 1 and kinds["tempo"]["missed"] == 1
    # targets missing: null, not 0
    assert kinds["strength"]["planned_km"] is None and kinds["strength"]["planned_time_s"] is None
    assert kinds["easy"]["planned_time_s"] == 3600 and kinds["tempo"]["planned_time_s"] is None


def test_open_workouts_and_the_current_week(conn) -> None:
    workout(conn, TODAY, "easy", "Today, not run yet")
    workout(conn, TODAY + timedelta(days=1), "threshold", "Tomorrow")
    act(conn, 1, TODAY - timedelta(days=1))
    workout(conn, TODAY - timedelta(days=1), "easy", "Yesterday")
    r = ad.adherence(conn, TODAY, n_weeks=2)
    assert [w["from"] for w in r["weeks"]] == [MONDAY, MONDAY + timedelta(days=7)]
    current = r["weeks"][-1]
    assert (current["planned"], current["done"], current["open"]) == (3, 1, 2)
    assert current["done_pct"] == 100  # of the workouts that were due
    assert r["totals"]["planned"] == 3 and r["weeks"][0]["planned"] == 0
    assert r["weeks"][0]["done_pct"] is None
    assert r["weeks"][0]["planned_km"] is None and current["planned_time_s"] is None
    assert r["plan_first_date"] == TODAY - timedelta(days=1)
    # a run today completes today's workout
    act(conn, 2, TODAY, hour=6)
    current = ad.adherence(conn, TODAY, n_weeks=1)["weeks"][-1]
    assert (current["done"], current["open"]) == (2, 1)


def test_a_link_is_never_given_twice(conn) -> None:
    act(conn, 1, on(1))
    workout(conn, on(1), "easy", "Easy", status="done", activity_id=1)
    second = workout(conn, on(1), "intervals", "Second session")
    week = ad.adherence(conn, on(6), n_weeks=1)["weeks"][0]
    state = {w["id"]: w["state"] for w in week["workouts"]}
    assert state[second] == "missed" and week["extra"]["count"] == 0


def test_no_plan(conn) -> None:
    act(conn, 1, on(1))
    r = ad.adherence(conn, on(6), n_weeks=1)
    assert r["plan_first_date"] is None
    assert r["totals"]["planned"] == 0 and r["totals"]["extra"]["count"] == 1
    with pytest.raises(ValueError, match="--weeks"):
        ad.adherence(conn, on(6), n_weeks=0)


# The same answers as coach plan ----------------------------------------------------------------


def test_agrees_with_coach_plan_show_and_done_auto(conn) -> None:
    """adherence implements coach plan's matching itself (analysis must not import tools):
    its week totals equal plan show's, and every workout it matches by rule 3 is the one
    coach plan done --activity auto links."""
    ids = _week(conn)
    second_week = on(7)
    act(conn, 20, second_week, km=9)
    workout(conn, second_week, "easy", "Easy one")
    workout(conn, second_week, "intervals", "Second on the same day")  # the run is taken
    workout(conn, TODAY, "threshold", "Today")
    workout(conn, TODAY + timedelta(days=2), "long", "Saturday")
    # 0.3.0: a planned cross session done as a ride, a climbing session logged by hand, and
    # a planned climb with two logged sessions that day
    act(conn, 21, on(8), type_key="indoor_cycling", km=20, minutes=45)
    workout(conn, on(8), "cross", "Cross")
    conn.execute(
        """INSERT INTO manual_sessions (date, sport, kind, duration_s, rpe)
           VALUES (%s, 'climb', 'bouldering', 5400, 7), (%s, 'climb', NULL, 1800, NULL),
                  (%s, 'climb', NULL, 2400, 5)""",
        (on(9), on(10), on(10)),
    )
    for k in (9, 10):
        w = workout(conn, on(k), "technique", "Climb")
        conn.execute("UPDATE planned_workouts SET sport = 'climb' WHERE id = %s", (w,))

    result = ad.adherence(conn, TODAY, n_weeks=2)
    for week in result["weeks"]:
        shown = plan.week(conn, week["from"], weeks=1, today=TODAY)["totals"]
        assert week["plan_show"] == shown

    # coach plan done --activity auto, in id order, on every running workout still planned
    # whose day has come
    inferred = {
        w["id"]: w for week in result["weeks"] for w in week["workouts"] if w["how"] == "auto"
    }
    unclear = {w["id"] for week in result["weeks"] for w in week["workouts"]
               if w["state"] == "unclear"}  # fmt: skip
    pending = conn.execute(
        """SELECT id, kind, sport FROM planned_workouts
            WHERE status = 'planned' AND date <= %s AND activity_id IS NULL
              AND kind <> 'rest' ORDER BY date, id""",
        (TODAY,),
    ).fetchall()
    assert len(pending) >= 9
    for row in pending:
        marked, remark = plan.mark(conn, row["id"], "done", activity="auto")
        what = "run" if row["sport"] == "run" else f"{row['sport']} session"
        if row["id"] in inferred:
            w = inferred[row["id"]]
            assert (marked["activity_id"], marked["manual_id"]) == (
                w["activity_id"], w["manual_id"],
            ), row  # fmt: skip
            assert remark is None
        elif row["id"] in unclear:
            assert marked["activity_id"] is None and f"several {what}s" in remark
        else:
            assert marked["activity_id"] is None and f"no unlinked {what}" in remark
    assert ids["auto"] in inferred
    sports = {w["sport"] for w in inferred.values()}
    assert {"run", "strength", "other", "climb"} <= sports
    assert any(w["manual_id"] for w in inferred.values())
