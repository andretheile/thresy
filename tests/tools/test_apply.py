"""``coach apply``: each change at most once, only the allowed commands, one bad entry alone."""

from __future__ import annotations

import inspect
import json
import shlex
import sys
import time
import typing
from datetime import timedelta
from typing import Any

import psycopg
import pytest
import typer

from tests.tools.test_send import coach
from thresy import db, logs
from thresy.cli import get_app
from thresy.sync.poller import holding_lock
from thresy.tools import apply, apply_list
from thresy.tools.dates import local_today

pytestmark = pytest.mark.db

SESSION = ["manual", "add", "strength", "30min"]


@pytest.fixture
def env(test_db, conn, tmp_path, monkeypatch) -> dict[str, str]:
    """As the agent's role: it may run what it applies, on a server with the three roles."""
    monkeypatch.chdir(tmp_path)  # no .env file
    return {"COACH_DATABASE_URL": test_db.agent_url, "COACH_TZ": "UTC"}


def change(change_id: Any, *words: Any) -> dict[str, Any]:
    return {"id": change_id, "do": list(words)}


def run(env, *changes: Any, args: tuple[str, ...] = (), code: int = 0) -> dict[str, Any]:
    result = coach(["apply", "--json", *args], env, input=json.dumps({"changes": list(changes)}))
    assert result.exit_code == code, result.output
    assert result.stderr == ""
    data = json.loads(result.stdout)
    assert set(data) == {"results", "error"}
    return data


def statuses(data: dict[str, Any]) -> list[str]:
    return [r["status"] for r in data["results"]]


def rows(conn) -> list[dict[str, Any]]:
    return conn.execute("SELECT * FROM applied_changes ORDER BY started_at, id").fetchall()


def count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


# At most once --------------------------------------------------------------------------------


def test_a_change_is_applied_once_and_its_outcome_kept(env, conn) -> None:
    wish = change("c-1", "manual", "add", "climb", "90min", "--kind", "bouldering")
    first = run(env, wish)["results"][0]
    assert (first["id"], first["status"], first["exit_code"]) == ("c-1", "done", 0)
    assert "outcome" not in first and "bouldering" in first["output"]

    again = run(env, wish)["results"][0]
    assert again == {**first, "status": "already", "outcome": "done"}
    assert count(conn, "manual_sessions") == 1

    (row,) = rows(conn)
    assert row["command"] == wish["do"] and row["status"] == "done" and row["exit_code"] == 0
    assert row["output"] == first["output"] and row["finished_at"] >= row["started_at"]


def test_an_id_twice_in_one_list_runs_once(env, conn) -> None:
    data = run(env, change("c-1", *SESSION), change("c-1", "coach", *SESSION))
    assert statuses(data) == ["done", "already"]  # a leading "coach" makes no difference
    assert count(conn, "manual_sessions") == 1


def test_a_failed_change_is_not_tried_again(env, conn) -> None:
    wish = change("c-1", "plan", "done", "4711")
    first = run(env, wish)["results"][0]
    assert first["status"] == "failed" and first["exit_code"] == 1
    assert first["output"].startswith("error: ") and "4711" in first["output"]
    again = run(env, wish)["results"][0]
    assert again == {**first, "status": "already", "outcome": "failed"}


def test_a_usage_error_is_a_failure_with_the_commands_own_message(env, conn) -> None:
    data = run(
        env,
        change("a", "manual", "add"),
        change("b", *SESSION, "--nonsense"),
        change("c", *SESSION, "--rpe", "many"),
    )
    assert statuses(data) == ["failed"] * 3
    assert [r["exit_code"] for r in data["results"]] == [2, 2, 2]
    said = [r["output"] for r in data["results"]]
    assert "Missing argument" in said[0] and "--nonsense" in said[1] and "--rpe" in said[2]
    assert count(conn, "manual_sessions") == 0


