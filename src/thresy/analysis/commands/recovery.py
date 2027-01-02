"""``coach analysis`` commands of the recovery group: sleep, HRV, resting heart rate, readiness.

``night`` (one night in detail), ``wellness`` (the trend over N days), ``day`` (how active and
how stressful a day was, against the usual day of its kind), ``hrv`` (HRV against
Garmin's band and the own baseline), ``rhr`` (resting heart rate against its baselines),
``sleep`` (duration, stages, timing, debt), ``readiness`` (today in components),
``illness-watch`` (the early-warning pattern) and ``cycle`` (the menstrual cycle, opt-in).
``night`` and ``readiness`` add the night's context (thresy.analysis.night_context).
Definitions: docs/analysis/recovery.md.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta
from typing import Annotated, Any

import typer

from thresy import catalog
from thresy.analysis.commands import common as c
from thresy.analysis.commands.common import PlotOption
from thresy.cli import JsonOption, fail

app = typer.Typer()


def _band(day: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    return f"{fmt.num(day['hrv_balanced_low'])}-{fmt.num(day['hrv_balanced_high'])}"


# night, wellness -----------------------------------------------------------------------------

RHR_PROVISIONAL = " (provisional: Garmin recomputes it during the day, it can still change)"


@catalog.evaluation(
    "coach analysis night [--date WAKE_DATE] [--plot]",
    question=(
        "How was last night (or the night to a given wake date): sleep stages, awake periods,"
        " HRV while asleep and in the first 3 h, resting heart rate?"
    ),
    group="recovery",
    sports="all",
    outputs=(
        "sleep",
        "hrv",
        "garmin_hrv",
        "resting_hr",
        "resting_hr_provisional",
        "awake_periods",
        "context",
    ),
    doc="docs/analysis/recovery.md#night",
)
@app.command()
def night(
    wake_date: Annotated[
        str | None,
        typer.Option("--date", help="Wake date YYYY-MM-DD: the night that ended that morning."),
    ] = None,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """One night's sleep stages, awake periods and HRV readings (default: last night).

    The night is keyed by wake date: --date 2030-01-02 is the night that ended that morning.
    HRV: average overall, while asleep (awake periods excluded), over the first 3 h of sleep,
    minimum and maximum with times, and per stage. The resting heart rate is the wake date's;
    today's is provisional (Garmin recomputes it during the day) until the sync has read the
    day's stats again after the day ended.

    context: whether training explains the night (the evening's sessions, their strain and
    end before sleep, the day's load against your own) and what else was present (bedtime,
    stress, travel, illness-watch; with tracking on the cycle phase and the evening's logged
    lifestyle entries). Always in --json; in the text only when the night is below normal.
    Definitions: docs/analysis/recovery.md (night context).
    """
    from thresy.analysis import fmt
    from thresy.analysis import night as nt

    settings = c.settings()
    day = c.parse_date(wake_date) or c.today()
    with c.session(json_out) as conn:
        result = nt.night(conn, day, settings.zone)
        result["context"] = _context(conn, day, settings)
    path = None
    if plot and result.get("readings"):
        from thresy.analysis import plots

        path = plots.plot_night(
            f"{day.isoformat()}", result, lang=settings.language, name=f"night-{day.isoformat()}"
        )
        result["plot"] = str(path)

    def text() -> str:
        r = result
        if "hrv" not in r:
            latest = r.get("latest_synced")
            hint = f"; latest synced night: {latest} (use --date {latest})" if latest else ""
            return f"night with wake date {day}: not synced yet{hint}"
        s, h, g = r["sleep"], r["hrv"], r["garmin_hrv"]
        lines = [
            f"night with wake date {day}: {fmt.clock(s['start_local'])}-{fmt.clock(s['end_local'])}"
            f" · sleep {fmt.duration(s['sleep_s'])} · score {fmt.num(s['score'])} · deep "
            f"{fmt.duration(s['deep_s'])}, light {fmt.duration(s['light_s'])}, REM "
            f"{fmt.duration(s['rem_s'])}, awake {fmt.duration(s['awake_s'])}",
            f"Garmin HRV {fmt.num(g['night_avg'])} ms ({g['status'] or '-'}, 7-day "
            f"{fmt.num(g['weekly_avg'])}, balanced {fmt.num(g['balanced_low'])}-"
            f"{fmt.num(g['balanced_high'])}) · resting HR {fmt.num(r['resting_hr'])}"
            + (RHR_PROVISIONAL if r.get("resting_hr_provisional") else ""),
            f"HRV readings: {h['n']} · avg all {fmt.num(h['avg_all'], 1)} · asleep (without "
            f"{h['n_awake']} awake) {fmt.num(h['avg_asleep'], 1)} · first 3 h "
            f"{fmt.num(h['avg_first_3h'], 1)} ({h['n_first_3h']} readings)",
        ]
        if h["min"]:
            lines.append(
                f"min {h['min']['value_ms']:.0f} at {fmt.clock(h['min']['local'])} · max "
                f"{h['max']['value_ms']:.0f} at {fmt.clock(h['max']['local'])} · per stage: "
                + ", ".join(f"{k} {fmt.num(v, 1)}" for k, v in h["per_stage"].items())
            )
        if r["awake_periods"]:
            lines.append(
                "awake: "
                + ", ".join(
                    f"{fmt.clock(a['start_local'])}-{fmt.clock(a['end_local'])} "
                    f"({fmt.duration(a['duration_s'])})"
                    for a in r["awake_periods"]
                )
            )
        else:
            lines.append("awake: none recorded")
        lines += _context_lines(r["context"])
        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)


@catalog.evaluation(
    "coach analysis wellness [--days N] [--end WAKE_DATE] [--since D] [--until D] [--plot]",
    question=(
        "How have HRV against its balanced range, resting heart rate and sleep developed over the"
        " last days and weeks?"
    ),
    group="recovery",
    sports="all",
    outputs=("daily", "summary", "nights_below_range", "last7", "prev7"),
    doc="docs/analysis/recovery.md#wellness",
)
@app.command()
def wellness(
    days: Annotated[
        int | None,
        typer.Option(help="Number of days (wake dates); default 28.", show_default=False),
    ] = None,
    end: Annotated[str | None, typer.Option(help="Last wake date (default: today).")] = None,
    since: Annotated[
        str | None,
        typer.Option(help="First wake date YYYY-MM-DD (instead of --days).", show_default=False),
    ] = None,
    until: Annotated[
        str | None,
        typer.Option(help="Last wake date YYYY-MM-DD (the same as --end).", show_default=False),
    ] = None,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """HRV against its balanced range, resting HR, sleep duration and score over N days.

    Also compares the last 7 days with the 7 before and counts nights below the range. A
    resting HR marked * is provisional: Garmin recomputes it during the day, so today's (and a
    recent day's until the sync has read its stats again after the day ended) can still change.
    --since and --until give a date range instead of --days and --end.
    """
    from thresy.analysis import fmt
    from thresy.analysis import wellness as wl

    try:
        last, days = c.date_window(days, end, since, until, default_days=28)
    except ValueError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    with c.session(json_out) as conn:
        result = wl.trend(conn, last, days, zone=c.settings().zone)
    path = None
    if plot:
        from thresy.analysis import plots

        path = plots.plot_wellness(
            f"{result['from']} – {result['to']}",
            result["daily"],
            lang=c.settings().language,
            name=f"wellness-{last.isoformat()}",
        )
        result["plot"] = str(path)

    def text() -> str:
        s = result["summary"]

        def blk(b: dict[str, Any]) -> str:
            return (
                f"HRV {fmt.num(b['hrv'], 1)}, resting HR {fmt.num(b['resting_hr'], 1)}, sleep "
                f"{fmt.duration(b['sleep_s'])}, score {fmt.num(b['sleep_score'])} "
                f"({c.quantity(b['nights'], 'night')})"
            )

        lines = [
            f"wake dates {result['from']} to {result['to']}",
            f"last 7 days: {blk(s['last7'])}",
            f"7 days before: {blk(s['prev7'])}",
            f"nights below balanced range: {s['nights_below_range']}, above: "
            f"{s['nights_above_range']}, without sleep data: {s['days_without_sleep']}",
            fmt.table(
                [
                    {
                        "date": d["wake_date"].isoformat(),
                        "hrv": fmt.num(d["hrv_night_avg"]),
                        "week": fmt.num(d["hrv_weekly_avg"]),
                        "range": _band(d) if d["hrv_balanced_low"] is not None else "-",
                        "flag": "below"
                        if d["below_range"]
                        else ("above" if d["above_range"] else ""),
                        "status": d["hrv_status"] or "-",
                        "rhr": fmt.num(d["resting_hr"])
                        + ("*" if d["resting_hr_provisional"] else ""),
                        "sleep": fmt.duration(d["sleep_s"]),
                        "score": fmt.num(d["sleep_score"]),
                        "steps": fmt.num(d["steps"]),
                    }
                    for d in result["daily"]
                ],
                [
                    ("date", "wake date"),
                    ("hrv", "HRV"),
                    ("week", "7d"),
                    ("range", "balanced"),
                    ("flag", ""),
                    ("status", "status"),
                    ("rhr", "RHR"),
                    ("sleep", "sleep"),
                    ("score", "score"),
                    ("steps", "steps"),
                ],
            ),
        ]
        if s["provisional_resting_hr"]:
            dates = ", ".join(d.isoformat() for d in s["provisional_resting_hr"])
            lines.append(
                f"* resting HR provisional ({dates}): Garmin recomputes it during the day, so it"
                " can still change"
            )
        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)


# day -------------------------------------------------------------------------------------------

DAY_HELP = c.paragraphs(
    """How active and how stressful a day was, each value against the athlete's usual day of
    the same kind: steps (also those outside the sessions), active time, intensity minutes,
    Garmin's stress level and minutes of high stress, Body Battery (at wake, highest, lowest,
    charged, drained). Most useful for a day without training.""",
    """The day is a calendar day, default yesterday (the last complete day; coach analysis
    night shows the night after it), with Garmin's daily summary of it (view daily_activity).
    A training day has an activity of any sport or a session logged with coach manual; a rest
    day has neither. Each value is compared with the days of the same kind among the 60 days
    before (at least 14; partial days left out): high at or above their 90th percentile and
    above their median, low at or below their 10th percentile and below their median.""",
    """On a training day the totals (steps, active time, intensity minutes, floors, calories)
    include the sessions: they are shown with the usual value but not judged. Only the steps
    outside the sessions are, against the training days that have them; when they cannot be
    computed (a ride or swim without a step count, a session logged by hand, multisport), the
    day's activity is not judged. Body Battery is judged against the own normal (lower than
    usual); Garmin's low band (25 or less) is shown beside the value, never flagged on its
    own.""",
    """Today, and yesterday until the sync has read its numbers again after the day ended, are
    partial: totals can still grow, so they are not judged low. --days N lists the N days up to
    --date, one row each. findings say what stood out as facts, never why. Definitions:
    docs/analysis/recovery.md (day).""",
)


def _day_date(value: str | None, json_out: bool) -> date:
    """``--date`` of ``day``: YYYY-MM-DD, ``today`` or ``yesterday`` (default); not in the
    future."""
    today = c.today()
    word = (value or "yesterday").strip().lower()
    from thresy.analysis.errors import AnalysisError

    try:
        on = {"today": today, "yesterday": today - timedelta(days=1)}.get(word)
        on = on or c.parse_date(word)
    except AnalysisError as exc:
        raise fail(f"{exc}; use YYYY-MM-DD, today or yesterday", as_json=json_out, code=2) from exc
    assert on is not None
    if on > today:
        raise fail(f"{on} lies in the future", as_json=json_out, code=2)
    return on


def _day_verdict(j: dict[str, Any]) -> str:
    if j["high"]:
        return "high"
    if j["low"]:
        return "low"
    if j["high"] is None and j["low"] is None:
        return "not judged yet (partial day)"
    if j["low"] is None:
        return "not high so far"
    if j["high"] is None:
        return "not low so far"
    return "normal"


def _day_judged(
    j: dict[str, Any],
    show: Callable[[Any], str],
    kind: str,
    judge: bool = True,
    them: str = "the sessions",
) -> str:
    """``, usual 8900 (80 % between 6200 and 11800): high`` for a value against its normal;
    with ``judge=False`` (a training day's totals) the usual value only."""
    from thresy.analysis import day as dy

    if j["value"] is None:
        return ""
    if not judge:
        if j["median"] is None:
            return f", not judged (it includes {them})"
        return f", usual {show(j['median'])} on {kind} days, not judged (it includes {them})"
    if j["p90"] is None:
        return f" (too few {kind} days to compare: {j['n']} of {dy.MIN_DAYS})"
    return (
        f", usual {show(j['median'])} (80 % between {show(j['p10'])} and {show(j['p90'])}):"
        f" {_day_verdict(j)}"
    )


def _day_session(s: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    what = s["sport"] if s["kind"] in (None, s["sport"]) else f"{s['sport']} ({s['kind']})"
    parts = [fmt.duration(s["duration_s"])]
    if s["steps"] is not None:
        parts.append(f"{fmt.num(s['steps'])} steps")
    if s["source"] == "manual":
        parts.append("logged")
    return f"{what} {', '.join(parts)}"


def _day_lines(r: dict[str, Any]) -> list[str]:
    """The text of one day."""
    from thresy.analysis import day as dy
    from thresy.analysis import fmt

    head = f"day {r['date']} ({r['weekday']})"
    if not r["has_data"]:
        latest = r.get("latest_with_data")
        hint = f"; latest day with one: {latest} (use --date {latest})" if latest else ""
        return [f"{head}: no daily summary from Garmin stored{hint}"]
    m, kind, cmp_ = r["measures"], r["kind"], r["comparison"]
    lines = [
        f"{head}, a {kind} day: each value against the {cmp_['days']} {kind} days among the"
        f" {dy.NORMAL_DAYS} before"
    ]
    if r["partial"]:
        lines.append(
            "partial: Garmin's numbers of this day can still change (today, or yesterday until"
            " the sync has read them again after the day ended); totals are not judged low"
        )
    lines.append("sessions: " + ("; ".join(_day_session(s) for s in r["sessions"]) or "none"))

    def n(x: Any) -> str:
        return fmt.num(x)

    rest = kind == dy.REST
    them = "the session" if len(r["sessions"]) == 1 else "the sessions"
    steps = m["steps"]
    goal = f" (goal {n(r['step_goal'])})" if r["step_goal"] is not None else ""
    outside = ""
    if not rest:
        oj = r["steps_outside_judged"]
        outside = (
            f" · outside {them} {n(oj['value'])}{_day_judged(oj, n, kind)}"
            if oj["value"] is not None
            else f" · outside {them}: not known ({r['steps_outside_note']}), so the day's"
            " activity is not judged"
        )
    lines.append(
        f"steps: {n(steps['value'])}{goal}{_day_judged(steps, n, kind, rest, them)}{outside}"
    )
    at, hi = m["active_time_min"], m["highly_active_min"]
    lines.append(
        f"active time: {dy.minutes_text(at['value'])} (highly active"
        f" {dy.minutes_text(hi['value'])}){_day_judged(at, dy.minutes_text, kind, rest, them)}"
    )
    im = m["intensity_min"]
    lines.append(
        f"intensity minutes: {n(im['value'])} (moderate {n(m['moderate_intensity_min']['value'])}"
        f" + 2 x vigorous {n(m['vigorous_intensity_min']['value'])})"
        f"{_day_judged(im, n, kind, rest, them)}"
    )
    avg, high = m["stress_avg"], m["stress_high_min"]
    lines.append(
        f"stress: average {n(avg['value'])} (max {n(m['stress_max']['value'])})"
        f"{_day_judged(avg, n, kind)} · high stress {n(high['value'])} min"
        f"{_day_judged(high, n, kind)} · medium {n(m['stress_medium_min']['value'])}, low"
        f" {n(m['stress_low_min']['value'])}, rest {n(m['stress_rest_min']['value'])} min"
    )
    bb, low, wake = r["body_battery"], m["bb_low"], m["bb_at_wake"]
    band = f", in Garmin's low band ({dy.BB_LOW} or less)" if bb["in_low_band"] else ""
    lines.append(
        f"Body Battery: lowest {n(bb['low'])}{_day_judged(low, n, kind)}{band} · at wake"
        f" {n(bb['at_wake'])}{_day_judged(wake, n, kind)} · highest {n(bb['high'])}, charged"
        f" {n(bb['charged'])}, drained {n(bb['drained'])}"
    )
    lines.append(
        f"floors {fmt.num(m['floors_up']['value'])} · active kcal {n(m['active_kcal']['value'])}"
        f" · sedentary {dy.minutes_text(m['sedentary_min']['value'])}"
    )
    lines.append("findings: " + ("; ".join(r["findings"]) or "nothing unusual"))
    return lines


@catalog.evaluation(
    "coach analysis day [--date D] [--days N]",
    question=(
        "How active and how stressful was a day — steps, active time, intensity minutes, stress,"
        " Body Battery — especially a day without training, against the athlete's usual?"
    ),
    group="recovery",
    sports="all",
    outputs=(
        "kind",
        "partial",
        "sessions",
        "measures",
        "steps_outside_sessions",
        "steps_outside_judged",
        "body_battery",
        "flags",
        "findings",
        "days",
    ),
    doc="docs/analysis/recovery.md#day",
)
@app.command("day", help=DAY_HELP)
def day_command(
    on: Annotated[
        str | None,
        typer.Option(
            "--date",
            help="The day: YYYY-MM-DD, today or yesterday (default: yesterday).",
            show_default=False,
        ),
    ] = None,
    days: Annotated[
        int | None,
        typer.Option(
            "--days", help="List the N days up to --date, one row each.", show_default=False
        ),
    ] = None,
    json_out: JsonOption = False,
) -> None:
    """How active and how stressful a day was, against the athlete's usual day of its kind."""
    from thresy.analysis import day as dy
    from thresy.analysis import fmt

    last = _day_date(on, json_out)
    if days is not None and not 1 <= days <= c.MAX_DAYS:
        raise fail(f"--days must be 1 to {c.MAX_DAYS}, not {days}", as_json=json_out, code=2)
    zone = c.settings().zone
    with c.session(json_out) as conn:
        if days is None:
            result = dy.day(conn, last, zone=zone)
        else:
            result = dy.days(conn, last, days, zone=zone)

    def text() -> str:
        if days is None:
            return "\n".join(_day_lines(result))
        rows = result["days"]
        kinds = [d["kind"] for d in rows if d["has_data"]]
        lines = [
            f"days {result['from']} to {result['to']}: {kinds.count('training')} training,"
            f" {kinds.count('rest')} rest; flags against the usual day of the same kind"
            f" ({dy.NORMAL_DAYS} days before each). On training days the totals include the"
            " sessions: only the steps outside them (outside; - when not known) are judged",
            fmt.table(
                [
                    {
                        "date": d["date"].isoformat() + ("*" if d["partial"] else ""),
                        "kind": d["kind"] if d["has_data"] else "-",
                        "steps": fmt.num(d["measures"]["steps"]["value"]),
                        "outside": (
                            ""
                            if d["kind"] == dy.REST or not d["has_data"]
                            else fmt.num(d["steps_outside_sessions"])
                        ),
                        "active": _clock_hm(
                            None
                            if d["measures"]["active_time_min"]["value"] is None
                            else d["measures"]["active_time_min"]["value"] * 60
                        ),
                        "im": fmt.num(d["measures"]["intensity_min"]["value"]),
                        "hs": fmt.num(d["measures"]["stress_high_min"]["value"]),
                        "wake": fmt.num(d["body_battery"]["at_wake"]),
                        "low": fmt.num(d["body_battery"]["low"]),
                        "flags": ", ".join(d["labels"]),
                    }
                    for d in rows
                ],
                [
                    ("date", "day"),
                    ("kind", "kind"),
                    ("steps", "steps"),
                    ("outside", "outside"),
                    ("active", "active"),
                    ("im", "int.min"),
                    ("hs", "hi-stress"),
                    ("wake", "BB wake"),
                    ("low", "BB low"),
                    ("flags", "flags"),
                ],
            ),
        ]
        partial = [d["date"].isoformat() for d in rows if d["partial"]]
        if partial:
            lines.append(
                f"* partial ({', '.join(partial)}): Garmin's numbers can still change; totals"
                " are not judged low"
            )
        found = [(d["date"], f) for d in rows for f in d["findings"]]
        if found:
            lines.append("findings:")
            lines += [f"  {d}: {f}" for d, f in found]
        return "\n".join(lines)

    c.out(result, json_out, text)


# hrv, rhr, sleep, readiness, illness-watch -----------------------------------------------------

DaysOption = Annotated[int, typer.Option("--days", help="Number of days (wake dates).")]
EndOption = Annotated[
    str | None, typer.Option("--end", help="Last wake date YYYY-MM-DD (default: today).")
]
NOT_A_DIAGNOSIS = "a training signal, not a diagnosis"
SINGLE_SIGNAL_DAYS = 14
"""illness-watch text: single-signal days are listed only from the last this many days."""
SINGLE_SIGNAL_SHOWN = 5
"""illness-watch text: at most this many single-signal days are listed (the newest)."""


def _period(days: int, end: str | None, json_out: bool) -> date:
    try:
        last, _ = c.date_window(days, end, default_days=days)
    except ValueError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    return last


def _signed(value: float | None, digits: int = 1) -> str:
    """``0.42`` -> ``"+0.4"``, ``-1.26`` -> ``"-1.3"``; a value that rounds to zero is
    ``"0.0"`` without a sign (never ``"-0.0"`` or ``"+-0.0"``)."""
    from thresy.analysis import fmt

    if value is None:
        return "-"
    shown = round(float(value), digits) + 0.0
    return ("+" if shown > 0 else "") + fmt.num(shown, digits)


def _clock_hm(seconds: float | None) -> str:
    """A duration as hours and minutes: ``27000`` -> ``"7:30"``, ``2700`` -> ``"0:45"``; a
    negative one that rounds to zero minutes is ``"0:00"``."""
    if seconds is None:
        return "-"
    total = round(seconds / 60)
    hours, minutes = divmod(abs(total), 60)
    return ("-" if total < 0 else "") + f"{hours}:{minutes:02d}"


def _hours(seconds: float | None) -> str:
    return "-" if seconds is None else _clock_hm(seconds) + " h"


def _night(wake_date: date) -> str:
    """``last night (D)`` for today's wake date, else ``the night to D``."""
    return f"last night ({wake_date})" if wake_date == c.today() else f"the night to {wake_date}"


def _hard_why(day: dict[str, Any]) -> str:
    """Why a day strained the body (thresy.analysis.hard.hard_days), with its load."""
    from thresy.analysis import fmt

    garmin = {
        "zones_4_5": "zones 4-5",
        "anaerobic_te": "anaerobic TE",
        "garmin_label": "Garmin label",
    }
    parts = [f"race {day['race']}"] * bool(day["race"])
    parts += [f"planned {k}" for k in day["planned"]]
    parts += [garmin[r] for r in day["reasons"] if r in garmin]
    if "rpe" in day["reasons"] and day.get("rpe") is not None:
        parts.append(f"logged RPE {day['rpe']}")
    if day["training_load"] is not None:
        top = " (top decile)" if "load_top_decile" in day["reasons"] else ""
        parts.append(f"load {fmt.num(day['training_load'])}{top}")
    return ", ".join(parts)


def _history(h: dict[str, Any] | None, show: Any = None) -> str:
    from thresy.analysis.own_history import own_history_text

    if not h or not h.get("n"):
        return ""
    return "  own history: " + (own_history_text(h, show) if show else own_history_text(h))


HRV_HELP = c.paragraphs(
    """Nightly HRV (Garmin's night average, rMSSD in ms) against Garmin's balanced range and
    against the athlete's own baseline, per wake date.""",
    """Baseline: mean and SD of ln(rMSSD) over the 60 nights before a night (at least 14). A
    night is low or high beyond 1 SD; the 7-night mean is low or high outside mean +- 0.5 SD
    (the normal range). Also the 7-night CV, streaks below the range and below the baseline,
    the first 3 h of the night to --end (awake periods left out, as coach analysis night), its
    place among the nights of the year, and for each race and hard day (a hard or long session,
    or an intense or big one whatever the plan said) the nights until HRV was back in the range
    and back to the baseline.""",
    """With cycle tracking on and 3 cycles of data, one line names the menstrual phase and
    how HRV usually shifts in it (coach analysis cycle). Definitions and sources:
    docs/analysis/recovery.md (hrv).""",
)


CYCLE_PHASE_NAMES = {
    "menstrual": "menstrual",
    "follicular": "follicular",
    "around_ovulation": "around ovulation",
    "luteal": "luteal",
}


def _cycle_model(conn: Any, day: date, settings: Any) -> Any:
    """The cycle model the recovery evaluations take into account: None unless cycle tracking
    is on and the athlete's own pattern covers 3 cycles (docs/analysis/recovery.md, cycle)."""
    if not settings.cycle_tracking:
        return None
    from thresy.analysis import cycle as cy

    return cy.recovery_context(conn, day, zone=settings.zone)


def _cycle_head(cyc: dict[str, Any]) -> str:
    return f"cycle day {cyc['day']}, {CYCLE_PHASE_NAMES[cyc['phase']]} (estimated)"


def _usual(shift: float | None, unit: str, digits: int = 0) -> str:
    """``usually 5 % lower than your baseline``; ``close to`` when it rounds to zero."""
    if shift is None or round(shift, digits) == 0:
        return "usually close to your baseline"
    size = f"{abs(shift):.{digits}f}"
    return f"usually {size}{unit} {'lower' if shift < 0 else 'higher'} than your baseline"


def _cycle_today(cyc: dict[str, Any], what: str) -> str:
    t = cyc.get("today")
    if not t:
        return ""
    return (
        f"; allowing for that, {what} is {t['adjusted_verdict']} (z {_signed(t['adjusted_z'])}"
        f" instead of {_signed(t['z'])})"
    )


# The night context (thresy.analysis.night_context) -------------------------------------------

NOT_LOADED = object()


def _context(
    conn: Any, day: date, settings: Any, *, cycle: Any = NOT_LOADED, comps: Any = None
) -> dict[str, Any] | None:
    """The context of the night to ``day``; the cycle and lifestyle parts only with their
    tracking on."""
    from thresy.analysis import night_context as nc

    if cycle is NOT_LOADED:
        cycle = _cycle_model(conn, day, settings)
    return nc.context(
        conn,
        day,
        zone=settings.zone,
        comps=comps,
        cycle=cycle,
        cycle_tracking=settings.cycle_tracking,
        lifestyle_tracking=settings.lifestyle_tracking,
    )


CONTEXT_REASONS = {
    "zones_4_5": "zones 4-5",
    "anaerobic_te": "anaerobic TE",
    "garmin_label": "Garmin label",
    "load_top_decile": "top-decile load",
    "race": "race",
}
CONTEXT_FACTORS = {
    "illness_pattern": "the illness-watch pattern",
    "time_zone_change": "a time-zone change",
    "jet_lag_adviser": "Garmin's jet lag adviser",
    "clock_change": "a clock change",
    "stress_high": "high stress",
    "high_stress_day": "much high stress during the day",
    "active_day": "an unusually active day",
    "body_battery_low": "Body Battery lower than usual",
    "late_bedtime": "a late bedtime",
    "short_sleep": "a short night",
    "cycle_luteal": "the luteal phase",
}
JUDGEMENT_NAMES = {
    "hrv low": "HRV low",
    "resting_hr high": "resting HR high",
    "sleep low": "sleep low",
}


def _reason(r: str) -> str:
    if r.startswith("plan:"):
        return f"planned {r[5:]}"
    return CONTEXT_REASONS.get(r, r)


def _session_text(s: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    what = s["race"] or s["name"] or s["sport"] or s["kind"] or "session"
    why = [_reason(r) for r in s["strain"]]
    parts = [s["type"] + (f": {', '.join(why)}" if why else "")]
    if s["training_load"] is not None:
        parts.append(f"load {fmt.num(s['training_load'])}")
    if s["end_local"] is not None:
        end = f"ended {fmt.clock(s['end_local'])}"
        if s["hours_before_sleep"] is not None:
            end += f", {fmt.num(s['hours_before_sleep'], 1)} h before sleep"
        parts.append(end)
    return f"{what} ({'; '.join(parts)})"


def _context_day_line(d: dict[str, Any]) -> str:
    """The night context's line on the evening's day (thresy.analysis.day.night_fact)."""
    from thresy.analysis import day as dy
    from thresy.analysis import fmt

    def usual(part: dict[str, Any] | None, show: Callable[[Any], str], judged: bool = True) -> str:
        if part is None or part["value"] is None:
            return "-"
        known = judged and part["median"] is not None and part["n"] >= dy.MIN_DAYS
        return show(part["value"]) + (f" (usual {show(part['median'])})" if known else "")

    rest = d["kind"] == dy.REST
    steps = f"steps {usual(d['steps'], fmt.num, rest)}"
    if not rest:
        steps += f", outside the sessions {usual(d['steps_outside_sessions'], fmt.num)}"
    band = f", in Garmin's low band ({dy.BB_LOW} or less)" if d["bb_in_low_band"] else ""
    words = [
        w
        for w, on in (
            ("unusually active" if rest else "unusually active besides the sessions",
             d["unusually_active"]),
            ("much high stress", d["high_stress"]),
            ("Body Battery lower than usual", d["bb_lower_than_usual"]),
        )
        if on
    ]  # fmt: skip
    partial = ", partial" if d["partial"] else ""
    return (
        f"  the day {d['date']} ({d['kind']} day{partial}): {steps},"
        f" active {usual(d['active_time_min'], dy.minutes_text, rest)}, high stress"
        f" {usual(d['stress_high_min'], lambda x: f'{fmt.num(x)} min')}, Body Battery lowest"
        f" {usual(d['bb_low'], fmt.num)}{band}: " + (", ".join(words) or "nothing unusual")
    )


def _context_lines(ctx: dict[str, Any] | None) -> list[str]:
    """The text of a night's context: only when the night is below normal."""
    from thresy.analysis import fmt
    from thresy.analysis import lifestyle as ls

    if not ctx or not ctx["below_normal"]:
        return []
    t = ctx["training"]
    why = []
    if "strain_day" in ctx["explained_by"]:
        why.append("a strain day (" + ", ".join(_reason(r) for r in t["strain_reasons"]) + ")")
    if "load_p90" in ctx["explained_by"]:
        why.append("the day's load at or above your 90th percentile")
    if "late_vigorous" in ctx["explained_by"]:
        late = min((s["hours_before_sleep"] for s in t["sessions"] if s["late"]), default=None)
        why.append(f"a vigorous session ended {fmt.num(late, 1)} h before sleep")
    below = ", ".join(JUDGEMENT_NAMES[b] for b in ctx["below"])
    head = f"night context ({below}): {ctx['wording']}"
    lines = [head + (": " + "; ".join(why) if why else "")]
    dl = t["day_load"]
    sessions = "; ".join(_session_text(s) for s in t["sessions"]) or "no training"
    load = f"day load {fmt.num(dl['load'])}"
    if dl["p90"] is not None:
        load += f" (your training days: median {fmt.num(dl['median'])}, 90th percentile"
        load += f" {fmt.num(dl['p90'])})"
    lines.append(f"  training {t['evening']}: {sessions} · {load}")
    tm = ctx["sleep_timing"]
    sleep = f"  bedtime {tm['bedtime_local'] or '-'}"
    if tm["median_bedtime_local"] is not None:
        sleep += (
            f" ({_signed(tm['diff_min'], 0)} min against the median {tm['median_bedtime_local']}"
            f" of {tm['nights']} nights)"
        )
    if tm["sleep_pct_of_median"] is not None:
        sleep += (
            f" · sleep {_hours(tm['sleep_s'])}, {fmt.num(tm['sleep_pct_of_median'])} % of your"
            " median"
        )
    lines.append(sleep)
    st = ctx["stress"]
    if st is not None and st["value"] is not None:
        where = (
            f"in the {st['hours_before_sleep']} h before sleep"
            if st["source"] == "evening"
            else f"on {st['date']} (day average)"
        )
        own = (
            f" (yours: median {fmt.num(st['median'])}, 90th percentile {fmt.num(st['p90'])})"
            f": {'high' if st['high'] else 'not high'}"
            if st["p90"] is not None
            else " (too few values to compare)"
        )
        lines.append(f"  stress {where}: {fmt.num(st['value'])}{own}")
    dy_ = ctx.get("day")
    if dy_ is not None:
        lines.append(_context_day_line(dy_))
    tr = ctx["travel"]
    if tr["change"] or tr["jet_lag_adviser_days"]:
        parts = []
        if tr["change"]:
            ch = tr["change"]
            kind = "a clock change" if ch["kind"] == "clock_change" else "a time-zone change"
            parts.append(
                f"UTC offset {ch['from_utc_offset']} -> {ch['to_utc_offset']} on the night to"
                f" {ch['wake_date']} ({kind})"
            )
        if tr["jet_lag_adviser_days"]:
            parts.append("Garmin's jet lag adviser holds data")
        lines.append("  travel: " + "; ".join(parts))
    ill = ctx["illness"]
    if ill and (ill["match"] or set(ill["fired"]) - {"hrv"}):  # HRV low is in the head
        names = (
            ", ".join(ill["fired"])
            .replace("resting_hr", "resting HR")
            .replace("hrv", "HRV")
            .replace("resp_rate", "breathing rate")
        )
        match = "the pattern matches" if ill["match"] else "one signal"
        lines.append(f"  illness-watch: {names} ({match}; {NOT_A_DIAGNOSIS})")
    cyc = ctx.get("cycle")
    if cyc:
        done = ", its usual shift already taken out" if cyc["adjusted"] else ""
        lines.append(
            f"  cycle day {cyc['day']}, {CYCLE_PHASE_NAMES[cyc['phase']]} (estimated){done}"
        )
    if "lifestyle" in ctx:
        lf = ctx["lifestyle"]
        logged = ", ".join(e.text() for e in lf["_entries"]) or "nothing"
        extra = lf["garmin_other_shown"]
        lines.append(
            f"  logged for the evening of {lf['date']}: {logged}"
            + (f" · also in Garmin: {', '.join(extra)}" if extra else "")
        )
    named = [CONTEXT_FACTORS.get(f) or f"{ls.KIND_TEXT[f]} (logged)" for f in ctx["factors"]]
    lines.append("  other factors present: " + (", ".join(named) if named else "none found"))
    return lines


@catalog.evaluation(
    "coach analysis hrv [--days N] [--end D] [--plot]",
    question=(
        "How is HRV against Garmin's balanced range and against the athlete's own 60-night"
        " baseline (7-night mean, CV, streaks below), and how many nights did it take to come"
        " back after races and hard days?"
    ),
    group="recovery",
    sports="all",
    outputs=(
        "latest",
        "rolling7",
        "baseline",
        "streaks",
        "recovery",
        "nights",
        "own_history",
        "cycle",
    ),
    doc="docs/analysis/recovery.md#hrv",
)
@app.command(help=HRV_HELP)
def hrv(
    days: DaysOption = 28,
    end: EndOption = None,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """Nightly HRV against Garmin's balanced range and the athlete's own baseline."""
    from thresy.analysis import fmt
    from thresy.analysis import hrv as hv

    last = _period(days, end, json_out)
    settings = c.settings()
    with c.session(json_out) as conn:
        cycle = _cycle_model(conn, last, settings)
        result = hv.analyze(conn, last, days, zone=settings.zone, cycle=cycle)
    path = None
    if plot:
        from thresy.analysis import recovery_plots

        path = recovery_plots.plot_hrv(
            f"HRV {result['from']} – {result['to']}",
            result["nights"],
            lang=settings.language,
            name=f"hrv-{last.isoformat()}",
        )
        result["plot"] = str(path)

    def text() -> str:
        r = result
        s = r["summary"]
        lines = [
            f"HRV, wake dates {r['from']} to {r['to']}: {s['nights_with_hrv']} of {s['nights']}"
            " nights with HRV"
        ]
        lt = r["latest"]
        if lt is None:
            seen = r["latest_with_hrv"]
            lines.append(
                f"{_night(r['to'])}: no HRV yet"
                + (f" (latest night with HRV: {seen})" if seen else "")
            )
        else:
            band = (
                f"{lt['band']} Garmin's range {fmt.num(lt['balanced_low'])}-"
                f"{fmt.num(lt['balanced_high'])}"
                if lt["band"]
                else "no Garmin range"
            )
            lines.append(
                f"{_night(lt['wake_date'])}: {fmt.num(lt['hrv_ms'])} ms, {band} · z "
                f"{_signed(lt['z'])} against the 60-night baseline: {lt['verdict'] or '-'}"
                f" · first 3 h {fmt.num(lt['first_3h_ms'])} ms"
            )
            hist = _history(lt["own_history"], lambda x: f"{x:.0f}")
            if hist:
                lines.append(hist)
        if "cycle" in r:
            cyc = r["cycle"]
            lines.append(
                f"{_cycle_head(cyc)}: your HRV in this phase is"
                f" {_usual(cyc['usual_shift']['hrv_pct'], ' %')}" + _cycle_today(cyc, "last night")
            )
        w = r["rolling7"]
        lines.append(
            f"7-night mean {fmt.num(w['mean_ms'])} ms ({c.quantity(w['nights'], 'night')}) · z "
            f"{_signed(w['z'])}: {w['verdict'] or '-'} (normal range {fmt.num(w['normal_low_ms'])}"
            f"-{fmt.num(w['normal_high_ms'])} ms) · CV {fmt.num(w['cv_pct'], 1)} % (median of"
            f" the 60 nights before {fmt.num(w['cv_median_60_pct'], 1)} %)"
        )
        if lt is not None and lt["garmin_status"]:
            lines.append(
                f"Garmin: 7-day average {fmt.num(lt['garmin_weekly_avg'])} ms, status "
                f"{lt['garmin_status']}"
            )
        b, o = r["streaks"]["below_band"], r["streaks"]["below_baseline"]
        lines.append(
            f"below Garmin's range: {c.quantity(s['nights_below_band'], 'night')},"
            f" {b['current']} in a row now, longest {b['longest']} · below own baseline (z < -1): "
            f"{c.quantity(s['nights_below_baseline'], 'night')}, {o['current']} now,"
            f" longest {o['longest']}"
        )
        if r["recovery"]:
            lines.append(
                "after races and hard days, nights until HRV was back (Garmin range; own baseline):"
            )
            for e in r["recovery"]:
                what = f"race {e['race']}" if e["race"] else f"{e['type']} ({_hard_why(e)})"

                def back(n: int | None, when: date | None) -> str:
                    return "not back yet" if n is None else f"{n} (back {when})"

                lines.append(
                    f"  {e['date']} {what}: {back(e['nights_below_band'], e['back_in_band'])};"
                    f" {back(e['nights_below_baseline'], e['back_to_baseline'])}"
                )
        lines.append(
            fmt.table(
                [
                    {
                        "date": n["wake_date"].isoformat(),
                        "hrv": fmt.num(n["hrv_ms"]),
                        "range": (
                            f"{fmt.num(n['balanced_low'])}-{fmt.num(n['balanced_high'])}"
                            if n["balanced_low"] is not None
                            else "-"
                        ),
                        "flag": "below" if n["band"] == "below" else "",
                        "z": _signed(n["z"]),
                        "w": fmt.num(n["rolling7_ms"]),
                        "wz": _signed(n["rolling7_z"]),
                        "f3": fmt.num(n["first_3h_ms"]),
                    }
                    for n in r["nights"]
                ],
                [
                    ("date", "wake date"),
                    ("hrv", "HRV"),
                    ("range", "range"),
                    ("flag", ""),
                    ("z", "z"),
                    ("w", "7d"),
                    ("wz", "7d z"),
                    ("f3", "3h"),
                ],
            )
        )
        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)


RHR_HELP = c.paragraphs(
    """Resting heart rate per wake date against its 7-day and 60-day baselines, as a z-score.""",
    """A day is elevated at z >= 1 against the mean and SD of the final values of the 60 days
    before it; the 7-day baseline is the mean of the 7 days before. Also the last 7 days
    against the 60-day mean and the days in a row elevated.""",
    """Today's value (and a recent day's until the sync has read its stats again after the day
    ended) is provisional: Garmin recomputes it during the day. It is marked * and left out of
    every baseline. With cycle tracking on and 3 cycles of data, one line names the menstrual
    phase and its usual shift. Definitions: docs/analysis/recovery.md (rhr).""",
)


@catalog.evaluation(
    "coach analysis rhr [--days N] [--end D] [--plot]",
    question=(
        "Is the resting heart rate raised against its 7- and 60-day baselines (z-score), and"
        " for how many days in a row?"
    ),
    group="recovery",
    sports="all",
    outputs=(
        "latest",
        "trend",
        "streaks",
        "daily",
        "provisional_resting_hr",
        "own_history",
        "cycle",
    ),
    doc="docs/analysis/recovery.md#rhr",
)
@app.command(help=RHR_HELP)
def rhr(
    days: DaysOption = 28,
    end: EndOption = None,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """Resting heart rate against its 7-day and 60-day baselines, as a z-score."""
    from thresy.analysis import fmt
    from thresy.analysis import rhr as rh

    last = _period(days, end, json_out)
    settings = c.settings()
    with c.session(json_out) as conn:
        cycle = _cycle_model(conn, last, settings)
        result = rh.analyze(conn, last, days, zone=settings.zone, cycle=cycle)
    path = None
    if plot:
        from thresy.analysis import recovery_plots

        path = recovery_plots.plot_rhr(
            f"{result['from']} – {result['to']}",
            result["daily"],
            lang=settings.language,
            name=f"rhr-{last.isoformat()}",
        )
        result["plot"] = str(path)

    def text() -> str:
        r = result
        s = r["summary"]
        lines = [
            f"resting HR, wake dates {r['from']} to {r['to']}:"
            f" {c.quantity(s['days_with_value'], 'day')} with a value"
        ]
        lt = r["latest"]
        if lt is None:
            lines.append("no resting heart rate in the period")
        else:
            prov = RHR_PROVISIONAL if lt["provisional"] else ""
            lines.append(
                f"latest ({lt['wake_date']}): {fmt.num(lt['resting_hr'])} bpm{prov} · 60-day mean"
                f" {fmt.num(lt['baseline_60_bpm'], 1)} (SD {fmt.num(lt['sd_60_bpm'], 1)}), z "
                f"{_signed(lt['z'])}: {lt['verdict'] or '-'} · 7 days before "
                f"{fmt.num(lt['baseline_7_bpm'], 1)} ({_signed(lt['delta_7_bpm'])})"
            )
            hist = _history(lt["own_history"], lambda x: f"{x:.0f}")
            if hist:
                lines.append(hist)
        if "cycle" in r:
            cyc = r["cycle"]
            lines.append(
                f"{_cycle_head(cyc)}: your resting HR in this phase is"
                f" {_usual(cyc['usual_shift']['resting_hr_bpm'], ' bpm', 1)}"
                + _cycle_today(cyc, "it")
            )
        t = r["trend"]
        lines.append(
            f"last 7 days without provisional values: mean {fmt.num(t['mean_7_bpm'], 1)} bpm"
            f" ({c.quantity(t['days'], 'day')}) against the 60-day mean"
            f" {fmt.num(t['baseline_60_bpm'], 1)}:"
            f" {_signed(t['delta_bpm'])} bpm, z {_signed(t['z'])}"
        )
        e = r["streaks"]["elevated"]
        lines.append(
            f"elevated (z >= 1): {c.quantity(s['days_elevated'], 'day')},"
            f" {e['current']} in a row now"
            + (" (including a provisional value)" if e["current_includes_provisional"] else "")
            + f", longest {e['longest']}"
        )
        lines.append(
            fmt.table(
                [
                    {
                        "date": d["wake_date"].isoformat(),
                        "rhr": fmt.num(d["resting_hr"]) + ("*" if d["provisional"] else ""),
                        "b60": fmt.num(d["baseline_60_bpm"], 1),
                        "z": _signed(d["z"]),
                        "b7": fmt.num(d["baseline_7_bpm"], 1),
                        "flag": "elevated" if d["elevated"] else "",
                    }
                    for d in r["daily"]
                ],
                [
                    ("date", "wake date"),
                    ("rhr", "RHR"),
                    ("b60", "60d"),
                    ("z", "z"),
                    ("b7", "7d"),
                    ("flag", ""),
                ],
            )
        )
        if r["provisional_resting_hr"]:
            dates = ", ".join(d.isoformat() for d in r["provisional_resting_hr"])
            lines.append(
                f"* provisional ({dates}): Garmin recomputes it during the day, so it can still"
                " change; left out of the baselines"
            )
        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)


SLEEP_HELP = c.paragraphs(
    """Sleep per wake date: duration, Garmin's score and the stage shares; timing consistency;
    sleep debt.""",
    """Timing: SD of sleep start, end and mid-sleep in local time, and the shift between
    work-day and free-day nights (wake date Saturday or Sunday), the social jet lag.""",
    """Debt: the last 7 and 14 nights against the athlete's own median sleep time of the 60
    nights before them (+ debt, - surplus), not against an assumed need. Definitions:
    docs/analysis/recovery.md (sleep).""",
)


@catalog.evaluation(
    "coach analysis sleep [--days N] [--end D]",
    question=(
        "How long, how well and how regularly has the athlete slept (stages, bed and wake time"
        " spread, weekday against weekend), and how big is the 7- and 14-day sleep debt against"
        " their own median?"
    ),
    group="recovery",
    sports="all",
    outputs=("latest", "summary", "timing", "debt", "nights", "own_history"),
    doc="docs/analysis/recovery.md#sleep",
)
@app.command(help=SLEEP_HELP)
def sleep(
    days: DaysOption = 28,
    end: EndOption = None,
    json_out: JsonOption = False,
) -> None:
    """Sleep duration, score and stage shares; timing consistency; sleep debt."""
    from thresy.analysis import fmt
    from thresy.analysis import sleep as sl

    last = _period(days, end, json_out)
    with c.session(json_out) as conn:
        result = sl.analyze(conn, last, days, zone=c.settings().zone)

    def pct(share: float | None) -> str:
        return "-" if share is None else f"{share * 100:.0f} %"

    def text() -> str:
        r = result
        s, t, d = r["summary"], r["timing"], r["debt"]
        lines = [
            f"sleep, wake dates {r['from']} to {r['to']}:"
            f" {c.quantity(s['nights'], 'night')} with sleep"
        ]
        lt = r["latest"]
        if lt is None:
            seen = r["latest_synced"]
            lines.append(
                f"{_night(r['to'])}: not synced yet"
                + (f" (latest synced night: {seen})" if seen else "")
            )
        else:
            lines.append(
                f"{_night(lt['wake_date'])}: {fmt.clock(lt['start_local'])}-"
                f"{fmt.clock(lt['end_local'])}, {_hours(lt['sleep_s'])}, score "
                f"{fmt.num(lt['score'])}"
            )
            hist = _history(lt["own_history"], _hours)
            if hist:
                lines.append(hist)
        lines.append(
            f"average {_hours(s['mean_sleep_s'])} (median {_hours(s['median_sleep_s'])}), score"
            f" {fmt.num(s['mean_score'])} · deep {pct(s['deep_share'])}, light "
            f"{pct(s['light_share'])}, REM {pct(s['rem_share'])} of sleep"
        )
        lines.append(
            f"timing: start {t['mean_start_local'] or '-'} (SD {fmt.num(t['start_sd_min'])} min),"
            f" end {t['mean_end_local'] or '-'} (SD {fmt.num(t['end_sd_min'])} min), mid-sleep SD"
            f" {fmt.num(t['mid_sd_min'])} min"
        )
        w, f_ = t["work_days"], t["free_days"]
        if t["social_jet_lag_min"] is not None:
            lines.append(
                f"work days ({c.quantity(w['nights'], 'night')}):"
                f" {w['start_local']}-{w['end_local']} · free days (wake Sat/Sun,"
                f" {c.quantity(f_['nights'], 'night')}): {f_['start_local']}-"
                f"{f_['end_local']} · social jet lag {fmt.num(t['social_jet_lag_min'])} min"
                f" (mid-sleep {_signed(t['mid_shift_min'], 0)} min on free days)"
            )
        if d["yardstick_s"] is None:
            lines.append(
                f"sleep debt: no yardstick (fewer than 14 nights between {d['yardstick_from']}"
                f" and {d['yardstick_to']})"
            )
        else:
            parts = [
                f"last {n} nights {_debt(d[f'last{n}']['debt_s'])}"
                f" ({c.quantity(d[f'last{n}']['nights'], 'night')})"
                for n in sl.DEBT_WINDOWS
            ]
            lines.append(
                f"sleep balance against your median of {_hours(d['yardstick_s'])} (nights"
                f" {d['yardstick_from']} to {d['yardstick_to']}): " + ", ".join(parts)
            )
        lines.append(
            fmt.table(
                [
                    {
                        "date": n["wake_date"].isoformat(),
                        "start": fmt.clock(n["start_local"]),
                        "end": fmt.clock(n["end_local"]),
                        "sleep": _clock_hm(n["sleep_s"]),
                        "score": fmt.num(n["score"]),
                        "deep": pct(n["deep_share"]),
                        "rem": pct(n["rem_share"]),
                    }
                    for n in r["nights"]
                ],
                [
                    ("date", "wake date"),
                    ("start", "start"),
                    ("end", "end"),
                    ("sleep", "sleep"),
                    ("score", "score"),
                    ("deep", "deep"),
                    ("rem", "REM"),
                ],
            )
        )
        return "\n".join(lines)

    c.out(result, json_out, text)


def _debt(seconds: float | None) -> str:
    """A signed sleep debt in words: ``4800`` -> ``"debt 1:20 h"``, ``-21840`` ->
    ``"surplus 6:04 h"``, one that rounds to 0:00 -> ``"even"``."""
    if seconds is None:
        return "-"
    if round(seconds / 60) == 0:
        return "even"
    return ("debt " if seconds > 0 else "surplus ") + _hours(abs(seconds))


READINESS_HELP = c.paragraphs(
    """Today (or --date) in components, each against the athlete's own normal, with a plain
    verdict: low, normal or high. They say where a value lies, not whether it is good.""",
    """HRV (last night against the 60-night baseline, and the 7-night mean), resting heart rate
    (z against 60 days, provisional marked), last night's sleep (against the own median of 60
    nights), acute load (the 7 days before against the own 7-day sums of the year) and days
    since the last race or hard day (a hard or long session, or an intense or big one whatever
    the plan said).""",
    """No combined score. Garmin's own training readiness (the wake-up calculation) follows on
    its own line, with its main factors and against its own median over 60 days
    (garmin_readiness); it is Garmin's estimate, not one of the components. With cycle
    tracking on and 3 cycles of data, the usual shift of the menstrual phase is taken out
    of HRV and resting HR before their verdicts. Definitions: docs/analysis/recovery.md
    (readiness).""",
    """context: when last night is below normal (HRV low, resting HR high or sleep low), whether
    training explains it ("consistent with training" or "not explained by training") and what
    else was present: bedtime, stress, travel, illness-watch, and with tracking on the cycle
    phase and the evening's logged lifestyle entries. Always in --json. Definitions:
    docs/analysis/recovery.md (night context).""",
)


@catalog.evaluation(
    "coach analysis readiness [--date D]",
    question=(
        "How ready is the athlete today, component by component against their own normal (HRV,"
        " resting heart rate, last night's sleep, acute load, days since the last hard"
        " session), without a combined score?"
    ),
    group="recovery",
    sports="all",
    outputs=("components", "deviations", "missing", "garmin_readiness", "cycle", "context"),
    doc="docs/analysis/recovery.md#readiness",
)
@app.command(help=READINESS_HELP)
def readiness(
    on: Annotated[
        str | None, typer.Option("--date", help="The day YYYY-MM-DD (default: today).")
    ] = None,
    json_out: JsonOption = False,
) -> None:
    """Today in components, each against the athlete's own normal, with a plain verdict."""
    from thresy.analysis import fmt
    from thresy.analysis import readiness as rd

    day = _period(1, on, json_out)
    settings = c.settings()
    with c.session(json_out) as conn:
        cycle = _cycle_model(conn, day, settings)
        result = rd.readiness(conn, day, zone=settings.zone, cycle=cycle)
        result["context"] = _context(conn, day, settings, cycle=cycle, comps=result["components"])

    def unadjusted(comp: dict[str, Any]) -> str:
        """`` (without the usual luteal shift: low)`` when the cycle changed the verdict."""
        if "cycle" not in result or comp.get("verdict_unadjusted") == comp["verdict"]:
            return ""
        phase = CYCLE_PHASE_NAMES[result["cycle"]["phase"]]
        return f" (without your usual {phase} shift: {comp['verdict_unadjusted'] or '-'})"

    def text() -> str:
        r = result
        comp = r["components"]
        h, rh_, sl, ld, hd = (
            comp["hrv"],
            comp["resting_hr"],
            comp["sleep"],
            comp["acute_load"],
            comp["days_since_hard"],
        )
        lines = [f"readiness {r['date']}: each component against the athlete's own normal"]
        if "cycle" in r:
            cyc, shift = r["cycle"], r["cycle"]["usual_shift"]
            lines.append(
                f"{_cycle_head(cyc)}: your usual shift in this phase (HRV"
                f" {_pct(shift['hrv_pct'])}, resting HR {_signed(shift['resting_hr_bpm'])} bpm)"
                " is taken out before the HRV and resting-HR verdicts"
            )
        if not r["synced"]:
            seen = r["latest_synced"]
            lines.append(
                f"the night to {r['date']} is not synced yet"
                + (f" (latest synced night: {seen})" if seen else "")
            )
        if h["hrv_ms"] is None:
            lines.append(f"HRV: no value for {_night(r['date'])}")
        else:
            band = (
                f" · Garmin range {fmt.num(h['balanced_low'])}-{fmt.num(h['balanced_high'])}:"
                f" {h['band']}"
                if h["band"]
                else ""
            )
            lines.append(
                f"HRV: {fmt.num(h['hrv_ms'])} ms {_night(r['date'])}, z {_signed(h['z'])}"
                f" against the 60-night baseline ({fmt.num(h['baseline_ms'])} ms):"
                f" {h['verdict'] or '-'}{unadjusted(h)}"
                f" · 7-night mean {fmt.num(h['rolling7_ms'])} ms, z {_signed(h['rolling7_z'])}:"
                f" {h['trend_verdict'] or '-'}{band}"
            )
        if rh_["resting_hr"] is None:
            lines.append("resting HR: no value")
        else:
            prov = " (provisional, can still change)" if rh_["provisional"] else ""
            lines.append(
                f"resting HR: {fmt.num(rh_['resting_hr'])} bpm{prov}, 60-day mean "
                f"{fmt.num(rh_['baseline_60_bpm'], 1)}, z {_signed(rh_['z'])}: "
                f"{rh_['verdict'] or '-'}{unadjusted(rh_)}"
            )
        if sl["sleep_s"] is None:
            lines.append("sleep: no night synced")
        else:
            lines.append(
                f"sleep: {_hours(sl['sleep_s'])}, {fmt.num(sl['pct_of_median'])} % of your median"
                f" {_hours(sl['median_60_s'])}: {sl['verdict'] or '-'} · score "
                f"{fmt.num(sl['score'])} (median {fmt.num(sl['score_median_60'])})"
            )
        oh = ld["own_history"]
        lines.append(
            f"acute load {ld['from']} to {ld['to']}: {fmt.num(ld['load_7d'])}"
            + (
                f", own 7-day sums median {fmt.num(oh['median'])}, 80 % between "
                f"{fmt.num(oh['p10'])} and {fmt.num(oh['p90'])}: {ld['verdict']}"
                if ld["verdict"]
                else " (too little training history to compare)"
            )
        )
        if hd["days"] is None:
            lines.append("days since hard: no race or hard day in the last year")
        else:
            lh = hd["last_hard"]
            why = _hard_why(lh)
            lines.append(
                f"days since hard: {hd['days']} ({lh['date']}: {why}): {hd['verdict'] or '-'}"
                f" · usual gap median {fmt.num(hd['gap_median_days'])}, 90th percentile "
                f"{fmt.num(hd['gap_p90_days'])} days"
            )
        lines.append(
            "away from normal: " + (", ".join(r["deviations"]) if r["deviations"] else "nothing")
        )
        lines += _context_lines(r["context"])
        lines.append(_garmin_readiness_line(r["date"], r["garmin_readiness"]))
        return "\n".join(lines)

    c.out(result, json_out, text)


GARMIN_FACTOR_NAMES = {
    "sleep": "sleep",
    "sleep_history": "sleep history",
    "recovery_time": "recovery time",
    "hrv": "HRV",
    "acute_load": "acute load",
    "stress_history": "stress history",
}


def _garmin_words(code: str | None) -> str:
    """Garmin's code as words: ``LISTEN_TO_YOUR_BODY`` -> ``listen to your body``."""
    return code.replace("_", " ").lower() if code else "-"


def _garmin_readiness_line(day: Any, g: dict[str, Any] | None) -> str:
    """The text line of Garmin's own training readiness (readiness)."""
    from thresy.analysis import fmt

    if g is None:
        return f"Garmin training readiness: none stored for {day}"
    factors = ", ".join(
        f"{GARMIN_FACTOR_NAMES.get(f['factor'], f['factor'])} {fmt.num(f['pct'])} %"
        f" {_garmin_words(f['feedback'])}"
        for f in g["factors"]
    )
    median = (
        f" · your 60-day median {fmt.num(g['median_60'], 1)} ({g['baseline_days']} days):"
        f" {_signed(g['diff'])}"
        if g["median_60"] is not None
        else f" · {c.quantity(g['baseline_days'], 'earlier day')} stored, too few for a median"
    )
    return (
        f"Garmin training readiness (Garmin's own estimate): {fmt.num(g['score'])}"
        f" {_garmin_words(g['level'])}, {_garmin_words(g['feedback'])}"
        + (f" · factors, lowest first: {factors}" if factors else "")
        + median
    )


def _one_signal(
    single: list[dict[str, Any]], last: date, describe: Callable[[dict[str, Any]], str]
) -> tuple[str, list[dict[str, Any]]]:
    """The illness-watch text line for the days with a single signal, and the days it lists.

    Over a long period such days are common, so the line gives their count and lists only the
    newest, at most ``SINGLE_SIGNAL_SHOWN`` from the last ``SINGLE_SIGNAL_DAYS`` days up to
    ``last``; JSON keeps every day."""
    if not single:
        return "", []
    recent_from = last - timedelta(days=SINGLE_SIGNAL_DAYS - 1)
    shown = [d for d in single if d["wake_date"] >= recent_from][-SINGLE_SIGNAL_SHOWN:]
    listed = "; ".join(f"{d['wake_date']} ({describe(d)})" for d in shown)
    count = f"one signal: {c.quantity(len(single), 'day')}"
    if len(shown) == len(single):
        return f"{count}: {listed}", shown
    if shown:
        return f"{count}, latest: {listed} (every day in --json)", shown
    return (
        f"{count}, none in the last {SINGLE_SIGNAL_DAYS} days (latest {single[-1]['wake_date']};"
        " every day in --json)",
        shown,
    )


ILLNESS_HELP = c.paragraphs(
    """The early-warning pattern of a coming illness: resting HR up, HRV down, night breathing
    rate up. A training signal, not a diagnosis.""",
    """Per wake date: resting HR at least 5 bpm above its 60-day mean on 2 or more days in a row;
    HRV below its baseline (z < -1); the night's breathing rate at least 1 per minute above its
    60-night mean (left out when the stored sleep data hold none). A day matches when 2 or more
    fire. With cycle tracking on and 3 cycles of data, the usual shift of each day's menstrual
    phase is taken out first. Definitions: docs/analysis/recovery.md (illness-watch).""",
)


@catalog.evaluation(
    "coach analysis illness-watch [--days N] [--end D]",
    question=(
        "Do resting heart rate, HRV and night breathing rate show the early-warning pattern of"
        " a coming illness (a training signal, not a diagnosis)?"
    ),
    group="recovery",
    sports="all",
    outputs=("matches", "daily", "components", "thresholds", "latest", "cycle"),
    doc="docs/analysis/recovery.md#illness-watch",
)
@app.command("illness-watch", help=ILLNESS_HELP)
def illness_watch(
    days: DaysOption = 14,
    end: EndOption = None,
    json_out: JsonOption = False,
) -> None:
    """The early-warning pattern: resting HR up, HRV down, night breathing rate up."""
    from thresy.analysis import fmt
    from thresy.analysis import illness as il

    last = _period(days, end, json_out)
    settings = c.settings()
    with c.session(json_out) as conn:
        cycle = _cycle_model(conn, last, settings)
        result = il.watch(conn, last, days, zone=settings.zone, cycle=cycle)

    def signals(d: dict[str, Any]) -> str:
        # On a day adjusted for the cycle, the values after the usual shift was taken out.
        adj = "_adjusted" if "match_unadjusted" in d else ""
        parts = []
        if "resting_hr" in d["fired"]:
            parts.append(
                f"resting HR {_signed(d[f'resting_hr_delta{adj}_bpm'], 0)} bpm,"
                f" {c.quantity(d[f'resting_hr_up_days{adj}'], 'day')}"
                + ("*" if d["provisional"] else "")
            )
        if "hrv" in d["fired"]:
            parts.append(f"HRV z {_signed(d[f'hrv_z{adj}'])}")
        if "resp_rate" in d["fired"]:
            parts.append(f"breathing {_signed(d[f'resp_rate_delta{adj}'])}/min")
        return ", ".join(parts)

    def text() -> str:
        r = result
        th = r["thresholds"]
        lines = [
            f"illness watch, wake dates {r['from']} to {r['to']}: {NOT_A_DIAGNOSIS}",
            f"signals: resting HR >= {fmt.num(th['rhr_up_bpm'])} bpm above its 60-day mean on"
            f" {th['rhr_min_days']}+ days in a row · HRV below its baseline (z < "
            f"{fmt.num(th['hrv_z'], 1)})"
            + (
                f" · night breathing rate >= {fmt.num(th['resp_rate_up'], 1)}/min above its"
                " 60-night mean"
                if r["resp_rate_available"]
                else " · night breathing rate: not in the stored sleep data, left out"
            )
            + f"; a day matches when {th['min_components']} or more fire",
        ]
        matched = [d for d in r["daily"] if d["match"]]
        single = [d for d in r["daily"] if d["fired"] and not d["match"]]
        if matched:
            lines.append(
                "matches: " + "; ".join(f"{d['wake_date']} ({signals(d)})" for d in matched)
            )
        else:
            lines.append("matches: none")
        line, shown = _one_signal(single, r["to"], signals)
        if line:
            lines.append(line)
        if any(d["provisional"] and "resting_hr" in d["fired"] for d in matched + shown):
            lines.append("* includes a provisional resting HR (Garmin can still change it)")
        if "cycle" in r:
            cyc = r["cycle"]
            lines.append(
                "cycle: your usual shift of each day's phase"
                f" ({c.quantity(cyc['n_cycles'], 'cycle')}) is taken out before the thresholds;"
                f" {cyc['wake_date']} is {_cycle_head(cyc)}"
            )
            by_day = {d["wake_date"]: d for d in r["daily"]}
            dropped = [d for d in cyc["changed"] if by_day[d]["match_unadjusted"]]
            added = [d for d in cyc["changed"] if by_day[d]["match"]]
            if dropped:
                lines.append(
                    "no match once the usual shift is taken out (it would match without):"
                    f" {', '.join(str(d) for d in dropped)}"
                )
            if added:
                lines.append(
                    "a match only once the usual shift is taken out:"
                    f" {', '.join(str(d) for d in added)}"
                )
        return "\n".join(lines)

    c.out(result, json_out, text)


# cycle ---------------------------------------------------------------------------------------

CYCLE_HELP = c.paragraphs(
    """The menstrual cycle, from Garmin's cycle data and the starts logged with coach athlete
    cycle log: today's cycle day and estimated phase (menstrual, follicular, around ovulation,
    luteal) with Garmin's own phase, the next start expected from the athlete's own
    median cycle, their last cycles against FIGO's normal limits, and their own HRV, resting
    heart rate, breathing rate and skin temperature by phase (from 3 complete cycles).""",
    """Flags worth raising with a doctor, not diagnoses: no period for 90 days or more, 2 of the
    last 3 cycles outside 24-38 days, a cycle length that varies by more than 9 days. None
    during a pregnancy Garmin tracks.""",
    """Only with COACH_CYCLE_TRACKING on (the athlete's opt-in); otherwise it says that tracking
    is off. Definitions and sources: docs/analysis/recovery.md (cycle).""",
)


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{_signed(value, 0)} %"


def _nights(phase: dict[str, Any]) -> int:
    """Nights behind a phase of the pattern (those with HRV, else with a resting HR)."""
    return int((phase.get("hrv_pct") or phase.get("resting_hr_bpm") or {}).get("n", 0))


@catalog.evaluation(
    "coach analysis cycle [--date D] [--cycles N]",
    question=(
        "Where in their menstrual cycle is the athlete (cycle day, estimated phase, next start),"
        " how regular are the cycles against FIGO's limits, how do HRV, resting heart rate"
        " and breathing rate usually shift by phase, and is anything worth raising with a"
        " doctor?"
    ),
    group="recovery",
    sports="all",
    outputs=("enabled", "now", "cycles", "pattern", "flags", "pregnancy", "starts"),
    doc="docs/analysis/recovery.md#cycle",
)
@app.command("cycle", help=CYCLE_HELP)
def cycle(
    on: Annotated[
        str | None, typer.Option("--date", help="The day YYYY-MM-DD (default: today).")
    ] = None,
    cycles: Annotated[
        int, typer.Option("--cycles", help="Complete cycles shown.", min=1, max=24)
    ] = 6,
    json_out: JsonOption = False,
) -> None:
    """The menstrual cycle: day and phase, cycle lengths, the own pattern by phase, flags."""
    from thresy.analysis import cycle as cy
    from thresy.analysis import fmt

    settings = c.settings()
    if not settings.cycle_tracking:
        c.out({"enabled": False, "note": cy.OFF_NOTE}, json_out, lambda: cy.OFF_NOTE)
        return
    day = _period(1, on, json_out)
    with c.session(json_out) as conn:
        result = cy.analyze(conn, day, zone=settings.zone, cycles=cycles)

    def text() -> str:
        r = result
        now, cyc, pat, preg = r["now"], r["cycles"], r["pattern"], r["pregnancy"]
        lines: list[str] = []
        if preg["active"]:
            due = f", due {preg['due_date']}" if preg["due_date"] else ""
            week = f", week {preg['week']}" if preg["week"] else ""
            lines.append(
                f"cycle {r['date']}: a pregnancy is tracked in Garmin{week}{due}; no phase, no"
                " flags, and the recovery evaluations are not adjusted"
            )
        elif now["last_start"] is None:
            lines.append(
                f"cycle {r['date']}: no period start known yet (log one with coach athlete"
                " cycle log DATE, or track it in Garmin Connect)"
            )
        else:
            est = now["estimate"]
            if now["phase"]:
                how = {
                    "own_median": f"from your median cycle of {fmt.num(est['cycle_days'])} days"
                    f" ({c.quantity(est['cycles'], 'cycle')})",
                    "garmin_predicted_cycle_length": "from Garmin's predicted cycle length of"
                    f" {fmt.num(est['cycle_days'])} days",
                    None: "from the period length",
                }[est["basis"]]
                phase = f"{CYCLE_PHASE_NAMES[now['phase']]}, estimated {how}"
            elif now["later_than_longest"]:
                phase = "later than your longest cycle: phase not estimated"
            else:
                phase = "phase not estimated (no cycle length known)"
            lines.append(f"cycle {r['date']}: day {now['cycle_day']}, {phase}")
            last = now["last_start"]
            parts = [f"last start {last['date']} ({last['source']})"]
            if now["expected_next_start"]:
                rng = now["expected_range"]
                span = (
                    f" (range {rng['from']} to {rng['to']})"
                    if rng and rng["from"] != rng["to"]
                    else ""
                )
                parts.append(f"next expected {now['expected_next_start']}{span}")
            if now["garmin_phase"] or now["garmin_predicted_start"]:
                g = [x for x in (now["garmin_phase"], now["garmin_predicted_start"]) if x]
                parts.append("Garmin: " + ", next ".join(str(x) for x in g))
            lines.append(" · ".join(parts))
        if cyc["n"]:
            fig = cyc["figo"]
            regular = {
                True: "regular",
                False: "irregular",
                None: f"regularity from {cy.MIN_REGULARITY_CYCLES} cycles",
            }[fig["regular"]]
            counts = fig["frequency_counts"]
            lines.append(
                f"cycles (last {cyc['n']}): {', '.join(str(n) for n in cyc['lengths_days'])} days"
                f" · median {fmt.num(cyc['median_days'])}, shortest {cyc['shortest_days']},"
                f" longest {cyc['longest_days']}, variation {fmt.num(cyc['variation_days'])} days"
                f" · FIGO: {counts['normal']} of {cyc['n']} within the normal 24-38 days;"
                f" {regular} (variation within 7-9 days, by age)"
            )
        if cyc["not_counted"]:
            lines.append(
                "not counted: "
                + "; ".join(
                    f"{x['start']} ({x['length_days']} days: {x['not_counted']})"
                    for x in cyc["not_counted"]
                )
            )
        if not preg["active"]:
            if pat["available"]:
                lines.append(
                    f"your pattern by phase, as the shift from your 60-day baseline"
                    f" ({c.quantity(pat['n_cycles'], 'cycle')} with nightly data):"
                )
                rows = []
                for phase in cy.PHASES:
                    p = pat["phases"][phase]

                    def mean(key: str, p: dict[str, Any] = p) -> float | None:
                        return (p.get(key) or {}).get("mean")

                    rows.append(
                        {
                            "phase": CYCLE_PHASE_NAMES[phase],
                            "hrv": _pct(mean("hrv_pct")),
                            "rhr": _signed(mean("resting_hr_bpm")),
                            "resp": _signed(mean("resp_rate_per_min")),
                            "skin": _signed(mean("skin_temp_c"), 2),
                            "n": str(_nights(p)),
                        }
                    )
                columns = [("phase", "phase"), ("hrv", "HRV"), ("rhr", "RHR bpm")]
                columns += [("resp", "breaths/min")]
                if pat["skin_temp_available"]:
                    columns += [("skin", "skin °C")]
                columns += [("n", "nights")]
                lines.append(fmt.table(rows, columns))
                lines.append("hrv, rhr, readiness and illness-watch take this pattern into account")
            else:
                lines.append(
                    f"your pattern by phase: needs {pat['min_cycles']} complete cycles with"
                    f" nightly data; {c.quantity(pat['complete_cycles'], 'cycle')},"
                    f" {pat['n_cycles']} with data ({pat['needed']} more needed)"
                )
        if r["flags"]:
            lines.append("worth raising with a doctor (a signal, not a diagnosis):")
            lines += [f"  {f['text']}" for f in r["flags"]]
        return "\n".join(lines)

    c.out(result, json_out, text)


# lifestyle -----------------------------------------------------------------------------------

LIFESTYLE_HELP = c.paragraphs(
    """Your own effect of what you log about an evening (alcohol, a late or heavy meal, late
    caffeine, stress, travel, a short night by choice; coach athlete log and Garmin's lifestyle
    logging): per kind, the nights after it against the other nights of the period. HRV as the
    median difference in %, resting HR in bpm (final values), sleep time and sleep score, with
    the nights in each group.""",
    """Nights after a strain day (a hard or long session, a race, an intense or big one) are
    left out of both groups. A kind needs 5 nights after it; with fewer the output says how
    many more are needed. An association in your own data, not proof.""",
    """Only with COACH_LIFESTYLE_TRACKING on (the athlete's opt-in); otherwise it says that
    tracking is off. Definitions: docs/analysis/recovery.md (lifestyle).""",
)


def _diff(part: dict[str, Any], unit: str, show: Callable[[float], str] | None = None) -> str:
    key = "diff_pct" if "diff_pct" in part else "diff"
    value = part[key]
    if value is None:
        return "-"
    if show is not None:
        return show(value)
    return f"{_signed(value)}{unit}"


@catalog.evaluation(
    "coach analysis lifestyle [--days N] [--end WAKE_DATE]",
    question=(
        "How do the athlete's nights after alcohol, a late or heavy meal, late caffeine, stress"
        " or travel compare with the other nights (HRV, resting heart rate, sleep), in their own"
        " data?"
    ),
    group="recovery",
    sports="all",
    outputs=("enabled", "kinds", "nights", "excluded_after_strain", "min_nights", "note"),
    doc="docs/analysis/recovery.md#lifestyle",
)
@app.command("lifestyle", help=LIFESTYLE_HELP)
def lifestyle(
    days: Annotated[
        int | None,
        typer.Option(help="Number of wake dates; default 365.", show_default=False),
    ] = None,
    end: Annotated[str | None, typer.Option(help="Last wake date (default: today).")] = None,
    json_out: JsonOption = False,
) -> None:
    """The nights after each logged kind against the other nights, in the athlete's own data."""
    from thresy.analysis import fmt
    from thresy.analysis import lifestyle as ls

    settings = c.settings()
    if not settings.lifestyle_tracking:
        c.out({"enabled": False, "note": ls.OFF_NOTE}, json_out, lambda: ls.OFF_NOTE)
        return
    n = days if days is not None else ls.ANALYSIS_DAYS
    last = _period(n, end, json_out)
    with c.session(json_out) as conn:
        result = ls.analyze(conn, last, n, zone=settings.zone)

    def text() -> str:
        r = result
        lines = [
            f"lifestyle {r['from']} to {r['to']}: the nights after each logged kind against the"
            f" other nights ({c.quantity(r['nights'], 'night')} synced;"
            f" {c.quantity(r['excluded_after_strain'], 'night')} after a strain day left out of"
            " both)"
        ]
        quiet = []
        for kind, k in r["kinds"].items():
            if not k["evenings_logged"]:
                quiet.append(kind)
                continue
            head = (
                f"{kind}: {c.quantity(k['evenings_logged'], 'evening')} logged,"
                f" {c.quantity(k['nights_after'], 'night')} after with data"
            )
            if not k["enough"]:
                more = (
                    f"{k['needed']} more needed"
                    if k["needed"]
                    else f"too few other nights ({k['nights_other']})"
                )
                lines.append(f"  {head}: {more} (at least {r['min_nights']})")
                continue
            h, rh_, sl, sc = k["hrv"], k["resting_hr"], k["sleep"], k["sleep_score"]
            lines.append(
                f"  {head}, {k['nights_other']} other · HRV {_diff(h, ' %')} (median"
                f" {fmt.num(h['median_after'])} against {fmt.num(h['median_other'])} ms)"
                f" · resting HR {_diff(rh_, ' bpm')} · sleep"
                f" {_diff(sl, '', lambda v: ('+' if v > 0 else '') + _clock_hm(v) + ' h')}"
                f" · score {_diff(sc, '', lambda v: _signed(v, 0))}"
            )
        if quiet:
            lines.append("  nothing logged: " + ", ".join(quiet))
        if r["evenings_logged"] == 0:
            lines.append(
                "  log what the athlete reports with coach athlete log add (or in Garmin"
                " Connect's lifestyle logging)"
            )
        lines.append(r["note"])
        return "\n".join(lines)

    c.out(result, json_out, text)
