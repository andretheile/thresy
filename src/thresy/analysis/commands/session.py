"""``coach analysis`` commands of the session group: one session in detail.

``activity`` (splits, halves, drift, climbs, stops), ``intervals`` (reps), ``intervals-compare``
(the same kind of session over time) and ``sensor`` (can the heart rate be trusted).
Definitions: docs/analysis/session.md.
"""

from __future__ import annotations

from typing import Annotated, Any

import typer

from thresy import catalog
from thresy.analysis.commands import common as c
from thresy.analysis.commands.common import (
    ActivityArg,
    AllTypesOption,
    DateOption,
    LastOption,
    PlotOption,
    Signal,
    Source,
)
from thresy.cli import JsonOption, fail

app = typer.Typer()


# activity -------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis activity [ACTIVITY] [--split-m M] [--all-types] [--plot]",
    question="How did one run go: splits, halves, heart-rate drift, climbs and stops?",
    group="session",
    sports=("run", "walk"),
    outputs=("activity", "totals", "splits", "halves", "drift", "climbs", "stops"),
    doc="docs/analysis/session.md#activity",
)
@catalog.evaluation(
    "coach analysis activity [ACTIVITY]",
    question=(
        "Did the heart rate drift against the pace over a run after the warm-up (aerobic"
        " decoupling, Pa:HR)?"
    ),
    group="session",
    sports=("run", "walk"),
    outputs=("drift", "drift_bpm", "decoupling_pct"),
    doc="docs/analysis/session.md#activity",
)
@app.command()
def activity(
    ref: ActivityArg = None,
    last: LastOption = False,
    on_date: DateOption = None,
    split_m: Annotated[float, typer.Option("--split-m", help="Split length in metres.")] = 1000,
    min_climb_m: Annotated[
        float, typer.Option("--min-climb-m", help="Smallest climb listed (net gain, m).")
    ] = 25,
    descents: Annotated[bool, typer.Option("--descents", help="List descents too.")] = False,
    all_types: AllTypesOption = False,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """One run in detail: splits, halves, heart-rate drift, climbs and stops."""
    from thresy.analysis import activity as act
    from thresy.analysis import fmt
    from thresy.analysis.data import load_records

    with c.session(json_out) as conn:
        sel = c.select(conn, ref, last, on_date, runs_only=not all_types)
        df = load_records(conn, sel.activity.id)
        result = act.summarize(
            sel.activity, df, split_m=split_m, climb_min_gain_m=min_climb_m, descents=descents
        )
    result["selected"] = sel.how
    path = None
    if plot:
        from thresy.analysis import plots

        path = plots.plot_activity(
            sel.activity.label,
            df,
            result["climbs"],
            lang=c.settings().language,
            name=f"activity-{sel.activity.id}",
        )
        result["plot"] = str(path)

    def text() -> str:
        t = result["totals"] or {}
        lines = [c.selected_line(sel)]
        if t:
            lines.append(
                f"distance {fmt.km(t['dist_m'])} km · timer {fmt.duration(t['time_s'])} · "
                f"elapsed {fmt.duration(t['elapsed_s'])} · moving {fmt.duration(t['moving_s'])} · "
                f"pace {fmt.pace(t['pace_s_per_km'])}/km"
            )
            lines.append(
                f"HR avg {fmt.num(t['avg_hr'])} max {fmt.num(t['max_hr'])} · ascent "
                f"{fmt.num(t['ascent_m'])} m (Garmin {fmt.num(t['garmin_elev_gain_m'])} m) · "
                f"descent {fmt.num(t['descent_m'])} m · cadence {fmt.num(t['cadence_spm'])} · "
                f"power {fmt.num(t['power_w'])} W · breathing {fmt.num(t['resp_rate'])}/min"
            )
        lines.append(f"\nsplits ({fmt.num(split_m)} m):")
        lines.append(
            fmt.table(
                [
                    {
                        "n": s["n"],
                        "km": fmt.km(s["end_m"], 2),
                        "time": fmt.duration(s["time_s"]),
                        "pace": fmt.pace(s["pace_s_per_km"]),
                        "hr": fmt.num(s["avg_hr"]),
                        "max": fmt.num(s["max_hr"]),
                        "up": fmt.num(s["ascent_m"]),
                        "down": fmt.num(s["descent_m"]),
                        "cad": fmt.num(s["cadence_spm"]),
                        "stop": fmt.duration(s["stopped_s"]) if s["stopped_s"] >= 5 else "",
                    }
                    for s in result["splits"]
                ],
                [
                    ("n", "#"),
                    ("km", "to km"),
                    ("time", "time"),
                    ("pace", "pace"),
                    ("hr", "HR"),
                    ("max", "max"),
                    ("up", "up"),
                    ("down", "down"),
                    ("cad", "cad"),
                    ("stop", "stopped"),
                ],
            )
        )
        h = result["halves"]
        if h:
            a, b = h["first"], h["second"]
            lines.append(
                f"\nhalves: first {fmt.pace(a['pace_s_per_km'])} HR {fmt.num(a['avg_hr'])} "
                f"(up {fmt.num(a['ascent_m'])} m) · second {fmt.pace(b['pace_s_per_km'])} "
                f"HR {fmt.num(b['avg_hr'])} (up {fmt.num(b['ascent_m'])} m) · pace change "
                f"{fmt.num(h['pace_diff_s_per_km'], 0)} s/km, HR change {fmt.num(h['hr_diff'], 0)}"
            )
        d = result["drift"]
        if "drift_bpm" in d:
            lines.append(
                f"drift (after {d['skip_s'] / 60:.0f} min, {fmt.duration(d['window_s'])}): HR "
                f"{d['first']['hr']} -> {d['second']['hr']} ({d['drift_bpm']:+} bpm), "
                f"decoupling {fmt.num(d['decoupling_pct'], 1)} % "
                f"(ascent {d['first']['ascent_m']:.0f} / {d['second']['ascent_m']:.0f} m)"
            )
        else:
            lines.append(f"drift: {d.get('note')}")
        lines.append(f"\nclimbs (>= {fmt.num(min_climb_m)} m):")
        lines.append(
            fmt.table(
                [
                    {
                        "n": c["n"],
                        "km": f"{c['start_km']:.2f}-{c['end_km']:.2f}",
                        "dist": fmt.num(c["dist_m"]),
                        "gain": f"{c['gain_m']:+.0f}",
                        "grade": f"{c['grade_pct']:.1f}%",
                        "time": fmt.duration(c["time_s"]),
                        "pace": fmt.pace(c["pace_s_per_km"]),
                        "vam": fmt.num(c["vam_m_per_h"]),
                        "hr": fmt.num(c["avg_hr"]),
                        "max": fmt.num(c["max_hr"]),
                    }
                    for c in result["climbs"]
                ],
                [
                    ("n", "#"),
                    ("km", "km"),
                    ("dist", "m"),
                    ("gain", "gain"),
                    ("grade", "grade"),
                    ("time", "time"),
                    ("pace", "pace"),
                    ("vam", "VAM"),
                    ("hr", "HR"),
                    ("max", "max"),
                ],
            )
        )
        st = result["stops"]
        lines.append(
            f"\nstopped: paused {fmt.duration(st['paused_s'])}, standing "
            f"{fmt.duration(st['standing_s'])}"
        )
        for s in st["stops"]:
            lines.append(
                f"  km {s['at_km']:.2f}  {fmt.duration(s['duration_s'])}  {s['kind']}"
                + (f"  {fmt.clock(s['start_local'])}" if s.get("start_local") else "")
            )
        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)


