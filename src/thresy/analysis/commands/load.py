"""``coach analysis`` commands of the load group: volume and training load over time.

``load`` (the last N days against the athlete's own history, acute:chronic, monotony),
``weeks`` (weekly volume and the year to date), ``months`` (months and years, year over year),
``distribution`` (intensity distribution in three zones), ``consistency`` (training days,
gaps, streaks, when), ``adherence`` (planned against done), ``quality`` (hard sessions and
their spacing) and ``taper`` (the weeks before races). Definitions: docs/analysis/load.md.

None of them reads per-second samples or imports pandas: everything is aggregated in SQL.
"""

from __future__ import annotations

from typing import Annotated, Any

import typer

from thresy import catalog
from thresy.analysis.commands import common as c
from thresy.analysis.commands.common import AllTypesOption, PlotOption
from thresy.cli import JsonOption, fail

app = typer.Typer()


SportOption = Annotated[
    str | None,
    typer.Option(
        "--sport",
        help="Sport families, comma-separated (run,ride,swim,...), or all. Default: all.",
    ),
]


def _totals_line(t: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    line = (
        f"{c.quantity(t['activities'], 'activity', 'activities')} · "
        f"{fmt.num(t['distance_km'], 1)} km · {fmt.duration(t['time_s'])} · "
        f"+{t['ascent_m']} m · load {t['training_load']}"
    )
    if t.get("without_load"):
        line += f" ({t['without_load']} without load, counted as 0)"
    return line + _logged_text(t)


def _logged_text(t: dict[str, Any]) -> str:
    """`` · 2 logged without a watch (sRPE 940, 1 without RPE)``, ``(no RPE)`` when none is
    rated; empty without logged sessions, so that the output stays as it was."""
    n = t.get("manual_sessions")
    if not n:
        return ""
    if t.get("srpe_load") is None:
        return f" · {n} logged without a watch (no RPE)"
    rpe = f", {t['without_rpe']} without RPE" if t.get("without_rpe") else ""
    return f" · {n} logged without a watch (sRPE {t['srpe_load']}{rpe})"


def _srpe_cell(t: dict[str, Any]) -> str:
    """A table cell under the heading sRPE: ``720``, ``720 (1 without RPE)``, ``no RPE`` when
    no logged session is rated, ``-`` without logged sessions."""
    if not t.get("manual_sessions"):
        return "-"
    if t.get("srpe_load") is None:
        return "no RPE"
    unrated = t.get("without_rpe") or 0
    return f"{t['srpe_load']}" + (f" ({unrated} without RPE)" if unrated else "")


def _hard_label(session: dict[str, Any]) -> str:
    """What made a session hard, in a word: the race, the planned kind, Garmin's reasons or
    the logged RPE."""
    if session["source"] == "race":
        return "race"
    if session["source"] == "plan":
        return str(session["kind"])
    if session["source"] == "manual":
        return f"{session['sport']} RPE {session['rpe']}"
    return "+".join(session["reasons"])


def _short(day: Any) -> str:
    return day.strftime("%m-%d") if day else "-"


# load -----------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis load [--date D] [--windows 7,28] [--since D] [--sport S|all] [--plot]",
    question=(
        "How high is the rolling load of the last 7 and 28 days (distance, time, training load)"
        " against what is usual for this athlete, and what do the acute:chronic ratio,"
        " monotony and strain say?"
    ),
    group="load",
    sports="all",
    outputs=(
        "windows",
        "total",
        "per_sport",
        "own_history",
        "hard_sessions",
        "acwr",
        "monotony",
        "training_load",
    ),
    doc="docs/analysis/load.md#load",
)
@app.command()
@c.doc_help
def load(
    on_date: Annotated[
        str | None,
        typer.Option("--date", help="Last day of the windows, included (default: today)."),
    ] = None,
    windows: Annotated[
        str, typer.Option("--windows", help="Window lengths in days, comma-separated.")
    ] = "7,28",
    since: Annotated[
        str | None,
        typer.Option(
            "--since",
            help="Compare with the windows that ended from this date on (default: a year"
            " before --date).",
        ),
    ] = None,
    sport: SportOption = None,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """The load of the last N days against the athlete's own history.

    Per window (the N days ending --date, included): activities, km, time, ascent and Garmin's
    training load, in total and per sport; distance and load against every window of the same
    length that ended from --since to the day before (median, p90, max with its end date, rank;
    rank 1 = the highest); hard sessions and long runs (races, the plan, else Garmin's training
    effects and load: docs/analysis.md, Hard sessions). For --date also the
    acute:chronic ratio (7 against 28 days, rolling means and EWMA) and Foster's monotony and
    strain over 7 days. Activities without a training load count as 0 and are counted. Every
    sport by default.
    """
    from thresy.analysis import fmt
    from thresy.analysis import load_rolling as lr
    from thresy.analysis.load_common import srpe_text

    families = c.sports(sport, json_out)
    try:
        lengths = [int(x) for x in windows.split(",") if x.strip()]
    except ValueError as exc:
        raise fail(
            f"--windows takes day counts separated by commas, not {windows!r}",
            as_json=json_out,
            code=2,
        ) from exc
    with c.session(json_out) as conn:
        today = c.today()
        end = c.parse_date(on_date) or today
        result = lr.evaluate(
            conn, end, today=today, windows=lengths, since=c.parse_date(since), sports=families
        )
    path = None
    if plot:
        from thresy.analysis import load_plot

        path = load_plot.plot_load(result, lang=c.settings().language)
        if path is not None:
            result["plot"] = str(path)

    def history_line(name: str, h: dict[str, Any], digits: int) -> str:
        if not h or not h["n"]:
            return f"{name}: no earlier windows to compare with"
        return (
            f"{name} rank {h['rank']} of {h['n'] + 1} · median {fmt.num(h['median'], digits)} · "
            f"p90 {fmt.num(h['p90'], digits)} · max {fmt.num(h['max'], digits)}"
            f" (to {h['max_to']})"
        )

    def text() -> str:
        r = result
        lines = [f"load up to {r['date']} ({c.sport_text(r['sport'])}; history since {r['since']})"]
        if r["first_activity"] is None:
            return lines[0] + "\nno activities"
        for w in r["windows"]:
            lines.append(
                f"{c.quantity(w['days'], 'day')} ({w['from']} to {w['to']}): "
                + _totals_line(w["total"])
            )
            if len(w["per_sport"]) > 1:
                lines.append(
                    "  "
                    + " | ".join(
                        f"{s['sport']} {s['activities']} · {fmt.num(s['distance_km'], 1)} km · "
                        f"{fmt.duration(s['time_s'])} · load {s['training_load']}"
                        + (f" · {srpe_text(s)}" if s.get("manual_sessions") else "")
                        for s in w["per_sport"]
                    )
                )
            h = w["own_history"]
            if h:
                lines.append(
                    f"  vs earlier {w['days']}-day windows: "
                    + history_line("load", h["training_load"], 0)
                    + "; "
                    + history_line("km", h["distance_km"], 1)
                )
            hs = w["hard_sessions"]
            kinds = ", ".join(f"{_hard_label(s)} {_short(s['date'])}" for s in hs["sessions"])
            line = f"  hard sessions: {hs['count']}" + (f" ({kinds})" if kinds else "")
            line += f" · long runs: {hs['long_runs']}"
            if hs["note"]:
                line += f" · {hs['note']}"
            lines.append(line)
        a, m = r["acwr"], r["monotony"]
        ro, ew = a["rolling"], a["ewma"]
        acwr = (
            f"acute:chronic {ro['acute_days']}:{ro['chronic_days']}: rolling "
            f"{fmt.num(ro['ratio'], 2)} (acute {fmt.num(ro['acute_mean'], 1)}/day, chronic "
            f"{fmt.num(ro['chronic_mean'], 1)}/day) · EWMA {fmt.num(ew['ratio'], 2)} (acute "
            f"{fmt.num(ew['acute'], 1)}, chronic {fmt.num(ew['chronic'], 1)})"
        )
        if not a["chronic_complete"]:
            acwr += (
                f" · only {c.quantity(a['history_days'], 'day')} of history: the chronic value"
                " is too low"
            )
        lines.append(acwr)
        lines.append(
            f"monotony {fmt.num(m['monotony'], 2)} · strain {fmt.num(m['strain'])} "
            f"({m['days']}-day load {m['load']}, mean {fmt.num(m['mean'], 1)} ± "
            f"{fmt.num(m['sd'], 1)} per day)"
        )
        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)


