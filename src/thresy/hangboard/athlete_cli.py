"""The athlete's side of ``coach hangboard``: ``my-board add|list|default|remove``, ``test``,
``log``, ``plan``, ``list`` and ``delete``.

Registered on :data:`thresy.hangboard.cli.app` (imported at the end of that module). The
commands write ``hangboard_boards``, ``hangboard_sets``, ``manual_sessions`` and
``planned_workouts`` with the caller's role, like ``coach manual`` and ``coach plan``; the
library is :mod:`thresy.hangboard.store` (rows), :mod:`thresy.hangboard.history` (S20 and
calibration), :mod:`thresy.hangboard.sets` (the ``--set`` line) and
:mod:`thresy.hangboard.planner` (the plan). docs/hangboard.md defines every number. The help
texts are written for the agent, which learns the commands from ``--help``.

Exit codes: 2 for a bad option, 1 for anything else; a safety refusal of ``plan`` exits 1 with
``{"error", "refused": REASON}`` under ``--json``.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, timedelta
from typing import Annotated, Any

import typer

from thresy.cli import JsonOption, emit, fail, to_json
from thresy.hangboard.cli import ScaleOption, _help, app

TEST_SESSION_MIN = 30
"""Time of a test session when --duration is not given: warm-up, work-up and attempts."""
LOG_WARMUP_MIN = 10
"""Warm-up added to the hangs' own time when ``log`` estimates a session's duration."""
GROUP_REST_MIN = 3
"""Rest between two groups, for the same estimate."""

my_board_app = typer.Typer(
    help=_help(
        """The athlete's own hangboards, from the catalogue (coach hangboard boards). Add the
        board they train on once (coach hangboard my-board add beastmaker-2000); the first one
        is the default, which test, log and plan use without --board.""",
        """REF names a board by its id (the #number), its --label or its catalogue key.""",
    ),
    no_args_is_help=True,
)
app.add_typer(my_board_app, name="my-board")

BOARD_JSON = "{id, board, name, label, default, note, created_at, removed_at}"
SET_JSON = (
    "{id, date, manual_id, activity_id, planned_id, board, grip, hands, protocol, sets, reps,"
    " hang_s, rest_s, set_rest_s, added_kg, body_weight_kg, effort, failed_rep, note,"
    " load_pct}"
)

RefArg = Annotated[
    str,
    typer.Argument(
        metavar="REF", help="The board's id, label or catalogue key.", show_default=False
    ),
]
BoardOption = Annotated[
    str | None,
    typer.Option(
        "--board",
        help="The board: one of the athlete's (id, label or key) or a catalogue key. Default:"
        " the athlete's default board.",
        show_default=False,
    ),
]
DayOption = Annotated[
    str | None,
    typer.Option(
        "--date",
        help="The day: YYYY-MM-DD, today, yesterday or a weekday (the last one). Default:"
        " today, or the day of --manual or --activity.",
        show_default=False,
    ),
]
ManualOption = Annotated[
    int | None,
    typer.Option(
        "--manual",
        help="Add to this logged session (coach manual list) instead of a new one.",
        show_default=False,
    ),
]
ActivityOption = Annotated[
    int | None,
    typer.Option(
        "--activity",
        help="Add to this Garmin activity (indoor climbing, strength) instead of a new session.",
        show_default=False,
    ),
]
DurationOption = Annotated[
    str | None,
    typer.Option(
        "--duration",
        help="The new session's time: 45min, 0:45, 1h. Default: estimated.",
        show_default=False,
    ),
]
RpeOption = Annotated[
    str | None,
    typer.Option(
        "--rpe",
        help="Session RPE of the new session, 1 to 10 (7 or more: hard).",
        show_default=False,
    ),
]
PlannedOption = Annotated[
    int | None,
    typer.Option(
        "--planned",
        help="The planned hangboard workout this was (its id); it is marked done.",
        show_default=False,
    ),
]
WeightOption = Annotated[
    float | None,
    typer.Option(
        "--weight",
        help="Body weight in kg. Default: the stored weight_kg, else Garmin's nearest weigh-in.",
        show_default=False,
    ),
]
NoteOption = Annotated[str | None, typer.Option("--note", help="A note.", show_default=False)]


# Plumbing --------------------------------------------------------------------------------------


class BadOption(ValueError):
    """A bad option found after the database was read (exit 2)."""


@contextmanager
def _db(json_out: bool) -> Iterator[Any]:
    """A connection with the caller's role; known errors become a clean ``error: …`` exit."""
    import psycopg

    from thresy import db
    from thresy.config import ConfigError
    from thresy.hangboard.store import HangboardError
    from thresy.tools.manual import ManualError
    from thresy.tools.plan import PlanError

    try:
        with db.connect() as conn:
            yield conn
    except BadOption as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    except (HangboardError, ManualError, PlanError, ConfigError) as exc:
        raise fail(str(exc), as_json=json_out) from exc
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction) as exc:
        message = "this database role may not change the hangboard tables (permission denied)"
        raise fail(message, as_json=json_out) from exc
    except psycopg.errors.UndefinedTable as exc:
        message = "the hangboard tables are missing: run coach db migrate"
        raise fail(message, as_json=json_out) from exc
    except psycopg.Error as exc:
        detail = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        raise fail(f"database error: {detail}", as_json=json_out) from exc


def _bad(exc: Exception | str, json_out: bool) -> typer.Exit:
    return fail(str(exc), as_json=json_out, code=2)


def _refuse(reason: str, message: str, json_out: bool) -> typer.Exit:
    """A safety refusal: exit 1, ``{"error", "refused"}`` under --json."""
    from thresy import logs

    if json_out:
        typer.echo(to_json({"error": logs.redact(message), "refused": reason}))
    else:
        typer.echo(f"refused: {message}", err=True)
    return typer.Exit(1)


def _today() -> date:
    from thresy.tools.dates import local_today

    return local_today()


def _kg(value: float) -> str:
    """``+12 kg``, ``-3.5 kg`` (with a minus sign), ``bw``."""
    if value == 0:
        return "bw"
    return f"{value:+g} kg".replace("-", "−")


