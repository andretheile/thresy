"""Sessions logged without a watch (``manual_sessions``) in the hard-session rules, the load
group and the recovery evaluations: time always counts, sRPE apart, RPE 7 or more is hard."""

from __future__ import annotations

import json
from datetime import date, time, timedelta
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.analysis.load_data import act, workout
from thresy.analysis import adherence as ad
from thresy.analysis import consistency as co
from thresy.analysis import hard
from thresy.analysis import load_rolling as lr
from thresy.analysis import months as mo
from thresy.analysis import quality as qu
from thresy.analysis import readiness as rd
from thresy.analysis import weeks as wk

pytestmark = pytest.mark.db

D = date(2030, 3, 13)  # a Wednesday


def day(n: int) -> date:
    return D - timedelta(days=n)


def logged(
    conn: Any,
    on: date,
    sport: str,
    minutes: float,
    *,
    rpe: int | None = None,
    kind: str | None = None,
    km: float | None = None,
    at: time | None = None,
) -> int:
    row = conn.execute(
        """INSERT INTO manual_sessions (date, start_time, sport, kind, duration_s, distance_m, rpe)
           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (on, at, sport, kind, round(minutes * 60), km * 1000 if km else None, rpe),
    ).fetchone()
    return int(row["id"])


def test_rpe_rules(conn) -> None:
    assert [hard.rpe_hard(r) for r in (None, 1, 6, 7, 10)] == [False, False, False, True, True]
    assert hard.srpe_load(7, 5400) == 630.0 and hard.srpe_load(None, 5400) is None
    assert hard.HARD_RPE == 7 and hard.rules()["hard_rpe"] == 7


def test_classify_logged_sessions(conn) -> None:
    act(conn, 1, day(3), km=10, load=90)
    hard_id = logged(conn, day(1), "climb", 90, rpe=8, kind="bouldering")
    easy_id = logged(conn, day(2), "strength", 45, rpe=6, kind="gym")
    unrated = logged(conn, day(2), "mobility", 30, kind="yoga")
    planned_easy = logged(conn, day(4), "climb", 60, rpe=8)
    w = workout(conn, day(4), "technique", "Moves")
    conn.execute(
        "UPDATE planned_workouts SET sport = 'climb', manual_id = %s, status = 'done'"
        " WHERE id = %s",
        (planned_easy, w),
    )
    sessions = hard.classify(conn, day(6), D, today=D)
    by = {s["manual_id"]: s for s in sessions if s["manual_id"]}
    s = by[hard_id]
    assert (s["type"], s["source"], s["reasons"], s["sport"], s["name"]) == (
        "hard", "manual", ["rpe"], "climb", "bouldering",
    )  # fmt: skip
    assert (s["rpe"], s["srpe_load"], s["time_s"], s["training_load"]) == (8, 720.0, 5400, None)
    assert s["activity_id"] is None and hard.strain(s) == ["rpe"]
    assert (by[easy_id]["type"], by[easy_id]["source"]) == ("easy", "manual")
    assert (by[unrated]["type"], by[unrated]["source"], by[unrated]["reasons"]) == (
        "easy", "none", [],
    )  # fmt: skip
    p = by[planned_easy]
    assert (p["type"], p["source"], p["kind"], p["workout_id"]) == ("easy", "plan", "technique", w)
    assert p["harder_than_planned"] is True and hard.strain(p) == ["rpe"]
    assert [s["date"] for s in sessions] == sorted(s["date"] for s in sessions)
    runs = hard.classify(conn, day(6), D, today=D, sports=["run"])
    assert [s["activity_id"] for s in runs] == [1]

    days = hard.hard_days(conn, day(6), D, today=D)
    assert set(days) == {day(1), day(4)}
    one = days[day(1)]
    assert (one["type"], one["reasons"], one["manual_ids"], one["rpe"]) == (
        "hard", ["rpe"], [hard_id], 8,
    )  # fmt: skip
    assert one["activity_ids"] == [] and one["training_load"] is None
    assert list(one) == ["date", "type", "reasons", "race", "planned", "activity_ids",
                         "training_load", "manual_ids", "rpe"]  # fmt: skip


def test_load_windows_count_time_and_srpe_apart(conn) -> None:
    act(conn, 1, D, km=10, minutes=50, load=100, ascent=100)
    logged(conn, day(1), "climb", 90, rpe=8, kind="bouldering")
    logged(conn, day(2), "run", 40, km=8)  # a run without the watch, no RPE
    logged(conn, day(40), "strength", 60, rpe=5)  # outside both windows... of 7 days
    r = lr.evaluate(conn, D, today=D)
    w7 = r["windows"][0]
    assert w7["total"] == {
        "activities": 3, "distance_km": 18.0, "time_s": (50 + 90 + 40) * 60, "ascent_m": 100,
        "training_load": 100, "without_load": 2, "manual_sessions": 2, "srpe_load": 720,
        "without_rpe": 1,
    }  # fmt: skip
    climb = next(s for s in w7["per_sport"] if s["sport"] == "climb")
    assert (climb["activities"], climb["time_s"], climb["srpe_load"]) == (1, 5400, 720)
    run = next(s for s in w7["per_sport"] if s["sport"] == "run")
    assert (run["activities"], run["distance_km"], run["training_load"]) == (2, 18.0, 100)
    assert [(s["source"], s["rpe"]) for s in w7["hard_sessions"]["sessions"]] == [("manual", 8)]
    # Garmin's load alone drives acute:chronic and monotony
    assert r["acwr"]["rolling"]["acute_mean"] == pytest.approx(100 / 7, abs=0.05)
    assert r["first_activity"] == day(40)
    rides = lr.evaluate(conn, D, today=D, sports=["ride"])
    assert rides["windows"][0]["total"]["activities"] == 0


def test_weeks_months_consistency(conn) -> None:
    act(conn, 1, D, km=10, minutes=50)
    logged(conn, day(1), "run", 40, km=8, rpe=4)
    logged(conn, day(1), "climb", 90, rpe=8)
    runs = wk.weeks(conn, D, 1)["weeks"][-1]
    assert (runs["runs"], runs["distance_km"], runs["time_s"]) == (2, 18.0, 90 * 60)
    assert (runs["manual_sessions"], runs["srpe_load"]) == (1, 160)
    every = wk.weeks(conn, D, 1, by_sport=True)["weeks"][-1]
    assert every["activities"] == 3 and every["time_s"] == 180 * 60
    assert {s["sport"]: s["time_s"] for s in every["per_sport"]} == {"run": 5400, "climb": 5400}
    assert every["manual_sessions"] == 2 and every["srpe_load"] == 880

    m = mo.months(conn, D, 1)
    march = next(x for x in m["months"] if x["month"] == "2030-03")
    assert (march["total"]["activities"], march["total"]["time_s"]) == (3, 180 * 60)
    assert (march["total"]["training_load"], march["total"]["srpe_load"]) == (100, 880)
    assert m["ytd"]["total"]["manual_sessions"] == 2

    c = co.consistency(conn, D, 7)
    assert (c["total"]["training_days"], c["total"]["activities"]) == (2, 3)
    assert c["total"]["manual_sessions"] == 2
    climbs = co.consistency(conn, D, 7, sports=["climb"])
    assert climbs["total"]["training_days"] == 1 and climbs["total"]["last_activity"] == day(1)


def test_adherence_matches_by_sport(conn) -> None:
    act(conn, 1, day(1), km=10)  # a run on the day of the planned climbing
    climb = workout(conn, day(1), "technique", "Bouldering")
    conn.execute("UPDATE planned_workouts SET sport = 'climb' WHERE id = %s", (climb,))
    session = logged(conn, day(1), "climb", 90, rpe=7)
    extra = logged(conn, day(2), "mobility", 30)
    ride = workout(conn, day(2), "endurance", "Ride")
    conn.execute("UPDATE planned_workouts SET sport = 'ride' WHERE id = %s", (ride,))
    r = ad.adherence(conn, D, 1)
    by = {w["id"]: w for w in r["weeks"][0]["workouts"]}
    assert (by[climb]["state"], by[climb]["how"], by[climb]["manual_id"]) == (
        "done", "auto", session,
    )  # fmt: skip
    assert by[climb]["done_time_s"] == 5400 and by[climb]["sport"] == "climb"
    assert by[ride]["state"] == "missed"  # the run is no ride
    assert r["totals"]["extra"]["ids"] == [1] and r["totals"]["extra"]["manual_ids"] == [extra]
    assert r["totals"]["extra"]["count"] == 2
    show = r["weeks"][0]["plan_show"]
    assert (show["manual_sessions"], show["manual_time_s"]) == (2, 120 * 60)


def test_quality_and_readiness(conn) -> None:
    for k in range(20, 40):
        act(conn, 100 + k, day(k), load=50 + k)
    logged(conn, day(2), "climb", 90, rpe=9, kind="bouldering")
    q = qu.quality(conn, D, today=D, days=7)
    assert q["hard_7d"] == 1
    (s,) = q["key_sessions"]
    assert (s["source"], s["rpe"], s["reasons"]) == ("manual", 9, ["rpe"])
    r = rd.days_since_hard(conn, D)
    assert r["days"] == 2 and r["last_hard"]["manual_ids"] == [1]


def test_text_shows_logged_sessions(conn, test_db, monkeypatch, tmp_path) -> None:
    from thresy.analysis.cli import app
    from thresy.analysis.commands import common
    from thresy.config import get_settings

    act(conn, 1, D, km=10, minutes=50, load=100)
    logged(conn, day(1), "climb", 90, rpe=8, kind="bouldering")
    logged(conn, day(2), "mobility", 30, kind="yoga")
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.agent_url)
    monkeypatch.setenv("COACH_TZ", "UTC")
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setattr(common, "today", lambda: D)
    get_settings.cache_clear()
    runner = CliRunner()

    def text(*args: str) -> str:
        result = runner.invoke(app, list(args))
        assert result.exit_code == 0, result.output
        return result.output

    load = text("load", "--windows", "7")
    assert "· 2 logged without a watch (sRPE 720, 1 without RPE)" in load
    assert "climb 1 · 0.0 km · 1:30:00 · load 0 · sRPE 720" in load
    assert "hard sessions: 1 (climb RPE 8 03-12)" in load
    weeks = text("weeks", "--weeks", "1", "--sport", "all")
    assert "logged · sRPE" in weeks and "2 · sRPE 720 (1 without RPE)" in weeks
    assert "(2 logged without a watch)" in text("consistency", "--days", "7")
    assert "· RPE 8 · by rpe" in text("quality", "--days", "7")
    data = json.loads(runner.invoke(app, ["load", "--windows", "7", "--json"]).output)
    assert data["windows"][0]["total"]["srpe_load"] == 720
    get_settings.cache_clear()


def test_recovery_text_names_the_rating() -> None:
    from thresy.analysis.commands.recovery import _hard_why

    day = {"race": None, "planned": [], "reasons": ["rpe"], "rpe": 8, "training_load": None}
    assert _hard_why(day) == "logged RPE 8"
    garmin = {"race": None, "planned": [], "reasons": ["zones_4_5"], "training_load": 120.0}
    assert _hard_why(garmin) == "zones 4-5, load 120"  # a day of 0.2.0 has no rpe key


def test_unrated_sessions_are_no_zero_effort(conn, test_db, monkeypatch, tmp_path) -> None:
    """srpe_load is null, not 0, when no logged session of a total is rated, and the text says
    "no RPE"; with some rated it counts the unrated ones apart."""
    from thresy.analysis.cli import app
    from thresy.analysis.commands import common
    from thresy.config import get_settings

    logged(conn, day(1), "mobility", 30, kind="yoga")
    logged(conn, day(2), "mobility", 20, kind="stretching")
    logged(conn, day(1), "climb", 90, rpe=8)
    logged(conn, day(2), "climb", 60)
    w7 = lr.evaluate(conn, D, today=D, windows=[7])["windows"][0]
    by = {s["sport"]: s for s in w7["per_sport"]}
    assert (by["mobility"]["srpe_load"], by["mobility"]["without_rpe"]) == (None, 2)
    assert (by["climb"]["srpe_load"], by["climb"]["without_rpe"]) == (720, 1)
    assert (w7["total"]["srpe_load"], w7["total"]["without_rpe"]) == (720, 3)
    mobility = lr.evaluate(conn, D, today=D, windows=[7], sports=["mobility"])
    assert mobility["windows"][0]["total"]["srpe_load"] is None
    assert (
        wk.weeks(conn, D, 1, by_sport=True, sports=["mobility"])["weeks"][-1]["srpe_load"] is None
    )
    assert wk.weeks(conn, D, 1)["weeks"][-1]["srpe_load"] is None  # no logged runs
    week = wk.weeks(conn, D, 1, by_sport=True)["weeks"][-1]
    assert (week["srpe_load"], week["without_rpe"]) == (720, 3)
    months = mo.months(conn, D, 1, sports=["mobility"])
    assert {m["total"]["srpe_load"] for m in months["months"]} == {None}
    assert months["ytd"]["total"]["srpe_load"] is None

    monkeypatch.setenv("COACH_DATABASE_URL", test_db.agent_url)
    monkeypatch.setenv("COACH_TZ", "UTC")
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path))
    monkeypatch.setattr(common, "today", lambda: D)
    get_settings.cache_clear()
    runner = CliRunner()

    def text(*args: str) -> str:
        result = runner.invoke(app, list(args))
        assert result.exit_code == 0, result.output
        return result.output

    load = text("load", "--windows", "7")
    assert "climb 2 · 0.0 km · 2:30:00 · load 0 · sRPE 720 (1 without RPE)" in load
    assert "mobility 2 · 0.0 km · 50:00 · load 0 · no RPE" in load
    assert "· 4 logged without a watch (sRPE 720, 3 without RPE)" in load
    assert "sRPE 0" not in load
    only = text("load", "--windows", "7", "--sport", "mobility")
    assert "· 2 logged without a watch (no RPE)" in only and "sRPE" not in only
    weeks = text("weeks", "--weeks", "2", "--sport", "mobility")
    assert "2 · no RPE" in weeks and "sRPE 0" not in weeks
    months = text("months", "--years", "1", "--sport", "mobility")
    march = next(line for line in months.splitlines() if line.startswith("2030-03"))
    assert "no RPE" in march  # the sRPE column, where 0 would read as no effort
    data = json.loads(
        runner.invoke(app, ["load", "--windows", "7", "--json", "--sport", "mobility"]).output
    )
    assert data["windows"][0]["total"]["srpe_load"] is None
    get_settings.cache_clear()
