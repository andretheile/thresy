"""Planned against done for hangboard work: a hangboard workout is done only by a hangboard
session, a climb workout of another kind not by a logged hangboard session, in
thresy.analysis.adherence (rule 3) and coach plan done --activity auto alike. All rows are
synthetic."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from psycopg.types.json import Jsonb

from tests.analysis.load_data import act
from thresy.analysis import adherence as ad
from thresy.tools import manual, plan

pytestmark = pytest.mark.db

TODAY = date(2030, 3, 15)  # a Friday


def on(n: int) -> date:
    return TODAY - timedelta(days=n)


def planned(conn: Any, day: date, kind: str, title: str) -> int:
    row = conn.execute(
        """INSERT INTO planned_workouts (date, title, kind, sport, target)
           VALUES (%s, %s, %s, 'climb', %s) RETURNING id""",
        (day, title, kind, Jsonb({"duration_min": 45})),
    ).fetchone()
    return int(row["id"])


def logged(conn: Any, day: date, kind: str) -> int:
    row = conn.execute(
        """INSERT INTO manual_sessions (date, sport, kind, duration_s, rpe)
           VALUES (%s, 'climb', %s, 2700, 7) RETURNING id""",
        (day, kind),
    ).fetchone()
    return int(row["id"])


def hangs(conn: Any, day: date, *, manual_id: int | None = None, activity_id: int | None = None):
    conn.execute(
        """INSERT INTO hangboard_sets (date, manual_id, activity_id, board, grip, hands,
                                       protocol, sets, reps, hang_s, set_rest_s, added_kg,
                                       body_weight_kg, effort)
           VALUES (%s, %s, %s, 'beastmaker-2000', 'little-edge:4F:half-crimp', 2, 'max-hang',
                   4, 1, 10, 180, 8, 64, 'reserve')""",
        (day, manual_id, activity_id),
    )


def matched(conn: Any) -> dict[int, tuple[str, int | None, int | None]]:
    """Workout id: (state, activity id, logged session id) as adherence matches them."""
    out = ad.match(conn, on(6), TODAY, TODAY)
    return {
        w["id"]: (
            w["state"],
            w["activity"]["id"] if w["activity"] else None,
            w["manual"]["id"] if w["manual"] else None,
        )
        for w in out["workouts"]
    }


def done_auto(conn: Any, workout_id: int) -> tuple[int | None, int | None]:
    row, _ = plan.mark(conn, workout_id, "done", activity="auto")
    return row["activity_id"], row["manual_id"]


def test_climbing_does_not_do_a_hangboard_workout(conn) -> None:
    act(conn, 101, on(3), type_key="bouldering", km=0, minutes=90)  # no hangs in it
    board = planned(conn, on(3), "hangboard", "Max hangs")
    bouldering = logged(conn, on(2), "bouldering")
    board2 = planned(conn, on(2), "hangboard", "Max hangs")
    assert matched(conn)[board] == ("missed", None, None)
    assert matched(conn)[board2] == ("missed", None, None)
    assert done_auto(conn, board) == (None, None)
    assert done_auto(conn, board2) == (None, None)
    assert manual.planned_same_day(conn, on(2), "climb", "bouldering") == []
    extra = {m["id"] for m in ad.match(conn, on(6), TODAY, TODAY)["manual"] if m["extra"]}
    assert bouldering in extra


def test_a_hangboard_session_does_not_do_a_climb_workout(conn) -> None:
    session = logged(conn, on(3), "hangboard")
    hangs(conn, on(3), manual_id=session)
    climb = planned(conn, on(3), "bouldering", "Bouldering")
    other = planned(conn, on(2), "technique", "Climbing")
    logged(conn, on(2), "hangboard")  # no sets logged into it: its kind decides
    assert matched(conn)[climb] == ("missed", None, None)
    assert matched(conn)[other] == ("missed", None, None)
    assert done_auto(conn, climb) == (None, None)
    assert done_auto(conn, other) == (None, None)
    assert manual.planned_same_day(conn, on(3), "climb", "hangboard") == []


def test_a_hangboard_session_does_a_hangboard_workout(conn) -> None:
    session = logged(conn, on(3), "hangboard")
    hangs(conn, on(3), manual_id=session)
    board = planned(conn, on(3), "hangboard", "Max hangs")
    act(conn, 102, on(2), type_key="strength_training", km=0, minutes=40)  # hangs on the watch
    hangs(conn, on(2), activity_id=102)
    board2 = planned(conn, on(2), "hangboard", "Repeaters")
    assert matched(conn)[board] == ("done", None, session)
    assert matched(conn)[board2] == ("done", 102, None)
    assert [w["id"] for w in manual.planned_same_day(conn, on(3), "climb", "hangboard")] == [board]
    assert done_auto(conn, board) == (None, session)
    assert done_auto(conn, board2) == (102, None)


def test_climbing_does_a_climb_workout_and_mixed_sessions_do_either(conn) -> None:
    bouldering = logged(conn, on(4), "bouldering")
    climb = planned(conn, on(4), "bouldering", "Bouldering")
    # an indoor-climbing activity with some hangs logged into it: either workout may take it
    act(conn, 103, on(3), type_key="indoor_climbing", km=0, minutes=120)
    hangs(conn, on(3), activity_id=103)
    climb2 = planned(conn, on(3), "technique", "Climbing")
    act(conn, 104, on(2), type_key="indoor_climbing", km=0, minutes=120)
    hangs(conn, on(2), activity_id=104)
    board = planned(conn, on(2), "hangboard", "Max hangs")
    assert matched(conn)[climb] == ("done", None, bouldering)
    assert matched(conn)[climb2] == ("done", 103, None)
    assert matched(conn)[board] == ("done", 104, None)
    assert done_auto(conn, climb) == (None, bouldering)
    assert done_auto(conn, climb2) == (103, None)
    assert done_auto(conn, board) == (104, None)


@pytest.mark.parametrize(
    ("kind", "session_kind", "sets", "expected"),
    [
        ("hangboard", "hangboard", False, True),
        ("hangboard", None, True, True),  # an activity with hangboard sets
        ("hangboard", "bouldering", True, True),  # hangs logged into a bouldering session
        ("hangboard", None, False, False),
        ("hangboard", "bouldering", False, False),
        ("bouldering", "hangboard", True, False),
        ("bouldering", "hangboard", False, False),
        ("bouldering", None, True, True),
        ("bouldering", "bouldering", False, True),
    ],
)
def test_candidate(kind, session_kind, sets, expected) -> None:
    assert ad.candidate("climb", kind, "climb", session_kind, sets) is expected
    assert ad.candidate(None, "easy", "run") is True  # the rules of other sports stay
