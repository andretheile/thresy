"""Migration 0011: manual_sessions, the sport of planned workouts, training_log's manual rows."""

from __future__ import annotations

import re
import shutil
from datetime import date, time

import psycopg
import pytest

from tests import synthetic
from thresy import db, migrate, sports, store

pytestmark = pytest.mark.db

COLUMNS_SQL = (
    "SELECT column_name, data_type, ordinal_position FROM information_schema.columns"
    " WHERE table_schema = current_schema() AND table_name = %s ORDER BY ordinal_position"
)


def _migration_text() -> str:
    (m,) = [m for m in migrate.discover() if m.version == 11]
    return m.path.read_text()


def test_the_sport_constraints_list_every_family() -> None:
    """Both CHECK lists of 0011 are thresy.sports.SPORTS: a new family needs a migration."""
    lists = re.findall(r"CHECK \(sport IN \(([^)]*)\)\)", _migration_text())
    assert len(lists) == 2
    for found in lists:
        assert tuple(re.findall(r"'(\w+)'", found)) == sports.SPORTS


def test_migration_keeps_activities_and_backfills_the_plan(fresh_db, tmp_path) -> None:
    before = tmp_path / "before"
    before.mkdir()
    for m in migrate.discover():
        if m.version < 11:
            shutil.copy(m.path, before / m.filename)
    with db.connect(fresh_db.app_url) as conn:
        migrate.migrate(conn, before)
        for i, key in enumerate(("running", "road_biking", "strength_training"), start=1):
            store.upsert_activity(conn, synthetic.activity(i, type_key=key), source="test")
        for kind in ("intervals", "strength", "cross", None, "rest"):
            conn.execute(
                "INSERT INTO planned_workouts (date, title, kind) VALUES (%s, %s, %s)",
                (date(2030, 1, 7), f"w {kind}", kind),
            )
        log_before = conn.execute("SELECT * FROM training_log ORDER BY id").fetchall()
        log_columns = conn.execute(COLUMNS_SQL, ("training_log",)).fetchall()
        runs_columns = conn.execute(COLUMNS_SQL, ("runs",)).fetchall()
        runs_before = conn.execute("SELECT * FROM runs ORDER BY id").fetchall()

        applied = [m.version for m in migrate.migrate(conn)]
        assert applied == [m.version for m in migrate.discover() if m.version >= 11]

        sports_now = conn.execute(
            "SELECT kind, sport, manual_id FROM planned_workouts ORDER BY id"
        ).fetchall()
        assert [(r["kind"], r["sport"]) for r in sports_now] == [
            ("intervals", "run"), ("strength", "strength"), ("cross", "other"), (None, "run"),
            ("rest", "run"),
        ]  # fmt: skip
        assert all(r["manual_id"] is None for r in sports_now)
        # training_log: the old columns in their order and types, three appended
        now_columns = conn.execute(COLUMNS_SQL, ("training_log",)).fetchall()
        assert now_columns[: len(log_columns)] == log_columns
        assert [(c["column_name"], c["data_type"]) for c in now_columns[len(log_columns) :]] == [
            ("manual_id", "bigint"), ("rpe", "smallint"), ("srpe_load", "double precision"),
        ]  # fmt: skip
        log_now = conn.execute("SELECT * FROM training_log ORDER BY id").fetchall()
        assert [{k: r[k] for k in log_before[0]} for r in log_now] == log_before
        assert all((r["manual_id"], r["rpe"], r["srpe_load"]) == (None,) * 3 for r in log_now)
        # runs and its rows are untouched; no other view depends on training_log
        assert conn.execute(COLUMNS_SQL, ("runs",)).fetchall() == runs_columns
        assert conn.execute("SELECT * FROM runs ORDER BY id").fetchall() == runs_before
        dependants = conn.execute(
            """SELECT DISTINCT v.relname FROM pg_depend d
                 JOIN pg_rewrite w ON w.oid = d.objid
                 JOIN pg_class v ON v.oid = w.ev_class
                WHERE d.refobjid = 'training_log'::regclass AND v.relname <> 'training_log'"""
        ).fetchall()
        assert dependants == []


def test_manual_rows_in_the_training_log(conn) -> None:
    store.upsert_activity(conn, synthetic.activity(1, type_key="running"), source="test")
    conn.execute(
        """INSERT INTO manual_sessions (date, start_time, sport, kind, duration_s, distance_m, rpe)
           VALUES ('2030-01-08', '18:30', 'climb', 'bouldering', 5400, NULL, 7),
                  ('2030-01-09', NULL, 'ride', NULL, 3600, 25000, NULL)"""
    )
    rows = conn.execute(
        "SELECT * FROM training_log WHERE source = 'manual' ORDER BY manual_id"
    ).fetchall()
    boulder, ride = rows
    assert boulder["id"] is None and boulder["start_utc"] is None
    assert boulder["start_local"].isoformat() == "2030-01-08T18:30:00"
    assert (boulder["local_date"], boulder["sport"], boulder["type"]) == (
        date(2030, 1, 8), "climb", "bouldering",
    )  # fmt: skip
    assert (boulder["duration_s"], boulder["rpe"], boulder["srpe_load"]) == (5400, 7, 630.0)
    assert boulder["training_load"] is None and boulder["has_records"] is False
    assert boulder["distance_km"] is None and boulder["moving_s"] is None
    assert (ride["type"], ride["distance_km"], ride["start_local"]) == ("ride", 25.0, None)
    assert ride["rpe"] is None and ride["srpe_load"] is None
    garmin = conn.execute("SELECT * FROM training_log WHERE id = 1").fetchone()
    assert garmin["source"] == "test" and garmin["manual_id"] is None


def test_constraints(conn) -> None:
    def insert(**values: object) -> None:
        row = {"date": date(2030, 1, 8), "sport": "climb", "duration_s": 60} | values
        names = ", ".join(row)
        conn.execute(
            f"INSERT INTO manual_sessions ({names}) VALUES ({', '.join(['%s'] * len(row))})",
            list(row.values()),
        )

    for bad in ({"sport": "bouldering"}, {"duration_s": 0}, {"rpe": 11}, {"rpe": 0},
                {"distance_m": 0.0}):  # fmt: skip
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            insert(**bad)
    insert(start_time=time(7, 0))
    (sid,) = conn.execute("SELECT id FROM manual_sessions").fetchone().values()
    conn.execute(
        "INSERT INTO planned_workouts (date, title, kind) VALUES ('2030-01-08', 'x', 'strength')"
    )
    planned = conn.execute("SELECT id, sport FROM planned_workouts").fetchone()
    assert planned["sport"] == "strength"  # the trigger's default
    conn.execute(
        "INSERT INTO planned_workouts (date, title, kind, sport) VALUES ('2030-01-08', 'y',"
        " 'strength', 'climb')"
    )
    assert conn.execute("SELECT sport FROM planned_workouts WHERE title = 'y'").fetchone() == {
        "sport": "climb"
    }  # an explicit sport wins
    store.upsert_activity(conn, synthetic.activity(5, type_key="running"), source="test")
    with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
        conn.execute(
            "UPDATE planned_workouts SET activity_id = 5, manual_id = %s WHERE id = %s",
            (sid, planned["id"]),
        )
    conn.execute("UPDATE planned_workouts SET manual_id = %s WHERE id = %s", (sid, planned["id"]))
    conn.execute("DELETE FROM manual_sessions WHERE id = %s", (sid,))
    assert conn.execute(
        "SELECT manual_id FROM planned_workouts WHERE id = %s", (planned["id"],)
    ).fetchone() == {"manual_id": None}
