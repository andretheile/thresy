"""The recovery commands end to end: hrv, rhr, sleep, readiness, illness-watch, and the date
range of wellness (synthetic database)."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.analysis.recovery_synth import D, before, put_race, readiness_history, stats_final
from thresy import catalog
from thresy.analysis.cli import app
from thresy.config import get_settings

runner = CliRunner()
NEW = ("hrv", "rhr", "sleep", "readiness", "illness-watch")


@pytest.fixture
def env(monkeypatch, tmp_path, test_db):
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_LANGUAGE", "en")
    monkeypatch.setenv("COACH_TZ", "UTC")
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def data(conn):
    readiness_history(conn, with_resp=True)
    put_race(conn, D - timedelta(days=9), name="Sample Half")
    # D lies ahead of the real clock: without a record of the sync every day would count as
    # today or later, so record that the days before D were read late enough to be final
    stats_final(conn, *before(D, 60))
    return conn


def run(*args: str):
    return runner.invoke(app, list(args))


def as_json(*args: str) -> dict:
    result = run(*args, "--json")
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_the_commands_are_listed_and_catalogued() -> None:
    out = run("--help").output
    for name in NEW:
        assert name in out
    catalog.load()
    entries = {" ".join(e.path): e for e in catalog.entries()}
    for name in NEW:
        entry = entries[f"analysis {name}"]
        assert entry.group == "recovery" and entry.question.endswith("?")
    found = {e.command for e in catalog.entries() if e.matches(["illness"])}
    assert "coach analysis illness-watch" in found


@pytest.mark.db
def test_hrv(env, data) -> None:
    r = as_json("hrv", "--end", D.isoformat(), "--days", "14", "--plot")
    assert r["latest"]["hrv_ms"] == 45 and r["latest"]["verdict"] == "low"
    assert set(r) >= {"latest", "rolling7", "baseline", "streaks", "recovery", "nights"}
    assert len(r["nights"]) == 14 and Path(r["plot"]).is_file()
    assert all(not k.startswith("_") for k in r["nights"][0])
    race = next(e for e in r["recovery"] if e["race"])
    assert race["date"] == (D - timedelta(days=9)).isoformat()
    text = run("hrv", "--end", D.isoformat(), "--days", "14").output
    assert f"the night to {D}: 45 ms, below Garmin's range 50-70" in text
    assert "race Sample Half" in text and "7-night mean" in text
    missing = run("hrv", "--end", (D + timedelta(days=1)).isoformat()).output
    assert f"no HRV yet (latest night with HRV: {D})" in missing


@pytest.mark.db
def test_rhr(env, data) -> None:
    # D lies ahead of the real clock: its resting heart rate is provisional
    r = as_json("rhr", "--end", D.isoformat(), "--days", "7", "--plot")
    assert r["latest"]["resting_hr"] == 56 and r["latest"]["provisional"] is True
    assert r["provisional_resting_hr"] == [D.isoformat()] and Path(r["plot"]).is_file()
    text = run("rhr", "--end", D.isoformat(), "--days", "7").output
    assert "56 bpm (provisional" in text and " 56* " in text and "* provisional" in text


@pytest.mark.db
def test_sleep(env, data) -> None:
    r = as_json("sleep", "--end", D.isoformat(), "--days", "14")
    assert r["latest"]["sleep_s"] == 300 * 60 and r["summary"]["nights"] == 14
    assert r["debt"]["last7"]["debt_s"] == 7200 and r["timing"]["nights"] == 14
    text = run("sleep", "--end", D.isoformat(), "--days", "14").output
    assert "sleep balance against your median of 7:00 h" in text
    assert "last 7 nights debt 2:00 h (7 nights)" in text and "social jet lag 6 min" in text


@pytest.mark.db
def test_readiness(env, data) -> None:
    r = as_json("readiness", "--date", D.isoformat())
    assert r["garmin_readiness"] is None and "hrv low" in r["deviations"]
    assert set(r["components"]) == {
        "hrv",
        "resting_hr",
        "sleep",
        "acute_load",
        "days_since_hard",
    }
    text = run("readiness", "--date", D.isoformat()).output
    assert f"HRV: 45 ms the night to {D}" in text and "(provisional, can still change)" in text
    assert "days since hard: 2" in text
    assert text.rstrip().endswith(f"Garmin training readiness: none stored for {D}")
    assert "load 150 (top decile)" in text
    later = run("readiness", "--date", (D + timedelta(days=1)).isoformat()).output
    assert f"not synced yet (latest synced night: {D})" in later


@pytest.mark.db
def test_readiness_with_garmins_own(env, data) -> None:
    from tests import garmin_synth as gs

    conn = data
    for day in before(D, 60):
        gs.put(conn, "training_readiness", day.isoformat(),
               [gs.readiness_record(day, 50 + day.toordinal() % 11)], day=day)  # fmt: skip
    today = [
        gs.readiness_record(D, 62, sleep_pct=82, recovery_pct=35, hrv_pct=55, acwr_pct=95,
                            sleep_history_pct=70, stress_history_pct=88),
        gs.readiness_record(D, 40, context="AFTER_POST_EXERCISE_RESET", hour=13),
    ]  # fmt: skip
    gs.put(conn, "training_readiness", D.isoformat(), today, day=D)
    g = as_json("readiness", "--date", D.isoformat())["garmin_readiness"]
    assert (g["score"], g["level"], g["context"]) == (62, "MODERATE", "AFTER_WAKEUP_RESET")
    assert [f["factor"] for f in g["factors"]][:2] == ["recovery_time", "hrv"]
    assert g["factors"][0] == {"factor": "recovery_time", "pct": 35, "feedback": "POOR"}
    assert g["baseline_days"] == 60 and g["median_60"] == 55 and g["diff"] == 7
    assert g["own_history"]["n"] == 60 and g["source"].startswith("Garmin's own estimate")
    text = run("readiness", "--date", D.isoformat()).output
    line = text.rstrip().splitlines()[-1]
    assert line == (
        "Garmin training readiness (Garmin's own estimate): 62 moderate, listen to your body ·"
        " factors, lowest first: recovery time 35 % poor, HRV 55 % moderate, sleep history 70 %"
        " good, sleep 82 % good, stress history 88 % very good, acute load 95 % very good ·"
        " your 60-day median 55.0 (60 days): +7.0"
    )
    # The components do not change with Garmin's numbers.
    assert "hrv low" in as_json("readiness", "--date", D.isoformat())["deviations"]


@pytest.mark.db
def test_illness_watch(env, data) -> None:
    r = as_json("illness-watch", "--end", D.isoformat(), "--days", "3")
    assert r["components"] == ["resting_hr", "hrv", "resp_rate"]
    assert r["matches"] == [] and r["latest"]["fired"] == ["hrv"]
    text = run("illness-watch", "--end", D.isoformat(), "--days", "3").output
    assert "a training signal, not a diagnosis" in text
    assert "matches: none" in text and f"one signal: 1 day: {D} (HRV z -" in text


@pytest.mark.db
def test_wellness_date_range(env, data) -> None:
    by_days = as_json("wellness", "--days", "7", "--end", D.isoformat())
    by_range = as_json(
        "wellness", "--since", (D - timedelta(days=6)).isoformat(), "--until", D.isoformat()
    )
    assert by_range == by_days
    assert as_json("wellness", "--until", D.isoformat())["days"] == 28


@pytest.mark.parametrize(
    "args",
    [
        ("wellness", "--since", "2030-03-01", "--days", "3"),
        ("wellness", "--end", "2030-03-01", "--until", "2030-03-02"),
        ("wellness", "--since", "2030-03-05", "--until", "2030-03-01"),
        ("hrv", "--days", "0"),
        ("sleep", "--end", "yesterday"),
        ("readiness", "--date", "2030-02-30"),
    ],
)
def test_bad_options_exit_2(args) -> None:
    result = run(*args, "--json")
    assert result.exit_code == 2, result.output
    assert "error" in json.loads(result.output)


def test_hours_and_minutes() -> None:
    from thresy.analysis.commands import recovery as cmd

    assert cmd._hours(27000) == "7:30 h" and cmd._hours(2700) == "0:45 h"
    assert cmd._hours(None) == "-" and cmd._clock_hm(-5400) == "-1:30"
    assert cmd._clock_hm(-10) == "0:00"


def test_sleep_debt_in_words() -> None:
    from thresy.analysis.commands import recovery as cmd

    assert cmd._debt(4800) == "debt 1:20 h" and cmd._debt(-21840) == "surplus 6:04 h"
    assert cmd._debt(-60) == "surplus 0:01 h" and cmd._debt(-20) == "even"
    assert cmd._debt(0) == "even" and cmd._debt(None) == "-"


@pytest.mark.parametrize(
    ("value", "digits", "shown"),
    [
        (-0.0, 1, "0.0"),
        (-0.04, 1, "0.0"),
        (0.04, 1, "0.0"),
        (0.0, 0, "0"),
        (-0.4, 0, "0"),
        (0.42, 1, "+0.4"),
        (-1.26, 1, "-1.3"),
        (3.0, 0, "+3"),
        (None, 1, "-"),
    ],
)
def test_signed_never_prints_a_negative_zero(value, digits, shown) -> None:
    from thresy.analysis.commands import recovery as cmd

    assert cmd._signed(value, digits) == shown


def test_one_signal_lists_only_the_newest_days() -> None:
    from thresy.analysis.commands import recovery as cmd

    def day(k: int) -> dict:
        return {"wake_date": D - timedelta(days=k)}

    def describe(d: dict) -> str:
        return "x"

    assert cmd._one_signal([], D, describe) == ("", [])
    few = [day(20), day(3)]
    assert cmd._one_signal(few, D, describe)[0] == (
        f"one signal: 2 days, latest: {D - timedelta(days=3)} (x) (every day in --json)"
    )
    many = [day(k) for k in range(300, -1, -5)]  # every fifth day up to D: 61 days
    line, shown = cmd._one_signal(many, D, describe)
    assert [d["wake_date"] for d in shown] == [D - timedelta(days=k) for k in (10, 5, 0)]
    assert line.startswith("one signal: 61 days, latest: ") and line.count("(x)") == 3
    dense = [day(k) for k in range(30, -1, -1)]
    assert [d["wake_date"] for d in cmd._one_signal(dense, D, describe)[1]] == [
        D - timedelta(days=k) for k in (4, 3, 2, 1, 0)
    ]
    old = [day(40), day(30)]
    assert cmd._one_signal(old, D, describe) == (
        f"one signal: 2 days, none in the last 14 days (latest {D - timedelta(days=30)};"
        " every day in --json)",
        [],
    )
    line, shown = cmd._one_signal([day(2)], D, describe)
    assert line == f"one signal: 1 day: {D - timedelta(days=2)} (x)" and len(shown) == 1