# weeks ----------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis weeks [--weeks N] [--all-types]",
    question=(
        "How much was run per week (distance, time, ascent, runs, longest run), and how does the"
        " year to date compare with last year?"
    ),
    group="load",
    sports=("run",),
    outputs=("weeks", "ytd", "ytd_last_year", "distance_km", "time_s", "longest_km"),
    doc="docs/analysis/load.md#weeks",
)
@catalog.evaluation(
    "coach analysis weeks --sport S|all [--weeks N]",
    question=(
        "How many hours went into each sport per week in multi-sport weeks, and how much"
        " distance, time and ascent per week for one sport or all?"
    ),
    group="load",
    sports="all",
    outputs=("weeks", "per_sport", "activities", "time_s", "distance_km", "ytd"),
    doc="docs/analysis/load.md#weeks",
)
@app.command()
@c.doc_help
def weeks(
    n_weeks: Annotated[int, typer.Option("--weeks", help="Number of weeks.")] = 12,
    all_types: AllTypesOption = False,
    sport: Annotated[
        str | None,
        typer.Option(
            "--sport",
            help="Sport families, comma-separated, or all: count those and show hours per"
            " sport. Default: runs only.",
        ),
    ] = None,
    json_out: JsonOption = False,
) -> None:
    """Weekly distance, time, ascent, runs and longest run; year-to-date totals.

    Weeks run Monday to Sunday; the year to date is compared with the same period last year.
    --sport counts the activities of those families (all: every one) and adds the hours per
    sport of every week.
    """
    from thresy.analysis import fmt
    from thresy.analysis import weeks as wk
    from thresy.analysis.load_common import srpe_text

    if sport is not None and all_types:
        raise fail("give --sport or --all-types, not both", as_json=json_out, code=2)
    families = c.sports(sport, json_out) if sport is not None else None
    with c.session(json_out) as conn:
        result = wk.weeks(
            conn,
            c.today(),
            n_weeks,
            runs_only=not all_types,
            by_sport=sport is not None,
            sports=families,
        )

    def text() -> str:
        def row(w: dict[str, Any], label: str) -> dict[str, Any]:
            return {
                "label": label,
                "runs": w["runs"],
                "km": fmt.num(w["distance_km"], 1),
                "time": fmt.duration(w["time_s"]),
                "up": fmt.num(w["ascent_m"]),
                "long": fmt.num(w["longest_km"], 1),
                "logged": f"{w.get('manual_sessions', 0)} · {srpe_text(w)}"
                if w.get("manual_sessions")
                else "-",
            }

        rows = [row(w, f"{w['from']} (W{w['week']:02d})") for w in result["weeks"]]
        rows += [
            row(result["ytd"], f"{result['today'].year} to date"),
            row(result["ytd_last_year"], f"{result['today'].year - 1} same period"),
        ]
        # sessions logged without a watch: a column only when there are some
        every = [*result["weeks"], result["ytd"], result["ytd_last_year"]]
        logged = any(w.get("manual_sessions") for w in every)
        table = fmt.table(
            rows,
            [
                ("label", "week from"),
                ("runs", "runs" if sport is None else "acts"),
                ("km", "km"),
                ("time", "time"),
                ("up", "up m"),
                ("long", "longest km"),
                *([("logged", "logged · sRPE")] if logged else []),
            ],
        )
        if sport is None:
            return table
        return table + "\n\n" + _hours_table(result)

    c.out(result, json_out, text)


