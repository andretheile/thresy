"""The view daily_activity (migration 0014): Garmin's daily summary as typed columns."""

from __future__ import annotations

import importlib.resources
import tomllib
from datetime import date

import pytest

from tests import synthetic
from thresy import store

pytestmark = pytest.mark.db

D = date(2030, 5, 6)


def row(conn, day: date) -> dict:
    found = conn.execute("SELECT * FROM daily_activity WHERE day = %s", (day,)).fetchone()
    assert found is not None
    return dict(found)


def test_the_summary_of_the_wake_date_is_that_calendar_day(conn) -> None:
    store.upsert_wellness(
        conn,
        D,
        sleep=synthetic.sleep(D),
        stats=synthetic.daily_stats(
            D, steps=12_345, active_min=95.5, highly_active_min=20, sedentary_min=600,
            moderate_min=12, vigorous_min=7, floors=9.84, high_min=42.2, bb_low=18,
        ),
    )  # fmt: skip
    r = row(conn, D)
    assert r == {
        "day": D,
        "steps": 12_345,
        "step_goal": 10_000,
        "active_min": 95.5,
        "highly_active_min": 20.0,
        "sedentary_min": 600.0,
        "moderate_intensity_min": 12,
        "vigorous_intensity_min": 7,
        "intensity_min": 26,  # 12 + 2 x 7
        "floors_up": 9.8,
        "active_kcal": 450,
        "stress_avg": 30,
        "stress_max": 90,
        "stress_rest_min": 400.0,
        "stress_low_min": 200.0,
        "stress_medium_min": 60.0,
        "stress_high_min": 42.2,  # 2532 s
        "bb_at_wake": 70,
        "bb_high": 75,
        "bb_low": 18,
        "bb_charged": 50,
        "bb_drained": 55,
    }


def test_negative_missing_and_odd_values_are_null(conn) -> None:
    stats = synthetic.daily_stats(
        D,
        averageStressLevel=-1,
        maxStressLevel=-2,
        highStressDuration=-1,
        bodyBatteryLowestValue=-1,
        activeSeconds="5400",  # a string, not a number
        dailyStepGoal=None,  # missing keys
        vigorousIntensityMinutes=None,
        bodyBatteryAtWakeTime=None,
        floorsAscended=True,
    )
    store.upsert_wellness(conn, D, stats=stats)
    r = row(conn, D)
    for column in ("stress_avg", "stress_max", "stress_high_min", "bb_low", "active_min",
                   "step_goal", "vigorous_intensity_min", "bb_at_wake", "floors_up"):  # fmt: skip
        assert r[column] is None, column
    assert r["intensity_min"] is None  # needs both moderate and vigorous
    assert r["moderate_intensity_min"] == 10 and r["stress_medium_min"] == 60.0
    assert r["steps"] == 8000 and r["bb_high"] == 75


def test_a_night_without_a_summary_has_an_empty_row(conn) -> None:
    store.upsert_wellness(conn, D, sleep=synthetic.sleep(D))
    r = row(conn, D)
    assert {k for k, v in r.items() if v is not None} == {"day"}


def test_older_rows_without_raw_stats_keep_their_columns(conn) -> None:
    """Rows written before raw_stats was kept, or by an import, still show steps, stress and the
    Body Battery charged from their columns (negative ones as NULL)."""
    conn.execute(
        "INSERT INTO wellness_daily (wake_date, steps, stress_avg, body_battery_charged)"
        " VALUES (%s, 7000, 28, 44), (%s, 6000, -1, -1)",
        (D, date(2030, 5, 5)),
    )
    assert (row(conn, D)["steps"], row(conn, D)["stress_avg"], row(conn, D)["bb_charged"]) == (
        7000,
        28,
        44,
    )
    older = row(conn, date(2030, 5, 5))
    assert older["steps"] == 6000 and older["stress_avg"] is None and older["bb_charged"] is None


def test_columns_comments_and_roles(conn, agent_conn, ro_conn) -> None:
    contract = tomllib.loads(
        importlib.resources.files("thresy").joinpath("contract.toml").read_text("utf-8")
    )
    columns = [
        r["column_name"]
        for r in conn.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'daily_activity' ORDER BY ordinal_position"
        )
    ]
    assert columns == contract["database"]["view_columns"]["daily_activity"]
    assert "daily_activity" in contract["database"]["views"]
    described = conn.execute(
        "SELECT count(*) AS n FROM unnest(%s::text[]) AS c(name)"
        " WHERE col_description('daily_activity'::regclass,"
        "   (SELECT attnum FROM pg_attribute WHERE attrelid = 'daily_activity'::regclass"
        "     AND attname = c.name)) IS NOT NULL",
        (columns,),
    ).fetchone()["n"]
    assert described == len(columns)
    assert conn.execute("SELECT obj_description('daily_activity'::regclass) AS d").fetchone()["d"]
    store.upsert_wellness(conn, D, stats=synthetic.daily_stats(D))
    for role in (agent_conn, ro_conn):
        assert role.execute("SELECT steps FROM daily_activity").fetchone()["steps"] == 8000