# intervals ------------------------------------------------------------------------------------


def _rep_table(reps: list[dict[str, Any]], *, with_date: bool = False) -> str:
    from thresy.analysis import fmt

    rows = [
        {
            "n": r["n"],
            "start": fmt.clock(r.get("start_local")),
            "time": fmt.duration(r["time_s"]),
            "dist": fmt.num(r["dist_m"]),
            "pace": fmt.pace(r["pace_s_per_km"]),
            "hr": fmt.num(r["avg_hr"]),
            "last30": fmt.num(r["hr_last30"]),
            "max": fmt.num(r["max_hr"]),
            "drop": fmt.num(r["hr_drop_60"]),
            "rec": fmt.duration(r["recovery_s"]),
            "cad": fmt.num(r["cadence_spm"]),
            "stride": fmt.num(r["stride_m"], 2),
            "resp": f"{fmt.num(r['resp_avg'])}/{fmt.num(r['resp_max'])}"
            if r.get("resp_avg") is not None
            else "-",
            "power": fmt.num(r["power_w"]),
        }
        for r in reps
    ]
    cols = [
        ("n", "#"),
        ("start", "start"),
        ("time", "time"),
        ("dist", "m"),
        ("pace", "pace"),
        ("hr", "HR"),
        ("last30", "HR30"),
        ("max", "max"),
        ("drop", "drop60"),
        ("rec", "rec"),
        ("cad", "cad"),
        ("stride", "stride"),
        ("resp", "breath"),
        ("power", "W"),
    ]
    return fmt.table(rows, cols)