def _hours_table(result: dict[str, Any]) -> str:
    """Hours per sport and week (the multi-sport view of ``weeks --sport``)."""
    from thresy.analysis import fmt
    from thresy.analysis.load_common import hours

    totals: dict[str, float] = {}
    for w in result["weeks"]:
        for s in w["per_sport"]:
            totals[s["sport"]] = totals.get(s["sport"], 0) + s["time_s"]
    sports = sorted(totals, key=lambda s: (-totals[s], s))
    if not sports:
        return "hours per sport: no activities"
    rows = []
    for w in result["weeks"]:
        by = {s["sport"]: s["time_s"] for s in w["per_sport"]}
        rows.append(
            {
                "label": str(w["from"]),
                **{s: hours(by[s]) if s in by else "-" for s in sports},
                "total": hours(w["time_s"]),
            }
        )
    cols = [("label", "hours, week from"), *((s, s) for s in sports), ("total", "total")]
    return fmt.table(rows, cols)


# months ---------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis months [--years N] [--sport S|all]",
    question=(
        "How much was trained per month and per year per sport (activities, km, hours, ascent,"
        " load), year over year: against the same month last year, and the year to date"
        " against last year?"
    ),
    group="load",
    sports="all",
    outputs=("months", "last_year", "change", "year_totals", "ytd", "ytd_last_year", "ytd_change"),
    doc="docs/analysis/load.md#months",
)
@app.command()
@c.doc_help
def months(
    years: Annotated[
        int, typer.Option("--years", help="Calendar years to show, this one included.")
    ] = 2,
    sport: SportOption = None,
    json_out: JsonOption = False,
) -> None:
    """Month and year totals per sport, year over year.

    Per calendar month of the last N years: activities, km, hours, ascent and Garmin's training
    load, against the same month a year earlier (the current month: against the same days of
    last year's month). Then the totals per year, and the year to date against the same period
    last year. Every sport by default, with the hours per sport.
    """
    from thresy.analysis import fmt
    from thresy.analysis import months as mo
    from thresy.analysis.load_common import hours

    families = c.sports(sport, json_out)
    with c.session(json_out) as conn:
        result = mo.months(conn, c.today(), years, sports=families)

    def pct(value: float | None) -> str:
        return "-" if value is None else f"{value:+.0f}%"

    def text() -> str:
        r = result
        rows = []
        for m in r["months"]:
            t = m["total"]
            rows.append(
                {
                    "month": m["month"] + ("*" if m["partial"] else ""),
                    "n": t["activities"],
                    "km": fmt.num(t["distance_km"], 0),
                    "h": hours(t["time_s"]),
                    "up": t["ascent_m"],
                    "load": t["training_load"],
                    "dkm": pct(m["change"]["distance_km_pct"]),
                    "dh": pct(m["change"]["time_s_pct"]),
                    "dload": pct(m["change"]["training_load_pct"]),
                    "srpe": _srpe_cell(t),
                }
            )
        logged = any(m["total"].get("manual_sessions") for m in r["months"])
        lines = [
            f"months ({c.sport_text(r['sport'])}); change against the same month last year"
            " (* = so far, against the same days)",
            fmt.table(
                rows,
                [
                    ("month", "month"),
                    ("n", "n"),
                    ("km", "km"),
                    ("h", "h"),
                    ("up", "up m"),
                    ("load", "load"),
                    *([("srpe", "sRPE")] if logged else []),
                    ("dkm", "km"),
                    ("dh", "h"),
                    ("dload", "load"),
                ],
            ),
        ]
        sports = []
        for m in r["months"]:
            for s in m["per_sport"]:
                if s["sport"] not in sports:
                    sports.append(s["sport"])
        if len(sports) > 1:
            per = []
            for m in r["months"]:
                by = {s["sport"]: s["time_s"] for s in m["per_sport"]}
                per.append({"month": m["month"], **{s: hours(by.get(s)) for s in sports}})
            lines += ["", fmt.table(per, [("month", "hours"), *((s, s) for s in sports)])]
        lines.append("")
        for y in r["year_totals"]:
            lines.append(
                f"{y['year']}{' so far' if y['partial'] else ''}: {_totals_line(y['total'])}"
            )
        ch = r["ytd_change"]
        lines.append(
            f"year to date: {_totals_line(r['ytd']['total'])}; same period last year: "
            f"{_totals_line(r['ytd_last_year']['total'])} (km {pct(ch['distance_km_pct'])}, "
            f"hours {pct(ch['time_s_pct'])}, load {pct(ch['training_load_pct'])})"
        )
        return "\n".join(lines)

    c.out(result, json_out, text)