def _signed(value: float) -> str:
    """``+4.1``, ``-2.0`` (with a minus sign)."""
    return f"{value:+.1f}".replace("-", "−")


def _set_text(row: Mapping[str, Any]) -> str:
    """``#5 little-edge:4F:half-crimp 5x1 10 s +12 kg, max-hang, max (hang 5 failed)``."""
    shape = f"{row['sets']}×{row['reps']} {row['hang_s']:g} s"
    rests = []
    if row.get("rest_s") is not None:
        rests.append(f"{row['rest_s']:g} s between hangs")
    if row.get("set_rest_s") is not None:
        rests.append(f"{row['set_rest_s']:g} s between sets")
    hands = " one arm" if row["hands"] == 1 else ""
    text = f"#{row['id']} {row['grip']}{hands} {shape} {_kg(row['added_kg'])}"
    if rests:
        text += f" ({', '.join(rests)})"
    text += f", {row['protocol']}, {row['effort']}"
    if row.get("failed_rep"):
        text += f" (hang {row['failed_rep']} failed)"
    return text


def _set_dict(row: Mapping[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in row.items() if k != "created_at"}
    bw = float(row["body_weight_kg"])
    out["load_pct"] = round(100 * (bw + float(row["added_kg"])) / bw, 1)
    return out


def _check_weight(weight: float | None, json_out: bool) -> None:
    if weight is not None and not 25 <= weight <= 200:
        raise _bad("--weight is 25 to 200 kg", json_out)


def _log_day(text: str | None, today: date, json_out: bool) -> date | None:
    from thresy.tools import manual

    if text is None:
        return None
    try:
        return manual.parse_log_day(text, today)
    except manual.ManualError as exc:
        raise _bad(exc, json_out) from exc


def _session_options(
    *,
    manual_id: int | None,
    activity_id: int | None,
    duration: str | None,
    rpe: str | None,
    json_out: bool,
) -> tuple[int | None, int | None]:
    """Check the session options; returns the duration in seconds and the RPE."""
    from thresy.tools import manual

    if manual_id is not None and activity_id is not None:
        raise _bad("give --manual or --activity, not both", json_out)
    if (manual_id is not None or activity_id is not None) and (duration or rpe):
        raise _bad(
            "--duration and --rpe describe a new session; with --manual or --activity the"
            " session exists (change it with coach manual change)",
            json_out,
        )
    try:
        seconds = manual.parse_duration(duration) if duration else None
        value = manual.check_rpe(rpe)
    except manual.ManualError as exc:
        raise _bad(exc, json_out) from exc
    return seconds, value


def _existing_session(conn: Any, manual_id: int | None, activity_id: int | None) -> Any:
    from thresy.hangboard import store

    if manual_id is not None:
        return store.manual_session(conn, manual_id)
    if activity_id is not None:
        return store.activity_session(conn, activity_id)
    return None


def _grade(s20: float, scale: str) -> tuple[dict[str, Any], str]:
    from thresy.hangboard import planner

    grade = planner.grade_range(s20, scale)
    return grade, planner.grade_text(grade, scale)


def _neighbours(conn: Any, day: date, manual_id: int | None) -> list[str]:
    """Notes on hangboard work the day before or after ``day``."""
    from thresy.hangboard import rules, store
    from thresy.tools.dates import short

    min_days = math.ceil(rules.MIN_REST_H / 24)
    first, last = store.adjacent_window([day], min_days)
    others = store.hangboard_days(conn, first, last, exclude_manual=manual_id)
    out = []
    for _, other, what in store.too_close([day], others, min_days):
        if other == day:
            continue
        out.append(
            f"note: hangboard also on {short(other)} ({', '.join(what)}): keep at least"
            f" {rules.MIN_REST_H:g} h between hangboard sessions"
        )
    return out


# my-board --------------------------------------------------------------------------------------


@my_board_app.command(
    "add",
    help=_help(
        """Add the athlete's board from the catalogue. Example: coach hangboard my-board add
        beastmaker-2000 --label home. A key the catalogue does not know is refused, and the
        known ones are listed (coach hangboard boards). The first board becomes the default;
        --default makes this one the default. The same key and label again is the same
        board.""",
        f"--json: {{stored: bool, board: {BOARD_JSON}}}.",
    ),
)
def my_board_add_command(
    key: Annotated[
        str,
        typer.Argument(metavar="KEY", help="The catalogue key, e.g. beastmaker-2000."),
    ],
    label: Annotated[
        str | None,
        typer.Option("--label", help="A name for it: home, gym.", show_default=False),
    ] = None,
    default: Annotated[bool, typer.Option("--default", help="Make it the default board.")] = False,
    note: NoteOption = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.hangboard import catalogue, store

    known_keys = catalogue.keys()
    if key not in known_keys:
        known = ", ".join(known_keys)
        raise _bad(f"unknown board {key!r}; the catalogue has: {known}", json_out)
    with _db(json_out) as conn:
        row, new = store.add_board(conn, key, label=label, default=default, note=note)
    verb = "added" if new else "already there"
    text = f"{verb}: {store.board_ref(row)} ({row['name']})" + (
        ", the default board" if row["default"] else ""
    )
    emit({"stored": new, "board": row}, as_json=json_out, text=text)


@my_board_app.command(
    "list",
    help=_help(
        "The athlete's boards, the default first. --all includes removed ones.",
        f"--json: {{boards: [{BOARD_JSON}]}}.",
    ),
)
def my_board_list_command(
    show_all: Annotated[bool, typer.Option("--all", help="Include removed boards.")] = False,
    json_out: JsonOption = False,
) -> None:
    from thresy.hangboard import store

    with _db(json_out) as conn:
        rows = store.boards(conn, removed=show_all)
    lines = []
    for b in rows:
        flags = []
        if b["default"]:
            flags.append("default")
        if b["removed_at"]:
            flags.append(f"removed {b['removed_at']:%Y-%m-%d}")
        if b["note"]:
            flags.append(f'"{b["note"]}"')
        lines.append(
            f"{store.board_ref(b)} {b['name']}" + (f" ({', '.join(flags)})" if flags else "")
        )
    text = "\n".join(lines) or (
        "no boards yet: add the athlete's with coach hangboard my-board add KEY"
    )
    emit({"boards": rows}, as_json=json_out, text=text)


@my_board_app.command(
    "default",
    help=_help(
        "Make a board the default for test, log and plan.",
        f"--json: {{board: {BOARD_JSON}}}.",
    ),
)
def my_board_default_command(ref: RefArg, json_out: JsonOption = False) -> None:
    from thresy.hangboard import store

    with _db(json_out) as conn:
        row = store.set_default(conn, ref)
    emit({"board": row}, as_json=json_out, text=f"default: {store.board_ref(row)} {row['name']}")


@my_board_app.command(
    "remove",
    help=_help(
        """Remove a board the athlete no longer uses; the hangs logged on it stay. If it was
        the default and one board remains, that one becomes the default.""",
        f"--json: {{board: {BOARD_JSON}, default: {BOARD_JSON} or null}}.",
    ),
)
def my_board_remove_command(ref: RefArg, json_out: JsonOption = False) -> None:
    from thresy.hangboard import store

    with _db(json_out) as conn:
        row, promoted = store.remove_board(conn, ref)
    lines = [f"removed: {store.board_ref(row)} {row['name']}"]
    if promoted:
        lines.append(f"default now: {store.board_ref(promoted)}")
    emit({"board": row, "default": promoted}, as_json=json_out, text="\n".join(lines))


# test ------------------------------------------------------------------------------------------


@app.command(
    "test",
    help=_help(
        """Record a finger-strength test: the largest load the athlete held for --seconds on
        one of the board's tests (coach hangboard board KEY lists them). Example: coach
        hangboard test two-arm-little-edges --added 12 --seconds 10 --rpe 8. Assistance
        (a pulley, feet on a chair): --assist 5. Prints S20 (the athlete's finger strength, %
        of body weight), the grade it suggests (approximate, about +-3 grades) and the change
        since the last and the first test. A plan needs a test at most 6 weeks old.""",
        """--grip KEY instead of a test records a maximal hang on any grip, to calibrate the
        load factor of that grip to the athlete (prints the personal factor). --grip test
        hangs need an S20 test within 6 weeks to calibrate.""",
        """Body weight: --weight, else the stored weight_kg, else Garmin's weigh-in within 30
        days; without one the test is refused. The test goes into a new logged session (climb,
        hangboard; --duration default 30 min, --rpe) or into --manual ID or --activity ID.
        --planned ID marks the planned retest done; without TEST it takes the retest's
        test.""",
        f"""--json: {{set: {SET_JSON}, stored: bool, board, test, grip, body_weight: {{weight_kg,
        source}}, s20: {{s20_pct, load_pct, depth_mm, seconds, factors}} or null, day_s20_pct,
        grade: {{ircra, label, band, s20_pct, sd_ircra, low, high}} or null, change:
        {{previous, first}}, calibration: {{board, grip, hands, prior, personal, efforts,
        observed, without_test, last}} or null, session: {{...}}, planned, notes}}.""",
    ),
)
def test_command(
    test_id: Annotated[
        str | None,
        typer.Argument(
            metavar="TEST",
            help="The board's test, e.g. two-arm-little-edges.",
            show_default=False,
        ),
    ] = None,
    grip: Annotated[
        str | None,
        typer.Option(
            "--grip", help="A grip key instead of a test, to calibrate it.", show_default=False
        ),
    ] = None,
    added: Annotated[
        float | None,
        typer.Option("--added", help="Weight added to the body, kg.", show_default=False),
    ] = None,
    assist: Annotated[
        float | None,
        typer.Option("--assist", help="Assistance (pulley, feet), kg.", show_default=False),
    ] = None,
    seconds: Annotated[
        float, typer.Option("--seconds", help="How long the hang lasted, s.")
    ] = 10.0,
    weight: WeightOption = None,
    board: BoardOption = None,
    day: DayOption = None,
    manual_id: ManualOption = None,
    activity_id: ActivityOption = None,
    duration: DurationOption = None,
    rpe: RpeOption = None,
    planned: PlannedOption = None,
    scale: ScaleOption = "font",
    note: NoteOption = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.hangboard import grades, history, rules, store, strength
    from thresy.tools import manual
    from thresy.tools.dates import short

    try:
        scale = grades.check_scale(scale)
    except grades.GradeError as exc:
        raise _bad(exc, json_out) from exc
    _check_weight(weight, json_out)
    if test_id and grip:
        raise _bad("give TEST or --grip, not both", json_out)
    if added is not None and assist is not None:
        raise _bad("give --added or --assist, not both", json_out)
    for name, value in (("--added", added), ("--assist", assist)):
        if value is not None and not 0 <= value <= 150:
            raise _bad(f"{name} is 0 to 150 kg", json_out)
    duration_s, rpe_value = _session_options(
        manual_id=manual_id, activity_id=activity_id, duration=duration, rpe=rpe, json_out=json_out
    )
    today = _today()
    given_day = _log_day(day, today, json_out)
    added_kg = (added or 0.0) - (assist or 0.0)
    notes: list[str] = []
    with _db(json_out) as conn:
        choice = store.choose_board(conn, board)
        b = choice.board
        if choice.mine is None:
            notes.append(
                f"note: {b.key} is not among the athlete's boards (coach hangboard my-board add"
                f" {b.key})"
            )
        workout = store.planned_hangboard(conn, planned) if planned is not None else None
        if workout is not None and not test_id and not grip:
            retest = workout["target"]["hangboard"].get("test") or {}
            test_id = retest.get("test")
        if not test_id and not grip:
            known = ", ".join(t.id for t in b.tests) or "none"
            raise BadOption(f"name the test (the {b.name} has: {known}) or give --grip KEY")
        grips = history.grip_map(b)
        if test_id:
            try:
                test = b.test(test_id)
            except KeyError:
                known = ", ".join(t.id for t in b.tests) or "none"
                raise BadOption(f"the {b.name} has no test {test_id!r} (known: {known})") from None
            the_grip = history.test_grip(b, test_id)
            hands = test.hands
            if not strength.TEST_SECONDS[0] <= seconds <= strength.TEST_SECONDS[1]:
                low, high = strength.TEST_SECONDS
                raise BadOption(f"test hangs last {low:g} to {high:g} s")
        else:
            if grip not in grips:
                raise BadOption(
                    f"the {b.name} has no grip {grip!r} (coach hangboard board {b.key} lists them)"
                )
            the_grip = grips[grip]
            hands = the_grip.hands
            if not 1 <= seconds <= 120:
                raise BadOption("a calibration hang lasts 1 to 120 s")
            if not the_grip.prescribed:
                notes.append(
                    f"warning: {the_grip.key} is not prescribed (monos and full crimp strain"
                    " the pulleys); recorded as told"
                )
        existing = _existing_session(conn, manual_id, activity_id)
        if existing is not None and given_day is not None and given_day != existing.date:
            raise BadOption(f"--date {given_day} but the session is on {existing.date}")
        the_day = existing.date if existing is not None else (given_day or today)
        if the_day > today:
            raise BadOption(f"{the_day} lies in the future: record tests that happened")
        weight_info = store.body_weight(conn, the_day, weight)
        bw = weight_info["weight_kg"]
        if bw + added_kg <= 0:
            raise BadOption("the assistance is at least the body weight: nothing was held")
        new = store.NewSet(
            date=the_day,
            board=b.key,
            grip=the_grip.key,
            hands=hands,
            protocol="test",
            sets=1,
            reps=1,
            hang_s=seconds,
            added_kg=added_kg,
            body_weight_kg=bw,
            effort="test",
            planned_id=planned,
            note=note,
        )
        with conn.transaction():
            session = existing or store.new_session(
                conn,
                day=the_day,
                duration_s=duration_s or TEST_SESSION_MIN * 60,
                rpe=rpe_value,
                note=None,
            )
            row, stored = store.add_sets(conn, session, [new])[0]
            planned_text = None
            planned_row = None
            if planned is not None:
                planned_row, planned_text = store.mark_done(conn, planned, session)
        if existing is None:  # read it again: the planned workout may link to it now
            session = replace(store.manual_session(conn, session.manual_id), new=session.new)
        rows = store.hangs(conn)
        notes += _neighbours(conn, the_day, session.manual_id)
    hang = history.Hang.from_row(row)
    result = history.test_result(hang)
    results = history.tests(rows)
    data: dict[str, Any] = {
        "set": _set_dict(row),
        "stored": stored,
        "board": b.key,
        "test": result.test_id if result else None,
        "grip": the_grip.key,
        "body_weight": weight_info,
        "s20": None,
        "day_s20_pct": None,
        "grade": None,
        "change": {"previous": None, "first": None},
        "calibration": None,
        "session": session.data,
        "planned": planned_row,
        "notes": notes,
    }
    load = "body weight" if added_kg == 0 else _kg(added_kg)
    what = f"test {result.test_id}" if result else f"calibration test on {the_grip.key}"
    lines = [
        f"{'stored' if stored else 'already stored'}: {what}, {b.name}, {short(the_day)}:"
        f" {seconds:g} s at {load}, body weight {bw:g} kg ({weight_info['source']})"
    ]
    if result is not None:
        day_best = history.best_by_day([r for r in results if r.date == the_day])[0]
        index = next(i for i, r in enumerate(history.best_by_day(results)) if r.date == the_day)
        change = history.change(history.best_by_day(results), index)
        grade, grade_line = _grade(day_best.s20, scale)
        c = result.conversion
        data.update(
            s20={**c.as_dict(), "test": result.test_id},
            day_s20_pct=round(day_best.s20, 1),
            grade=grade,
            change=change,
        )
        lines.append(
            f"S20: {result.s20:.1f} % of body weight ({c.load_pct:.1f} % held for"
            f" {c.seconds:g} s on {c.depth_mm:g} mm, {c.arms} {'arms' if c.arms == 2 else 'arm'})"
        )
        if day_best.hang.id != hang.id:
            lines.append(f"the day's best test counts: S20 {day_best.s20:.1f} %")
        lines.append(f"grade: {grade_line}")
        prev, first = change["previous"], change["first"]
        if prev is None:
            lines.append("change: the first test")
        else:
            text = (
                f"change: {_signed(prev['change_pct'])} points since {short(prev['date'])}"
                f" ({prev['s20_pct']:.1f} %)"
            )
            if first["date"] != prev["date"]:
                text += (
                    f", {_signed(first['change_pct'])} since the first test"
                    f" {short(first['date'])} ({first['s20_pct']:.1f} %)"
                )
            lines.append(text)
    else:
        calibration = history.calibrate(rows, results).get((b.key, the_grip.key, hands))
        if calibration is not None:
            data["calibration"] = calibration.as_dict()
            mine = next((o for o in calibration.observations if o.hang.id == hang.id), None)
            if mine is not None:
                lines.append(
                    f"held {mine.capacity10_pct:.1f} % of body weight for 10 s; S20"
                    f" {mine.test.s20:.1f} ({short(mine.test.date)}) -> factor {mine.factor:.3f}"
                )
            else:
                lines.append(
                    f"no S20 test within {rules.S20_MAX_AGE_DAYS:g} days of"
                    f" {short(the_day)}: stored, but it calibrates the grip only with a test"
                    " nearby (coach hangboard test TEST)"
                )
            lines.append(
                f"grip factor: model {calibration.prior:.3f}, personal {calibration.personal:.3f}"
                f" from {calibration.n} effort{'s' if calibration.n != 1 else ''} (the model"
                f" counts as {rules.PRIOR_WEIGHT:g})"
            )
    lines.append(
        f"session: {manual.line(session.data) if session.manual_id else session.text}"
        + (" (new)" if session.new else "")
    )
    if planned_text:
        lines.append(planned_text)
    lines += notes
    emit(data, as_json=json_out, text="\n".join(lines))


# log -------------------------------------------------------------------------------------------


def _estimate_s(groups: Sequence[Any]) -> int:
    """A session's time from its groups: their hangs and rests, the warm-up and the rests
    between groups, rounded up to 5 min."""
    total = LOG_WARMUP_MIN * 60 + GROUP_REST_MIN * 60 * max(len(groups) - 1, 0)
    for g in groups:
        per_set = g.reps * g.hang_s + (g.reps - 1) * (g.rest_s or 0)
        total += g.sets * per_set + (g.sets - 1) * (g.set_rest_s or 0)
    return int(300 * math.ceil(total / 300))


@app.command(
    "log",
    help=_help(
        """Log hangboard work the athlete did, one --set per group of identical hangs. Example
        (five max hangs of 10 s on the little edges, half crimp, +12 kg, the last one failed,
        3 min rest): coach hangboard log --set "little-edge:4F:half-crimp 5x1 10s/3min +12kg
        fail=5" --rpe 7. Repeaters: --set "big-edge:4F:open 4x6 7s/3s/3min -3kg".""",
        """--set: GRIP SETSxREPS HANG/REST/SET_REST LOAD EFFORT. GRIP is a grip key of the
        board (coach hangboard board KEY). SETSxREPS: 5x1 five single hangs, 4x6 four sets of
        six. Times: 10s, 10, 3min, 1:30; with one hang per set the second time is the rest
        between sets. LOAD: +12kg added, -5kg assistance, bw (default). EFFORT: max (a hang
        failed or nothing was left), reserve (default) or easy; fail=N marks hang N of the
        group failed and makes it max. Also: max-hang, repeater or other (else inferred),
        one-arm.""",
        """--effort, --failed-rep and --protocol apply to sets that do not say (--failed-rep
        only with one --set). --planned ID logs the planned session: without --set it copies
        the prescription (effort reserve) and marks the workout done; record a planned retest
        with coach hangboard test instead.""",
        """Grips are checked against the board; monos and full crimp are logged with a
        warning. Body weight: --weight, else the stored weight_kg, else Garmin's weigh-in.
        The hangs go into a new logged session (climb, hangboard; --duration default
        estimated, --rpe: ask the athlete once) or into --manual ID or --activity ID. max and
        test efforts calibrate the grips; reserve and easy do not. The same group in the
        same session is stored once.""",
        f"""--json: {{stored: [{SET_JSON} plus new], session: {{...}}, planned, notes}}.""",
    ),
)
def log_command(
    set_lines: Annotated[
        list[str] | None,
        typer.Option(
            "--set",
            help="One group: GRIP SETSxREPS HANG/REST/SET_REST LOAD EFFORT; repeatable.",
            show_default=False,
        ),
    ] = None,
    effort: Annotated[
        str | None,
        typer.Option(
            "--effort",
            help="max, reserve or easy, for sets that do not say. Default: reserve.",
            show_default=False,
        ),
    ] = None,
    failed_rep: Annotated[
        int | None,
        typer.Option(
            "--failed-rep", help="The hang that failed (1 = the first).", show_default=False
        ),
    ] = None,
    protocol: Annotated[
        str | None,
        typer.Option(
            "--protocol",
            help="max-hang, repeater or other, for sets that do not say. Default: inferred.",
            show_default=False,
        ),
    ] = None,
    weight: WeightOption = None,
    board: BoardOption = None,
    day: DayOption = None,
    manual_id: ManualOption = None,
    activity_id: ActivityOption = None,
    duration: DurationOption = None,
    rpe: RpeOption = None,
    planned: PlannedOption = None,
    note: NoteOption = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.hangboard import history, sets, store
    from thresy.tools import manual

    _check_weight(weight, json_out)
    set_lines = set_lines or []
    if not set_lines and planned is None:
        raise _bad(f"give at least one --set ({sets.SYNTAX}) or --planned ID", json_out)
    if failed_rep is not None and len(set_lines) != 1:
        raise _bad("--failed-rep goes with exactly one --set; else use fail=N in each", json_out)
    if effort is not None and effort not in sets.LOG_EFFORTS:
        raise _bad(f"--effort is one of {', '.join(sets.LOG_EFFORTS)}", json_out)
    if protocol is not None and protocol not in sets.LOG_PROTOCOLS:
        raise _bad(f"--protocol is one of {', '.join(sets.LOG_PROTOCOLS)}", json_out)
    try:
        specs = [
            sets.resolve(
                sets.parse_set(line), effort=effort, protocol=protocol, failed_rep=failed_rep
            )
            for line in set_lines
        ]
    except sets.SetError as exc:
        raise _bad(exc, json_out) from exc
    duration_s, rpe_value = _session_options(
        manual_id=manual_id, activity_id=activity_id, duration=duration, rpe=rpe, json_out=json_out
    )
    today = _today()
    given_day = _log_day(day, today, json_out)
    notes: list[str] = []
    with _db(json_out) as conn:
        workout = store.planned_hangboard(conn, planned) if planned is not None else None
        prescription = workout["target"]["hangboard"] if workout else None
        if prescription is not None and not specs:
            if prescription.get("session") == "test":
                retest = (prescription.get("test") or {}).get("test", "TEST")
                raise BadOption(
                    f"planned #{planned} is a retest: record it with coach hangboard test"
                    f" {retest} --added KG --planned {planned}"
                )
            specs = [
                sets.SetSpec(
                    grip=g["grip"],
                    sets=int(g["sets"]),
                    reps=int(g["reps"]),
                    hang_s=float(g["hang_s"]),
                    rest_s=g.get("rest_s"),
                    set_rest_s=g.get("set_rest_s"),
                    added_kg=float(g["added_kg"]),
                    effort=effort or "reserve",
                    protocol=g.get("protocol") or "other",
                    hands=int(g.get("hands") or 2),
                )
                for g in prescription.get("groups") or []
            ]
            if not specs:
                raise BadOption(f"planned #{planned} prescribes no hangs: log them with --set")
        board_ref = board
        if board_ref is None and prescription is not None:
            board_ref = prescription.get("board")
        choice = store.choose_board(conn, board_ref)
        b = choice.board
        if choice.mine is None:
            notes.append(
                f"note: {b.key} is not among the athlete's boards (coach hangboard my-board add"
                f" {b.key})"
            )
        grips = history.grip_map(b)
        for spec in specs:
            g = grips.get(spec.grip)
            if g is None:
                stem = spec.grip.split(":")[0]
                similar = [k for k in grips if k.startswith(f"{stem}:")][:8]
                hint = f" (on {stem}: {', '.join(similar)})" if similar else ""
                raise BadOption(
                    f"the {b.name} has no grip {spec.grip!r}{hint}; coach hangboard board"
                    f" {b.key} lists them"
                )
            if spec.hands == 2 and g.hands == 1:
                raise BadOption(f"{g.key} is a one-arm grip")
            if not g.prescribed:
                notes.append(
                    f"warning: {g.key} is not prescribed (monos and full crimp strain the"
                    " pulleys); logged as told"
                )
        existing = _existing_session(conn, manual_id, activity_id)
        if existing is not None and given_day is not None and given_day != existing.date:
            raise BadOption(f"--date {given_day} but the session is on {existing.date}")
        the_day = existing.date if existing is not None else (given_day or today)
        weight_info = store.body_weight(conn, the_day, weight)
        bw = weight_info["weight_kg"]
        groups = []
        for spec in specs:
            if bw + spec.added_kg <= 0:
                raise BadOption(f"{spec.grip}: the assistance is at least the body weight")
            groups.append(
                store.NewSet(
                    date=the_day,
                    board=b.key,
                    grip=spec.grip,
                    hands=spec.hands or grips[spec.grip].hands,
                    protocol=spec.protocol or "other",
                    sets=spec.sets,
                    reps=spec.reps,
                    hang_s=spec.hang_s,
                    rest_s=spec.rest_s if spec.reps > 1 else None,
                    set_rest_s=spec.set_rest_s,
                    added_kg=spec.added_kg,
                    body_weight_kg=bw,
                    effort=spec.effort or "reserve",
                    failed_rep=spec.failed_rep,
                    planned_id=planned,
                    note=note,
                )
            )
        if existing is None:
            garmin = manual.garmin_same_day(conn, the_day, "climb")
            garmin += manual.garmin_same_day(conn, the_day, "strength")
            for a in garmin:
                notes.append(
                    f"note: Garmin has {a['type']} that day (activity {a['activity_id']}): if"
                    " the hangs were part of it, log them with --activity"
                    f" {a['activity_id']} instead"
                )
        planned_minutes = (workout["target"].get("duration_min") if workout else None) or 0
        with conn.transaction():
            session = existing or store.new_session(
                conn,
                day=the_day,
                duration_s=duration_s or int(planned_minutes * 60) or _estimate_s(groups),
                rpe=rpe_value,
                note=None,
            )
            stored = store.add_sets(conn, session, groups)
            planned_row, planned_text = (None, None)
            if planned is not None:
                planned_row, planned_text = store.mark_done(conn, planned, session)
        if existing is None:  # read it again: the planned workout may link to it now
            session = replace(store.manual_session(conn, session.manual_id), new=session.new)
        notes += _neighbours(conn, the_day, session.manual_id)
    lines = [f"{'stored' if new else 'already stored'}: {_set_text(row)}" for row, new in stored]
    lines.append(
        f"session: {manual.line(session.data) if session.manual_id else session.text}"
        + (" (new)" if session.new else "")
    )
    lines.append(f"body weight {bw:g} kg ({weight_info['source']})")
    if planned_text:
        lines.append(planned_text)
    if session.new and rpe_value is None:
        lines.append(
            "no RPE: ask the athlete how hard the session was (1-10) and set it with coach"
            f" manual change {session.manual_id} --rpe N"
        )
    lines += notes
    data = {
        "stored": [{**_set_dict(row), "new": new} for row, new in stored],
        "session": session.data,
        "body_weight": weight_info,
        "planned": planned_row,
        "notes": notes,
    }
    emit(data, as_json=json_out, text="\n".join(lines))


# plan ------------------------------------------------------------------------------------------


@app.command(
    "plan",
    help=_help(
        """A block of hangboard sessions on the athlete's board, with loads from their last
        test. Prints it; --save writes the sessions to the plan (planned workouts, kind
        hangboard, sport climb), where coach plan show lists them and coach hangboard log
        --planned ID logs them. Example: coach hangboard plan --weeks 4 --per-week 2 --goal
        mixed --age 30 --years-climbing 5 --save.""",
        """Needs a test at most 6 weeks old (coach hangboard test); loads always come from it,
        never from a grade. --age and --years-climbing are required. Refused: under 16, less
        than a year of climbing (just climb), --finger-injury (see a physiotherapist first),
        two hangboard days in a row (at least 48 h between sessions, also against hangboard
        sessions already logged or planned: --save refuses, the print warns). With 1-2 years
        of climbing: repeaters only. Monos, full crimp and one-arm grips are never
        prescribed.""",
        """--goal strength: max hangs (10 s at the load held for 13 s, 3 min rest; sets 4, 5,
        6 over the build weeks at 95, 100 and 102.5 %); mixed: the second session of each week
        is repeaters; endurance: repeaters (7 s on, 3 s off, 6 hangs a set, at 65 % of the 10 s
        maximum). The last week is a deload (85 %), the last session a retest. Every session
        starts with a written-out warm-up. --focus edges, pockets or mixed chooses the grips:
        those on which the athlete's 13 s maximum lies near 120 % of body weight. Calibrated
        grips (coach hangboard test --grip, max efforts) use the athlete's own factor.""",
        """--start: the block's first day (default: the next Monday, today included); weeks
        run seven days from it. --days mon,thu sets the weekdays (default by --per-week: tue;
        mon,thu; mon,wed,fri).""",
        """--json: {board, board_name, s20_pct, body_weight_kg, goal, focus, weeks, per_week,
        days, start, end, grips: {max-hang, repeater: [{grip, label, factor, calibrated,
        capacity13_pct, capacity10_pct, in_window}]}, candidates, sessions: [{date, week,
        index, number, kind, deload, title, description, duration_min, target}], notes, test:
        {date, test, s20_pct, days_old}, grade, body_weight, conflicts: [{date, other, what}],
        saved: [planned workout] or null}. Refusals: {error, refused: REASON}.""",
    ),
)
def plan_command(
    age: Annotated[
        float,
        typer.Option("--age", help="The athlete's age in years.", show_default=False),
    ],
    years_climbing: Annotated[
        float,
        typer.Option("--years-climbing", help="Years of regular climbing.", show_default=False),
    ],
    board: BoardOption = None,
    start: Annotated[
        str | None,
        typer.Option(
            "--start",
            help="First day of the block: YYYY-MM-DD, today, tomorrow, a weekday (the next"
            " one) or +N days. Default: the next Monday, today included.",
            show_default=False,
        ),
    ] = None,
    weeks: Annotated[int, typer.Option("--weeks", help="Weeks of the block, 2 to 6.")] = 4,
    per_week: Annotated[
        int | None,
        typer.Option("--per-week", help="Sessions a week, 1 to 3. Default: 2.", show_default=False),
    ] = None,
    days: Annotated[
        str | None,
        typer.Option(
            "--days", help="Weekdays, e.g. mon,thu. Default by --per-week.", show_default=False
        ),
    ] = None,
    goal: Annotated[str, typer.Option("--goal", help="strength, mixed or endurance.")] = "strength",
    focus: Annotated[str, typer.Option("--focus", help="edges, pockets or mixed.")] = "edges",
    finger_injury: Annotated[
        bool,
        typer.Option("--finger-injury", help="A finger is injured or hurts: no plan."),
    ] = False,
    weight: WeightOption = None,
    scale: ScaleOption = "font",
    save: Annotated[bool, typer.Option("--save", help="Write the sessions to the plan.")] = False,
    json_out: JsonOption = False,
) -> None:
    from thresy.hangboard import grades, history, planner, rules, store
    from thresy.tools import plan as plan_tools
    from thresy.tools.dates import parse_day, short

    if not 0 < age < 120 or not 0 <= years_climbing < 100:
        raise _bad("--age and --years-climbing take years", json_out)
    _check_weight(weight, json_out)
    try:
        scale = grades.check_scale(scale)
        weekdays, per = planner.parse_days(days, per_week)
        planner.check_options(goal=goal, focus=focus, weeks=weeks, per_week=per)
    except (grades.GradeError, planner.PlanInputError) as exc:
        raise _bad(exc, json_out) from exc
    athlete = planner.Athlete(age, years_climbing, finger_injury)
    try:
        planner.check_athlete(athlete)
        planner.check_days(weekdays)
    except planner.Refusal as exc:
        raise _refuse(exc.reason, exc.message, json_out) from exc
    except planner.PlanInputError as exc:
        raise _bad(exc, json_out) from exc
    today = _today()
    if start is None:
        first_day = today + timedelta(days=(7 - today.weekday()) % 7)
    else:
        try:
            first_day = parse_day(start, today)
        except ValueError as exc:
            raise _bad(exc, json_out) from exc
        if first_day < today:
            raise _bad(f"--start {first_day} lies in the past", json_out)
    with _db(json_out) as conn:
        choice = store.choose_board(conn, board)
        b = choice.board
        rows = store.hangs(conn, last=today)
        results = history.tests(rows)
        days_best = history.best_by_day(results)
        latest = days_best[-1] if days_best else None
        if latest is None or (today - latest.date).days > rules.S20_MAX_AGE_DAYS:
            known = ", ".join(t.id for t in b.tests) or "a test"
            first_test = b.tests[0].id if b.tests else "TEST"
            age_text = (
                f"the last, on {short(latest.date)}, is {(today - latest.date).days} days old"
                if latest
                else "there is none"
            )
            raise _refuse(
                "no-recent-test",
                f"a plan needs a finger-strength test at most {rules.S20_MAX_AGE_DAYS:g} days"
                f" old, and {age_text}. Test first: coach hangboard test {first_test}"
                f" --added KG --seconds 10 (the {b.name} has {known}); or plan a test session"
                " with coach plan add.",
                json_out,
            )
        calibrations = history.calibrate(rows, results)
        overrides = history.overrides(calibrations, b.key)
        try:
            weight_info = store.body_weight(conn, today, weight)
        except store.HangboardError:
            if weight is not None:
                raise
            weight_info = {
                "weight_kg": latest.hang.body_weight_kg,
                "source": f"the test of {latest.date}",
            }
        same_board = latest.hang.board == b.key
        test_id = latest.test_id if same_board else (b.tests[0].id if b.tests else "")
        test_seconds = latest.hang.hang_s if same_board else 10.0
        context = {
            "s20_pct": round(latest.s20, 1),
            "s20_date": latest.date.isoformat(),
            "body_weight_kg": weight_info["weight_kg"],
            "goal": goal,
            "focus": focus,
        }
        try:
            plan = planner.make_plan(
                board=b,
                s20=latest.s20,
                test_id=test_id,
                test_seconds=test_seconds,
                body_kg=weight_info["weight_kg"],
                athlete=athlete,
                goal=goal,
                focus=focus,
                weeks=weeks,
                per_week=per,
                days=weekdays,
                start=first_day,
                overrides=overrides,
                context=context,
            )
        except planner.PlanInputError as exc:
            raise BadOption(str(exc)) from exc
        except planner.Refusal as exc:
            raise _refuse(exc.reason, exc.message, json_out) from exc
        dates = [s.date for s in plan.sessions]
        min_days = math.ceil(rules.MIN_REST_H / 24)
        others = store.hangboard_days(conn, *store.adjacent_window(dates, min_days))
        conflicts = store.too_close(dates, others, min_days)
        if save and conflicts:
            listed = "; ".join(
                f"{short(d)} next to {short(o)} ({', '.join(w)})" for d, o, w in conflicts
            )
            raise _refuse(
                "days-in-a-row",
                f"the plan puts hangboard days next to hangboard work already logged or planned"
                f" ({listed}): fingers need at least {rules.MIN_REST_H:g} h between sessions."
                " Move or delete the old workouts (coach plan move, coach plan delete) or"
                " choose another --start or --days.",
                json_out,
            )
        saved = None
        if save:
            with conn.transaction():
                saved = [
                    plan_tools.add(
                        conn,
                        day=s.date,
                        title=s.title,
                        kind=store.HANGBOARD_KIND,
                        description=s.description(),
                        target=s.target(),
                        sport="climb",
                    )
                    for s in plan.sessions
                ]
    grade, grade_line = _grade(latest.s20, scale)
    data = plan.as_dict()
    data.update(
        test={
            "date": latest.date,
            "test": latest.test_id,
            "board": latest.hang.board,
            "s20_pct": round(latest.s20, 1),
            "days_old": (today - latest.date).days,
        },
        grade=grade,
        body_weight=weight_info,
        conflicts=[{"date": d, "other": o, "what": w} for d, o, w in conflicts],
        saved=saved,
    )
    emit(data, as_json=json_out, text=_plan_text(plan, data, grade_line, saved))


def _plan_text(
    plan: Any, data: Mapping[str, Any], grade_line: str, saved: Sequence[Mapping[str, Any]] | None
) -> str:
    from thresy.hangboard import planner
    from thresy.tools.dates import short

    test = data["test"]
    bw = data["body_weight"]
    days = ", ".join(planner.DAY_NAMES[d] for d in plan.days)
    lines = [
        f"Hangboard plan on the {plan.board.name}: {plan.weeks} weeks from {short(plan.start)},"
        f" {plan.per_week} session{'s' if plan.per_week > 1 else ''} a week ({days}), goal"
        f" {plan.goal}, focus {plan.focus}.",
        f"From the test of {short(test['date'])} ({test['test']}, {test['days_old']} days ago):"
        f" S20 {test['s20_pct']:.1f} % of body weight; body weight {bw['weight_kg']:g} kg"
        f" ({bw['source']}).",
        f"Grade: {grade_line}. Loads come from the test, not the grade.",
    ]
    for kind, grips in plan.grips.items():
        listed = ", ".join(
            f"{planner.grip_label(c.grip)} {c.capacity13_pct:.0f} %"
            + (" (calibrated)" if c.calibrated else "")
            for c in grips
        )
        lines.append(
            f"Grips for {planner.SESSION_WORDS[kind]} (13 s maximum, % of body weight): {listed}."
        )
    for s in plan.sessions:
        lines += ["", f"{short(s.date)}  {s.title}  (about {s.duration_min} min)"]
        lines += [f"    {line}" for line in s.description().splitlines()[1:]]
    if plan.notes or data["conflicts"]:
        lines.append("")
    lines += [f"note: {n}" for n in plan.notes]
    for c in data["conflicts"]:
        lines.append(
            f"warning: {short(c['date'])} lies next to hangboard work on {short(c['other'])}"
            f" ({', '.join(c['what'])}): at least 48 h between sessions; --save refuses this"
        )
    lines.append("")
    if saved:
        lines.append(f"saved {len(saved)} planned workouts:")
        lines += [f"    #{w['id']} {short(w['date'])} {w['title']}" for w in saved]
        lines.append(
            "Log each with coach hangboard log --planned ID (the retest: coach hangboard"
            " test --planned ID)."
        )
    else:
        lines.append(
            f"Not saved: add --save to write the {len(plan.sessions)} sessions to the plan."
        )
    return "\n".join(lines)


# list and delete -------------------------------------------------------------------------------


@app.command(
    "list",
    help=_help(
        """The hangs logged in the last --days days (today included), by day and session,
        with the ids that coach hangboard delete takes.""",
        f"""--json: {{from, to, sets: [{SET_JSON}], sessions, hangs, time_under_tension_s}}.""",
    ),
)
def list_command(
    days: Annotated[int, typer.Option("--days", help="Days shown, up to today.", min=1)] = 28,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import fmt
    from thresy.hangboard import history, store
    from thresy.tools.dates import short

    last = _today()
    first = last - timedelta(days=days - 1)
    with _db(json_out) as conn:
        rows = store.set_rows(conn, first=first, last=last)
    hangs = [history.Hang.from_row(r) for r in rows]
    sessions = {h.session for h in hangs}
    tut = sum(h.tut_s for h in hangs)
    lines = []
    current = None
    for r, h in zip(rows, hangs, strict=True):
        key = (r["date"], h.session)
        if key != current:
            current = key
            where = f"logged session #{h.manual_id}" if h.manual_id else f"activity {h.activity_id}"
            lines.append(f"{short(r['date'])} ({where}, {r['board']})")
        lines.append(f"    {_set_text(r)}")
    lines.append(
        f"{len(sessions)} sessions, {sum(h.hangs for h in hangs)} hangs,"
        f" {fmt.duration(tut)} under tension ({first} to {last})"
        if rows
        else f"no hangs logged from {first} to {last}"
    )
    data = {
        "from": first,
        "to": last,
        "sets": [_set_dict(r) for r in rows],
        "sessions": len(sessions),
        "hangs": sum(h.hangs for h in hangs),
        "time_under_tension_s": tut,
    }
    emit(data, as_json=json_out, text="\n".join(lines))


@app.command(
    "delete",
    help=_help(
        """Delete one logged group of hangs by its id (coach hangboard list). The session
        stays; delete it with coach manual delete if it held nothing else.""",
        f"--json: {{deleted: {SET_JSON}}}.",
    ),
)
def delete_command(
    set_id: Annotated[int, typer.Argument(metavar="ID", help="The hang group's id.")],
    json_out: JsonOption = False,
) -> None:
    from thresy.hangboard import store

    with _db(json_out) as conn:
        row = store.delete_set(conn, set_id)
    emit({"deleted": _set_dict(row)}, as_json=json_out, text=f"deleted: {_set_text(row)}")
