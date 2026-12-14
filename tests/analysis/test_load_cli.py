"""The load group's commands end to end: text, JSON shape, options and errors."""

from __future__ import annotations

import json
import re
from datetime import timedelta

import pytest
from typer.testing import CliRunner

from tests.analysis.load_data import act, hr_zones, race, workout
from thresy.analysis.cli import app
from thresy.config import get_settings
from thresy.tools.dates import local_today

pytestmark = pytest.mark.db
runner = CliRunner()


@pytest.fixture
def env(monkeypatch, tmp_path, test_db):
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_LANGUAGE", "en")
    monkeypatch.setenv("COACH_TZ", "UTC")
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.agent_url)
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


@pytest.fixture
def data(conn):
    today = local_today()
    for n in range(40):
        day = today - timedelta(days=n)
        act(conn, 100 + n, day, km=8 + n % 3, load=60 + 10 * (n % 4),
            hrTimeInZone_1=1200, hrTimeInZone_2=1200, hrTimeInZone_3=600,
            hrTimeInZone_4=300, hrTimeInZone_5=120)  # fmt: skip
    act(conn, 200, today - timedelta(days=1), type_key="cycling", km=50, minutes=100, load=None)
    act(conn, 201, today - timedelta(days=400), km=10, load=80)
    workout(conn, today - timedelta(days=2), "intervals", "Reps", status="done", activity_id=102)
    workout(conn, today - timedelta(days=1), "easy", "Easy", distance_km=8)
    workout(conn, today + timedelta(days=1), "long", "Long", distance_km=24)
    race(conn, today - timedelta(days=3), "Test race", result={"time": "41:00", "time_s": 2460})
    return today


def as_json(*args: str) -> dict:
    result = runner.invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def text(*args: str) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def test_load(env, data) -> None:
    out = as_json("load")
    assert list(out) == ["date", "sport", "since", "first_activity", "windows", "acwr",
                         "monotony"]  # fmt: skip
    w7 = out["windows"][0]
    assert w7["days"] == 7 and w7["total"]["activities"] == 8 and w7["total"]["without_load"] == 1
    assert set(w7["own_history"]) == {"distance_km", "training_load"}
    assert w7["own_history"]["training_load"]["better"] == "higher"
    # the planned intervals on D-2, and the race on D-3 (whose run also has a top-decile load)
    hs = w7["hard_sessions"]
    assert hs["count"] == 2 and [s["source"] for s in hs["sessions"]] == ["race", "plan"]
    assert hs["sessions"][0]["reasons"] == ["race", "load_top_decile"]
    assert out["acwr"]["rolling"]["ratio"] is not None and out["monotony"]["monotony"] > 0
    assert "_series" not in out
    shown = text("load", "--windows", "7", "--plot")
    assert "7 days (" in shown and "acute:chronic 7:28" in shown and "monotony" in shown
    assert "1 without load, counted as 0" in shown and "rank" in shown
    assert f"plot: {env / 'ws' / 'out' / f'load-{data.isoformat()}.png'}" in shown
    rides = as_json("load", "--sport", "ride", "--windows", "3")
    assert rides["sport"] == ["ride"] and rides["windows"][0]["total"]["activities"] == 1
    past = as_json("load", "--date", (data - timedelta(days=7)).isoformat(), "--since",
                   (data - timedelta(days=30)).isoformat())  # fmt: skip
    assert past["date"] == (data - timedelta(days=7)).isoformat()


def test_option_errors(env, data) -> None:
    for args in (
        ["load", "--sport", "running"],
        ["load", "--windows", "seven"],
        ["weeks", "--sport", "all", "--all-types"],
        ["distribution", "--weeks", "2", "--months", "2"],
        ["months", "--sport", "bike"],
    ):
        result = runner.invoke(app, [*args, "--json"])
        assert result.exit_code == 2, args
        assert "error" in json.loads(result.output)
    result = runner.invoke(app, ["load", "--windows", "0"])
    assert result.exit_code == 1 and "--windows" in result.output