# distribution ---------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis distribution [--weeks N | --months N] [--sport S|all]",
    question=(
        "How was training intensity distributed per week or month in three zones (low,"
        " moderate, high), and was it polarized, pyramidal or threshold?"
    ),
    group="load",
    sports="all",
    outputs=(
        "periods",
        "low_pct",
        "moderate_pct",
        "high_pct",
        "polarization_index",
        "label",
        "total",
    ),
    doc="docs/analysis/load.md#distribution",
)
@app.command()
@c.doc_help
def distribution(
    n_weeks: Annotated[
        int | None, typer.Option("--weeks", help="Weeks to show (default 8).")
    ] = None,
    n_months: Annotated[
        int | None, typer.Option("--months", help="Calendar months to show instead of weeks.")
    ] = None,
    sport: SportOption = None,
    json_out: JsonOption = False,
) -> None:
    """The intensity distribution in a 3-zone model, per week or month.

    Source: the time in Garmin's five heart-rate zones from each activity's summary, mapped to
    three zones: Garmin zones 1-3 low, 4 moderate, 5 high. Each period with at least an hour of
    zone time is classified as polarized, pyramidal or threshold (high_intensity and low_only
    for the edge cases), with the polarization index of Treff et al. 2019. Every sport by
    default.
    """
    from thresy.analysis import distribution as di
    from thresy.analysis import fmt
    from thresy.analysis.load_common import hours

    if n_weeks is not None and n_months is not None:
        raise fail("give --weeks or --months, not both", as_json=json_out, code=2)
    families = c.sports(sport, json_out)
    with c.session(json_out) as conn:
        result = di.distribution(conn, c.today(), weeks=n_weeks, months=n_months, sports=families)

    def text() -> str:
        r = result
        rows = [
            {
                "from": str(p["from"]) + ("*" if p["partial"] else ""),
                "h": hours(p["zone_time_s"]),
                "low": fmt.num(p["low_pct"]),
                "mod": fmt.num(p["moderate_pct"]),
                "high": fmt.num(p["high_pct"]),
                "pi": fmt.num(p["polarization_index"], 2),
                "label": p["label"] or "-",
                "nz": p["without_zones"] or "",
            }
            for p in r["periods"]
        ]
        t = r["total"]
        lines = [
            f"intensity per {r['period']} ({c.sport_text(r['sport'])}), Garmin HR zones 1-3 low,"
            " 4 moderate, 5 high (% of zone time; * = so far)",
            fmt.table(
                rows,
                [
                    ("from", f"{r['period']} from"),
                    ("h", "h"),
                    ("low", "low%"),
                    ("mod", "mod%"),
                    ("high", "high%"),
                    ("pi", "PI"),
                    ("label", "shape"),
                    ("nz", "no zones"),
                ],
            ),
            f"all: low {fmt.num(t['low_pct'])} % · moderate {fmt.num(t['moderate_pct'])} % · "
            f"high {fmt.num(t['high_pct'])} % · PI {fmt.num(t['polarization_index'], 2)} · "
            f"{t['label'] or '-'}",
        ]
        return "\n".join(lines)

    c.out(result, json_out, text)


