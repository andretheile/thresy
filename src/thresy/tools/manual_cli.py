"""``coach manual add|list|change|delete``: sessions the watch did not record.

Mounted at the top level of ``coach`` through :mod:`thresy.tools.cli`, next to ``coach plan``:
the coach writes ``manual_sessions`` with its own role. The logic and the validation are in
:mod:`thresy.tools.manual`; the evaluations that count the sessions are in
:mod:`thresy.analysis` (load group, hard sessions). The help texts are written for the agent,
which learns the commands from ``--help``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Annotated, Any

import typer

from thresy.cli import JsonOption, emit, fail


def _help(*paragraphs: str) -> str:
    """One line per paragraph, so the terminal wraps it cleanly. No square brackets: the help
    renderer would read them as markup."""
    return "\n\n".join(" ".join(p.split()) for p in paragraphs)


app = typer.Typer()

MANUAL_HELP = _help(
    """Sessions the watch did not record, as the athlete tells you in chat: bouldering, gym
    strength, yoga, a ride or run without the watch. Store one as soon as the athlete mentions
    it (coach manual add climb 90min --kind bouldering --rpe 7), so that load, weeks, months,
    consistency, adherence, quality, hrv and readiness count it. Without it they miss the
    session and misjudge the week.""",
    """Ask for the session RPE when the athlete does not give it: how hard was the whole
    session, from 1 (very, very easy) to 10 (maximal); 3 moderate, 5 hard, 7 very hard. RPE 7
    or more makes it a hard session. Its session RPE load (RPE x minutes) is reported apart and
    never added to Garmin's training load.""",
    """Check first that Garmin did not record it (coach plan show lists the day's activities);
    add warns when Garmin has an activity of the same sport that day. If a planned workout of
    that sport waits on that day, add names it: mark it with coach plan done ID --manual
    SESSION.""",
    "Ids are the #numbers in the output. Text by default, --json for everything.",
)
manual_app = typer.Typer(help=MANUAL_HELP, no_args_is_help=True)
app.add_typer(manual_app, name="manual")

SESSION_JSON = (
    "{id, date, start_time, start_local, sport, kind, duration_s, distance_m, rpe, srpe_load,"
    " hard, note, created_at, workout_ids}"
)
SportArg = Annotated[
    str,
    typer.Argument(
        metavar="SPORT",
        help="The sport family: run, ride, swim, walk, ski, row, paddle, climb, strength,"
        " cardio, mobility, multisport or other.",
        show_default=False,
    ),
]
KindOption = Annotated[
    str | None,
    typer.Option(
        "--kind",
        help="What it was, in a word or two: bouldering, gym, yoga, spin class.",
        show_default=False,
    ),
]
TimeOption = Annotated[
    str | None,
    typer.Option("--time", help="Local start time, HH:MM.", show_default=False),
]
RpeOption = Annotated[
    str | None,
    typer.Option(
        "--rpe",
        help="Session RPE, 1 to 10: how hard the whole session was (7 or more: hard).",
        show_default=False,
    ),
]
DistanceOption = Annotated[
    str | None,
    typer.Option(
        "--distance",
        help="Distance, e.g. 12, 12km, 800m (a bare number up to 100 is km).",
        show_default=False,
    ),
]
NoteOption = Annotated[
    str | None,
    typer.Option("--note", help="What the athlete said, briefly.", show_default=False),
]


@contextmanager
def _db(json_out: bool) -> Iterator[Any]:
    """A connection with the caller's role; known errors become a clean ``error: …`` exit."""
    import psycopg

    from thresy import db
    from thresy.config import ConfigError
    from thresy.tools.manual import ManualError

    try:
        with db.connect() as conn:
            yield conn
    except (ManualError, ConfigError) as exc:
        raise fail(str(exc), as_json=json_out) from exc
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction) as exc:
        message = "this database role may not change the logged sessions (permission denied)"
        raise fail(message, as_json=json_out) from exc
    except psycopg.errors.UndefinedTable as exc:
        message = "the table manual_sessions is missing: run coach db migrate"
        raise fail(message, as_json=json_out) from exc
    except psycopg.Error as exc:
        detail = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        raise fail(f"database error: {detail}", as_json=json_out) from exc