@catalog.evaluation(
    "coach analysis intervals [ACTIVITY] [--source auto|laps|records] [--signal speed|power]"
    " [--plot]",
    question=(
        "What were the reps of one interval session: pace, heart rate, last 30 s, HR drop,"
        " recovery, cadence, stride, breathing and power?"
    ),
    group="session",
    sports=("run",),
    outputs=("source", "reps", "recoveries", "summary"),
    doc="docs/analysis/session.md#intervals",
)
@app.command()
def intervals(
    ref: ActivityArg = None,
    last: LastOption = False,
    on_date: DateOption = None,
    source: Annotated[
        Source,
        typer.Option(help="auto: laps from a workout or lap presses, else records; or force one."),
    ] = Source.auto,
    signal: Annotated[
        Signal,
        typer.Option(help="Signal for detection from records: speed, or power for hill repeats."),
    ] = Signal.speed,
    min_work_s: Annotated[
        float, typer.Option("--min-work-s", help="Shortest rep when detecting from records.")
    ] = 15,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """Reps of an interval session: pace, HR, recovery, cadence, stride, breathing, power.

    Reps come from workout laps or lap presses when they describe the session, otherwise from
    the per-second speed (--signal power for hill repeats). Per rep: time, distance, pace, HR
    average, over the last 30 s and maximum, HR drop in the first 60 s of recovery, recovery
    length, cadence, stride length, breathing rate and power.
    """
    from thresy.analysis import fmt
    from thresy.analysis import intervals as iv
    from thresy.analysis.data import load_laps, load_records

    with c.session(json_out) as conn:
        sel = c.select(conn, ref, last, on_date)
        df = load_records(conn, sel.activity.id)
        laps = load_laps(conn, sel.activity.id, df["ts"].iloc[0] if len(df) else None)
        result = iv.analyze(
            sel.activity,
            df,
            laps,
            source=source.value,
            min_work_s=min_work_s,
            signal=signal.value,
        )
    result["selected"] = sel.how
    path = None
    if plot and result["reps"]:
        from thresy.analysis import plots

        path = plots.plot_intervals(
            sel.activity.label,
            df,
            result["reps"],
            lang=c.settings().language,
            name=f"intervals-{sel.activity.id}",
        )
        result["plot"] = str(path)

    def text() -> str:
        lines = [c.selected_line(sel)]
        how = {
            "workout": "workout steps (lap intensity)",
            "laps": f"lap presses, split by {result['signal']}",
            "records": f"per-second {result['signal']}, threshold {result['threshold']}",
        }.get(result["source"])
        if not result["reps"]:
            lines.append(f"no intervals found ({result['note'] or result['source']})")
            return "\n".join(lines)
        lines.append(f"{len(result['reps'])} reps from {how}")
        lines.append(_rep_table(result["reps"]))
        s = result["summary"]
        lines.append(
            f"\nall reps: {fmt.km(s['dist_m'])} km in {fmt.duration(s['time_s'])}, pace "
            f"{fmt.pace(s['pace_s_per_km'])}, HR {fmt.num(s['avg_hr'])} (last 30 s "
            f"{fmt.num(s['hr_last30'])}, max {fmt.num(s['max_hr'])}), HR first->last rep "
            f"{fmt.num(s['hr_first_to_last'], 0)}, drop60 {fmt.num(s['hr_drop_60'])}, recovery "
            f"{fmt.duration(s['recovery_s'])} (median)"
        )
        if result["recoveries"]:
            lines.append("recoveries:")
            lines.append(
                fmt.table(
                    [
                        {
                            "after": r["after_rep"],
                            "time": fmt.duration(r["time_s"]),
                            "dist": fmt.num(r["dist_m"]),
                            "pace": fmt.pace(r["pace_s_per_km"]),
                            "hr": fmt.num(r["avg_hr"]),
                            "min": fmt.num(r["min_hr"]),
                        }
                        for r in result["recoveries"]
                    ],
                    [
                        ("after", "after #"),
                        ("time", "time"),
                        ("dist", "m"),
                        ("pace", "pace"),
                        ("hr", "HR"),
                        ("min", "min HR"),
                    ],
                )
            )
        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)