# consistency ----------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis consistency [--days N] [--sport S|all]",
    question=(
        "How regularly does the athlete train: training and rest days, the longest gap,"
        " streaks, and on which weekdays and at what time of day?"
    ),
    group="load",
    sports="all",
    outputs=(
        "total",
        "per_sport",
        "training_days",
        "rest_days",
        "longest_gap",
        "longest_streak",
        "weekdays",
        "time_of_day",
    ),
    doc="docs/analysis/load.md#consistency",
)
@app.command()
@c.doc_help
def consistency(
    days: Annotated[int, typer.Option("--days", help="Number of days up to today.")] = 84,
    sport: SportOption = None,
    json_out: JsonOption = False,
) -> None:
    """Training days and rest days, the longest gap, streaks, weekdays and times of day.

    Over the last N days (today included): days with an activity, days without, the longest
    run of each, the current streak, and per weekday and time of day (local start) how often
    the athlete trained. In total and per sport.
    """
    from thresy.analysis import consistency as co

    families = c.sports(sport, json_out)
    with c.session(json_out) as conn:
        result = co.consistency(conn, c.today(), days, sports=families)

    def block(name: str, s: dict[str, Any]) -> list[str]:
        gap, streak = s["longest_gap"], s["longest_streak"]
        lines = [
            f"{name}: {c.quantity(s['training_days'], 'training day')}, "
            f"{c.quantity(s['rest_days'], 'rest day')}"
            f" of {s['days']} ({s['training_days_per_week']} per week), "
            f"{c.quantity(s['activities'], 'activity', 'activities')}"
            + (
                f" ({s['manual_sessions']} logged without a watch)"
                if s.get("manual_sessions")
                else ""
            ),
            f"  longest gap {c.quantity(gap['days'], 'day')} ({_short(gap['from'])} to "
            f"{_short(gap['to'])}) · longest streak {c.quantity(streak['days'], 'day')} "
            f"({_short(streak['from'])} to {_short(streak['to'])}) · current streak "
            f"{c.quantity(s['current_streak_days'], 'day')} · last {s['last_activity'] or '-'}"
            + (f" ({c.quantity(s['days_since_last'], 'day')} ago)" if s["days_since_last"] else ""),
            "  weekdays: "
            + " ".join(
                f"{w['weekday']} {w['training_days']}/{w['of_days']}" for w in s["weekdays"]
            ),
            "  start: "
            + " · ".join(
                f"{t['bucket']} {t['share_pct']}%" for t in s["time_of_day"] if t["activities"]
            )
            + (f" · median {s['median_start_local']}" if s["median_start_local"] else ""),
        ]
        if s.get("manual_sessions") and not any(t["activities"] for t in s["time_of_day"]):
            lines[-1] += "- (logged without a start time)"
        return lines

    def text() -> str:
        r = result
        lines = [f"{r['from']} to {r['to']} ({c.sport_text(r['sport'])})"]
        lines += block("all", r["total"])
        if len(r["per_sport"]) > 1:
            for s in r["per_sport"]:
                lines += block(s["sport"], s)
        return "\n".join(lines)

    c.out(result, json_out, text)


