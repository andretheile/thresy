"""Migration 0013: hangboard_boards and hangboard_sets, their constraints, the agent's rights,
and the default sport of planned hangboard workouts."""

from __future__ import annotations

from datetime import date
from typing import Any

import psycopg
import pytest

from tests import synthetic
from thresy import store
from thresy.analysis.adherence import default_sport
from thresy.tools.plan import KINDS

pytestmark = pytest.mark.db

DAY = date(2030, 1, 8)


def _session(conn: Any) -> int:
    return conn.execute(
        "INSERT INTO manual_sessions (date, sport, kind, duration_s)"
        " VALUES (%s, 'climb', 'hangboard', 2400) RETURNING id",
        (DAY,),
    ).fetchone()["id"]


def _row(**values: Any) -> dict[str, Any]:
    return {
        "date": DAY,
        "board": "beastmaker-2000",
        "grip": "little-edge:4F:half-crimp",
        "hands": 2,
        "protocol": "max-hang",
        "sets": 5,
        "reps": 1,
        "hang_s": 10,
        "set_rest_s": 180,
        "added_kg": 10,
        "body_weight_kg": 70,
        "effort": "reserve",
    } | values


def _insert(conn: Any, **values: Any) -> int:
    row = _row(**values)
    names = ", ".join(row)
    return conn.execute(
        f"INSERT INTO hangboard_sets ({names}) VALUES ({', '.join(['%s'] * len(row))})"
        " RETURNING id",
        list(row.values()),
    ).fetchone()["id"]


def test_a_set_group_and_a_test(conn) -> None:
    manual = _session(conn)
    _insert(conn, manual_id=manual)
    _insert(
        conn, manual_id=manual, protocol="test", effort="test", sets=1, set_rest_s=None, added_kg=-4
    )
    rows = conn.execute("SELECT * FROM hangboard_sets ORDER BY id").fetchall()
    assert [(r["protocol"], r["effort"], r["added_kg"]) for r in rows] == [
        ("max-hang", "reserve", 10.0),
        ("test", "test", -4.0),
    ]


@pytest.mark.parametrize(
    "values",
    [
        {"manual_id": None},  # no session
        {"hands": 3},
        {"protocol": "dead-hang"},
        {"effort": "hard"},
        {"sets": 0},
        {"reps": 31},
        {"hang_s": 0},
        {"body_weight_kg": 20},
        {"added_kg": -80},  # more assistance than body weight
        {"protocol": "test"},  # a test needs effort test
        {"effort": "test"},  # and effort test needs a test
        {"protocol": "test", "effort": "test", "sets": 3},  # a test is one hang
        {"failed_rep": 2},  # a failed hang is effort max
        {"effort": "max", "failed_rep": 6},  # 5 x 1: there is no 6th hang
        {"rest_s": 3},  # no rest between the hangs of a one-hang set
        {"board": "Beastmaker 2000"},
        {"grip": "little edge"},
    ],
)
def test_constraints(conn, values: dict[str, Any]) -> None:
    manual = _session(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        _insert(conn, **({"manual_id": manual} | values))


def test_one_session_link_and_cascades(conn) -> None:
    store.upsert_activity(conn, synthetic.activity(7, type_key="indoor_climbing"), source="test")
    manual = _session(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        _insert(conn, manual_id=manual, activity_id=7)
    workout = conn.execute(
        "INSERT INTO planned_workouts (date, title, kind) VALUES (%s, 'Hangboard', 'hangboard')"
        " RETURNING id",
        (DAY,),
    ).fetchone()["id"]
    a = _insert(conn, manual_id=manual, planned_id=workout)
    b = _insert(conn, activity_id=7, effort="max", failed_rep=5)
    conn.execute("DELETE FROM planned_workouts WHERE id = %s", (workout,))
    assert conn.execute("SELECT planned_id FROM hangboard_sets WHERE id = %s", (a,)).fetchone() == {
        "planned_id": None
    }
    conn.execute("DELETE FROM manual_sessions WHERE id = %s", (manual,))
    conn.execute("DELETE FROM activities WHERE id = 7")
    left = conn.execute("SELECT id FROM hangboard_sets WHERE id IN (%s, %s)", (a, b)).fetchall()
    assert left == []


def test_boards_one_active_default_and_no_duplicates(conn) -> None:
    def add(board: str, label: str | None = None, default: bool = False) -> int:
        return conn.execute(
            "INSERT INTO hangboard_boards (board, label, is_default) VALUES (%s, %s, %s)"
            " RETURNING id",
            (board, label, default),
        ).fetchone()["id"]

    home = add("beastmaker-2000", "home", default=True)
    add("beastmaker-2000", "gym")
    with pytest.raises(psycopg.errors.UniqueViolation):
        add("other-board", default=True)
    with pytest.raises(psycopg.errors.UniqueViolation):
        add("beastmaker-2000", "home")
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE hangboard_boards SET removed_at = now() WHERE id = %s", (home,))
    conn.execute(
        "UPDATE hangboard_boards SET removed_at = now(), is_default = false WHERE id = %s", (home,)
    )
    add("beastmaker-2000", "home", default=True)  # the removed one no longer counts
    with pytest.raises(psycopg.errors.CheckViolation):
        add("Beast maker")


def test_the_trigger_gives_every_kind_the_default_sport(conn) -> None:
    """Writers that set no sport get thresy.analysis.adherence.default_sport of the kind."""
    for kind in (*KINDS, None):
        sport = conn.execute(
            "INSERT INTO planned_workouts (date, title, kind) VALUES (%s, 'w', %s) RETURNING sport",
            (DAY, kind),
        ).fetchone()["sport"]
        assert sport == default_sport(kind), kind
    assert default_sport("hangboard") == "climb"


def test_the_agent_writes_both_tables(conn, agent_conn) -> None:
    manual = _session(conn)
    board = agent_conn.execute(
        "INSERT INTO hangboard_boards (board, is_default) VALUES ('beastmaker-2000', true)"
        " RETURNING id"
    ).fetchone()["id"]
    agent_conn.execute("UPDATE hangboard_boards SET label = 'home' WHERE id = %s", (board,))
    row = _insert(agent_conn, manual_id=manual)
    agent_conn.execute("UPDATE hangboard_sets SET note = 'fine' WHERE id = %s", (row,))
    agent_conn.execute("DELETE FROM hangboard_sets")
    agent_conn.execute("DELETE FROM hangboard_boards")
    assert conn.execute("SELECT count(*) AS n FROM hangboard_sets").fetchone()["n"] == 0
