"""``coach apply``: the command around :mod:`thresy.tools.apply`."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Annotated

import typer

from thresy import logs
from thresy.cli import JsonOption, emit, fail
from thresy.tools import apply_list as al

BUSY = 5  # as in `coach sync once`

app = typer.Typer()


def _commands() -> str:
    """The allowed commands, grouped: ``plan add, change, move; races add, ...``."""
    groups: dict[str, list[str]] = {}
    for path in sorted(al.ALLOWED):
        name = f"{path[-1]} (with --save)" if path == al.HANGBOARD_PLAN else path[-1]
        groups.setdefault(" ".join(path[:-1]), []).append(name)
    return "; ".join(f"{group} {', '.join(names)}" for group, names in groups.items())


def _stop(message: str, *, as_json: bool, code: int = 1) -> typer.Exit:
    """Nothing was done: the same object as always under --json, with no results."""
    if not as_json:
        return fail(message, code=code)
    emit({"results": [], "error": logs.redact(message)}, as_json=True)
    return typer.Exit(code)


APPLY_HELP = "\n\n".join(
    " ".join(p.split())
    for p in (
        """Apply a list of changes to the athlete's own records, each id at most once. For a
        host's script that may write while its assistant only reads (docs/hosted.md); who can
        run the commands themselves needs none of this.""",
        """Input (a file, or standard input): an object with a list "changes"; each entry has an
        "id" (1 to 64 letters, digits, dots, underscores, hyphens) and "do", the words of one
        coach command as a list of strings. Other keys are ignored.""",
        f"Commands: {_commands()}. Everything else is refused.",
        """A change is done, failed (the command's own exit code and message), already (this id
        ran before: its stored outcome), refused (not run), unknown (a call died while it ran; it
        is not run again) or waiting (not started: hand it over again). Nothing but waiting
        entries needs to stay in the list.""",
        f"""At most {al.MAX_CHANGES} changes are applied in one call; the rest is waiting. Dates
        like today or yesterday mean the day the list is applied, so write dates out.""",
        """--json: {results: one {id, status, exit_code, output, outcome (only with already)} per
        entry, in the list's order; error}. Exit codes: 0 the list was worked through, whatever
        became of each change; 1 database error; 2 the input is not the documented form; 5
        another coach apply is at work.""",
    )
)


@app.command("apply", help=APPLY_HELP)
def apply_command(
    file: Annotated[
        str, typer.Argument(metavar="FILE", help="The list; - reads standard input.")
    ] = "-",
    budget_s: Annotated[
        float | None,
        typer.Option(
            "--budget-s",
            metavar="SECONDS",
            help=(
                "Start no change when less than 5 s (at most half the budget) of this time is"
                " left; what was not started is waiting."
            ),
            show_default=False,
        ),
    ] = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.config import ConfigError
    from thresy.tools.apply import apply

    begin = time.monotonic()
    if budget_s is not None and not budget_s > 0:
        raise _stop("--budget-s must be positive", as_json=json_out, code=2)
    try:
        if file == "-":
            raw = sys.stdin.buffer.read(al.MAX_INPUT_BYTES + 1)
        else:
            with Path(file).open("rb") as f:
                raw = f.read(al.MAX_INPUT_BYTES + 1)
        entries = al.parse(raw)
    except OSError as exc:
        raise _stop(f"cannot read {file}: {exc.strerror}", as_json=json_out, code=2) from exc
    except al.InputError as exc:
        raise _stop(str(exc), as_json=json_out, code=2) from exc

    deadline = None
    if budget_s is not None:
        deadline = begin + budget_s - min(al.BUDGET_RESERVE_S, budget_s / 2)
    try:
        report = apply(entries, deadline=deadline)
    except ConfigError as exc:
        raise _stop(str(exc), as_json=json_out) from exc

    lines = [result.line() for result in report.results]
    if report.error and not json_out:
        typer.echo(f"error: {report.error}", err=True)
    data = {"results": [r.as_dict() for r in report.results], "error": report.error}
    if json_out or lines:
        emit(data, as_json=json_out, text="\n".join(lines))
    if report.busy:
        raise typer.Exit(BUSY)
    if report.error:
        raise typer.Exit(1)
