"""coach athlete log add|show|delete through the CLI (database)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.analysis import lifestyle_synth as synth
from tests.tools.test_send import coach
from thresy.analysis import lifestyle as ls

pytestmark = pytest.mark.db

TODAY = datetime.now(UTC).date()  # the CLI's today (COACH_TZ=UTC)


@pytest.fixture
def env(test_db, tmp_path, monkeypatch) -> dict[str, str]:
    monkeypatch.chdir(tmp_path)  # no .env file
    return {
        "COACH_DATABASE_URL": test_db.agent_url,
        "COACH_TZ": "UTC",
        "COACH_LIFESTYLE_TRACKING": "true",
    }


def run(args: list[str], env: dict[str, str], code: int = 0) -> Any:
    result = coach([*args, "--json"], env)
    assert result.exit_code == code, result.output
    return json.loads(result.output)


def test_every_log_command_says_tracking_is_off(conn, env) -> None:
    off = {**env, "COACH_LIFESTYLE_TRACKING": "false"}
    for args in (
        ["athlete", "log", "add", "alcohol", "--amount", "2"],
        ["athlete", "log", "show"],
        ["athlete", "log", "delete", "1"],
    ):
        data = run(args, off)
        assert data == {"enabled": False, "note": ls.OFF_NOTE}, args
        text = coach(args, off)
        assert text.exit_code == 0 and "lifestyle tracking is off" in text.output
    assert conn.execute("SELECT count(*) AS n FROM lifestyle_log").fetchone()["n"] == 0


def test_the_agent_adds_shows_and_deletes_entries(conn, env) -> None:
    yesterday = TODAY - timedelta(days=1)
    stored = run(["athlete", "log", "add", "alcohol", "--amount", "3", "--time", "21:30"], env)
    entry = stored["entry"]
    assert stored["stored"] is True and entry["date"] == yesterday.isoformat()
    assert entry["wake_date"] == TODAY.isoformat() and entry["unit"] == "standard drinks"
    assert entry["amount"] == 3 and entry["time_local"] == "21:30" and entry["source"] == "manual"
    again = coach(["athlete", "log", "add", "alcohol", "--date", "yesterday"], env)
    assert again.exit_code == 0
    assert f"already stored: #{entry['id']}" in again.output and "delete #" in again.output
    run(["athlete", "log", "add", "other", "--date", "today", "--note", "a late call"], env)
    synth.put_garmin(
        conn, yesterday, synth.behaviour(synth.LATE_MEALS), synth.behaviour(synth.ILLNESS)
    )

    shown = run(["athlete", "log", "show", "--days", "3"], env)
    assert [(e["kind"], e["source"]) for e in shown["entries"]] == [
        ("alcohol", "manual"),
        ("late_meal", "garmin"),
        ("other", "manual"),
    ]
    assert [g["name"] for g in shown["garmin_other"]] == ["Illness"]
    text = coach(["athlete", "log", "show"], env).output
    assert f"#{entry['id']:<5} {yesterday}  alcohol (3 standard drinks, 21:30)" in text
    assert f"garmin {yesterday}  late_meal (in Garmin)" in text
    assert f"{yesterday}  Illness" in text

    deleted = run(["athlete", "log", "delete", str(entry["id"])], env)
    assert deleted["deleted"]["kind"] == "alcohol"
    kinds = [e["kind"] for e in run(["athlete", "log", "show"], env)["entries"]]
    assert kinds == ["late_meal", "other"]


def test_bad_input_is_refused(conn, env) -> None:
    for args, code, message in [
        (["add", "wine"], 2, "unknown kind"),
        (["add", "late_meal", "--amount", "2"], 2, "takes no amount"),
        (["add", "alcohol", "--amount", "80"], 2, "looks like a mistake"),
        (["add", "other"], 2, "needs a --note"),
        (["add", "stress", "--time", "late"], 2, "not a time of day"),
        (["add", "stress", "--date", "tomorrow"], 2, "lies in the future"),
        (["add", "stress", "--date", "someday"], 1, "not a date"),
        (["delete", "12345"], 1, "no lifestyle log entry #12345"),
    ]:
        data = run(["athlete", "log", *args], env, code)
        assert message in data["error"], args
    assert conn.execute("SELECT count(*) AS n FROM lifestyle_log").fetchone()["n"] == 0


def test_the_read_only_role_may_not_write(conn, test_db, env) -> None:
    ro = {**env, "COACH_DATABASE_URL": test_db.ro_url}
    data = run(["athlete", "log", "add", "stress"], ro, 1)
    assert "may not change the lifestyle log" in data["error"]
    assert run(["athlete", "log", "show"], ro)["entries"] == []
