"""How active and how stressful a day was: thresy.analysis.day and `coach analysis day`
(synthetic data; the dates lie in the past, so nothing depends on the real clock)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from typer.testing import CliRunner

from tests import synthetic
from thresy import store
from thresy.analysis import day as dy
from thresy.analysis.cli import app
from thresy.config import get_settings

runner = CliRunner()
D = date(2025, 5, 19)  # a Monday
UTC_ZONE = ZoneInfo("UTC")
LATER = datetime(2025, 7, 1, 12, tzinfo=UTC)  # "now" for the library: every day is final


@pytest.fixture
def env(monkeypatch, tmp_path, test_db):
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_LANGUAGE", "en")
    monkeypatch.setenv("COACH_TZ", "UTC")
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def put_stats(conn: Any, day: date, **kw: Any) -> None:
    store.upsert_wellness(conn, day, stats=synthetic.daily_stats(day, **kw))


def put_activity(
    conn: Any, activity_id: int, day: date, *, steps: int | None, type_key: str = "running"
) -> None:
    start = datetime.combine(day, time(7), tzinfo=UTC)
    extra = {"steps": steps} if steps is not None else {}
    payload = synthetic.activity(
        activity_id,
        type_key=type_key,
        start_local=start.strftime("%Y-%m-%d %H:%M:%S"),
        start_gmt=start.strftime("%Y-%m-%d %H:%M:%S"),
        duration=2700.0,
        **extra,
    )
    store.upsert_activity(conn, payload, source="test")


def put_manual(conn: Any, day: date, sport: str = "climb", kind: str = "bouldering") -> None:
    conn.execute(
        "INSERT INTO manual_sessions (date, sport, kind, duration_s) VALUES (%s, %s, %s, 5400)",
        (day, sport, kind),
    )


def history(conn: Any, day: date = D, days: int = 60) -> None:
    """``days`` days before ``day``: odd ones training days (a run of 6,000 steps), even ones rest
    days. Rest days: steps 8,000-8,800 (median 8,400), active 1:10-1:26 h (median 1:18 h), high
    stress 15-23 min (median 19), Body Battery lowest 35-43 (median 39). Training days: steps
    15,200-16,800 (median 16,000), so 9,200-10,800 outside the run (median 10,000), active
    2:22-2:38 h, high stress 21-29 min, lowest 26-34."""
    for k in range(1, days + 1):
        d, v = day - timedelta(days=k), k % 10
        if k % 2:
            put_activity(conn, 50_000 + k, d, steps=6000)
            put_stats(conn, d, steps=15_000 + 200 * v, active_min=100 + 2 * v,
                      highly_active_min=40, high_min=20 + v, bb_low=25 + v)  # fmt: skip
        else:
            put_stats(conn, d, steps=8_000 + 100 * v, active_min=60 + 2 * v,
                      highly_active_min=10, high_min=15 + v, bb_low=35 + v)  # fmt: skip


def busy_rest_day(conn: Any, day: date = D, **kw: Any) -> None:
    """An unusually active and stressful rest day with Body Battery lower than usual (and in
    Garmin's low band)."""
    values = {"steps": 24_800, "active_min": 170, "highly_active_min": 50, "moderate_min": 60,
              "vigorous_min": 30, "high_min": 95, "bb_low": 8}  # fmt: skip
    put_stats(conn, day, **(values | kw))


def evaluate(conn: Any, day: date = D, now: datetime = LATER) -> dict[str, Any]:
    return dy.day(conn, day, zone=UTC_ZONE, now=now)


# Judging (pure) ---------------------------------------------------------------------------------


def test_judged_mirrors_the_night_context_rule() -> None:
    history = list(range(1, 21))  # 1 .. 20: p10 2.9, median 10.5, p90 18.1
    assert dy.judged(19, history) == {
        "value": 19, "n": 20, "median": 10, "p10": 3, "p90": 18, "high": True, "low": False,
    }  # fmt: skip
    assert dy.judged(2, history)["low"] is True and dy.judged(10, history)["high"] is False
    flat = [30] * 20
    assert (dy.judged(30, flat)["high"], dy.judged(30, flat)["low"]) == (False, False)
    few = dy.judged(99, history[: dy.MIN_DAYS - 1])
    assert few["high"] is None and few["p90"] is None and few["n"] == 13 and few["median"] == 7
    assert dy.judged(None, history)["high"] is None
    assert dy.judged(5, [None, float("nan"), *history])["n"] == 20


def test_a_partial_day_is_not_judged_where_it_can_still_change() -> None:
    history = list(range(1, 21))
    up = dy.judged(1, history, partial=True, changes=dy.UP)
    assert up["low"] is None and up["high"] is False  # a total can still grow
    assert dy.judged(25, history, partial=True, changes=dy.UP)["high"] is True
    down = dy.judged(25, history, partial=True, changes=dy.DOWN)
    assert down["high"] is None and down["low"] is False  # a lowest value can still fall
    both = dy.judged(25, history, partial=True, changes=dy.BOTH)
    assert both["high"] is None and both["low"] is None
    fixed = dy.judged(1, history, partial=True, changes=dy.FIXED)
    assert fixed["low"] is True


def test_steps_outside_sessions() -> None:
    run = {"source": "garmin", "sport": "run", "steps": 6000}
    assert dy.steps_outside(15_000, []) == (0, 15_000, None)
    assert dy.steps_outside(15_000, [run, run | {"steps": 1000}]) == (7000, 8000, None)
    assert dy.steps_outside(None, [run])[1] is None
    for other, why in (
        ({"source": "manual", "sport": "climb", "steps": None}, "logged by hand"),
        ({"source": "garmin", "sport": "ride", "steps": None}, "without a step count"),
        ({"source": "garmin", "sport": "multisport", "steps": 100}, "multisport"),
    ):
        _, outside, note = dy.steps_outside(15_000, [run, other])
        assert outside is None and why in note
    assert dy.steps_outside(5000, [run]) == (
        6000,
        None,
        "the activities hold more steps than the day",
    )


def test_text_helpers() -> None:
    assert dy.steps_text(24_800) == "24,800" and dy.steps_text(None) == "-"
    assert dy.minutes_text(220) == "3 h 40 min" and dy.minutes_text(45) == "45 min"
    assert dy.minutes_text(120) == "2 h" and dy.minutes_text(59.6) == "1 h"


# The day against its own normal ---------------------------------------------------------------


@pytest.mark.db
def test_an_unusually_active_stressful_rest_day(conn) -> None:
    history(conn)
    busy_rest_day(conn)
    r = evaluate(conn)
    assert r["kind"] == "rest" and r["sessions"] == [] and not r["partial"]
    assert r["comparison"] == {"kind": "rest", "from": D - timedelta(days=60),
                               "to": D - timedelta(days=1), "days": 30}  # fmt: skip
    m = r["measures"]
    assert m["steps"] == {"value": 24_800, "n": 30, "median": 8400, "p10": 8000, "p90": 8800,
                          "high": True, "low": False}  # fmt: skip
    assert m["active_time_min"]["value"] == 220 and m["active_time_min"]["median"] == 78
    assert m["intensity_min"]["value"] == 120 and m["intensity_min"]["high"] is True
    assert m["stress_high_min"]["high"] is True and m["stress_high_min"]["median"] == 19
    assert m["stress_avg"]["high"] is False  # 30 on every day
    assert r["body_battery"] == {"at_wake": 70, "high": 75, "low": 8, "charged": 50,
                                 "drained": 55, "in_low_band": True}  # fmt: skip
    assert r["steps_outside_sessions"] == 24_800 and r["steps_in_sessions"] == 0
    assert r["steps_outside_judged"] is None and r["activity_note"].startswith("a rest day")
    assert r["step_goal"] == 10_000
    assert {"steps high", "active_time_min high", "stress_high_min high", "bb_low low"} <= set(
        r["flags"]
    )
    assert r["labels"] == ["active", "stressful", "BB low"]
    assert r["findings"] == [
        "an unusually active rest day: 24,800 steps (usual 8,400), 3 h 40 min active (usual"
        " 1 h 18 min), 120 intensity minutes (usual 20)",
        "a stressful day: 95 min high stress (usual 19)",
        "Body Battery lower than usual: 8 at its lowest (usual 39), in Garmin's low band"
        " (25 or less)",
    ]
    for word in ("because", "caused", "due to"):
        assert not any(word in f for f in r["findings"])


@pytest.mark.db
def test_a_training_day_is_compared_with_training_days(conn) -> None:
    history(conn)
    put_activity(conn, 60_000, D, steps=6000)
    put_stats(conn, D, steps=16_000, active_min=110, highly_active_min=40, high_min=25, bb_low=30)
    r = evaluate(conn)
    assert r["kind"] == "training" and r["comparison"]["days"] == 30
    assert r["sessions"] == [
        {"sport": "run", "kind": "running", "duration_s": 2700.0, "source": "garmin",
         "activity_id": 60_000, "manual_id": None, "steps": 6000}
    ]  # fmt: skip
    # the totals are shown against the training days, not judged: the run is in them
    m = r["measures"]
    assert m["steps"] == {"value": 16_000, "n": 30, "median": 16_000, "p10": 15_200,
                          "p90": 16_800, "high": None, "low": None}  # fmt: skip
    assert m["active_time_min"]["high"] is None and m["intensity_min"]["low"] is None
    assert m["stress_high_min"]["high"] is False and m["bb_low"]["low"] is False  # judged
    assert r["steps_in_sessions"] == 6000 and r["steps_outside_sessions"] == 10_000
    assert r["steps_outside_judged"] == {"value": 10_000, "n": 30, "median": 10_000,
                                         "p10": 9200, "p90": 10_800, "high": False,
                                         "low": False}  # fmt: skip
    assert "steps outside the sessions are judged" in r["activity_note"]
    assert r["findings"] == [] and r["labels"] == [] and r["flags"] == []

    # a long run: many steps in all, as many as usual outside it -> nothing unusual
    long_day = D + timedelta(days=1)
    put_activity(conn, 60_002, long_day, steps=20_000)
    put_stats(conn, long_day, steps=30_000, active_min=200, highly_active_min=90)
    long_run = evaluate(conn, long_day)
    assert long_run["steps_outside_sessions"] == 10_000
    assert long_run["measures"]["steps"]["high"] is None
    assert long_run["findings"] == [] and long_run["labels"] == []

    # a short run on a day on the feet -> active besides the session
    busy = D + timedelta(days=2)
    put_activity(conn, 60_003, busy, steps=6000)
    put_stats(conn, busy, steps=26_000, high_min=25, bb_low=30)
    r = evaluate(conn, busy)
    assert r["steps_outside_judged"]["high"] is True and r["labels"] == ["active"]
    assert r["flags"] == ["steps_outside_sessions high"]
    assert r["findings"] == [
        "an unusually active day besides the session: 20,000 steps outside it (usual 10,000)"
    ]

    # the same day without its run is a rest day, judged on its totals
    conn.execute("DELETE FROM activities WHERE id = 60003")
    rest = evaluate(conn, busy)
    assert rest["kind"] == "rest" and rest["measures"]["steps"]["high"] is True
    assert rest["findings"][0].startswith("an unusually active rest day: 26,000 steps")


@pytest.mark.db
def test_a_logged_session_makes_a_training_day(conn) -> None:
    history(conn)
    put_manual(conn, D)
    put_stats(conn, D, steps=9000)
    r = evaluate(conn)
    assert r["kind"] == "training"
    assert r["sessions"][0]["source"] == "manual" and r["sessions"][0]["kind"] == "bouldering"
    assert r["steps_outside_sessions"] is None and "logged by hand" in r["steps_outside_note"]
    # no steps outside the session: the training day's activity is not judged at all
    assert r["steps_outside_judged"]["value"] is None and r["steps_outside_judged"]["n"] == 30
    assert r["steps_outside_judged"]["high"] is None and dy.unusually_active(r) is None
    assert r["activity_note"] == (
        "a training day without steps outside the sessions (a session logged by hand: the"
        " watch may or may not have counted it): its activity is not judged"
    )
    put_activity(conn, 60_001, D + timedelta(days=1), steps=None, type_key="road_biking")
    put_stats(conn, D + timedelta(days=1), steps=30_000)
    ride = evaluate(conn, D + timedelta(days=1))
    assert ride["kind"] == "training" and ride["steps_outside_sessions"] is None
    assert ride["labels"] == [] and ride["findings"] == []


@pytest.mark.db
def test_too_few_days_of_the_kind_are_not_judged(conn) -> None:
    history(conn, days=20)  # 10 rest days
    busy_rest_day(conn)
    r = evaluate(conn)
    steps = r["measures"]["steps"]
    assert steps["n"] == 10 and steps["high"] is None and steps["p90"] is None
    assert steps["median"] == 8400
    # Garmin's low band alone is information, never a flag or a finding
    assert r["body_battery"]["in_low_band"] is True
    assert r["flags"] == [] and r["labels"] == [] and r["findings"] == []


@pytest.mark.db
def test_missing_and_negative_values(conn) -> None:
    history(conn)
    busy_rest_day(conn, averageStressLevel=-1, highStressDuration=-2, bodyBatteryLowestValue=None)
    r = evaluate(conn)
    m = r["measures"]
    assert m["stress_avg"]["value"] is None and m["stress_avg"]["high"] is None
    assert m["stress_high_min"]["value"] is None and m["stress_high_min"]["n"] == 30
    assert r["body_battery"]["low"] is None and r["body_battery"]["in_low_band"] is None
    assert r["labels"] == ["active"]
    assert all("stress" not in f and "Body Battery" not in f for f in r["findings"])
    # a day without a summary
    empty = evaluate(conn, D + timedelta(days=3))
    assert empty["has_data"] is False and empty["latest_with_data"] == D
    assert empty["findings"] == [] and empty["body_battery"]["in_low_band"] is None


@pytest.mark.db
def test_today_and_a_day_not_read_again_are_partial(conn) -> None:
    history(conn)
    busy_rest_day(conn, steps=2000, active_min=20, highly_active_min=5)  # a quiet morning
    morning = datetime.combine(D, time(10), tzinfo=UTC)
    r = evaluate(conn, now=morning)
    assert r["partial"] is True
    steps = r["measures"]["steps"]
    assert steps["low"] is None and steps["high"] is False  # the day is not over
    assert r["measures"]["intensity_min"]["high"] is True  # already more than usual
    assert r["measures"]["stress_avg"]["high"] is None
    assert r["measures"]["bb_low"]["low"] is True  # a lowest value can only fall further
    assert r["labels"] == ["stressful", "BB low"]
    # a past day whose stats the sync last read before the day was final
    store.set_sync_state(
        conn, "wellness_fetched", {D.isoformat(): {"stats_at": f"{D}T20:00:00+00:00"}}
    )
    assert evaluate(conn)["partial"] is True
    store.set_sync_state(
        conn,
        "wellness_fetched",
        {D.isoformat(): {"stats_at": f"{D + timedelta(days=1)}T13:00:00+00:00"}},
    )
    final = evaluate(conn)
    assert final["partial"] is False and final["measures"]["steps"]["low"] is True
    assert "steps low" in final["flags"]
    # a quiet day is a flag, not a label or a finding
    assert final["labels"] == ["stressful", "BB low"]
    assert not any("quiet" in f or "steps" in f for f in final["findings"])


@pytest.mark.db
def test_partial_days_are_left_out_of_the_normal(conn) -> None:
    history(conn)
    busy_rest_day(conn)
    before = evaluate(conn)["comparison"]["days"]
    # the sync read the day before last only during that day: it is still partial
    late = D - timedelta(days=2)
    store.set_sync_state(
        conn, "wellness_fetched", {late.isoformat(): {"stats_at": f"{late}T18:00:00+00:00"}}
    )
    assert evaluate(conn)["comparison"]["days"] == before - 1


# coach analysis day -----------------------------------------------------------------------------


def run(*args: str) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result.output


@pytest.mark.db
def test_the_command_text_and_json(env, conn) -> None:
    history(conn)
    busy_rest_day(conn)
    text = run("day", "--date", D.isoformat())
    assert text.splitlines()[0] == (
        "day 2025-05-19 (Mon), a rest day: each value against the 30 rest days among the 60 before"
    )
    assert "sessions: none" in text
    assert "steps: 24800 (goal 10000), usual 8400 (80 % between 8000 and 8800): high" in text
    assert "active time: 3 h 40 min (highly active 50 min), usual 1 h 18 min" in text
    assert "high stress 95 min, usual 19 (80 % between 15 and 23): high" in text
    assert (
        "Body Battery: lowest 8, usual 39 (80 % between 35 and 43): low, in Garmin's low band"
        " (25 or less)" in text
    )
    assert text.splitlines()[-1].startswith("findings: an unusually active rest day: 24,800 steps")

    data = json.loads(run("day", "--date", D.isoformat(), "--json"))
    assert data["date"] == D.isoformat() and data["kind"] == "rest"
    assert {"partial", "sessions", "measures", "steps_outside_sessions", "steps_outside_judged",
            "activity_note", "body_battery", "flags", "findings",
            "constants"} <= set(data)  # fmt: skip
    assert data["constants"] == {"normal_days": 60, "min_days": 14, "low_quantile": 0.1,
                                 "high_quantile": 0.9, "bb_low_band": 25}  # fmt: skip


@pytest.mark.db
def test_the_command_text_of_a_training_day(env, conn) -> None:
    history(conn)
    put_activity(conn, 60_000, D, steps=6000)
    put_stats(conn, D, steps=16_000, active_min=110, highly_active_min=40)
    text = run("day", "--date", D.isoformat())
    assert "sessions: run (running) 45:00, 6000 steps" in text
    assert (
        "steps: 16000 (goal 10000), usual 16000 on training days, not judged (it includes the"
        " session) · outside the session 10000, usual 10000 (80 % between 9200 and 10800): normal"
    ) in text
    assert (
        "active time: 2 h 30 min (highly active 40 min), usual 2 h 30 min on training days" in text
    )
    put_activity(conn, 60_001, D, steps=None, type_key="road_biking")
    text = run("day", "--date", D.isoformat())
    assert (
        "· outside the sessions: not known (an activity without a step count), so the day's"
        " activity is not judged"
    ) in text


@pytest.mark.db
def test_the_command_lists_days(env, conn) -> None:
    history(conn)
    busy_rest_day(conn)
    text = run("day", "--date", D.isoformat(), "--days", "7")
    lines = text.splitlines()
    assert lines[0].startswith("days 2025-05-13 to 2025-05-19: 3 training, 4 rest;")
    assert "only the steps outside them (outside; - when not known) are judged" in lines[0]
    assert lines[1].split() == ["day", "kind", "steps", "outside", "active", "int.min",
                                "hi-stress", "BB", "wake", "BB", "low", "flags"]  # fmt: skip
    row = next(line for line in lines if line.startswith("2025-05-19"))
    assert row.split()[:4] == ["2025-05-19", "rest", "24800", "3:40"]  # no outside on rest days
    assert row.endswith("active, stressful, BB low")
    training = next(line for line in lines if line.startswith("2025-05-18"))
    assert training.split()[:5] == ["2025-05-18", "training", "15200", "9200", "2:22"]
    assert "findings:" in lines
    assert "  2025-05-19: a stressful day: 95 min high stress (usual 19)" in lines
    data = json.loads(run("day", "--date", D.isoformat(), "--days", "7", "--json"))
    assert [d["date"] for d in data["days"]][-1] == D.isoformat() and len(data["days"]) == 7
    assert data["from"] == "2025-05-13" and data["to"] == D.isoformat()


@pytest.mark.db
def test_the_command_defaults_to_yesterday_and_checks_its_options(env, conn) -> None:
    from thresy.analysis.commands import common

    history(conn)
    busy_rest_day(conn)
    env.setattr(common, "today", lambda: D + timedelta(days=1))
    assert json.loads(run("day", "--json"))["date"] == D.isoformat()
    assert json.loads(run("day", "--date", "yesterday", "--json"))["date"] == D.isoformat()
    today = json.loads(run("day", "--date", "today", "--json"))
    assert today["date"] == (D + timedelta(days=1)).isoformat() and today["has_data"] is False
    assert "no daily summary from Garmin stored; latest day with one: 2025-05-19" in run(
        "day", "--date", "today"
    )
    for bad in (["--date", "2025-05-21"], ["--date", "monday"], ["--days", "0"]):
        result = runner.invoke(app, ["day", *bad, "--json"])
        assert result.exit_code == 2, bad
        assert "error" in json.loads(result.output)


def test_the_help_is_written_for_the_coach() -> None:
    text = runner.invoke(app, ["day", "--help"]).output
    for words in ("training day", "rest day", "90th percentile", "partial", "Body Battery",
                  "daily_activity", "docs/analysis/recovery.md"):  # fmt: skip
        assert words in " ".join(text.split()), words