def test_an_id_for_another_command_is_refused(env, conn) -> None:
    run(env, change("c-1", *SESSION))
    (result,) = run(env, change("c-1", "manual", "add", "strength", "45min"))["results"]
    assert result["status"] == "refused" and "different command" in result["output"]
    assert count(conn, "manual_sessions") == 1
    assert rows(conn)[0]["command"] == SESSION


def test_running_is_committed_before_the_command_starts(env, conn, monkeypatch) -> None:
    seen = []
    real = apply.run_command

    def spy(wish):
        seen.extend(rows(conn))  # another connection: it sees only what is committed
        return real(wish)

    monkeypatch.setattr(apply, "run_command", spy)
    run(env, change("c-1", *SESSION))
    assert [(r["id"], r["status"], r["finished_at"]) for r in seen] == [("c-1", "running", None)]


def test_a_change_from_a_dead_call_is_unknown_and_never_run(env, conn, monkeypatch) -> None:
    def die(wish):
        raise KeyboardInterrupt

    wish = change("c-1", *SESSION)
    with monkeypatch.context() as m:
        m.setattr(apply, "run_command", die)
        result = coach(["apply", "--json"], env, input=json.dumps({"changes": [wish]}))
        assert result.exit_code != 0
    for _ in range(2):
        data = run(env, wish, change("c-2", *SESSION))
        assert data["results"][0]["status"] == "unknown"
        assert data["results"][0]["exit_code"] is None
        assert "may have taken effect" in data["results"][0]["output"]
    assert count(conn, "manual_sessions") == 1  # c-2, once
    assert [r["status"] for r in rows(conn)] == ["running", "done"]


def test_a_connection_lost_while_the_command_ran_is_unknown(env, conn, monkeypatch) -> None:
    from thresy.tools import manual

    def cut(conn_, *args, **kwargs):
        pid = conn_.info.backend_pid
        conn.execute("SELECT pg_terminate_backend(%s)", (pid,))
        conn_.execute("SELECT 1")

    # the test's own connection belongs to the same role as the command's
    env = {**env, "COACH_DATABASE_URL": make_app_url(conn, env)}
    with monkeypatch.context() as m:
        m.setattr(manual, "add", cut)
        data = run(env, change("c-1", *SESSION), change("c-2", "plan", "skip", "1"))
    assert statuses(data) == ["unknown", "failed"]
    assert statuses(run(env, change("c-1", *SESSION))) == ["unknown"]


def make_app_url(conn, env) -> str:
    from psycopg.conninfo import make_conninfo

    return make_conninfo(
        env["COACH_DATABASE_URL"], user=conn.info.user, password=conn.info.password
    )