def test_weeks_with_sports(env, data) -> None:
    default = as_json("weeks", "--weeks", "2")
    assert "per_sport" not in default["weeks"][-1] and default["runs_only"] is True
    assert "runs" in text("weeks", "--weeks", "2").splitlines()[0]
    multi = as_json("weeks", "--weeks", "2", "--sport", "all")
    assert multi["sport"] == "all" and multi["weeks"][-1]["per_sport"]
    shown = text("weeks", "--weeks", "2", "--sport", "all")
    assert "hours, week from" in shown and "ride" in shown


def test_months_distribution_consistency(env, data) -> None:
    months = as_json("months", "--years", "1")
    assert months["months"][-1]["partial"] is True and "ytd_change" in months
    assert "year to date" in text("months")
    dist = as_json("distribution", "--weeks", "3")
    assert len(dist["periods"]) == 3 and dist["periods"][-1]["low_pct"] is not None
    assert dist["periods"][0]["label"] == "pyramidal"
    assert "shape" in text("distribution", "--months", "2")
    cons = as_json("consistency", "--days", "28")
    assert cons["total"]["training_days"] == 28 and cons["total"]["rest_days"] == 0
    assert "longest gap" in text("consistency", "--sport", "all")


def test_adherence_quality_taper(env, data) -> None:
    ad = as_json("adherence", "--weeks", "2")
    tomorrow_this_week = data.weekday() != 6  # the long run is planned for tomorrow
    assert ad["totals"]["planned"] == 2 + tomorrow_this_week and ad["totals"]["done"] == 2
    assert ad["totals"]["open"] == int(tomorrow_this_week)
    shown = text("adherence", "--weeks", "1")
    assert "done %" in shown
    # distances planned, no durations: the planned hours are "-", not 0
    assert "/-" in shown and "/0.0" not in shown
    qu = as_json("quality")
    assert qu["hard"] >= 1 and any(s["source"] == "plan" for s in qu["key_sessions"])
    assert "hard sessions" in text("quality", "--days", "7")
    tp = as_json("taper")
    (x,) = tp["races"]
    assert x["result"]["time"] == "41:00" and "taper_drop" in x
    assert "41:00" in text("taper")
    result = runner.invoke(app, ["taper", "--race", "2001-01-01"])
    assert result.exit_code == 1 and "no race" in result.output


def test_singular_for_one(env, conn) -> None:
    today = local_today()
    act(conn, 1, today - timedelta(days=2))
    act(conn, 2, today - timedelta(days=6), **hr_zones(12))
    act(conn, 3, today - timedelta(days=5), **hr_zones(12))
    shown = text("consistency", "--days", "3")
    assert "1 training day, 2 rest days" in shown and "1 activity" in shown
    assert "longest streak 1 day " in shown and "(1 day ago)" not in shown
    assert "2 days ago" in shown
    assert "1 activity ·" in text("load", "--windows", "1,3")
    assert "1 day (" in text("load", "--windows", "1")
    assert "closest 1 day apart" in text("quality", "--days", "7")
    for out in (text("consistency"), text("load"), text("quality")):
        assert not re.search(r"\b1 (days|activities|weeks|runs)\b", out), out


def test_empty_database(env, conn) -> None:
    assert "no activities" in text("load")
    assert as_json("adherence")["plan_first_date"] is None
    assert "no races" in text("taper")
    assert as_json("quality")["hard"] == 0


def test_quality_marks_a_session_harder_than_planned(env, conn) -> None:
    yesterday = local_today() - timedelta(days=1)
    act(conn, 1, yesterday, name="Easy jog", **hr_zones(15))
    workout(conn, yesterday, "easy", "Easy", status="done", activity_id=1)
    (s,) = as_json("quality", "--days", "7")["sessions"]
    assert (s["type"], s["harder_than_planned"], s["garmin_reasons"]) == (
        "easy", True, ["zones_4_5"],
    )  # fmt: skip
    shown = text("quality", "--days", "7")
    assert f"{yesterday} harder than planned (easy): Easy jog" in shown
    assert "Z4-5 15 min · Garmin: zones_4_5" in shown
