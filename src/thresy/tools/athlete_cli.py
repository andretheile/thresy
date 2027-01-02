"""``coach athlete thresholds show|set|history|delete``: the athlete's dated reference values;
``coach athlete cycle log|show|delete``: the period starts the athlete reports (opt-in);
``coach athlete log add|show|delete``: what the athlete reports about an evening (opt-in).

Mounted at the top level of ``coach`` through :mod:`thresy.tools.cli`, next to ``coach plan``:
like the plan, the thresholds are something the coach writes with its own role
(``coach_agent`` may change ``athlete_thresholds``), whereas everything under
``coach analysis`` only reads. The rules (which value is in force on a day, the observed
fallbacks) live in :mod:`thresy.analysis.thresholds`; the zones built on them in
:mod:`thresy.analysis.zones`. Neither imports pandas.
The cycle log is read by :mod:`thresy.analysis.cycle`, and only while ``COACH_CYCLE_TRACKING`` is
on; the lifestyle log by :mod:`thresy.analysis.lifestyle`, only while
``COACH_LIFESTYLE_TRACKING`` is on.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Annotated, Any

import typer

from thresy import catalog
from thresy.cli import JsonOption, emit, fail
from thresy.tools.dates import DAY_HELP


def _help(*paragraphs: str) -> str:
    """One line per paragraph, so the terminal wraps it cleanly. No square brackets: the help
    renderer would read them as markup."""
    return "\n\n".join(" ".join(p.split()) for p in paragraphs)


app = typer.Typer()

ATHLETE_HELP = _help(
    """What the coach knows about the athlete as numbers: thresholds, their cycle log, and
    what they report about an evening (alcohol, late meals, ...).""",
)
THRESHOLDS_HELP = _help(
    """The athlete's thresholds with the day each applies from: maximum, resting and lactate
    threshold heart rate (max_hr, resting_hr, lthr, in bpm), threshold pace for runs
    (threshold_pace_s_per_km), FTP for rides (ftp_w), critical swim speed
    (css_s_per_100m), vo2max and weight_kg.""",
    """The value for a day is the newest one from on or before that day; a value for the sport
    in question comes before a value for every sport. Store a new value with set when a test,
    a race or the athlete gives one (a correction is a new value too); history shows what was
    in force when. Without a stored value, max_hr and resting_hr are observed from the data
    (the 98th percentile of the activities' maximum heart rate over 365 days; the median of
    Garmin's resting heart rate over 28 days) and labelled observed: say so when you use
    them.""",
    "Zones (heart rate, power, pace) built on them: coach athlete thresholds show --sport S.",
)

CYCLE_HELP = _help(
    """Period starts and ends the athlete tells you about, next to what Garmin knows: log
    one when they mention it (coach athlete cycle log yesterday), so that coach analysis cycle
    and the recovery evaluations know their cycle day. An entry wins over a Garmin start within 3
    days. --kind none records a cycle without a bleed (e.g. on hormonal contraception).""",
    """Only with COACH_CYCLE_TRACKING on (the athlete's opt-in): otherwise every command says
    that tracking is off, stores nothing and exits 0.""",
)

LOG_HELP = _help(
    """What the athlete tells you about an evening, for the context of the night after it:
    alcohol (--amount in standard drinks), late_meal, heavy_meal, caffeine_late (--amount in
    servings), stress, travel, short_night_planned (a short night by choice), other (--note
    says what). Log it only when the athlete agrees. --date is the evening's date (default
    yesterday: the evening before last night). Garmin's own lifestyle logging is merged in: an
    entry here replaces Garmin's of the same kind and date.""",
    """coach analysis night and readiness list the evening's entries when a night is below
    normal; coach analysis lifestyle compares the nights after each kind with the others.""",
    """Only with COACH_LIFESTYLE_TRACKING on (the athlete's opt-in): otherwise every command
    says that tracking is off, stores nothing and exits 0.""",
)