def test_an_unreachable_database_is_no_outcome(env, conn, monkeypatch) -> None:
    """The command's own connection fails: nothing ran, so the id stays free."""
    wishes = [change("c-1", *SESSION), change("c-2", *SESSION)]
    real, calls = db.connect, []

    def connect(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise db.ConnectionFailed("connection refused")
        return real(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(db, "connect", connect)
        data = run(env, *wishes, code=1)
    assert statuses(data) == ["waiting", "waiting"]
    assert data["error"] == "database error: connection refused"
    assert rows(conn) == []
    assert statuses(run(env, *wishes)) == ["done", "done"]


def test_no_database_at_all(env) -> None:
    url = "postgresql://someone:hunter2hunter2@127.0.0.1:1/nowhere"
    data = run({"COACH_DATABASE_URL": url}, change("c-1", *SESSION), change("c-2", "db"), code=1)
    assert statuses(data) == ["waiting", "refused"]
    assert data["error"].startswith("database error: ") and "hunter2" not in data["error"]


def test_no_database_configured(monkeypatch) -> None:
    for name in ("PGHOST", "PGSERVICE"):
        monkeypatch.delenv(name, raising=False)
    data = run({"COACH_NO_DOTENV": "1"}, change("c-1", *SESSION), code=1)
    assert data["results"] == [] and "PGHOST" in data["error"]


def test_an_outcome_that_cannot_be_recorded_is_still_reported(env, conn, monkeypatch) -> None:
    def broken(conn_, result):
        raise psycopg.OperationalError("the connection is lost")

    with monkeypatch.context() as m:
        m.setattr(apply, "_record", broken)
        data = run(env, change("c-1", *SESSION), change("c-2", *SESSION), code=1)
    assert statuses(data) == ["done", "waiting"]
    assert statuses(run(env, change("c-1", *SESSION))) == ["unknown"]


def test_a_missing_table_says_what_to_do(env, fresh_db) -> None:
    data = run({"COACH_DATABASE_URL": fresh_db.app_url}, change("c-1", *SESSION), code=1)
    assert data["error"] == "the table applied_changes is missing: run coach db migrate"
    assert statuses(data) == ["waiting"]


def test_a_role_that_may_only_read(env, test_db) -> None:
    data = run({**env, "COACH_DATABASE_URL": test_db.ro_url}, change("c-1", *SESSION), code=1)
    assert "may only read" in data["error"] and statuses(data) == ["waiting"]


# Which commands ------------------------------------------------------------------------------

NOT_APPLIED = {
    "analysis", "apply", "backup", "bridge", "chat", "db", "import", "route", "runner", "schema",
    "send", "sql", "sync", "weather", "web", "workspace",
    "athlete cycle show", "athlete log show", "athlete thresholds history",
    "athlete thresholds show", "hangboard board", "hangboard boards", "hangboard grips",
    "hangboard list", "hangboard my-board list", "manual list", "plan show", "races list",
    "races show",
}  # fmt: skip
"""Everything else: a new command belongs here or in ALLOWED, and somebody has to decide which."""


def leaves(command: Any, path: tuple[str, ...] = ()) -> dict[tuple[str, ...], Any]:
    children = getattr(command, "commands", None)
    if children is None:
        return {path: command}
    return {p: c for name, sub in children.items() for p, c in leaves(sub, (*path, name)).items()}


def tree() -> dict[tuple[str, ...], Any]:
    return leaves(typer.main.get_command(get_app()))


def test_every_command_is_either_applied_or_refused_on_purpose() -> None:
    paths = set(tree())
    assert paths >= apply_list.ALLOWED
    undecided = {
        " ".join(p)
        for p in paths - apply_list.ALLOWED
        if not any(" ".join(p[:n]) in NOT_APPLIED for n in range(1, len(p) + 1))
    }
    assert undecided == set()


def takes_a_file(command: Any) -> bool:
    hints = typing.get_type_hints(inspect.unwrap(command.callback))
    names = {word for param in command.params for word in param.name.split("_")}
    return any("Path" in repr(h) or "File" in repr(h) for h in hints.values()) or bool(
        names & {"file", "path", "dir", "plot", "input"}
    )


def test_no_applied_command_takes_a_file() -> None:
    """One that does must refuse the option here before it may join ALLOWED."""
    commands = tree()
    assert takes_a_file(commands["send", "photo"]) and takes_a_file(commands["route", "plan"])
    assert [path for path in apply_list.ALLOWED if takes_a_file(commands[path])] == []


@pytest.mark.parametrize(
    "words",
    [
        ["db", "migrate"],
        ["sync", "once"],
        ["sync", "login", "--code", "1"],
        ["sql", "SELECT 1"],
        ["send", "text", "hello"],
        ["route", "plan", "--start", "1,1", "--distance", "5"],
        ["analysis", "day"],
        ["analysis", "segments", "import"],
        ["import", "legacy"],
        ["backup", "run"],
        ["bridge", "run"],
        ["workspace", "init"],
        ["runner", "run", "hello"],
        ["web", "run"],
        ["apply"],
        ["plan", "show"],
        ["hangboard", "list"],
        ["hangboard", "my-board", "list"],
        ["--verbose", "manual", "add", "strength", "30min"],
        ["manual"],
        ["manual add", "strength", "30min"],
        ["MANUAL", "ADD", "strength", "30min"],
        ["coach", "coach", "manual", "add", "strength", "30min"],
        ["manual", "--help"],
        ["manual", "add", "--help"],
        ["/bin/sh", "-c", "true"],
        ["hangboard", "plan", "--age", "30", "--years-climbing", "5"],
    ],
)
def test_everything_else_is_refused_without_a_trace(env, conn, monkeypatch, words) -> None:
    monkeypatch.setattr(apply, "run_command", lambda c: pytest.fail("it ran"))
    (result,) = run(env, change("c-1", *words))["results"]
    assert result["status"] == "refused" and result["exit_code"] is None and result["output"]
    assert rows(conn) == []  # the id stays free for a proper command


def test_words_are_never_a_shell_line(env, conn, tmp_path) -> None:
    note = "$(touch x) `touch x`; touch x && rm -rf . | cat > x"
    data = run(env, change("c-1", *SESSION, "--note", note))
    assert statuses(data) == ["done"]
    assert conn.execute("SELECT note FROM manual_sessions").fetchone()["note"] == note
    assert list(tmp_path.iterdir()) == []


def test_opt_ins_stay_in_force(env, conn) -> None:
    wishes = [
        change("a", "athlete", "cycle", "log", "yesterday"),
        change("b", "athlete", "log", "add", "alcohol", "--amount", "1"),
    ]
    data = run(env, *wishes)
    assert statuses(data) == ["refused", "refused"]
    assert all("off" in r["output"] for r in data["results"])
    on = {**env, "COACH_CYCLE_TRACKING": "true", "COACH_LIFESTYLE_TRACKING": "true"}
    assert statuses(run(on, *wishes)) == ["done", "done"]  # the ids were not used up
    assert count(conn, "cycle_log") == 1 and count(conn, "lifestyle_log") == 1


def test_every_allowed_command_works(env, conn) -> None:
    """One realistic list with each of them, in an order that makes sense."""
    today = local_today()
    on = {**env, "COACH_CYCLE_TRACKING": "true", "COACH_LIFESTYLE_TRACKING": "true"}
    day = (today - timedelta(days=1)).isoformat()
    soon = (today + timedelta(days=30)).isoformat()
    conn.execute(
        "INSERT INTO activities (id, start_local, start_utc, local_date, type, is_run, duration_s,"
        " source) VALUES (1, %s, %s, %s, 'running', true, 1800, 'garmin')",
        (f"{day} 08:00", f"{day} 08:00+00", day),
    )
    lines = f"""
        plan add {day} Easy --duration-min 40
        plan add {soon} Long --duration-min 90
        plan change 2 --title Longer
        plan move 2 {(today + timedelta(days=29)).isoformat()}
        plan link 1 1
        plan done 1 --activity 1
        plan skip 2 --note tired
        plan delete 2
        races add {soon} Example-10k --distance-km 10
        races change 1 --priority A
        races result 1 --time 50:00
        races delete 1
        manual add strength 30min
        manual change 1 --rpe 3
        manual delete 1
        athlete thresholds set max_hr 190
        athlete thresholds delete 1
        athlete cycle log {day}
        athlete cycle delete 1
        athlete log add stress
        athlete log delete 1
        hangboard my-board add beastmaker-2000
        hangboard my-board default 1
        hangboard test two-arm-little-edges --added 10 --weight 70
        hangboard log --set 'little-edge:4F:half-crimp 5x1 10s/3min +5kg' --weight 70
        hangboard plan --age 30 --years-climbing 6 --weeks 4 --save
        hangboard delete 1
        hangboard my-board remove 1
    """
    commands = [shlex.split(line) for line in lines.strip().splitlines()]
    used = {tuple(c[:n]) for c in commands for n in (2, 3)}
    assert used >= apply_list.ALLOWED
    data = run(on, *(change(f"n{i}", *c) for i, c in enumerate(commands)))
    went_wrong = [
        (commands[i], r["output"]) for i, r in enumerate(data["results"]) if r["status"] != "done"
    ]
    assert went_wrong == []


# The list ------------------------------------------------------------------------------------


def test_one_bad_entry_does_not_stop_the_others(env, conn) -> None:
    data = run(
        env,
        "not an object",
        {"do": SESSION},
        change("bad id!", *SESSION),
        change("no-words"),
        {"id": "text", "do": "manual add strength 30min"},
        change("number", "manual", "add", "strength", 30),
        change("sql", "sql", "DROP TABLE runs"),
        {**change("ok", *SESSION), "asked_at": "any other key is ignored"},
        change("fails", "races", "delete", "99"),
        change("ok-2", "manual", "add", "strength", "45min"),
    )
    assert statuses(data) == ["refused"] * 7 + ["done", "failed", "done"]
    ids = [r["id"] for r in data["results"]]
    assert ids == [None, None, None, "no-words", "text", "number", "sql", "ok", "fails", "ok-2"]
    assert count(conn, "manual_sessions") == 2


@pytest.mark.parametrize(
    "change_id", ["", "a" * 65, "a b", "a/b", "a\n", "é", 7, None, ["a"], "'; DROP TABLE x"]
)
def test_ids_have_one_form(env, conn, change_id) -> None:
    (result,) = run(env, change(change_id, *SESSION))["results"]
    assert (result["id"], result["status"]) == (None, "refused")
    assert count(conn, "manual_sessions") == 0


@pytest.mark.parametrize(
    "words,why",
    [
        ([*SESSION, *["x"] * 61], "at most 64 words"),
        ([*SESSION, "--note", "x" * 2001], "at most 2,000 characters"),
        ([*SESSION, *["x" * 1999] * 5], "at most 2,000 characters, a command 8,000"),
        ([*SESSION, "--note", "a\x00b"], "control character"),
        ([*SESSION, "--note", "a\x1b[2Jb"], "control character"),
        ([*SESSION, "--note", "a\ud800b"], "control character"),
    ],
)
def test_bounds_of_a_command(env, conn, words, why) -> None:
    (result,) = run(env, change("c-1", *words))["results"]
    assert result["status"] == "refused" and why in result["output"]
    assert rows(conn) == []


def test_what_exceeds_one_call_waits(env, conn) -> None:
    wishes = [change(f"c-{i}", "plan", "delete", str(i)) for i in range(1, 53)]
    data = run(env, *wishes)
    assert statuses(data) == ["failed"] * 50 + ["waiting"] * 2
    assert data["results"][-1]["id"] == "c-52"
    assert statuses(run(env, *wishes[50:])) == ["failed"] * 2


@pytest.mark.parametrize(
    "text",
    ["", "[]", "{}", '{"changes": {}}', "nonsense", '{"changes": [', "\ufeff", "[" * 100_000],
)
@pytest.mark.parametrize("as_json", [False, True])
def test_input_that_is_not_the_form(env, text, as_json) -> None:
    result = coach(["apply", *(["--json"] if as_json else [])], env, input=text)
    assert result.exit_code == 2
    if as_json:
        data = json.loads(result.stdout)
        assert data["results"] == [] and data["error"].startswith("the input ")
    else:
        assert result.stdout == "" and result.stderr.startswith("error: the input ")


def test_input_has_a_limit_and_may_be_a_file(env, conn, tmp_path) -> None:
    huge = json.dumps({"changes": [], "more": "x" * apply_list.MAX_INPUT_BYTES})
    assert coach(["apply"], env, input=huge).exit_code == 2
    wish = tmp_path / "list.json"
    wish.write_text(json.dumps({"changes": [change("c-1", *SESSION)]}))
    result = coach(["apply", str(wish), "--json"], env)
    assert result.exit_code == 0 and statuses(json.loads(result.stdout)) == ["done"]
    missing = coach(["apply", str(tmp_path / "none.json")], env)
    assert missing.exit_code == 2 and "cannot read" in missing.stderr
    wish.write_bytes(b'{"changes": ["\xff"]}')
    assert coach(["apply", str(wish)], env).exit_code == 2


def test_an_empty_list_needs_no_database(monkeypatch) -> None:
    monkeypatch.setattr(db, "connect", lambda *a, **k: pytest.fail("connected"))
    assert run({"COACH_NO_DOTENV": "1"}) == {"results": [], "error": None}
    result = coach(["apply"], {}, input='{"changes": []}')
    assert result.exit_code == 0 and result.output == ""


def test_text_output_is_one_line_each(env, conn) -> None:
    wishes = [
        change("c-1", *SESSION, "--note", "two\nlines"),
        change("c-2", "sql", "x"),
        change("c-3", "plan", "done", "9"),
    ]
    text = json.dumps({"changes": wishes})
    result = coach(["apply", "-"], env, input=text)
    lines = result.stdout.splitlines()
    assert result.exit_code == 0 and len(lines) == 3
    assert [line.split()[:2] for line in lines] == [
        ["c-1", "done"], ["c-2", "refused"], ["c-3", "failed"],
    ]  # fmt: skip
    again = coach(["apply", "-"], env, input=text).stdout.splitlines()
    assert again[0].startswith("c-1  already (done)  ")


# Budget, lock, output ------------------------------------------------------------------------


def test_the_budget_leaves_the_rest_waiting(env, conn, monkeypatch) -> None:
    clock = {"now": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])
    real = apply.run_command

    def slow(wish):
        clock["now"] += 20
        return real(wish)

    monkeypatch.setattr(apply, "run_command", slow)
    wishes = [change(f"c-{i}", "manual", "add", "strength", f"{i + 1}0min") for i in range(4)]
    data = run(env, *wishes, args=("--budget-s", "45"))  # none starts after 40 s
    assert statuses(data) == ["done", "done", "waiting", "waiting"]
    assert data["error"] is None and count(conn, "manual_sessions") == 2
    assert statuses(run(env, *wishes)) == ["already", "already", "done", "done"]
    # a small budget keeps half of itself in reserve
    data = run(env, *(change(f"d-{i}", *SESSION) for i in range(2)), args=("--budget-s", "4"))
    assert statuses(data) == ["done", "waiting"]


@pytest.mark.parametrize("budget", ["0", "-5", "nan"])
def test_a_budget_is_positive(env, budget) -> None:
    result = coach(["apply", "--budget-s", budget], env, input='{"changes": []}')
    assert result.exit_code == 2 and "must be positive" in result.stderr


def test_one_call_at_a_time(env, conn) -> None:
    wish = change("c-1", *SESSION)
    with holding_lock(conn, apply.APPLY_LOCK) as locked:
        assert locked
        data = run(env, wish, change("c-2", "sql", "x"), code=5)
        assert statuses(data) == ["waiting", "refused"] and "another coach apply" in data["error"]
    assert statuses(run(env, wish)) == ["done"]
    with holding_lock(conn, apply.APPLY_LOCK) as locked:
        assert locked  # the call before let go of it


def test_output_is_redacted_and_bounded(env, conn, monkeypatch) -> None:
    from thresy.tools import manual

    url = "postgresql://someone:hunter2hunter2@db/thresy"

    def leak(*args, **kwargs):
        print("begin " + "x" * 5000 + " end")
        print("out", url)
        print("err", url, file=sys.stderr)
        raise RuntimeError(f"cannot use {url}")

    monkeypatch.setattr(manual, "add", leak)
    (result,) = run(env, change("c-1", *SESSION))["results"]
    assert result["status"] == "failed" and result["exit_code"] == 1
    said = result["output"]
    assert len(said) <= apply.MAX_OUTPUT_CHARS
    assert said.startswith("begin xxx") and "\n[...]\n" in said
    assert said.count(f"someone:{logs.MASK}@db") == 3 and "hunter2" not in said
    assert rows(conn)[0]["output"] == said


def test_a_command_has_no_input_to_read(env, conn, monkeypatch) -> None:
    from thresy.tools import manual

    monkeypatch.setattr(manual, "add", lambda *a, **k: typer.confirm("sure?"))
    (result,) = run(env, change("c-1", *SESSION))["results"]
    assert result["status"] == "failed"