# adherence ------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis adherence [--weeks N]",
    question=(
        "How much of the plan was done per week and per kind of session: planned, done,"
        " skipped, missed and extra sessions, distance and time?"
    ),
    group="load",
    sports="all",
    outputs=(
        "weeks",
        "per_kind",
        "planned",
        "done",
        "skipped",
        "missed",
        "extra",
        "done_pct",
        "totals",
    ),
    doc="docs/analysis/load.md#adherence",
)
@app.command()
@c.doc_help
def adherence(
    n_weeks: Annotated[
        int, typer.Option("--weeks", help="Weeks to show, the current one included.")
    ] = 4,
    json_out: JsonOption = False,
) -> None:
    """Planned against done per week and per kind: planned count, distance and time; done,
    skipped, missed, unclear and still open; extra activities.

    Workouts are matched to activities by the rules of coach plan: the linked activity, else
    the only run of the day not linked yet (what coach plan done --activity auto would link).
    Moved workouts and planned rest days are not counted.
    """
    from thresy.analysis import adherence as ad
    from thresy.analysis import fmt
    from thresy.analysis.load_common import hours

    with c.session(json_out) as conn:
        result = ad.adherence(conn, c.today(), n_weeks)

    def text() -> str:
        r = result

        def row(label: str, b: dict[str, Any]) -> dict[str, Any]:
            return {
                "label": label,
                "plan": b["planned"],
                "done": b["done"],
                "skip": b["skipped"],
                "miss": b["missed"] + b["unclear"],
                "open": b["open"],
                "extra": b["extra"]["count"],
                "km": f"{fmt.num(b['done_km'], 0)}/{fmt.num(b['planned_km'], 0)}",
                "h": f"{hours(b['done_time_s'])}/{hours(b['planned_time_s'])}",
                "pct": fmt.num(b["done_pct"]),
            }

        rows = [row(f"{w['from']} (W{w['week']:02d})", w) for w in r["weeks"]]
        rows.append(row("all", r["totals"]))
        cols = [
            ("label", "week from"),
            ("plan", "plan"),
            ("done", "done"),
            ("skip", "skip"),
            ("miss", "miss"),
            ("open", "open"),
            ("extra", "extra"),
            ("km", "km done/plan"),
            ("h", "h done/plan"),
            ("pct", "done %"),
        ]
        lines = [fmt.table(rows, cols)]
        if r["per_kind"]:
            kinds = [
                {
                    "kind": k["kind"],
                    "plan": k["planned"],
                    "done": k["done"],
                    "skip": k["skipped"],
                    "miss": k["missed"] + k["unclear"],
                    "open": k["open"],
                }
                for k in r["per_kind"]
            ]
            lines += [
                "",
                fmt.table(
                    kinds,
                    [
                        ("kind", "kind"),
                        ("plan", "plan"),
                        ("done", "done"),
                        ("skip", "skip"),
                        ("miss", "miss"),
                        ("open", "open"),
                    ],
                ),
            ]
        unclear = [w for wk_ in r["weeks"] for w in wk_["workouts"] if w["state"] == "unclear"]
        missed = [w for wk_ in r["weeks"] for w in wk_["workouts"] if w["state"] == "missed"]
        for w in missed:
            lines.append(f"missed: #{w['id']} {w['date']} {w['kind'] or '-'}: {w['title']}")
        for w in unclear:
            ids = ", ".join(
                [str(i) for i in w["candidates"]]
                + [f"logged #{i}" for i in w.get("manual_candidates", [])]
            )
            sport = w.get("sport") or "run"
            what = "runs" if sport == "run" else f"{sport} sessions"
            how = "--activity ID" + (" or --manual ID" if w.get("manual_candidates") else "")
            lines.append(
                f"unclear: #{w['id']} {w['date']} {w['title']}: several {what} that day ({ids});"
                f" link one with coach plan done {how}"
            )
        if r["plan_first_date"] is None:
            lines.append("no planned workouts are stored")
        elif r["plan_first_date"] > r["from"]:
            lines.append(f"the plan starts on {r['plan_first_date']}")
        return "\n".join(lines)

    c.out(result, json_out, text)


