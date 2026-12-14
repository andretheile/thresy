"""coach manual add|list|change|delete: validation, storage, links to the plan, the role."""

from __future__ import annotations

import json
from datetime import date, time, timedelta

import pytest

from tests import synthetic
from tests.tools.test_send import coach
from thresy import store
from thresy.tools import manual
from thresy.tools.dates import local_today

TODAY = date(2030, 3, 6)  # a Wednesday


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("90min", 5400), ("90 min", 5400), ("90m", 5400), ("45", 2700), ("1:30", 5400),
        ("1:30:15", 5415), ("0:45", 2700), ("1h30", 5400), ("1h", 3600), ("1.5h", 5400),
        ("1,5h", 5400), ("2 hours", 7200), ("12.5", 750),
    ],
)  # fmt: skip
def test_durations(text: str, seconds: int) -> None:
    assert manual.parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "abc", "0", "0:00", "25h", "1h75", "-5", "1:3", "90s"])
def test_bad_durations(text: str) -> None:
    with pytest.raises(manual.ManualError):
        manual.parse_duration(text)


def test_sport_rpe_time_kind_and_day() -> None:
    assert manual.check_sport(" Climb ") == "climb"
    with pytest.raises(manual.ManualError, match=r"bouldering is climb: give climb and --kind"):
        manual.check_sport("bouldering")
    with pytest.raises(manual.ManualError, match="gym is strength"):
        manual.check_sport("gym")
    with pytest.raises(manual.ManualError, match="unknown sport 'chess'; use one of run"):
        manual.check_sport("chess")
    assert [manual.check_rpe(v) for v in (None, "1", 10, " 7 ")] == [None, 1, 10, 7]
    for bad in ("0", "11", "7.5", "hard"):
        with pytest.raises(manual.ManualError):
            manual.check_rpe(bad)
    assert manual.parse_time("18:30") == time(18, 30) and manual.parse_time("7.05") == time(7, 5)
    with pytest.raises(manual.ManualError):
        manual.parse_time("25:00")
    assert manual.check_kind("  Spin   Class ") == "spin class" and manual.check_kind(" ") is None
    with pytest.raises(manual.ManualError):
        manual.check_kind("x" * 61)
    assert manual.parse_distance("12") == 12000 and manual.parse_distance("800m") == 800
    assert manual.parse_log_day("today", TODAY) == TODAY
    assert manual.parse_log_day("yesterday", TODAY) == TODAY - timedelta(days=1)
    assert manual.parse_log_day("wed", TODAY) == TODAY  # today included
    assert manual.parse_log_day("mon", TODAY) == TODAY - timedelta(days=2)  # the last one
    assert manual.parse_log_day("thu", TODAY) == TODAY - timedelta(days=6)
    assert manual.parse_log_day("2030-03-01", TODAY) == date(2030, 3, 1)
    with pytest.raises(manual.ManualError, match="lies in the future"):
        manual.parse_log_day("tomorrow", TODAY)
    with pytest.raises(manual.ManualError, match="not a date"):
        manual.parse_log_day("someday", TODAY)


@pytest.fixture
def env(test_db, tmp_path, monkeypatch) -> dict[str, str]:
    monkeypatch.chdir(tmp_path)  # no .env file
    return {"COACH_DATABASE_URL": test_db.agent_url, "COACH_TZ": "UTC"}


def run(env: dict[str, str], *args: str) -> dict:
    result = coach(["manual", *args, "--json"], env)
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