thresholds_app = typer.Typer(help=THRESHOLDS_HELP, no_args_is_help=True)
cycle_app = typer.Typer(help=CYCLE_HELP, no_args_is_help=True)
log_app = typer.Typer(help=LOG_HELP, no_args_is_help=True)
athlete_app = typer.Typer(help=ATHLETE_HELP, no_args_is_help=True)
athlete_app.add_typer(thresholds_app, name="thresholds")
athlete_app.add_typer(cycle_app, name="cycle")
athlete_app.add_typer(log_app, name="log")
app.add_typer(athlete_app, name="athlete")

SportOption = Annotated[
    str | None,
    typer.Option(
        "--sport",
        help="A sport family (run, ride, swim, ...); all = the values for every sport only.",
        show_default=False,
    ),
]


@contextmanager
def _db(
    json_out: bool, table: str = "athlete_thresholds", what: str = "the thresholds"
) -> Iterator[Any]:
    """A connection with the caller's role; known errors become a clean ``error: …`` exit."""
    import psycopg

    from thresy import db
    from thresy.analysis.cycle import CycleError
    from thresy.analysis.lifestyle import LifestyleError
    from thresy.analysis.thresholds import ThresholdError
    from thresy.config import ConfigError

    try:
        with db.connect() as conn:
            yield conn
    except (ThresholdError, CycleError, LifestyleError, ConfigError) as exc:
        raise fail(str(exc), as_json=json_out) from exc
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction) as exc:
        message = f"this database role may not change {what} (permission denied)"
        raise fail(message, as_json=json_out) from exc
    except psycopg.errors.UndefinedTable as exc:
        message = f"the table {table} is missing: run coach db migrate"
        raise fail(message, as_json=json_out) from exc
    except psycopg.Error as exc:
        detail = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        raise fail(f"database error: {detail}", as_json=json_out) from exc


def _day(text: str | None, json_out: bool) -> date:
    from thresy.tools.dates import local_today, parse_day

    today = local_today()
    if text is None:
        return today
    try:
        return parse_day(text, today)
    except ValueError as exc:
        raise fail(str(exc), as_json=json_out) from exc


def _sport(text: str | None, json_out: bool) -> str | None:
    """A family, ``all`` (returned as is), or None."""
    from thresy.analysis.thresholds import ALL_SPORTS
    from thresy.sports import SPORTS

    if text is None:
        return None
    value = text.strip().lower()
    if value != ALL_SPORTS and value not in SPORTS:
        known = ", ".join(SPORTS)
        raise fail(f"unknown sport {text!r}; use one of {known} or all", as_json=json_out, code=2)
    return value


def _line(t: Any) -> str:
    sport = t.sport or "all sports"
    if t.source == "observed":
        return f"{t.metric:<24} {t.text:<14} observed: {t.basis}"
    note = f" ({t.note})" if t.note else ""
    return f"{t.metric:<24} {t.text:<14} {sport}, from {t.valid_from}, {t.source} #{t.id}{note}"