# quality --------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis quality [--days 14] [--sport S|all]",
    question=(
        "How many hard sessions and long runs were there in the last 7 and 14 days, how many"
        " days apart, and what made each one hard?"
    ),
    group="load",
    sports="all",
    outputs=(
        "hard_7d",
        "long_7d",
        "hard",
        "long",
        "min_days_apart",
        "own_history",
        "key_sessions",
        "sessions",
    ),
    doc="docs/analysis/load.md#quality",
)
@app.command()
@c.doc_help
def quality(
    days: Annotated[int, typer.Option("--days", help="Number of days up to today.")] = 14,
    sport: SportOption = None,
    json_out: JsonOption = False,
) -> None:
    """Hard sessions and long runs of the last days, and the days between them.

    Hard comes from a race that was run; else from the plan where an activity is matched to a
    planned workout (kinds threshold, intervals, hills, tempo, fartlek, race; long runs apart);
    otherwise from Garmin: at least 10 min in heart-rate zones 4-5, anaerobic training effect
    at least 2.0, or Garmin's label threshold, VO2max, anaerobic or speed. An unplanned session
    without these but with a training load in the top decile of the athlete's activities of
    the past year (every sport) is long. Each session says which, and a planned easy session
    with such a signal is marked harder than planned (docs/analysis.md, Hard sessions). The
    hard sessions of the last 7 days are also put against every 7-day window of the year
    before.
    """
    from thresy.analysis import fmt
    from thresy.analysis import quality as qu

    families = c.sports(sport, json_out)
    with c.session(json_out) as conn:
        today = c.today()
        result = qu.quality(conn, today, today=today, days=days, sports=families)

    def text() -> str:
        r = result
        lines = [
            f"{r['from']} to {r['to']} ({c.sport_text(r['sport'])}): hard sessions "
            f"{r['hard_7d']} in 7 days, {r['hard']} in {c.quantity(r['days'], 'day')} · long runs "
            f"{r['long_7d']} in 7 days, {r['long']} in {c.quantity(r['days'], 'day')} · closest "
            + (
                f"{c.quantity(r['min_days_apart'], 'day')} apart"
                if r["min_days_apart"] is not None
                else "- (fewer than two)"
            )
        ]
        h = r["own_history"]["hard_7d"]
        if h["n"]:
            lines.append(
                f"hard sessions in 7 days over the past year: median {fmt.num(h['median'])}, "
                f"p90 {fmt.num(h['p90'])}; now rank {h['rank']} of {h['n'] + 1} (1 = most)"
            )
        if r["plan_first_date"] is None:
            lines.append("no plan stored: every session is judged by Garmin's numbers")
        elif not r["plan_covers_period"]:
            lines.append(
                f"the plan starts on {r['plan_first_date']}: earlier sessions are judged by"
                " Garmin's numbers"
            )

        def signals(s: dict[str, Any]) -> str:
            te = ""
            if s["aerobic_te"] is not None or s["anaerobic_te"] is not None:
                te = f" · TE {fmt.num(s['aerobic_te'], 1)}/{fmt.num(s['anaerobic_te'], 1)}"
            if s["z45_min"] is not None:
                te += f" · Z4-5 {fmt.num(s['z45_min'])} min"
            if s.get("rpe") is not None:
                te += f" · RPE {s['rpe']}"
            return te

        for s in r["key_sessions"]:
            gap = (
                f" (+{s['days_since_previous']} d)" if s["days_since_previous"] is not None else ""
            )
            what = s["name"] or s["sport"] or ""
            extra = [g for g in s["garmin_reasons"] if g not in s["reasons"]]
            lines.append(
                f"{s['date']}{gap} {s['type']}: {what} · {fmt.num(s['distance_km'], 1)} km · "
                f"load {fmt.num(s['training_load'])}{signals(s)} · by {', '.join(s['reasons'])}"
                + (f" (Garmin: {', '.join(extra)})" if extra else "")
            )
        for s in r["sessions"]:
            if s["harder_than_planned"]:
                why = f" · Garmin: {', '.join(s['garmin_reasons'])}" if s["garmin_reasons"] else ""
                lines.append(
                    f"{s['date']} harder than planned ({s['kind']}): {s['name'] or s['sport']}"
                    f"{signals(s)}{why}"
                )
        return "\n".join(lines)

    c.out(result, json_out, text)