def _today() -> date:
    from thresy.tools.dates import local_today

    return local_today()


def _bad(exc: Exception, json_out: bool) -> typer.Exit:
    """A bad option: exit code 2."""
    return fail(str(exc), as_json=json_out, code=2)


@manual_app.command(
    "add",
    help=_help(
        """Store a session the watch did not record. Examples: coach manual add climb 90min
        --kind bouldering --rpe 7; coach manual add strength 1:00 --kind gym --date yesterday
        --time 18:30 --rpe 6; coach manual add ride 2h --distance 45 --rpe 4 --note "commute,
        watch flat". DURATION: 90min, 1:30 (hours:minutes), 1h30, 1.5h or minutes (45).""",
        """--date defaults to today; a weekday such as mon is the last one. Future dates, an
        unknown sport, a duration over 24 h and an RPE outside 1-10 are refused (exit 2). The
        same date, sport, kind, start and duration again is stored once.""",
        f"""--json: {{stored: bool, session: {SESSION_JSON}, garmin_same_day: [{{activity_id,
        type, start_local, time_s}}], planned: [{{id, title, kind, sport}}]}}.""",
    ),
)
def add_command(
    sport: SportArg,
    duration: Annotated[
        str,
        typer.Argument(metavar="DURATION", help="90min, 1:30, 1h30, 1.5h or 45 (minutes)."),
    ],
    kind: KindOption = None,
    day: Annotated[
        str | None,
        typer.Option(
            "--date",
            help="The day: YYYY-MM-DD, today, yesterday or a weekday (the last one). Default:"
            " today.",
            show_default=False,
        ),
    ] = None,
    at: TimeOption = None,
    rpe: RpeOption = None,
    distance: DistanceOption = None,
    note: NoteOption = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.tools import manual

    today = _today()
    try:
        values = {
            "sport": manual.check_sport(sport),
            "duration_s": manual.parse_duration(duration),
            "kind": manual.check_kind(kind),
            "day": manual.parse_log_day(day, today) if day is not None else today,
            "start_time": manual.parse_time(at),
            "rpe": manual.check_rpe(rpe),
            "distance_m": manual.parse_distance(distance),
            "note": manual.check_note(note),
        }
    except manual.ManualError as exc:
        raise _bad(exc, json_out) from exc
    with _db(json_out) as conn:
        session, new = manual.add(conn, **values)
        garmin = manual.garmin_same_day(conn, session["date"], session["sport"])
        planned = manual.planned_same_day(conn, session["date"], session["sport"])
    planned = [w for w in planned if w["id"] not in session["workout_ids"]]
    if new:
        lines = ["stored: " + manual.line(session)]
    else:
        lines = [
            f"already stored: {manual.line(session)} (change it with coach manual change"
            f" {session['id']})"
        ]
    if garmin:
        found = ", ".join(
            f"{g['activity_id']} {g['type']}"
            + (f" at {g['start_local']:%H:%M}" if g["start_local"] else "")
            + f" {fmt_duration(g['time_s'])}"
            for g in garmin
        )
        lines.append(
            f"note: Garmin has {session['sport']} that day ({found}): if it is the same"
            f" session, delete this one (coach manual delete {session['id']})"
        )
    for w in planned:
        lines.append(
            f"planned that day: #{w['id']} {w['title']} ({w['sport']}): mark it with"
            f" coach plan done {w['id']} --manual {session['id']}"
        )
    data = {"stored": new, "session": session, "garmin_same_day": garmin, "planned": planned}
    emit(data, as_json=json_out, text="\n".join(lines))


def fmt_duration(seconds: float | None) -> str:
    from thresy.analysis import fmt

    return fmt.duration(seconds)


@manual_app.command(
    "list",
    help=_help(
        """The logged sessions of the last --days days (today included), oldest first, with
        their ids, and the totals: count, time, session RPE load, hard ones.""",
        f"""--json: {{from, to, sessions: [{SESSION_JSON}], totals: {{sessions, time_s,
        srpe_load, without_rpe, hard, hard_rpe}}}}.""",
    ),
)
def list_command(
    days: Annotated[int, typer.Option("--days", help="Days shown, up to today.", min=1)] = 28,
    json_out: JsonOption = False,
) -> None:
    from thresy.tools import manual

    last = _today()
    first = last - timedelta(days=days - 1)
    with _db(json_out) as conn:
        sessions = manual.listing(conn, first, last)
    totals = manual.totals(sessions)
    lines = [f"logged sessions {first} to {last}:"]
    lines += [f"  {manual.line(s)}" for s in sessions] or ["  none"]
    if sessions:
        lines.append(
            f"total: {totals['sessions']} · {fmt_duration(totals['time_s'])} · sRPE"
            f" {totals['srpe_load']}"
            + (f" ({totals['without_rpe']} without RPE)" if totals["without_rpe"] else "")
            + f" · hard (RPE {totals['hard_rpe']}+): {totals['hard']}"
        )
    data = {"from": first, "to": last, "sessions": sessions, "totals": totals}
    emit(data, as_json=json_out, text="\n".join(lines))


def _optional(value: str | None) -> tuple[bool, str | None]:
    """Whether an option was given, and its value; ``none`` or an empty value clears."""
    if value is None:
        return False, None
    if value.strip().lower() in ("", "none"):
        return True, None
    return True, value


@manual_app.command(
    "change",
    help=_help(
        """Correct a logged session: any of its fields. --kind, --time, --rpe, --distance and
        --note take none to clear them.""",
        f"--json: {SESSION_JSON}.",
    ),
)
def change_command(
    session_id: Annotated[int, typer.Argument(metavar="ID", help="The id from list.")],
    sport: Annotated[
        str | None, typer.Option("--sport", help="The sport family.", show_default=False)
    ] = None,
    duration: Annotated[
        str | None,
        typer.Option("--duration", help="90min, 1:30, 1h30, 1.5h or 45.", show_default=False),
    ] = None,
    kind: KindOption = None,
    day: Annotated[
        str | None,
        typer.Option(
            "--date", help="YYYY-MM-DD, today, yesterday or a weekday.", show_default=False
        ),
    ] = None,
    at: TimeOption = None,
    rpe: RpeOption = None,
    distance: DistanceOption = None,
    note: NoteOption = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.tools import manual

    values: dict[str, Any] = {}
    try:
        if sport is not None:
            values["sport"] = manual.check_sport(sport)
        if duration is not None:
            values["duration_s"] = manual.parse_duration(duration)
        if day is not None:
            values["date"] = manual.parse_log_day(day, _today())
        for name, raw, check in (
            ("kind", kind, manual.check_kind),
            ("start_time", at, manual.parse_time),
            ("rpe", rpe, manual.check_rpe),
            ("distance_m", distance, manual.parse_distance),
            ("note", note, manual.check_note),
        ):
            given, value = _optional(raw)
            if given:
                values[name] = check(value) if value is not None else None
    except manual.ManualError as exc:
        raise _bad(exc, json_out) from exc
    with _db(json_out) as conn:
        session = manual.change(conn, session_id, values)
    emit(session, as_json=json_out, text="changed: " + manual.line(session))


@manual_app.command(
    "delete",
    help=_help(
        """Delete a logged session entered by mistake or twice (for instance when Garmin
        recorded it after all). A planned workout linked to it loses the link and keeps its
        status.""",
        f"--json: {{deleted: {SESSION_JSON}, unlinked_workouts: [ids]}}.",
    ),
)
def delete_command(
    session_id: Annotated[int, typer.Argument(metavar="ID", help="The id from list.")],
    json_out: JsonOption = False,
) -> None:
    from thresy.tools import manual

    with _db(json_out) as conn:
        gone = manual.delete(conn, session_id)
    text = "deleted: " + manual.line(gone)
    if gone["workout_ids"]:
        text += "\nunlinked from planned " + ", ".join(f"#{i}" for i in gone["workout_ids"])
    emit({"deleted": gone, "unlinked_workouts": gone["workout_ids"]}, as_json=json_out, text=text)