@pytest.mark.db
def test_add_list_change_delete_as_the_agent(env, conn) -> None:
    today = local_today()
    yesterday = today - timedelta(days=1)
    added = run(env, "add", "climb", "90min", "--kind", "Bouldering", "--rpe", "8",
                "--time", "18:00", "--note", "felt strong")  # fmt: skip
    s = added["session"]
    assert added["stored"] is True and added["garmin_same_day"] == [] and added["planned"] == []
    assert (s["date"], s["start_time"], s["sport"], s["kind"]) == (
        today.isoformat(), "18:00", "climb", "bouldering",
    )  # fmt: skip
    assert (s["duration_s"], s["rpe"], s["srpe_load"], s["hard"]) == (5400, 8, 720.0, True)
    assert s["start_local"] == f"{today.isoformat()}T18:00:00" and s["workout_ids"] == []
    again = run(env, "add", "climb", "1:30", "--kind", "bouldering", "--time", "18:00")
    assert again["stored"] is False and again["session"]["id"] == s["id"]

    store.upsert_activity(
        conn,
        synthetic.activity(
            77, type_key="strength_training", start_local=f"{yesterday} 07:00:00",
            start_gmt=f"{yesterday} 07:00:00",
        ),
        source="test",
    )  # fmt: skip
    conn.execute(
        "INSERT INTO planned_workouts (date, title, kind) VALUES (%s, 'Gym', 'strength')",
        (yesterday,),
    )
    gym = coach(["manual", "add", "strength", "45", "--date", "yesterday", "--kind", "gym"], env)
    assert gym.exit_code == 0, gym.output
    assert "stored: #2 " in gym.output and "45:00 · no RPE" in gym.output
    assert "note: Garmin has strength that day (77 strength_training at 07:00" in gym.output
    assert "coach plan done 1 --manual 2" in gym.output

    listed = run(env, "list", "--days", "7")
    assert [x["id"] for x in listed["sessions"]] == [2, 1]  # oldest first
    assert listed["totals"] == {
        "sessions": 2, "time_s": 8100, "srpe_load": 720, "without_rpe": 1, "hard": 1,
        "hard_rpe": 7,
    }  # fmt: skip
    text = coach(["manual", "list"], env).output
    assert "#1 " in text and "climb, bouldering · 1:30:00 · RPE 8 (hard) · sRPE 720" in text
    assert "felt strong" in text and "total: 2 · 2:15:00 · sRPE 720 (1 without RPE)" in text

    changed = run(env, "change", "1", "--rpe", "6", "--note", "none", "--duration", "75")
    assert (changed["rpe"], changed["note"], changed["duration_s"], changed["hard"]) == (
        6, None, 4500, False,
    )  # fmt: skip
    done = coach(["plan", "done", "1", "--manual", "2"], env)
    assert done.exit_code == 0, done.output
    assert "logged session #2" in done.output
    assert run(env, "list")["sessions"][0]["workout_ids"] == [1]
    gone = run(env, "delete", "2")
    assert gone["unlinked_workouts"] == [1] and gone["deleted"]["id"] == 2
    row = conn.execute("SELECT status, manual_id FROM planned_workouts WHERE id = 1").fetchone()
    assert row == {"status": "done", "manual_id": None}
    assert [x["id"] for x in run(env, "list")["sessions"]] == [1]


@pytest.mark.db
@pytest.mark.parametrize(
    "args",
    [
        ["add", "bouldering", "90min"],
        ["add", "climb", "abc"],
        ["add", "climb", "25h"],
        ["add", "climb", "60", "--rpe", "11"],
        ["add", "climb", "60", "--date", "tomorrow"],
        ["add", "climb", "60", "--time", "7pm"],
        ["add", "ride", "60", "--distance", "far"],
        ["change", "1", "--rpe", "0"],
        ["change", "1", "--sport", "chess"],
    ],
)
def test_invalid_input_exits_2(env, args) -> None:
    result = coach(["manual", *args, "--json"], env)
    assert result.exit_code == 2, result.output
    assert "error" in json.loads(result.output)


@pytest.mark.db
def test_unknown_ids_and_empty_changes(env, conn) -> None:
    for args in (["change", "9", "--rpe", "5"], ["delete", "9"]):
        result = coach(["manual", *args], env)
        assert result.exit_code == 1 and "no logged session #9" in result.output
    run(env, "add", "mobility", "30", "--kind", "yoga")
    result = coach(["manual", "change", "1"], env)
    assert result.exit_code == 1 and "nothing to change" in result.output
    listed = coach(["manual", "list"], env).output
    assert "logged sessions" in listed and "total: 1 · 30:00 · no RPE · hard" in listed
    assert run(env, "list")["totals"]["srpe_load"] is None  # nothing rated: not 0


@pytest.mark.db
def test_the_read_only_role_may_not_write(test_db, tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    env = {"COACH_DATABASE_URL": test_db.ro_url, "COACH_TZ": "UTC"}
    result = coach(["manual", "add", "climb", "60"], env)
    assert result.exit_code == 1 and "may not change the logged sessions" in result.output