# taper ----------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis taper [--race D] [--sport S|all]",
    question=(
        "How did the tapers before races go: load and volume in the 3 weeks before each race"
        " against the 6 weeks before that, side by side with the results?"
    ),
    group="load",
    sports="all",
    outputs=("races", "taper_drop", "final_week_drop", "base", "taper", "final_week", "result"),
    doc="docs/analysis/load.md#taper",
)
@app.command()
@c.doc_help
def taper(
    race: Annotated[
        str | None,
        typer.Option("--race", help="Only the race(s) on this date (YYYY-MM-DD); may be ahead."),
    ] = None,
    sport: SportOption = None,
    json_out: JsonOption = False,
) -> None:
    """Load and volume in the 3 weeks before each race against the 6 weeks before that.

    Per race: weekly averages of km, time and Garmin's training load in the base (days 63 to
    22 before the race), the taper (days 21 to 1) and the final week (days 7 to 1), and the
    drop from base to taper and to the final week in percent; the result where stored. Every
    race up to today except those marked dns, or --race D. Every sport by default.
    """
    from thresy.analysis import fmt
    from thresy.analysis import taper as tp

    families = c.sports(sport, json_out)
    with c.session(json_out) as conn:
        result = tp.taper(conn, c.today(), race=c.parse_date(race), sports=families)

    def pct(value: float | None) -> str:
        return "-" if value is None else f"{value:.0f}%"

    def km_load(week: dict[str, Any]) -> str:
        return f"{fmt.num(week.get('distance_km'), 0)}/{fmt.num(week.get('training_load'))}"

    def text() -> str:
        r = result
        if not r["races"]:
            return "no races up to today (coach races list)"
        rows = []
        for x in r["races"]:
            base, tap = x["base"]["per_week"] or {}, x["taper"]["per_week"] or {}
            res = x["result"] or {}
            rows.append(
                {
                    "race": f"{x['date']} {x['name'][:18]}",
                    "base": km_load(base),
                    "taper": km_load(tap),
                    "dkm": pct(x["taper_drop"]["distance_km_pct"]),
                    "dload": pct(x["taper_drop"]["training_load_pct"]),
                    "final": pct(x["final_week_drop"]["training_load_pct"]),
                    "result": res.get("time") or "-",
                }
            )
        lines = [
            f"tapers ({c.sport_text(r['sport'])}): km/load per week, base (6 weeks) against"
            " taper (3 weeks before the race); drop in %",
            fmt.table(
                rows,
                [
                    ("race", "race"),
                    ("base", "base km/load"),
                    ("taper", "taper km/load"),
                    ("dkm", "km drop"),
                    ("dload", "load drop"),
                    ("final", "last wk load drop"),
                    ("result", "result"),
                ],
            ),
        ]
        partial = [x for x in r["races"] if not x["taper"]["complete"]]
        for x in partial:
            so_far = c.quantity(x["taper"]["days"], "day")
            lines.append(f"{x['date']} {x['name']}: taper so far ({so_far})")
        return "\n".join(lines)

    c.out(result, json_out, text)
