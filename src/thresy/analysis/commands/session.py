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
    question=(
        "How did one session go: splits (pace, or speed for rides), halves, heart-rate drift,"
        " climbs and stops; power with NP and IF for rides, vertical speed for hikes, lengths"
        " and pace per 100 m for swims?"
    ),
    group="session",
    sports=("run", "walk", "ride", "swim", "ski", "row", "paddle"),
    outputs=(
        "activity",
        "totals",
        "splits",
        "halves",
        "drift",
        "climbs",
        "stops",
        "power",
        "vertical",
        "swim",
    ),
    doc="docs/analysis/session.md#activity",
)
@catalog.evaluation(
    "coach analysis activity [ACTIVITY]",
    question=(
        "Did the heart rate drift against the pace over a run or ride after the warm-up (aerobic"
        " decoupling, Pa:HR; Pw:HR with power)?"
    ),
    group="session",
    sports=("run", "ride"),
    outputs=("drift", "drift_bpm", "decoupling_pct", "pw_hr_pct"),
    doc="docs/analysis/session.md#activity",
)
@app.command()
def activity(
    ref: ActivityArg = None,
    last: LastOption = False,
    on_date: DateOption = None,
    split_m: Annotated[
        float | None,
        typer.Option(
            "--split-m", help="Split length in metres (default 1000; rides 5000, rowing 500)."
        ),
    ] = None,
    min_climb_m: Annotated[
        float, typer.Option("--min-climb-m", help="Smallest climb listed (net gain, m).")
    ] = 25,
    descents: Annotated[bool, typer.Option("--descents", help="List descents too.")] = False,
    all_types: AllTypesOption = False,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """One run in detail: splits, halves, heart-rate drift, climbs and stops.

    Other sports by id or with --all-types: rides in km/h with rpm cadence and power (NP, IF,
    TSS), hikes and walks with vertical speed, swims as a summary with lengths and pace per
    100 m.
    """
    from thresy.analysis import activity as act
    from thresy.analysis import fmt
    from thresy.analysis import session_activity as sa
    from thresy.analysis.data import load_records
    from thresy.analysis.session_common import activity_extras, load_frame

    if split_m is not None and split_m <= 0:
        raise fail("--split-m must be above 0", as_json=json_out, code=2)
    with c.session(json_out) as conn:
        sel = sa.select(conn, ref, last, on_date, runs_only=not all_types)
        extras = activity_extras(conn, sel.activity.id)
        sport = extras["sport"]
        if split_m is None:
            split_m = sa.split_length(sport)
        if sport == "swim":
            result = sa.swim_summary(conn, sel.activity, extras)
        else:
            if sport == "run":
                df = load_records(conn, sel.activity.id)
            else:
                df = load_frame(conn, sel.activity.id)
            result = act.summarize(
                sel.activity, df, split_m=split_m, climb_min_gain_m=min_climb_m, descents=descents
            )
            if sport != "run":
                sa.add_sport(conn, result, sel.activity, sport, extras, df)
    result["selected"] = sel.how
    if sport == "swim":
        c.out(result, json_out, lambda: _swim_text(sel, result))
        return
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
        if sport != "run":
            return _sport_activity_text(sel, result, sport, split_m, min_climb_m) + c.plot_line(
                path
            )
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


def _speed_text(item: dict[str, Any] | None) -> str:
    return (item or {}).get("speed_text") or "-"


def _sport_activity_text(
    sel: Any, result: dict[str, Any], sport: str, split_m: float, min_climb_m: float
) -> str:
    """The text of ``activity`` for a sport other than running."""
    from thresy.analysis import fmt
    from thresy.analysis.session_common import speed_cell, speed_unit_text

    t = result["totals"] or {}
    cad_key = "cadence_rpm" if "cadence_rpm" in t else "cadence_spm"
    cad_unit = "rpm" if cad_key == "cadence_rpm" else "spm"
    lines = [c.selected_line(sel), f"sport: {sport}"]
    if t:
        lines.append(
            f"distance {fmt.km(t['dist_m'])} km · timer {fmt.duration(t['time_s'])} · "
            f"elapsed {fmt.duration(t['elapsed_s'])} · moving {fmt.duration(t['moving_s'])} · "
            f"{_speed_text(t)}"
        )
        lines.append(
            f"HR avg {fmt.num(t['avg_hr'])} max {fmt.num(t['max_hr'])} · ascent "
            f"{fmt.num(t['ascent_m'])} m (Garmin {fmt.num(t['garmin_elev_gain_m'])} m) · "
            f"descent {fmt.num(t['descent_m'])} m · cadence {fmt.num(t.get(cad_key))} {cad_unit}"
            f" · power {fmt.num(t['power_w'])} W · breathing {fmt.num(t['resp_rate'])}/min"
        )
    p = result.get("power")
    if p:
        lines.append(
            f"power: avg {fmt.num(p['avg_power_w'])} W · NP {fmt.num(p['np_w'])} W"
            f" ({p['np_source']}) · IF {fmt.num(p['intensity_factor'], 2)} · TSS"
            f" {fmt.num(p['tss'])} ({p['if_tss_source'] or 'no FTP'})"
            + (f" · FTP {fmt.num(p['ftp_w'])} W ({p['ftp_source']})" if p["ftp_w"] else "")
        )
    v = result.get("vertical")
    if v:
        lines.append(
            f"vertical speed (moving time): up {fmt.num(v['ascent_m_per_h'])} m/h, down"
            f" {fmt.num(v['descent_m_per_h'])} m/h"
        )
    lines.append(f"\nsplits ({fmt.num(split_m)} m):")
    walk = sport == "walk"
    rows = [
        {
            "n": s["n"],
            "km": fmt.km(s["end_m"], 2),
            "time": fmt.duration(s["time_s"]),
            "speed": speed_cell(s["dist_m"] / s["time_s"] if s.get("time_s") else None, sport),
            "hr": fmt.num(s["avg_hr"]),
            "max": fmt.num(s["max_hr"]),
            "up": fmt.num(s["ascent_m"]),
            "down": fmt.num(s["descent_m"]),
            "vert": fmt.num(s.get("vertical_m_per_h")),
            "cad": fmt.num(s.get(cad_key)),
            "power": fmt.num(s.get("power_w")),
            "stop": fmt.duration(s["stopped_s"]) if s["stopped_s"] >= 5 else "",
        }
        for s in result["splits"]
    ]
    cols = [
        ("n", "#"),
        ("km", "to km"),
        ("time", "time"),
        ("speed", speed_unit_text(sport)),
        ("hr", "HR"),
        ("max", "max"),
        ("up", "up"),
        ("down", "down"),
        *([("vert", "m/h")] if walk else []),
        ("cad", "cad"),
        *([("power", "W")] if any(s.get("power_w") for s in result["splits"]) else []),
        ("stop", "stopped"),
    ]
    lines.append(fmt.table(rows, cols))
    h = result["halves"]
    if h:
        a, b = h["first"], h["second"]
        lines.append(
            f"\nhalves: first {_speed_text(a)} HR {fmt.num(a['avg_hr'])} (up"
            f" {fmt.num(a['ascent_m'])} m) · second {_speed_text(b)} HR {fmt.num(b['avg_hr'])}"
            f" (up {fmt.num(b['ascent_m'])} m) · HR change {fmt.num(h['hr_diff'], 0)}"
        )
    d = result["drift"]
    if "drift_bpm" in d:
        pw = d.get("pw_hr_pct")
        if "decoupling_note" in d:
            coupling = f"decoupling {d['decoupling_note']}"
        else:
            coupling = f"Pa:HR {fmt.num(d['decoupling_pct'], 1)} %" + (
                f", Pw:HR {fmt.num(pw, 1)} %" if pw is not None else ""
            )
        lines.append(
            f"drift (after {d['skip_s'] / 60:.0f} min, {fmt.duration(d['window_s'])}): HR "
            f"{d['first']['hr']} -> {d['second']['hr']} ({d['drift_bpm']:+} bpm), {coupling}"
            f" (ascent {d['first']['ascent_m']:.0f} / {d['second']['ascent_m']:.0f} m)"
        )
    else:
        lines.append(f"drift: {d.get('note')}")
    lines.append(f"\nclimbs (>= {fmt.num(min_climb_m)} m):")
    lines.append(
        fmt.table(
            [
                {
                    "n": x["n"],
                    "km": f"{x['start_km']:.2f}-{x['end_km']:.2f}",
                    "dist": fmt.num(x["dist_m"]),
                    "gain": f"{x['gain_m']:+.0f}",
                    "grade": f"{x['grade_pct']:.1f}%",
                    "time": fmt.duration(x["time_s"]),
                    "speed": _speed_text(x),
                    "vam": fmt.num(x["vam_m_per_h"]),
                    "hr": fmt.num(x["avg_hr"]),
                    "power": fmt.num(x["power_w"]),
                }
                for x in result["climbs"]
            ],
            [
                ("n", "#"),
                ("km", "km"),
                ("dist", "m"),
                ("gain", "gain"),
                ("grade", "grade"),
                ("time", "time"),
                ("speed", "speed"),
                ("vam", "VAM"),
                ("hr", "HR"),
                ("power", "W"),
            ],
        )
    )
    st = result["stops"]
    lines.append(
        f"\nstopped: paused {fmt.duration(st['paused_s'])}, standing "
        f"{fmt.duration(st['standing_s'])}"
    )
    return "\n".join(lines)


def _swim_text(sel: Any, result: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    w = result["swim"]
    n = w["lengths"]
    lines = [c.selected_line(sel), "sport: swim"]
    lines.append(
        f"distance {fmt.num(w['distance_m'])} m · time {fmt.duration(w['time_s'])} · moving"
        f" {fmt.duration(w['moving_s'])} · {w.get('speed_text') or '-'}"
        + (f" ({w['pace_basis']})" if w.get("pace_basis") else "")
    )
    pool = w["pool_length_m"]
    lines.append(
        f"pool {fmt.num(pool)} m · lengths {n['active']} active, {n['rest']} rest"
        + (f" (Garmin {w['garmin_active_lengths']})" if w["garmin_active_lengths"] else "")
        + (
            " · " + ", ".join(f"{k} {v}" for k, v in n["by_stroke"].items())
            if n["by_stroke"]
            else ""
        )
    )
    lines.append(
        f"SWOLF {fmt.num(w['avg_swolf'])} · stroke rate {fmt.num(w['avg_stroke_rate'])}/min ·"
        f" strokes per length {fmt.num(w['avg_strokes_per_length'], 1)} · HR avg"
        f" {fmt.num(w['avg_hr'])} max {fmt.num(w['max_hr'])}"
    )
    return "\n".join(lines)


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
    if any("top_m" in r for r in reps):
        for row, r in zip(rows, reps, strict=True):
            row["top"] = fmt.num(r.get("top_m"))
            row["cut"] = fmt.num(r.get("cut_s"))
        cols += [("top", "top m"), ("cut", "cut s")]
    return fmt.table(rows, cols)


def _lat_lon(text: str) -> tuple[float, float] | None:
    parts = text.replace(" ", "").split(",")
    if len(parts) != 2:
        return None
    try:
        lat, lon = float(parts[0]), float(parts[1])
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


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
@catalog.evaluation(
    "coach analysis intervals [ACTIVITY] --top-lap N|--top-point LAT,LON",
    question=(
        "How did hill reps go when each rep is cut where it comes closest to the top (the end"
        " of a lap, or a point), so the same climb compares across days?"
    ),
    group="session",
    sports=("run",),
    outputs=("top", "reps", "top_m", "top_reached", "cut_s", "summary"),
    doc="docs/analysis/session.md#hill-reps-cut-at-the-top",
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
    top_lap: Annotated[
        int | None,
        typer.Option(
            "--top-lap",
            help="Hill reps: end each rep where it comes closest to the end of this lap.",
        ),
    ] = None,
    top_point: Annotated[
        str | None,
        typer.Option(
            "--top-point",
            metavar="LAT,LON",
            help="Hill reps: end each rep where it comes closest to this point.",
        ),
    ] = None,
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

    if top_lap is not None and top_point is not None:
        raise fail("give --top-lap or --top-point, not both", as_json=json_out, code=2)
    point = None
    if top_point is not None:
        point = _lat_lon(top_point)
        if point is None:
            raise fail(
                f"--top-point is LAT,LON in degrees, not {top_point!r}", as_json=json_out, code=2
            )
    top_kw: dict[str, Any] = {}
    if point is not None:
        top_kw["top_point"] = point
    if top_lap is not None:
        top_kw["top_lap"] = top_lap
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
            **top_kw,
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
        top = result.get("top")
        if top:
            where = f"the end of lap {top['lap']}" if top["lap"] else "the given point"
            lines.append(
                f"each rep ends where it comes closest to {where} ({top['lat']:.5f},"
                f" {top['lon']:.5f}) in its second half; top = metres from it there, cut ="
                f" seconds removed"
            )
            short = [str(r["n"]) for r in result["reps"] if r.get("top_reached") is False]
            if short:
                lines.append(
                    f"rep {', '.join(short)} did not get within {iv.TOP_REACHED_M:.0f} m of it"
                )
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


# laps -----------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis laps [ACTIVITY] [--all-types]",
    question=(
        "What did each lap of one activity look like: start, time, distance, pace or speed,"
        " heart rate (mean, max, last 60 s), power, ascent, temperature, cadence and workout"
        " step?"
    ),
    group="session",
    sports="all",
    outputs=("laps", "summary", "hr_last60", "intensity", "wkt_step"),
    doc="docs/analysis/session.md#laps",
)
@app.command()
def laps(
    ref: ActivityArg = None,
    last: LastOption = False,
    on_date: DateOption = None,
    all_types: AllTypesOption = False,
    json_out: JsonOption = False,
) -> None:
    """The lap table: one row per lap as the watch recorded it.

    Start (local clock), timer time, distance, pace or speed, heart rate (mean, max, mean of
    the last 60 s), power, ascent and descent, temperature, cadence (steps, or rpm for rides),
    breathing rate, intensity and workout step, and what ended the lap.
    """
    from thresy.analysis import fmt
    from thresy.analysis import laps as lp
    from thresy.analysis.data import AnalysisError, load_laps
    from thresy.analysis.session_common import activity_extras, load_frame

    with c.session(json_out) as conn:
        sel = c.select(conn, ref, last, on_date, runs_only=not all_types)
        sport = activity_extras(conn, sel.activity.id)["sport"]
        df = load_frame(conn, sel.activity.id)
        rows = load_laps(conn, sel.activity.id, df["ts"].iloc[0] if len(df) else None)
        if rows.empty:
            raise AnalysisError(f"activity {sel.activity.id} has no laps")
        result = lp.lap_rows(sel.activity, sport, df, rows)
    result["selected"] = sel.how

    def text() -> str:
        from thresy.analysis.session_common import speed_cell, speed_unit_text

        s = result["summary"]
        cad_key = "cadence_rpm" if result["cadence_unit"] == "rpm" else "cadence_spm"
        lines = [
            c.selected_line(sel),
            f"{s['n']} laps · {fmt.km(s['dist_m'])} km in {fmt.duration(s['time_s'])} · "
            f"{s.get('speed_text') or '-'}"
            + (f" · {s['with_workout_steps']} workout steps" if s["with_workout_steps"] else "")
            + (f" · {s['manual']} ended by the lap button" if s["manual"] else ""),
        ]
        rows = [
            {
                "n": r["n"],
                "start": r["start_local"].strftime("%H:%M:%S") if r["start_local"] else "-",
                "time": fmt.duration(r["time_s"]),
                "km": fmt.km(r["dist_m"]),
                "speed": speed_cell(r["speed_mps"], sport),
                "hr": fmt.num(r["avg_hr"]),
                "max": fmt.num(r["max_hr"]),
                "last60": fmt.num(r["hr_last60"]),
                "power": fmt.num(r["power_w"]),
                "up": fmt.num(r["ascent_m"]),
                "down": fmt.num(r["descent_m"]),
                "temp": fmt.num(r["temp_c"]),
                "cad": fmt.num(r[cad_key]),
                "step": " ".join(
                    x
                    for x in (
                        r["intensity"] or "",
                        f"#{r['wkt_step']}" if r["wkt_step"] is not None else "",
                    )
                    if x
                ),
                "end": r["trigger"] or "",
            }
            for r in result["laps"]
        ]
        cols = [
            ("n", "#"),
            ("start", "start"),
            ("time", "time"),
            ("km", "km"),
            ("speed", speed_unit_text(sport)),
            ("hr", "HR"),
            ("max", "max"),
            ("last60", "HR60"),
            ("power", "W"),
            ("up", "up"),
            ("down", "down"),
            ("temp", "°C"),
            ("cad", result["cadence_unit"]),
            ("step", "step"),
            ("end", "ended by"),
        ]
        lines.append(fmt.table(rows, cols))
        return "\n".join(lines)

    c.out(result, json_out, text)


# timeline -------------------------------------------------------------------------------------


FromOption = Annotated[
    str | None,
    typer.Option(
        "--from",
        help="Start: local clock HH:MM:SS, timer time m:ss (75:00 = 1 h 15 min) or km (3.2).",
    ),
]
ToOption = Annotated[str | None, typer.Option("--to", help="End, in the same forms as --from.")]


@catalog.evaluation(
    "coach analysis timeline [ACTIVITY] [--by time|distance] [--bin 60s|250m] [--from X]"
    " [--to Y] [--all-types]",
    question=(
        "How did heart rate, pace or speed, cadence, power, altitude, temperature and breathing"
        " rate develop through one activity, minute by minute or every 250 m?"
    ),
    group="session",
    sports="all",
    outputs=("bins", "part", "by", "bin_s", "bin_m"),
    doc="docs/analysis/session.md#timeline",
)
@app.command()
def timeline(
    ref: ActivityArg = None,
    last: LastOption = False,
    on_date: DateOption = None,
    by: Annotated[
        str | None, typer.Option("--by", help="time or distance (default: from --bin, else time).")
    ] = None,
    bin_text: Annotated[
        str | None,
        typer.Option("--bin", help="Bin size: 60s, 2min, 250m, 1km (default 60s or 250m)."),
    ] = None,
    start: FromOption = None,
    end: ToOption = None,
    all_types: AllTypesOption = False,
    json_out: JsonOption = False,
) -> None:
    """One activity as a binned series: HR, pace or speed, cadence, power, altitude,
    temperature and breathing rate per bin of timer time or distance.

    --from/--to choose a part: a local clock time HH:MM:SS (two colons), a timer time m:ss (one
    colon; minutes may exceed 59) or a distance in km (a number, 'km' optional).
    """
    from thresy.analysis import fmt
    from thresy.analysis import timeline as tl
    from thresy.analysis.data import AnalysisError
    from thresy.analysis.session_common import (
        activity_extras,
        load_frame,
        parse_point,
        speed_cell,
        speed_unit_text,
    )

    try:
        by_value, size = tl.parse_bin(bin_text, by)
        p_from = parse_point(start) if start else None
        p_to = parse_point(end) if end else None
    except AnalysisError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    with c.session(json_out) as conn:
        sel = c.select(conn, ref, last, on_date, runs_only=not all_types)
        sport = activity_extras(conn, sel.activity.id)["sport"]
        df = load_frame(conn, sel.activity.id)
        result = tl.timeline(
            sel.activity, sport, df, by=by_value, bin_size=size, start=p_from, end=p_to
        )
    result["selected"] = sel.how

    def text() -> str:
        part = result["part"]
        cad_key = "cadence_rpm" if result["cadence_unit"] == "rpm" else "cadence_spm"
        size_text = f"{fmt.num(size)} s" if by_value == "time" else f"{fmt.num(size)} m"
        lines = [
            c.selected_line(sel),
            f"{len(result['bins'])} bins of {size_text} ({by_value}) from "
            f"{fmt.when(part['start_local'], seconds=True)} (timer "
            f"{fmt.duration(part['timer_start_s'])}, km {part['start_km']:.2f}) to "
            f"{fmt.when(part['end_local'], seconds=True)} (km {part['end_km']:.2f})",
        ]
        rows = [
            {
                "start": b["start_local"].strftime("%H:%M:%S") if b["start_local"] else "-",
                "timer": fmt.duration(b["timer_start_s"]),
                "km": f"{b['start_km']:.2f}",
                "speed": speed_cell(b["speed_mps"], sport),
                "hr": fmt.num(b["avg_hr"]),
                "max": fmt.num(b["max_hr"]),
                "cad": fmt.num(b[cad_key]),
                "power": fmt.num(b["power_w"]),
                "alt": fmt.num(b["alt_m"]),
                "temp": fmt.num(b["temp_c"], 1),
                "resp": fmt.num(b["resp_rate"]),
            }
            for b in result["bins"]
        ]
        cols = [
            ("start", "start"),
            ("timer", "timer"),
            ("km", "km"),
            ("speed", speed_unit_text(sport)),
            ("hr", "HR"),
            ("max", "max"),
            ("cad", result["cadence_unit"]),
            ("power", "W"),
            ("alt", "alt"),
            ("temp", "°C"),
            ("resp", "breath"),
        ]
        lines.append(fmt.table(rows, cols))
        return "\n".join(lines)

    c.out(result, json_out, text)


# stretch --------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis stretch RANGE [RANGE ...]",
    question=(
        "How did chosen stretches compare side by side (ID@3.2-5.0 or ID@10:05:00-10:25:00, from"
        " one or several activities): time, distance, pace or speed, heart rate, power, cadence,"
        " ascent and breathing?"
    ),
    group="session",
    sports="all",
    outputs=("stretches", "range", "time_s", "dist_m", "avg_hr", "ascent_m"),
    doc="docs/analysis/session.md#stretch",
)
@app.command()
def stretch(
    ranges: Annotated[
        list[str],
        typer.Argument(
            metavar="RANGE...",
            help="ID@FROM-TO: km (123456@3.2-5.0), local clock (123456@10:05:00-10:25:00) or"
            " timer time (123456@5:00-25:00).",
            show_default=False,
        ),
    ],
    json_out: JsonOption = False,
) -> None:
    """Stats over chosen stretches, side by side; stretches may come from different activities.

    Each RANGE is ID@FROM-TO; ID is an activity id, 'last' or a date; FROM and TO are a local
    clock time HH:MM:SS, a timer time m:ss or a distance in km. Per stretch: timer time,
    distance, pace or speed, heart rate (mean, max), power, cadence, ascent and breathing rate.
    """
    from thresy.analysis import stretch as st
    from thresy.analysis.data import AnalysisError
    from thresy.analysis.session_common import parse_range

    try:
        specs = [parse_range(r) for r in ranges]
    except AnalysisError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    with c.session(json_out) as conn:
        found = st.stretches(conn, specs)
    result = {"stretches": found}
    c.out(result, json_out, lambda: _stretch_text(found))


def _stretch_text(found: list[dict[str, Any]]) -> str:
    from thresy.analysis import fmt
    from thresy.analysis.session_common import side_by_side

    def cad(x: dict[str, Any]) -> str:
        if x.get("cadence_rpm") is not None:
            return f"{fmt.num(x['cadence_rpm'])} rpm"
        return fmt.num(x.get("cadence_spm"))

    rows = [
        ("range", lambda x: x["range"]),
        ("activity", lambda x: str(x["activity_id"])),
        ("date", lambda x: x["local_date"].isoformat()),
        ("sport", lambda x: x["sport"]),
        (
            "clock",
            lambda x: (
                f"{x['start_local']:%H:%M:%S}-{x['end_local']:%H:%M:%S}"
                if x["start_local"]
                else "-"
            ),
        ),
        ("km", lambda x: f"{x['start_km']:.2f}-{x['end_km']:.2f}"),
        ("time", lambda x: fmt.duration(x["time_s"])),
        ("distance m", lambda x: fmt.num(x["dist_m"])),
        ("pace/speed", lambda x: x.get("speed_text") or "-"),
        ("HR avg", lambda x: fmt.num(x["avg_hr"])),
        ("HR max", lambda x: fmt.num(x["max_hr"])),
        ("power W", lambda x: fmt.num(x["power_w"])),
        ("cadence", cad),
        ("ascent m", lambda x: fmt.num(x["ascent_m"])),
        ("descent m", lambda x: fmt.num(x["descent_m"])),
        ("breathing", lambda x: fmt.num(x["resp_rate"])),
        ("stopped", lambda x: fmt.duration(x["stopped_s"])),
    ]
    return side_by_side(found, rows, [f"#{k + 1}" for k in range(len(found))])


# drift ----------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis drift BLOCK [BLOCK ...] [--skip-s 120] [--plot]",
    question=(
        "Did heart rate and breathing drift within a steady block (ID@10:05:00-10:35:00), or the"
        " same block on different days: first against second half, Pa:HR or Pw:HR decoupling,"
        " with the sensor check?"
    ),
    group="session",
    sports="all",
    outputs=("blocks", "change", "decoupling_pct", "pa_hr_pct", "pw_hr_pct", "sensor"),
    doc="docs/analysis/session.md#drift",
)
@app.command()
def drift(
    blocks: Annotated[
        list[str],
        typer.Argument(
            metavar="BLOCK...",
            help="ID@HH:MM:SS-HH:MM:SS (local clock); also ID@km-km or ID@m:ss-m:ss.",
            show_default=False,
        ),
    ],
    skip_s: Annotated[
        float, typer.Option("--skip-s", help="Timer seconds skipped at each block's start.")
    ] = 120,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """Did heart rate and breathing drift within a steady effort?

    Per block: the whole block, then the first and second half after --skip-s (split at the
    timer midpoint), the change in heart rate, breathing, power and pace or speed, and the
    decoupling (Pw:HR with power, else Pa:HR). Standing samples are left out. The heart-rate
    check of each activity is reported for the block, because a sensor surge looks like drift.
    """
    from thresy.analysis import drift as dr
    from thresy.analysis.data import AnalysisError
    from thresy.analysis.session_common import parse_range

    if skip_s < 0:
        raise fail("--skip-s must not be negative", as_json=json_out, code=2)
    try:
        specs = [parse_range(b) for b in blocks]
    except AnalysisError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    with c.session(json_out) as conn:
        found = dr.drift_blocks(conn, specs, skip_s=skip_s, keep_frames=plot)
    result: dict[str, Any] = {"skip_s": skip_s, "blocks": found}
    path = None
    if plot:
        from thresy.analysis import session_plots

        name = "drift-" + "-".join(
            f"{b['activity_id']}-{b['start_local']:%H%M%S}" if b["start_local"] else "x"
            for b in found
        )
        path = session_plots.plot_drift(
            found, skip_s=skip_s, window=dr.SMOOTH_S, lang=c.settings().language, name=name
        )
        result["plot"] = str(path)
    c.out(result, json_out, lambda: _drift_text(found) + c.plot_line(path))


def _drift_text(found: list[dict[str, Any]]) -> str:
    from thresy.analysis import fmt

    def part_text(p: dict[str, Any]) -> str:
        return (
            f"{fmt.duration(p['moving_s'])} moving, {fmt.km(p['dist_m'])} km,"
            f" {p.get('speed_text') or '-'}, HR {fmt.num(p['avg_hr'])}, breathing"
            f" {fmt.num(p['resp_rate'])}, {fmt.num(p['power_w'])} W, up {fmt.num(p['ascent_m'])} m"
        )

    def signed(value: float | None, digits: int = 0) -> str:
        return "-" if value is None else f"{value:+.{digits}f}"

    lines = []
    for k, b in enumerate(found, start=1):
        start, end = b["start_local"], b["end_local"]
        clock = f"{start:%H:%M:%S}-{end:%H:%M:%S}" if start and end else b["block"]
        lines.append(f"block {k}: {b['activity_id']} {b['local_date']} {clock} ({b['sport']})")
        lines.append(f"  whole: {part_text(b['whole'])}")
        if "first" in b:
            skipped = fmt.duration(b["skip_s"])
            lines.append(f"  first half (after {skipped}): {part_text(b['first'])}")
            lines.append(f"  second half: {part_text(b['second'])}")
        if "change" in b:
            ch = b["change"]
            units = {
                "pace_change_s_per_km": ("pace", "s/km"),
                "speed_change_kmh": ("speed", "km/h"),
                "pace_change_s_per_100m": ("pace", "s/100m"),
                "pace_change_s_per_500m": ("pace", "s/500m"),
            }
            speed = next(
                (
                    f"{units[k][0]} {signed(v, 1)} {units[k][1]}"
                    for k, v in ch.items()
                    if k in units
                ),
                "",
            )
            lines.append(
                f"  change: HR {signed(ch['hr_bpm'], 1)} bpm, breathing"
                f" {signed(ch['resp_rate'], 1)}/min, power {signed(ch['power_w'])} W"
                + (f", {speed}" if speed else "")
                + f" · {b['decoupling_basis'] or 'decoupling'} {fmt.num(b['decoupling_pct'], 1)} %"
                + (
                    f" (Pa:HR {fmt.num(b['pa_hr_pct'], 1)} %)"
                    if b["decoupling_basis"] == "Pw:HR" and b["pa_hr_pct"] is not None
                    else ""
                )
            )
        elif b.get("note"):
            lines.append(f"  {b['note']}")
        sensor = b["sensor"]
        events = ", ".join(e["kind"] for e in sensor["events"])
        lines.append(
            f"  sensor: {sensor['verdict']} for the activity; in the block "
            + (
                f"{events} ({fmt.duration(sensor['flagged_in_block_s'])} flagged)"
                if events
                else "nothing flagged"
            )
        )
    return "\n".join(lines)


# zones ----------------------------------------------------------------------------------------


DaysOption = Annotated[
    int | None,
    typer.Option("--days", help="A period of this many days up to today instead of one activity."),
]
SportOption = Annotated[
    str | None,
    typer.Option("--sport", help="With --days: families, comma-separated, or all (default run)."),
]


def _check_sport(sport: str | None, json_out: bool) -> None:
    """Refuse an unknown family in --sport with exit code 2."""
    from thresy.sports import SPORTS

    items = [s.strip().lower() for s in (sport or "").split(",") if s.strip()]
    unknown = [s for s in items if s != "all" and s not in SPORTS]
    if unknown:
        raise fail(
            f"unknown sport {', '.join(unknown)}; use {', '.join(SPORTS)} or all",
            as_json=json_out,
            code=2,
        )


@catalog.evaluation(
    "coach analysis zones [ACTIVITY] [--hr-model M] [--all-types]",
    question=(
        "How much time did one activity spend in each heart-rate zone, and in power and pace"
        " zones, with the thresholds the zones rest on?"
    ),
    group="session",
    sports="all",
    outputs=("hr", "power", "pace", "missing", "zones", "basis"),
    doc="docs/analysis/session.md#zones",
)
@catalog.evaluation(
    "coach analysis zones --days N [--sport S] [--own] [--limit N]",
    question=(
        "How much time in each zone over the last days or weeks (Garmin's zones from the"
        " summaries, or own zones activity by activity with --own)?"
    ),
    group="session",
    sports="all",
    outputs=("period", "hr", "power", "source", "activities"),
    doc="docs/analysis/session.md#zones",
)
@app.command()
def zones(
    ref: ActivityArg = None,
    last: LastOption = False,
    on_date: DateOption = None,
    days: DaysOption = None,
    sport: SportOption = None,
    own: Annotated[
        bool, typer.Option("--own", help="With --days: own zones, activity by activity.")
    ] = False,
    limit: Annotated[
        int, typer.Option("--limit", help="With --own: the newest N activities.")
    ] = 20,
    hr_model: Annotated[
        str | None, typer.Option("--hr-model", help="pct_max_hr, pct_lthr or hrr.")
    ] = None,
    all_types: AllTypesOption = False,
    json_out: JsonOption = False,
) -> None:
    """Time in zones: of one activity (heart rate; power and pace where there are thresholds),
    or over a period with --days (Garmin's zones, or own zones with --own)."""
    from thresy.analysis import session_zones as sz

    if days is not None and (ref is not None or last or on_date is not None):
        raise fail("give an activity or --days, not both", as_json=json_out, code=2)
    if days is None and (own or sport is not None):
        raise fail("--own and --sport go with --days", as_json=json_out, code=2)
    if days is not None and days < 1:
        raise fail("--days must be at least 1", as_json=json_out, code=2)
    if limit < 1:
        raise fail("--limit must be at least 1", as_json=json_out, code=2)
    _check_sport(sport, json_out)
    if days is not None:
        with c.session(json_out) as conn:
            result = sz.period_zones(
                conn,
                days=days,
                end=c.today(),
                sport=sport or "run",
                own=own,
                limit=limit,
                hr_model=hr_model,
            )
        c.out(result, json_out, lambda: _period_zones_text(result))
        return
    from thresy.analysis.data import load_records
    from thresy.analysis.session_common import activity_extras

    with c.session(json_out) as conn:
        sel = c.select(conn, ref, last, on_date, runs_only=not all_types)
        family = activity_extras(conn, sel.activity.id)["sport"]
        df = load_records(conn, sel.activity.id, ["dist", "speed", "hr", "power"])
        result = sz.activity_zones(conn, sel.activity, family, df, hr_model=hr_model)
    result["selected"] = sel.how
    c.out(result, json_out, lambda: c.selected_line(sel) + "\n" + _zones_text(result))


def _zone_line(item: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    return " · ".join(
        f"{z['name']} {fmt.duration(z['time_s'])}"
        + (f" ({z['share']:.0%})" if z["share"] is not None else "")
        for z in item["zones"]
    )


def _zones_text(result: dict[str, Any]) -> str:
    lines = []
    for kind in ("hr", "power", "pace"):
        item = result.get(kind)
        if item:
            lines.append(item["text"])
            lines.append("  " + _zone_line(item))
        elif kind in result.get("missing", {}):
            lines.append(f"{kind}: {result['missing'][kind]}")
    return "\n".join(lines)


def _period_zones_text(result: dict[str, Any]) -> str:
    p = result["period"]
    head = (
        f"time in zones {p['start']} to {p['end']} ({p['days']} days), sport {result['sport']}, "
        + (
            "Garmin's own zones from the activity summaries"
            if result["source"] == "garmin"
            else f"own zones of the newest {result['activities']} of {result['considered']}"
            " activities with per-second data"
        )
    )
    lines = [head]
    for kind in ("hr", "power", "pace"):
        item = result.get(kind)
        if not item:
            continue
        lines.append(f"{kind} ({item['activities']} activities): {_zone_line(item)}")
        for zs in item.get("zone_sets", []):
            lines.append(f"  {zs['text']} ({zs['activities']} activities)")
    if len(lines) == 1:
        lines.append("no time in zones in this period")
    return "\n".join(lines)


# effort ---------------------------------------------------------------------------------------


SexOption = Annotated[
    str,
    typer.Option("--sex", help="TRIMP weighting: m (0.64, 1.92) or f (0.86, 1.67)."),
]


@catalog.evaluation(
    "coach analysis effort [ACTIVITY] [--sex m|f] [--all-types]",
    question=(
        "How hard was one session: Garmin's training load, Banister TRIMP, hrTSS from LTHR, and"
        " for power NP, IF and TSS?"
    ),
    group="session",
    sports="all",
    outputs=("garmin", "trimp", "hr_tss", "power", "own_history"),
    doc="docs/analysis/session.md#effort",
)
@catalog.evaluation(
    "coach analysis effort --days N [--sport S] [--sex m|f]",
    question=(
        "What load did each session of the last days carry (training load, TRIMP, hrTSS, TSS),"
        " and in total?"
    ),
    group="session",
    sports="all",
    outputs=("sessions", "totals", "period", "threshold_sources"),
    doc="docs/analysis/session.md#effort",
)
@app.command()
def effort(
    ref: ActivityArg = None,
    last: LastOption = False,
    on_date: DateOption = None,
    days: DaysOption = None,
    sport: SportOption = None,
    sex: SexOption = "m",
    all_types: AllTypesOption = False,
    json_out: JsonOption = False,
) -> None:
    """Session load: Garmin's training load, Banister TRIMP, hrTSS (from LTHR) and, with power,
    NP, IF and TSS (from FTP, or Garmin's). With --days: every session of the period."""
    from thresy.analysis import effort as ef

    if sex not in ef.TRIMP_COEFFICIENTS:
        raise fail("--sex is m or f", as_json=json_out, code=2)
    if days is not None and (ref is not None or last or on_date is not None):
        raise fail("give an activity or --days, not both", as_json=json_out, code=2)
    if days is None and sport is not None:
        raise fail("--sport goes with --days", as_json=json_out, code=2)
    if days is not None and days < 1:
        raise fail("--days must be at least 1", as_json=json_out, code=2)
    _check_sport(sport, json_out)
    if days is not None:
        with c.session(json_out) as conn:
            result = ef.period_effort(conn, days=days, end=c.today(), sport=sport or "run", sex=sex)
        c.out(result, json_out, lambda: _period_effort_text(result))
        return
    from thresy.analysis.session_common import activity_extras, load_frame

    with c.session(json_out) as conn:
        sel = c.select(conn, ref, last, on_date, runs_only=not all_types)
        extras = activity_extras(conn, sel.activity.id)
        df = load_frame(conn, sel.activity.id) if sel.activity.has_records else None
        result = ef.session_effort(conn, sel.activity, extras, df, sex=sex)
    result["selected"] = sel.how
    c.out(result, json_out, lambda: c.selected_line(sel) + "\n" + _effort_text(result))


def _threshold_text(item: dict[str, Any] | None, name: str) -> str:
    from thresy.analysis import fmt

    if not item:
        return f"{name} -"
    return f"{name} {fmt.num(item['value'])} {item['source']}"


def _effort_text(result: dict[str, Any]) -> str:
    from thresy.analysis import fmt
    from thresy.analysis.own_history import own_history_text

    g = result["garmin"]
    h = result["own_history"]["training_load"]
    lines = [
        f"Garmin: training load {fmt.num(g['training_load'])}"
        + (f" ({own_history_text(h, lambda x: f'{x:.0f}')}, 365 days)" if h["n"] else "")
        + f" · aerobic TE {fmt.num(g['aerobic_te'], 1)} · anaerobic TE"
        f" {fmt.num(g['anaerobic_te'], 1)}"
    ]
    t = result["trimp"]
    method = {"samples": "per-second HR", "average_hr": "average HR"}.get(t["method"] or "", "")
    lines.append(
        f"TRIMP {fmt.num(t['value'])}"
        + (f" ({method}; " if method else " (")
        + f"{_threshold_text(t['resting_hr'], 'resting')}, {_threshold_text(t['max_hr'], 'max')};"
        f" {t['sex']} weighting)" + (f" {t['note']}" if t.get("note") else "")
    )
    hs = result["hr_tss"]
    lines.append(
        f"hrTSS {fmt.num(hs['value'])} ({_threshold_text(hs['lthr'], 'LTHR')})"
        + (f" {hs['note']}" if hs.get("note") else "")
    )
    p = result.get("power")
    if p:
        lines.append(
            f"power: NP {fmt.num(p['np_w'])} W · IF {fmt.num(p['intensity_factor'], 2)} · TSS"
            f" {fmt.num(p['tss'])} ({_threshold_text(p['ftp'], 'FTP')})"
            + (f" {p['note']}" if p.get("note") else "")
        )
    if g["tss"] is not None or g["intensity_factor"] is not None:
        lines.append(
            f"Garmin power: TSS {fmt.num(g['tss'])} · IF {fmt.num(g['intensity_factor'], 2)} · NP"
            f" {fmt.num(g['norm_power_w'])} W"
        )
    return "\n".join(lines)


def _period_effort_text(result: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    p = result["period"]
    t = result["totals"]
    lines = [
        f"{t['n']} sessions {p['start']} to {p['end']} ({p['days']} days), sport"
        f" {result['sport']}: time {fmt.duration(t['time_s'])} · training load"
        f" {fmt.num(t['training_load'])} · TRIMP {fmt.num(t['trimp'])} · hrTSS"
        f" {fmt.num(t['hr_tss'])} · TSS {fmt.num(t['tss'])}",
        "TRIMP and hrTSS from the average heart rate; thresholds "
        + ", ".join(f"{k} {'/'.join(v) or '-'}" for k, v in result["threshold_sources"].items()),
    ]
    lines.append(
        fmt.table(
            [
                {
                    "date": s["local_date"].isoformat(),
                    "sport": s["sport"],
                    "name": (s["name"] or "")[:20],
                    "time": fmt.duration(s["time_s"]),
                    "hr": fmt.num(s["avg_hr"]),
                    "load": fmt.num(s["training_load"]),
                    "trimp": fmt.num(s["trimp"]),
                    "hrtss": fmt.num(s["hr_tss"]),
                    "tss": fmt.num(s["tss"]),
                }
                for s in result["sessions"]
            ],
            [
                ("date", "date"),
                ("sport", "sport"),
                ("name", "name"),
                ("time", "time"),
                ("hr", "HR"),
                ("load", "load"),
                ("trimp", "TRIMP"),
                ("hrtss", "hrTSS"),
                ("tss", "TSS"),
            ],
        )
    )
    return "\n".join(lines)


# compare --------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis compare ID ID [ID ...]",
    question=(
        "How do sessions of the same workout or course on different days compare side by side:"
        " totals, pace or speed, heart rate, power, cadence, ascent, decoupling, temperature and"
        " sensor status?"
    ),
    group="session",
    sports="all",
    outputs=("sessions", "totals", "decoupling", "temperature", "sensor"),
    doc="docs/analysis/session.md#compare",
)
@app.command()
def compare(
    refs: Annotated[
        list[str],
        typer.Argument(
            metavar="ID ID...",
            help="Two or more activity ids (or dates, 'last').",
            show_default=False,
        ),
    ],
    json_out: JsonOption = False,
) -> None:
    """Sessions side by side: totals, pace or speed, heart rate, power, cadence, ascent,
    decoupling, temperature and the sensor verdict."""
    from thresy.analysis import compare as cm

    if len(refs) < 2:
        raise fail("give at least two activities", as_json=json_out, code=2)
    with c.session(json_out) as conn:
        result = cm.compare(conn, refs)
    c.out(result, json_out, lambda: _compare_text(result))


def _compare_text(result: dict[str, Any]) -> str:
    from thresy.analysis import fmt
    from thresy.analysis.session_common import side_by_side

    sessions = result["sessions"]

    def cad(x: dict[str, Any]) -> str:
        t = x["totals"]
        if t.get("cadence_rpm") is not None:
            return f"{fmt.num(t['cadence_rpm'])} rpm"
        return fmt.num(t.get("cadence_spm"))

    rows = [
        ("date", lambda x: x["local_date"].isoformat()),
        ("start", lambda x: f"{x['start_local']:%H:%M}" if x["start_local"] else "-"),
        ("sport", lambda x: x["sport"]),
        ("distance km", lambda x: fmt.km(x["totals"]["dist_m"])),
        ("timer", lambda x: fmt.duration(x["totals"]["time_s"])),
        ("moving", lambda x: fmt.duration(x["totals"]["moving_s"])),
        ("pace/speed", lambda x: x["totals"].get("speed_text") or "-"),
        ("grade-adj.", lambda x: (x["gap"] or {}).get("speed_text") or "-"),
        ("HR avg", lambda x: fmt.num(x["totals"]["avg_hr"])),
        ("HR max", lambda x: fmt.num(x["totals"]["max_hr"])),
        ("power W", lambda x: fmt.num(x["totals"]["power_w"])),
        ("cadence", cad),
        ("ascent m", lambda x: fmt.num(x["totals"]["ascent_m"])),
        ("breathing", lambda x: fmt.num(x["totals"]["resp_rate"])),
        ("drift bpm", lambda x: fmt.num(x["decoupling"]["drift_bpm"], 1)),
        ("Pa:HR %", lambda x: fmt.num(x["decoupling"]["pa_hr_pct"], 1)),
        ("Pw:HR %", lambda x: fmt.num(x["decoupling"]["pw_hr_pct"], 1)),
        ("temp °C", lambda x: fmt.num(x["temperature"]["avg_c"], 1)),
        ("sensor", lambda x: x["sensor"]["verdict"]),
    ]
    text = side_by_side(sessions, rows, [str(s["activity_id"]) for s in sessions])
    if result["mixed_sports"]:
        text += "\nnote: different sports (" + ", ".join(result["sports"]) + ")"
    return text


# similar --------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis similar [ACTIVITY] [--limit N] [--same-route] [--dist-tol F] [--gain-tol F]"
    " [--since D] [--all-types]",
    question=(
        "Which earlier sessions are comparable to this one (same sport, similar distance and"
        " ascent per km, optionally the same course), and where does it rank among them by pace"
        " and heart rate?"
    ),
    group="session",
    sports="all",
    outputs=("similar", "own_history", "count", "filters", "pace_basis"),
    doc="docs/analysis/session.md#similar",
)
@app.command()
def similar(
    ref: ActivityArg = None,
    last: LastOption = False,
    on_date: DateOption = None,
    limit: Annotated[int, typer.Option("--limit", help="Sessions listed (newest first).")] = 10,
    same_route: Annotated[
        bool, typer.Option("--same-route", help="Only sessions on the same course.")
    ] = False,
    dist_tol: Annotated[
        float, typer.Option("--dist-tol", help="Allowed distance deviation, as a fraction.")
    ] = 0.15,
    gain_tol: Annotated[
        float, typer.Option("--gain-tol", help="Allowed deviation of ascent per km, a fraction.")
    ] = 0.30,
    since: Annotated[
        str | None, typer.Option("--since", help="From this date (YYYY-MM-DD).")
    ] = None,
    all_types: AllTypesOption = False,
    json_out: JsonOption = False,
) -> None:
    """Comparable sessions: same sport, distance within ±15 %, ascent per km within ±30 %
    (--same-route: also the same course), and this activity's rank among them by pace
    (grade-adjusted where Garmin gives it), heart rate and metres per beat."""
    from thresy.analysis import similar as sm

    if limit < 1 or dist_tol <= 0 or gain_tol <= 0:
        raise fail("--limit, --dist-tol and --gain-tol must be positive", as_json=json_out, code=2)
    with c.session(json_out) as conn:
        sel = c.select(conn, ref, last, on_date, runs_only=not all_types, need_records=same_route)
        result = sm.similar(
            conn,
            sel.activity,
            limit=limit,
            dist_tol=dist_tol,
            gain_tol=gain_tol,
            same_route=same_route,
            since=c.parse_date(since),
        )
    result["selected"] = sel.how
    c.out(result, json_out, lambda: c.selected_line(sel) + "\n" + _similar_text(result))


def _similar_text(result: dict[str, Any]) -> str:
    from thresy.analysis import fmt
    from thresy.analysis.own_history import own_history_text
    from thresy.analysis.session_common import speed_unit_text

    f = result["filters"]
    sport = result["sport"]
    lo, hi = f["distance_km"]
    gain = f["ascent_m_per_km"]
    lines = [
        f"{result['count']} similar {sport} sessions ({lo:.1f}-{hi:.1f} km"
        + (f", {max(gain[0], 0):.0f}-{gain[1]:.0f} m/km ascent" if gain else "")
        + (", same course" if f["same_route"] else "")
        + (f", since {f['since']}" if f["since"] else "")
        + ")"
    ]
    if result["count"]:
        hist = result["own_history"]
        speed_key = next(k for k in hist if k not in ("avg_hr", "ef_m_per_beat"))
        basis = "grade-adjusted " if result["pace_basis"] == "grade_adjusted" else ""

        def show(x: float) -> str:
            return fmt.pace(x) if speed_key.startswith("pace") else f"{x:.1f}"

        lines.append(f"{basis}{speed_key.split('_')[0]}: {own_history_text(hist[speed_key], show)}")
        lines.append(f"HR: {own_history_text(hist['avg_hr'], lambda x: f'{x:.0f}')}")
        lines.append(
            f"metres per beat: {own_history_text(hist['ef_m_per_beat'], lambda x: f'{x:.2f}')}"
        )
    this = result["this"]
    rows = [this, *result["similar"]]
    lines.append(
        fmt.table(
            [
                {
                    "date": r["local_date"].isoformat(),
                    "id": r["id"],
                    "name": (r["name"] or "")[:20],
                    "km": fmt.num(r["distance_km"], 2),
                    "up": fmt.num(r["ascent_m_per_km"], 1),
                    "speed": (r.get("speed_text") or "-").split("/")[0],
                    "gap": ((r.get("gap") or {}).get("speed_text") or "-").split("/")[0],
                    "hr": fmt.num(r["avg_hr"]),
                    "ef": fmt.num(r["ef_m_per_beat"], 2),
                    "this": "<" if k == 0 else "",
                }
                for k, r in enumerate(rows)
            ],
            [
                ("date", "date"),
                ("id", "id"),
                ("name", "name"),
                ("km", "km"),
                ("up", "m/km"),
                ("speed", speed_unit_text(sport)),
                ("gap", "GAP"),
                ("hr", "HR"),
                ("ef", "m/beat"),
                ("this", ""),
            ],
        )
    )
    return "\n".join(lines)