@catalog.evaluation(
    "coach athlete thresholds show [--sport S] [--day D]",
    question=(
        "Which thresholds (max, resting and threshold heart rate, threshold pace, FTP, CSS) are"
        " in force, from when and from which source, and which training zones follow?"
    ),
    group="helpers",
    sports="all",
    outputs=("thresholds", "zones", "metric", "value", "source", "valid_from", "low_bpm"),
    doc="docs/analysis.md#thresholds-and-zones",
)
@thresholds_app.command(
    "show",
    help=_help(
        """The thresholds in force on a day (default today). With --sport: one value per metric
        for that sport (its own value before the one for every sport), and the zones built on
        them: power from ftp_w, pace from threshold_pace_s_per_km for run and walk, and heart
        rate from what is stored, a stored value before an observed one: % of lthr when an
        lthr is stored, else heart-rate reserve (hrr) when max_hr and resting_hr are both
        stored, else % of max_hr (observed when none is stored). --hr-model picks a model
        instead. Without --sport: every stored value in force, per sport.""",
        """--json: {day, sport, thresholds: [{id, metric, value, unit, text, sport, valid_from,
        source, note, basis, n}], hr_model, zones}; hr_model (only with --sport) is {model,
        reason}: which heart-rate model and why. zones (only with --sport) has hr, power and
        pace, each null or {kind, model, unit, source, basis, zones: [{zone, name, low_bpm,
        high_bpm}]} (low_w/high_w for power, low_s_per_km/high_s_per_km for pace: Z1 is the
        slowest), and missing: why a kind has no zones. A source of observed means taken from
        the data, not measured.""",
    ),
)
def show_command(
    sport: SportOption = None,
    day: Annotated[
        str | None, typer.Option("--day", help=f"{DAY_HELP}. Default: today.", show_default=False)
    ] = None,
    hr_model: Annotated[
        str | None,
        typer.Option(
            "--hr-model",
            help="pct_lthr, hrr or pct_max_hr. Default: chosen from what is stored.",
            show_default=False,
        ),
    ] = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import thresholds as th
    from thresy.analysis import zones

    when = _day(day, json_out)
    family = _sport(sport, json_out)
    if hr_model is not None and hr_model not in zones.HR_MODELS:
        known = ", ".join(zones.HR_MODELS)
        raise fail(f"unknown --hr-model {hr_model!r}; use one of {known}", as_json=json_out, code=2)
    with _db(json_out) as conn:
        if family is None:
            found = th.all_in_force(conn, when)
            in_force, choice = None, None
        else:
            target = None if family == th.ALL_SPORTS else family
            values = th.for_sport(conn, when, target)
            found = [t for t in values.values() if t is not None]
            in_force = zones.zones_in_force(conn, target, when, hr_model=hr_model)
            model, reason = (
                (hr_model, "asked for with --hr-model")
                if hr_model
                else zones.default_hr_model(values)
            )
            choice = {"model": model, "reason": reason}
    data: dict[str, Any] = {
        "day": when,
        "sport": family,
        "thresholds": [t.as_dict() for t in found],
        "hr_model": choice,
        "zones": in_force.as_dict() if in_force else None,
    }
    lines = [f"thresholds in force on {when}" + (f" for {family}" if family else "") + ":"]
    lines += [_line(t) for t in found] or [
        "(none stored; coach athlete thresholds set METRIC VALUE)"
    ]
    if in_force is not None:
        for kind in ("hr", "power", "pace"):
            zone_set = getattr(in_force, kind)
            if zone_set is not None:
                lines.append(zones.zones_text(zone_set))
            elif kind != "pace" or family in ("run", "walk"):
                lines.append(f"no {kind} zones: {in_force.missing[kind]}")
            if kind == "hr" and choice is not None:
                lines.append(f"  heart-rate model {choice['model']}: {choice['reason']}")
    emit(data, as_json=json_out, text="\n".join(lines))


@catalog.evaluation(
    "coach athlete thresholds history [METRIC] [--sport S]",
    question="How have the athlete's thresholds (e.g. max HR, threshold pace, FTP) changed?",
    group="helpers",
    sports="all",
    outputs=("thresholds", "metric", "value", "valid_from", "source", "note"),
    doc="docs/analysis.md#thresholds-and-zones",
)
@thresholds_app.command(
    "history",
    help=_help(
        """Every stored value, newest first: id, metric, value, sport, from, source, note. With
        METRIC only that metric; with --sport that sport's values and those for every sport.
        Observed values are not stored and do not appear here (show lists them).""",
        "--json: {metric, sport, thresholds: [{id, metric, value, unit, text, ...}]}.",
    ),
)
def history_command(
    metric: Annotated[
        str | None, typer.Argument(help="e.g. max_hr, lthr, ftp_w.", show_default=False)
    ] = None,
    sport: SportOption = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import thresholds as th

    family = _sport(sport, json_out)
    with _db(json_out) as conn:
        found = th.history(conn, metric, family)
    data = {"metric": metric, "sport": family, "thresholds": [t.as_dict() for t in found]}
    text = "\n".join(_line(t) for t in found) or "no thresholds stored"
    emit(data, as_json=json_out, text=text)


@thresholds_app.command(
    "set",
    help=_help(
        """Store a threshold from a day on: coach athlete thresholds set lthr 172 --from
        2030-04-02 --note "30 min test". Paces also as m:ss: set threshold_pace_s_per_km 4:05,
        set css_s_per_100m 1:45.""",
        """--sport defaults to run for threshold_pace_s_per_km, ride for ftp_w, swim for
        css_s_per_100m, every sport otherwise; --sport all stores a value for every sport.
        --from defaults to today. --source: manual (the athlete said so, or a test), garmin
        (read from Garmin), estimate (you derived it from sessions or races). Values that look
        like a unit mistake are refused. A correction is a new value; delete removes a wrong
        entry.""",
        "--json: {threshold: {id, metric, value, unit, text, sport, valid_from, source, note}}.",
    ),
)
def set_command(
    metric: Annotated[str, typer.Argument(help="e.g. max_hr, lthr, threshold_pace_s_per_km.")],
    value: Annotated[
        str, typer.Argument(help="A number in the metric's unit, or m:ss for a pace.")
    ],
    sport: SportOption = None,
    valid_from: Annotated[
        str | None,
        typer.Option("--from", help=f"Valid from: {DAY_HELP}. Default: today.", show_default=False),
    ] = None,
    source: Annotated[str, typer.Option("--source", help="manual, garmin or estimate.")] = "manual",
    note: Annotated[
        str | None, typer.Option("--note", help="Where it comes from.", show_default=False)
    ] = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import thresholds as th

    start = _day(valid_from, json_out)
    try:
        spec = th.check_metric(metric)
        number = th.parse_value(spec, value)
        family = th.check_sport(spec, sport)
        origin = th.check_source(source)
    except th.ThresholdError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    with _db(json_out) as conn:
        stored = th.add(
            conn, spec.name, number, valid_from=start, sport=family, source=origin, note=note
        )
    emit({"threshold": stored.as_dict()}, as_json=json_out, text="stored: " + _line(stored))


@thresholds_app.command(
    "delete",
    help=_help(
        """Remove one stored value by its id (from history), e.g. one entered by mistake. To
        record a change, set a new value instead: the old one stays in the history.""",
        "--json: {deleted: {id, metric, value, ...}}.",
    ),
)
def delete_command(
    threshold_id: Annotated[int, typer.Argument(metavar="ID", help="The id from history.")],
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import thresholds as th

    with _db(json_out) as conn:
        gone = th.delete(conn, threshold_id)
    emit({"deleted": gone.as_dict()}, as_json=json_out, text="deleted: " + _line(gone))


# The cycle log -------------------------------------------------------------------------------


def _tracking_off(json_out: bool) -> bool:
    """Whether cycle tracking is off; if so, say it (exit 0)."""
    from thresy.analysis.cycle import OFF_NOTE
    from thresy.config import get_settings

    if get_settings().cycle_tracking:
        return False
    emit({"enabled": False, "note": OFF_NOTE}, as_json=json_out, text=OFF_NOTE)
    return True


def _entry_line(e: Any) -> str:
    note = f" ({e.note})" if e.note else ""
    return f"#{e.id:<5} {e.day}  {e.kind}{note}"


@cycle_app.command(
    "log",
    help=_help(
        """Store what the athlete reported: coach athlete cycle log yesterday (a period
        started), --kind period_end (it ended), --kind none (no bleed this cycle). The same day
        and kind twice is stored once.""",
        "--json: {enabled, stored: bool, entry: {id, date, kind, note, created_at}}.",
    ),
)
def cycle_log_command(
    day: Annotated[str, typer.Argument(metavar="DATE", help=f"{DAY_HELP}.")],
    kind: Annotated[
        str, typer.Option("--kind", help="period_start, period_end or none.")
    ] = "period_start",
    note: Annotated[
        str | None,
        typer.Option("--note", help="What the athlete said, briefly.", show_default=False),
    ] = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import cycle as cy

    if _tracking_off(json_out):
        return
    when = _day(day, json_out)
    if when > _day(None, json_out):
        raise fail(f"{when} lies in the future; log what has happened", as_json=json_out, code=2)
    try:
        kind = cy.check_kind(kind)
    except cy.CycleError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    with _db(json_out, "cycle_log", "the cycle log") as conn:
        entry, new = cy.add(conn, when, kind, note)
    text = ("stored: " if new else "already stored: ") + _entry_line(entry)
    data = {"enabled": True, "stored": new, "entry": entry.as_dict()}
    emit(data, as_json=json_out, text=text)


@cycle_app.command(
    "show",
    help=_help(
        """The log, oldest first, and the period starts the coach works with: Garmin's and the
        logged ones merged, each with its source (garmin or manual).""",
        """--json: {enabled, entries: [{id, date, kind, note, created_at}], starts: [{date,
        source, period_days, log_id}]}.""",
    ),
)
def cycle_show_command(
    last: Annotated[int, typer.Option("--last", help="Starts shown, newest.", min=1)] = 12,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import cycle as cy

    if _tracking_off(json_out):
        return
    today = _day(None, json_out)
    with _db(json_out, "cycle_log", "the cycle log") as conn:
        from thresy.config import get_settings

        model = cy.load(conn, today, zone=get_settings().zone, wellness=False)
    starts = model.starts[-last:]
    data = {
        "enabled": True,
        "entries": [e.as_dict() for e in model.log],
        "starts": [st.as_dict() for st in starts],
    }
    lines = ["log:"] + [f"  {_entry_line(e)}" for e in model.log] if model.log else ["log: empty"]
    lines.append("period starts (merged):" if starts else "period starts: none known")
    for st in starts:
        period = f", period {st.period_days} d" if st.period_days else ""
        ref = f" #{st.log_id}" if st.log_id else ""
        lines.append(f"  {st.day}  {st.source}{ref}{period}")
    emit(data, as_json=json_out, text="\n".join(lines))


@cycle_app.command(
    "delete",
    help=_help(
        "Remove one log entry by its id (from show), e.g. one entered by mistake.",
        "--json: {enabled, deleted: {id, date, kind, note, created_at}}.",
    ),
)
def cycle_delete_command(
    entry_id: Annotated[int, typer.Argument(metavar="ID", help="The id from show.")],
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import cycle as cy

    if _tracking_off(json_out):
        return
    with _db(json_out, "cycle_log", "the cycle log") as conn:
        gone = cy.delete(conn, entry_id)
    data = {"enabled": True, "deleted": gone.as_dict()}
    emit(data, as_json=json_out, text="deleted: " + _entry_line(gone))


# The lifestyle log ---------------------------------------------------------------------------


def _lifestyle_off(json_out: bool) -> bool:
    """Whether lifestyle tracking is off; if so, say it (exit 0)."""
    from thresy.analysis.lifestyle import OFF_NOTE
    from thresy.config import get_settings

    if get_settings().lifestyle_tracking:
        return False
    emit({"enabled": False, "note": OFF_NOTE}, as_json=json_out, text=OFF_NOTE)
    return True


def _log_line(e: Any) -> str:
    ref = f"#{e.id:<5}" if e.id is not None else "garmin"
    return f"{ref} {e.day}  {e.text()}"


@log_app.command(
    "add",
    help=_help(
        """Store what the athlete reported about an evening: coach athlete log add alcohol
        --amount 3 --time 21:00 (the evening before last night), coach athlete log add
        late_meal --date 2030-03-03, coach athlete log add other --note "neighbours' party".
        The same date and kind twice is stored once (other: the same note); delete the entry
        first to change it.""",
        """--json: {enabled, stored: bool, entry: {id, date, wake_date, kind, amount, unit,
        time_local, note, source, created_at}}.""",
    ),
)
def log_add_command(
    kind: Annotated[
        str,
        typer.Argument(
            metavar="KIND",
            help="alcohol, late_meal, heavy_meal, caffeine_late, stress, travel,"
            " short_night_planned or other.",
        ),
    ],
    day: Annotated[
        str | None,
        typer.Option(
            "--date",
            help=f"The evening: {DAY_HELP}. Default: yesterday.",
            show_default=False,
        ),
    ] = None,
    at: Annotated[
        str | None,
        typer.Option("--time", help="Local time of day, HH:MM.", show_default=False),
    ] = None,
    amount: Annotated[
        float | None,
        typer.Option(
            "--amount",
            help="alcohol: standard drinks; caffeine_late: servings.",
            show_default=False,
        ),
    ] = None,
    note: Annotated[
        str | None,
        typer.Option("--note", help="What the athlete said, briefly.", show_default=False),
    ] = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import lifestyle as ls

    if _lifestyle_off(json_out):
        return
    today = _day(None, json_out)
    when = _day(day, json_out) if day is not None else ls.evening_of(today)
    if when > today:
        raise fail(f"{when} lies in the future; log what has happened", as_json=json_out, code=2)
    try:
        kind = ls.check_kind(kind)
        ls.check_amount(kind, amount)
        ls.check_note(kind, note)
        clock = ls.check_time(at)
    except ls.LifestyleError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    with _db(json_out, "lifestyle_log", "the lifestyle log") as conn:
        entry, new = ls.add(conn, when, kind, amount=amount, at=clock, note=note)
    if new:
        text = "stored: " + _log_line(entry)
    else:
        text = f"already stored: {_log_line(entry)} (delete #{entry.id} first to change it)"
    data = {"enabled": True, "stored": new, "entry": entry.as_dict()}
    emit(data, as_json=json_out, text=text)


@log_app.command(
    "show",
    help=_help(
        """The entries of the last --days evenings (today's included), oldest first: the log
        (with ids for delete) and Garmin's lifestyle logging merged, each with its source
        (manual or garmin). Garmin's other behaviours logged that evening (illness, screens
        before bed, ...) are listed apart.""",
        """--json: {enabled, from, to, entries: [{id, date, wake_date, kind, amount, unit,
        time_local, note, source, created_at}], garmin_other: [{date, behaviour_id, name,
        category, amount, sub_types}]}.""",
    ),
)
def log_show_command(
    days: Annotated[int, typer.Option("--days", help="Evenings shown, up to today.", min=1)] = 30,
    json_out: JsonOption = False,
) -> None:
    from datetime import timedelta

    from thresy.analysis import lifestyle as ls

    if _lifestyle_off(json_out):
        return
    last = _day(None, json_out)
    first = last - timedelta(days=days - 1)
    with _db(json_out, "lifestyle_log", "the lifestyle log") as conn:
        found = ls.evenings(conn, first, last)
    entries = [e for ev in found.values() for e in ev.entries]
    other = [(ev.day, b) for ev in found.values() for b in ev.garmin_other]
    data = {
        "enabled": True,
        "from": first,
        "to": last,
        "entries": [e.as_dict() for e in entries],
        "garmin_other": [{"date": d, **b.as_dict()} for d, b in other],
    }
    lines = [f"evenings {first} to {last}:"]
    lines += [f"  {_log_line(e)}" for e in entries] or ["  nothing logged"]
    if other:
        lines.append("also logged in Garmin:")
        lines += [f"  {d}  {b.name or b.behaviour_id}" for d, b in other]
    emit(data, as_json=json_out, text="\n".join(lines))


@log_app.command(
    "delete",
    help=_help(
        "Remove one log entry by its id (from show), e.g. one entered by mistake.",
        "--json: {enabled, deleted: {id, date, wake_date, kind, amount, ...}}.",
    ),
)
def log_delete_command(
    entry_id: Annotated[int, typer.Argument(metavar="ID", help="The id from show.")],
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import lifestyle as ls

    if _lifestyle_off(json_out):
        return
    with _db(json_out, "lifestyle_log", "the lifestyle log") as conn:
        gone = ls.delete(conn, entry_id)
    data = {"enabled": True, "deleted": gone.as_dict()}
    emit(data, as_json=json_out, text="deleted: " + _log_line(gone))
