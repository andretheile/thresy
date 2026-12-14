"""coach athlete cycle log|show|delete and coach analysis cycle, through the CLI (database)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.analysis import cycle_synth as cs
from tests.tools.test_send import coach
from thresy.analysis import cycle as cy

pytestmark = pytest.mark.db

TODAY = datetime.now(UTC).date()  # the CLI's today (COACH_TZ=UTC)


@pytest.fixture
def env(test_db, tmp_path, monkeypatch) -> dict[str, str]:
    monkeypatch.chdir(tmp_path)  # no .env file
    return {
        "COACH_DATABASE_URL": test_db.agent_url,
        "COACH_TZ": "UTC",
        "COACH_CYCLE_TRACKING": "true",
    }


def run(args: list[str], env: dict[str, str], code: int = 0) -> Any:
    result = coach([*args, "--json"], env)
    assert result.exit_code == code, result.output
    return json.loads(result.output)


def test_every_cycle_command_says_tracking_is_off(conn, env) -> None:
    off = {**env, "COACH_CYCLE_TRACKING": "false"}
    for args in (
        ["athlete", "cycle", "log", "yesterday"],
        ["athlete", "cycle", "show"],
        ["athlete", "cycle", "delete", "1"],
    ):
        data = run(args, off)
        assert data["enabled"] is False and "COACH_CYCLE_TRACKING" in data["note"], args
        text = coach(args, off)
        assert text.exit_code == 0 and "cycle tracking is off" in text.output
    assert conn.execute("SELECT count(*) AS n FROM cycle_log").fetchone()["n"] == 0


def test_the_agent_logs_shows_and_deletes_entries(conn, env) -> None:
    yesterday = TODAY - timedelta(days=1)
    stored = run(["athlete", "cycle", "log", "yesterday", "--note", "said so in chat"], env)
    assert stored["stored"] is True and stored["entry"]["date"] == yesterday.isoformat()
    assert stored["entry"]["kind"] == "period_start"
    again = run(["athlete", "cycle", "log", yesterday.isoformat()], env)
    assert again["stored"] is False and again["entry"]["id"] == stored["entry"]["id"]
    run(["athlete", "cycle", "log", "today", "--kind", "period-end"], env)
    # A Garmin start 30 days earlier, from a stored day view.
    garmin_start = TODAY - timedelta(days=31)
    cs.put_view(conn, garmin_start, cs.day_view(garmin_start, garmin_start, phase=1))

    shown = run(["athlete", "cycle", "show"], env)
    assert [e["kind"] for e in shown["entries"]] == ["period_start", "period_end"]
    assert [(s["date"], s["source"], s["period_days"]) for s in shown["starts"]] == [
        (garmin_start.isoformat(), "garmin", 5),
        (yesterday.isoformat(), "manual", 2),
    ]
    text = coach(["athlete", "cycle", "show"], env)
    assert f"{yesterday}  manual #{stored['entry']['id']}, period 2 d" in text.output

    deleted = run(["athlete", "cycle", "delete", str(stored["entry"]["id"])], env)
    assert deleted["deleted"]["date"] == yesterday.isoformat()
    assert [e["kind"] for e in run(["athlete", "cycle", "show"], env)["entries"]] == ["period_end"]


def test_bad_input_is_refused(conn, env) -> None:
    for args, code, message in [
        (["log", "yesterday", "--kind", "spotting"], 2, "unknown kind"),
        (["log", "tomorrow"], 2, "lies in the future"),
        (["log", "someday"], 1, "not a date"),
        (["delete", "12345"], 1, "no cycle log entry #12345"),
    ]:
        data = run(["athlete", "cycle", *args], env, code)
        assert message in data["error"], args


def test_the_read_only_role_may_not_write(conn, test_db, env) -> None:
    ro = {**env, "COACH_DATABASE_URL": test_db.ro_url}
    data = run(["athlete", "cycle", "log", "yesterday"], ro, 1)
    assert "may not change the cycle log" in data["error"]
    assert run(["athlete", "cycle", "show"], ro)["entries"] == []


def test_analysis_cycle(conn, env) -> None:
    off = run(["analysis", "cycle"], {**env, "COACH_CYCLE_TRACKING": "false"})
    assert off == {"enabled": False, "note": cy.OFF_NOTE}
    cs.athlete(conn)
    data = run(["analysis", "cycle", "--date", cs.D.isoformat()], env)
    assert data["enabled"] is True and data["now"]["phase"] == "luteal"
    assert "_raw" not in json.dumps(data)  # private keys stay out of JSON
    assert data["pattern"]["phases"]["luteal"]["hrv_pct"]["n_cycles"] == 4
    text = coach(["analysis", "cycle", "--date", cs.D.isoformat()], env)
    assert text.exit_code == 0, text.output
    lines = text.output.splitlines()
    assert lines[0].startswith(f"cycle {cs.D}: day 22, luteal, estimated from your median cycle")
    assert "cycles (last 4): 28, 28, 28, 28 days" in text.output
    assert "your pattern by phase" in text.output and "skin °C" in text.output
    assert "worth raising" not in text.output


def test_analysis_cycle_with_cycles_but_no_nights(conn, env) -> None:
    # Four logged starts (3 complete cycles) and no wellness data at all.
    for k in range(4):
        cs.log(conn, cs.D - timedelta(days=21 + 28 * (3 - k)))
    args = ["analysis", "cycle", "--date", cs.D.isoformat()]
    pattern = run(args, env)["pattern"]
    assert pattern["available"] is False and pattern["phases"] is None
    assert pattern["min_cycles"] == 3 and pattern["complete_cycles"] == 3
    assert pattern["n_cycles"] == 0 and pattern["needed"] == 3
    text = coach(args, env)
    assert text.exit_code == 0, text.output
    assert (
        "your pattern by phase: needs 3 complete cycles with nightly data;"
        " 3 cycles, 0 with data (3 more needed)"
    ) in text.output
    # Nights from 69 days before today: a baseline (14 nights) from day -55 on, so only the
    # last complete cycle (days -49 to -22) has enough nights against it.
    cs.put_nights(conn, cs.D - timedelta(days=69), cs.D, cs.regular_starts(8))
    pattern = run(args, env)["pattern"]
    assert pattern["complete_cycles"] == 3 and pattern["n_cycles"] == 1
    assert pattern["needed"] == 2
    assert "3 cycles, 1 with data (2 more needed)" in coach(args, env).output