@catalog.evaluation(
    "coach analysis intervals-compare --rep-m M|--rep-s S [--first N] [--since D] [--plot]",
    question=(
        "How have sessions with the same kind of rep (e.g. 1 km or 3 min) developed over months"
        " and years?"
    ),
    group="session",
    sports=("run",),
    outputs=("sessions", "analysed", "scanned"),
    doc="docs/analysis/session.md#intervals-compare",
)
@app.command("intervals-compare")
def intervals_compare(
    rep_m: Annotated[
        float | None, typer.Option("--rep-m", help="Rep distance in metres, e.g. 1000.")
    ] = None,
    rep_s: Annotated[
        float | None, typer.Option("--rep-s", help="Rep duration in seconds, e.g. 180.")
    ] = None,
    tolerance: Annotated[
        float, typer.Option(help="Allowed deviation from the rep length, as a fraction.")
    ] = 0.15,
    since: Annotated[str | None, typer.Option(help="From this date (YYYY-MM-DD).")] = None,
    until: Annotated[str | None, typer.Option(help="Up to this date (YYYY-MM-DD).")] = None,
    min_reps: Annotated[int, typer.Option("--min-reps", help="Fewest matching reps.")] = 3,
    first: Annotated[
        int | None,
        typer.Option("--first", help="Average only the first N matching reps of each session."),
    ] = None,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """Compare interval sessions of the same kind over time, e.g. all ~1 km reps.

    Scans every run with per-second data (optionally in a date range) and lists the sessions
    with enough reps of the given distance or duration: pace, HR, HR over the last 30 s, HR
    drop, recovery, cadence and stride, averaged over the matching reps (or the first N).
    """
    from thresy.analysis import fmt
    from thresy.analysis import intervals as iv

    if rep_m is None and rep_s is None:
        raise fail("give --rep-m or --rep-s", as_json=json_out, code=2)

    def progress(message: str) -> None:
        if not json_out:
            typer.echo(message, err=True)

    with c.session(json_out) as conn:
        result = iv.compare_sessions(
            conn,
            rep_m=rep_m,
            rep_s=rep_s,
            tolerance=tolerance,
            since=c.parse_date(since),
            until=c.parse_date(until),
            min_reps=min_reps,
            first_n=first,
            progress=progress,
        )
    kind = f"{fmt.num(rep_m)} m" if rep_m else f"{fmt.num(rep_s)} s"
    path = None
    if plot and result["sessions"]:
        from thresy.analysis import plots

        path = plots.plot_sessions(
            f"{kind} reps",
            result["sessions"],
            lang=c.settings().language,
            name=f"intervals-compare-{kind.replace(' ', '')}",
        )
        result["plot"] = str(path)

    def text() -> str:
        lines = [
            f"sessions with >= {min_reps} reps of {kind} (±{tolerance:.0%}); analysed "
            f"{result['analysed']} of {result['scanned']} runs with per-second data"
            + (f"; first {first} reps averaged" if first else "")
        ]
        lines.append(
            fmt.table(
                [
                    {
                        "date": s["date"].isoformat(),
                        "id": s["activity_id"],
                        "name": (s["name"] or "")[:28],
                        "reps": f"{s['n_used']}/{s['n_reps']}",
                        "pace": fmt.pace(s["pace_s_per_km"]),
                        "hr": fmt.num(s["avg_hr"]),
                        "last30": fmt.num(s["hr_last30"]),
                        "max": fmt.num(s["max_hr"]),
                        "drop": fmt.num(s["hr_drop_60"]),
                        "rec": fmt.duration(s["recovery_s"]),
                        "cad": fmt.num(s["cadence_spm"]),
                        "stride": fmt.num(s["stride_m"], 2),
                        "src": s["source"],
                    }
                    for s in result["sessions"]
                ],
                [
                    ("date", "date"),
                    ("id", "id"),
                    ("name", "name"),
                    ("reps", "reps"),
                    ("pace", "pace"),
                    ("hr", "HR"),
                    ("last30", "HR30"),
                    ("max", "max"),
                    ("drop", "drop60"),
                    ("rec", "rec"),
                    ("cad", "cad"),
                    ("stride", "stride"),
                    ("src", "from"),
                ],
            )
        )
        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)


