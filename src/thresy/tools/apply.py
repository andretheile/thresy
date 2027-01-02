"""``coach apply``: run a list of changes to the athlete's own records, each at most once.

For a host (docs/hosted.md) where the assistant may only read the database, and a script with
write rights runs every few minutes: the assistant writes down which ``coach`` commands it wants,
the script hands the list over. The list comes from a model, so it is treated as untrusted input:

* Only the commands in :data:`thresy.tools.apply_list.ALLOWED` run, found by their exact path in
  the real command tree; everything else is refused. They run in this process with the words as
  given: no shell, and no second grammar, so each command's own checks and defaults apply.
* An id is applied at most once over any number of calls (table ``applied_changes``, migration
  0015). "running" is committed before the command runs; an id found running without a live
  call has an unknown outcome and is never run again.
* One bad entry does not stop the others.
"""

from __future__ import annotations

import contextlib
import io
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import psycopg
import typer
from psycopg.types.json import Jsonb

from thresy import db, logs
from thresy.store import Conn
from thresy.sync.poller import holding_lock
from thresy.tools.apply_list import MAX_CHANGES, Change, Result, check, usable_id

APPLY_LOCK = 0x5448_4150  # "THAP": one `coach apply` at a time per database

MAX_OUTPUT_CHARS = 2_000


@dataclass
class Report:
    results: list[Result]
    error: str | None = None
    """Why the list could not be worked through (the rest is ``waiting``)."""
    busy: bool = False


# One command ---------------------------------------------------------------------------------


def shorten(text: str) -> str:
    """At most :data:`MAX_OUTPUT_CHARS`, cut in the middle: what was stored under which number
    tends to stand at the end."""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    gap = "\n[...]\n"
    tail = MAX_OUTPUT_CHARS // 2
    return text[: MAX_OUTPUT_CHARS - tail - len(gap)] + gap + text[-tail:]


def _clean(text: str) -> str:
    text = text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8").strip()
    return shorten(logs.redact(text))


def find_command(path: Sequence[str]) -> Any:
    """The command behind ``coach <path>`` in the real command tree."""
    from thresy.cli import get_app

    command: Any = typer.main.get_command(get_app())
    for name in path:
        command = command.commands[name]
    return command


def run_command(change: Change) -> tuple[int, str, BaseException | None]:
    """Run the command in this process: its exit code, what it printed, and the exception
    behind a failure when there is one."""
    command = find_command(change.path)
    args = list(change.words[len(change.path) :])
    printed = io.StringIO()
    code, cause = 0, None
    stdin = sys.stdin
    sys.stdin = io.StringIO()  # nothing to read, and nobody to ask
    try:
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            try:
                with command.make_context(" ".join(("coach", *change.path)), args) as ctx:
                    command.invoke(ctx)
            except typer.Exit as exc:
                code, cause = exc.exit_code, exc.__cause__
            except Exception as exc:
                # A usage error (click's) has an exit code and a message of its own.
                code, cause = getattr(exc, "exit_code", 1), exc
                message = exc.format_message() if hasattr(exc, "format_message") else str(exc)
                print(f"error: {message or type(exc).__name__}")
    finally:
        sys.stdin = stdin
    return code, _clean(printed.getvalue()), cause


def _connection_lost(exc: BaseException | None) -> bool:
    """Whether the connection broke while the command was at work, so that nobody can say what
    was committed. An error the server answered with has an SQLSTATE and was rolled back."""
    if not isinstance(exc, psycopg.OperationalError | psycopg.InterfaceError):
        return False
    state = exc.sqlstate
    return state is None or state.startswith("08") or state in ("57P01", "57P02", "57P03")


# The whole list ------------------------------------------------------------------------------

_UNKNOWN = (
    "this change was started and its end was not recorded: it may have taken effect or not."
    " Look at the records, and ask again under a new id if it is missing"
)


def _apply_one(conn: Conn, change: Change) -> Result:
    """Claim the id, run the command, record the outcome. Raises ``psycopg.Error`` when the
    database is the problem; :class:`db.ConnectionFailed` means that nothing ran."""
    command = list(change.words)
    claimed = conn.execute(
        "INSERT INTO applied_changes (id, command) VALUES (%s, %s)"
        " ON CONFLICT (id) DO NOTHING RETURNING id",
        (change.id, Jsonb(command)),
    ).fetchone()
    if claimed is None:
        row = conn.execute(
            "SELECT command, status, exit_code, output FROM applied_changes WHERE id = %s",
            (change.id,),
        ).fetchone()
        assert row is not None
        if row["command"] != command:
            return Result(
                change.id, "refused", output="this id was used for a different command before"
            )
        if row["status"] == "running":
            return Result(change.id, "unknown", output=_UNKNOWN)
        return Result(change.id, "already", row["exit_code"], row["output"] or "", row["status"])

    code, output, cause = run_command(change)
    if isinstance(cause, db.ConnectionFailed):
        conn.execute("DELETE FROM applied_changes WHERE id = %s", (change.id,))
        raise cause
    if _connection_lost(cause):
        return Result(change.id, "unknown", output=f"{output}\n{_UNKNOWN}".strip())
    return Result(change.id, "done" if code == 0 else "failed", code, output)


def _record(conn: Conn, result: Result) -> None:
    conn.execute(
        "UPDATE applied_changes SET status = %s, exit_code = %s, output = %s, finished_at = now()"
        " WHERE id = %s AND status = 'running'",
        (result.status, result.exit_code, result.output, result.id),
    )


def database_message(exc: psycopg.Error) -> str:
    if isinstance(exc, psycopg.errors.UndefinedTable):
        return "the table applied_changes is missing: run coach db migrate"
    if isinstance(
        exc, psycopg.errors.InsufficientPrivilege | psycopg.errors.ReadOnlySqlTransaction
    ):
        return "this database role or session may only read: coach apply needs one that may write"
    lines = str(exc).strip().splitlines()
    return logs.redact(f"database error: {lines[0] if lines else type(exc).__name__}")


def apply(entries: Sequence[Any], *, deadline: float | None = None) -> Report:
    """Work through the list in order. ``deadline`` (``time.monotonic()``): no change starts
    after it. What was not started is ``waiting``: hand it over again."""
    results: list[Result | None] = [None] * len(entries)
    todo: list[tuple[int, Change]] = []
    for i, entry in enumerate(entries[:MAX_CHANGES]):
        checked = check(entry)
        if isinstance(checked, Result):
            results[i] = checked
        else:
            todo.append((i, checked))
    report = Report([])
    if todo:
        try:
            with db.connect() as conn, holding_lock(conn, APPLY_LOCK) as locked:
                if not locked:
                    report.busy = True
                    report.error = "another coach apply is at work: try again in a moment"
                for i, change in todo if locked else ():
                    if deadline is not None and time.monotonic() >= deadline:
                        break
                    results[i] = _apply_one(conn, change)
                    if results[i].status in ("done", "failed"):
                        _record(conn, results[i])
        except psycopg.Error as exc:
            report.error = database_message(exc)
    for i, entry in enumerate(entries):
        report.results.append(results[i] or Result(usable_id(entry), "waiting"))
    return report