# sensor ---------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis sensor [ACTIVITY] [--all-types] [--plot]",
    question=(
        "Can the heart rate of one activity be trusted: cadence lock, level shifts, surges,"
        " spikes, dropouts, and the average and maximum without them?"
    ),
    group="session",
    sports="all",
    outputs=(
        "verdict",
        "flagged_s",
        "avg_hr_clean",
        "max_hr_clean",
        "cadence_lock",
        "level_shifts",
        "surges",
        "spikes",
        "dropouts",
    ),
    doc="docs/analysis/session.md#sensor",
)
@app.command()
def sensor(
    ref: ActivityArg = None,
    last: LastOption = False,
    on_date: DateOption = None,
    all_types: AllTypesOption = False,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """Can the heart rate be trusted? Cadence lock, level shifts, surges, jumps, spikes,
    dropouts.

    Cadence lock = the wrist sensor reports the step rate as heart rate. Level shift = heart
    rate settles far from where it was at the same effort and gradient: one side is wrong. Surge
    = heart rate shoots up and then falls back over minutes while effort (power, else speed) and
    gradient stay the same: a real heart does not overshoot like that, so those samples are
    left out. Also gives the average and maximum heart rate without the flagged samples, and a
    verdict (ok, suspect, unreliable).
    """
    from thresy.analysis import fmt
    from thresy.analysis import sensor as sn
    from thresy.analysis.data import load_records

    with c.session(json_out) as conn:
        sel = c.select(conn, ref, last, on_date, runs_only=not all_types)
        df = load_records(conn, sel.activity.id, ["dist", "speed", "hr", "cad", "power", "alt"])
        result = sn.check(df, sel.activity)
    result["selected"] = sel.how
    path = None
    if plot:
        from thresy.analysis import plots

        path = plots.plot_sensor(
            sel.activity.label,
            df,
            result,
            lang=c.settings().language,
            name=f"sensor-{sel.activity.id}",
        )
        result["plot"] = str(path)

    def text() -> str:
        lines = [c.selected_line(sel)]
        if not result["has_hr"]:
            return "\n".join([*lines, "no heart rate recorded"])
        lines.append(
            f"verdict: {result['verdict']} · flagged {fmt.duration(result['flagged_s'])} "
            f"({result['flagged_share']:.0%} of moving time) · HR avg {fmt.num(result['avg_hr'])} "
            f"max {fmt.num(result['max_hr'])} · without flagged samples avg "
            f"{fmt.num(result['avg_hr_clean'])} max {fmt.num(result['max_hr_clean'])}"
        )
        for x in result["cadence_lock"]:
            lines.append(
                f"cadence lock ({x['confidence']}): km {fmt.num(x['from_km'], 2)}-"
                f"{fmt.num(x['to_km'], 2)}, {fmt.duration(x['duration_s'])}, HR {x['avg_hr']} vs "
                f"cadence {x['avg_cadence']} (mean diff {x['mean_abs_diff']}, r {x['corr']}, "
                f"edge jump {x['edge_jump_bpm']} bpm)"
            )
        for x in result["spikes"]:
            lines.append(
                f"spike: km {fmt.num(x['at_km'], 2)}, {x['duration_s']} s up to {x['max_hr']:.0f}"
                f" (around {x['baseline_hr']})"
            )
        if result["jumps"]:
            lines.append(f"jumps of >= 20 bpm within 3 s: {len(result['jumps'])}")
        for x in result["dropouts"]:
            lines.append(f"dropout: {fmt.duration(x['duration_s'])} without heart rate")
        for x in result["level_shifts"]:
            lines.append(
                f"level shift at km {fmt.num(x['at_km'], 2)}: "
                f"HR {x['hr_before']} -> {x['hr_after']}"
                f" at the same {x['effort']} (change {x['effort_change']:.0%}); one side is wrong."
                f" Share within 5 bpm of cadence: before {x['near_cadence_before']}, after"
                f" {x['near_cadence_after']} (near 1 = sensor reading the step rate)"
            )
        for x in result["surges"]:
            lines.append(
                f"surge at km {fmt.num(x['from_km'], 2)}-{fmt.num(x['to_km'], 2)}: HR "
                f"{x['hr_before']} -> {x['hr_peak']} within {fmt.duration(x['rise_s'])}, back "
                f"to {x['hr_end']} {fmt.duration(x['decay_s'])} later, at the same {x['effort']} "
                f"(change {x['effort_change']:.0%}) and gradient; a heart does not overshoot and"
                " fall back at a constant effort, so these samples are left out"
            )

        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)
