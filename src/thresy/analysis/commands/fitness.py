"""``coach analysis`` commands of the fitness group: markers over months and courses.

``bests`` and ``records`` (best efforts), ``predict`` (a race time), ``efficiency``, ``heat``
and ``terrain`` (the athlete's own curves), ``fitness`` (markers by month),
``thresholds-estimate`` (suggested thresholds with evidence), ``race-review`` (a race after the
fact), ``grades`` (how hilly courses are), ``segments list|import|history|match`` (fixed
segments over time), ``route find|compare`` (runs on the same course) and ``garmin-status``
(Garmin's own estimates). Definitions: docs/analysis/fitness.md.
"""

from __future__ import annotations

from pathlib import Path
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
)
from thresy.cli import JsonOption, fail

app = typer.Typer()
segments_app = typer.Typer(
    help="Fixed segments (start and end point): list, import definitions, history, matches.",
    no_args_is_help=True,
)
route_app = typer.Typer(
    help="Courses: find runs on the same course; compare two runs aligned by position.",
    no_args_is_help=True,
)
app.add_typer(segments_app, name="segments")
app.add_typer(route_app, name="route")


# route ----------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis route find [ACTIVITY] [--min-coverage F] [--all-types]",
    question="Which other runs were on the same course as this one?",
    group="fitness",
    sports=("run", "walk"),
    outputs=("reference", "matches", "coverage", "on_course"),
    doc="docs/analysis/fitness.md#route-find-and-route-compare",
)
@route_app.command("find")
def route_find(
    ref: ActivityArg = None,
    last: LastOption = False,
    on_date: DateOption = None,
    min_coverage: Annotated[
        float, typer.Option("--min-coverage", help="Share of the course the other run covers.")
    ] = 0.8,
    limit: Annotated[int, typer.Option(help="At most this many.")] = 10,
    all_types: AllTypesOption = False,
    json_out: JsonOption = False,
) -> None:
    """Other runs on the same course as ACTIVITY, for 'route compare'.

    coverage = share of ACTIVITY's track the other run covers; on_course = share of the other
    run that lies on ACTIVITY's track.
    """
    from thresy.analysis import fmt
    from thresy.analysis import route as rt

    with c.session(json_out) as conn:
        sel = c.select(conn, ref, last, on_date, runs_only=not all_types)
        found = rt.find_same_course(
            conn, sel.activity, min_coverage=min_coverage, limit=limit, all_types=all_types
        )
    result = {"reference": sel.activity.as_dict(), "selected": sel.how, "matches": found}

    def text() -> str:
        return (
            c.selected_line(sel)
            + "\n"
            + fmt.table(
                [
                    {
                        "date": m["date"].isoformat(),
                        "id": m["activity_id"],
                        "name": (m["name"] or "")[:40],
                        "km": fmt.num(m["distance_km"], 2),
                        "cov": f"{m['coverage']:.0%}",
                        "on": f"{m['on_course']:.0%}",
                    }
                    for m in found
                ],
                [
                    ("date", "date"),
                    ("id", "id"),
                    ("name", "name"),
                    ("km", "km"),
                    ("cov", "coverage"),
                    ("on", "on course"),
                ],
            )
        )

    c.out(result, json_out, text)


@catalog.evaluation(
    "coach analysis route compare A B [--step-m M] [--plot]",
    question=(
        "Where along a shared course did one run gain or lose time against another, section by"
        " section and on the climbs?"
    ),
    group="fitness",
    sports=("run", "walk"),
    outputs=("delta_s", "sections", "climbs", "most_lost", "hr_a", "hr_b"),
    doc="docs/analysis/fitness.md#route-find-and-route-compare",
)
@route_app.command("compare")
def route_compare(
    a: Annotated[str, typer.Argument(help="Reference run (the course): id, date or 'last'.")],
    b: Annotated[str, typer.Argument(help="Run compared with it: id, date or 'last'.")],
    step_m: Annotated[float, typer.Option("--step-m", help="Section length in metres.")] = 1000,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """Two runs on the same course aligned by position: where time was won or lost.

    A is the course (the reference). Total and per-section time difference B minus A
    (positive = B slower), heart rate of both, the course's climbs, and time stopped.
    """
    from thresy.analysis import fmt
    from thresy.analysis import route as rt

    with c.session(json_out) as conn:
        sa = c.select(conn, a, False, None, runs_only=False)
        sb = c.select(conn, b, False, None, runs_only=False)
        result = rt.compare(conn, sa.activity, sb.activity, step_m=step_m)
    path = None
    if plot:
        from thresy.analysis import plots

        path = plots.plot_route(
            f"{sa.activity.local_date} vs {sb.activity.local_date}",
            result,
            str(sa.activity.local_date),
            str(sb.activity.local_date),
            lang=c.settings().language,
            name=f"route-{sa.activity.id}-{sb.activity.id}",
        )
        result["plot"] = str(path)

    def text() -> str:
        r = result
        lines = [
            f"A: {sa.activity.label}",
            f"B: {sb.activity.label}",
            f"common course km {r['common']['from_km']:.2f}-{r['common']['to_km']:.2f} "
            f"(course {fmt.km(r['course_length_m'])} km; {r['on_route_b']:.0%} of B on it)",
            f"A {fmt.duration(r['time_a_s'])} HR {fmt.num(r['hr_a'])} stopped "
            f"{fmt.duration(r['stopped_a_s'])} · B {fmt.duration(r['time_b_s'])} HR "
            f"{fmt.num(r['hr_b'])} stopped {fmt.duration(r['stopped_b_s'])} · B - A "
            f"{fmt.signed_duration(r['delta_s'])}",
            "",
            fmt.table(
                [
                    {
                        "n": s["n"],
                        "km": f"{s['from_km']:.1f}-{s['to_km']:.1f}",
                        "up": fmt.num(s["gain_m"]),
                        "a": fmt.duration(s["time_a_s"]),
                        "b": fmt.duration(s["time_b_s"]),
                        "d": fmt.signed_duration(s["delta_s"]),
                        "cum": fmt.signed_duration(s["cum_delta_s"]),
                        "hra": fmt.num(s["hr_a"]),
                        "hrb": fmt.num(s["hr_b"]),
                    }
                    for s in r["sections"]
                ],
                [
                    ("n", "#"),
                    ("km", "km"),
                    ("up", "up m"),
                    ("a", "A"),
                    ("b", "B"),
                    ("d", "B-A"),
                    ("cum", "cum"),
                    ("hra", "HR A"),
                    ("hrb", "HR B"),
                ],
            ),
        ]
        if r["climbs"]:
            lines.append("\nclimbs on the course:")
            lines.append(
                fmt.table(
                    [
                        {
                            "km": f"{c['from_km']:.1f}-{c['to_km']:.1f}",
                            "gain": f"+{c['gain_m']}",
                            "grade": f"{c['grade_pct']}%",
                            "a": fmt.duration(c["time_a_s"]),
                            "b": fmt.duration(c["time_b_s"]),
                            "d": fmt.signed_duration(c["delta_s"]),
                            "hra": fmt.num(c["hr_a"]),
                            "hrb": fmt.num(c["hr_b"]),
                        }
                        for c in r["climbs"]
                    ],
                    [
                        ("km", "km"),
                        ("gain", "gain"),
                        ("grade", "grade"),
                        ("a", "A"),
                        ("b", "B"),
                        ("d", "B-A"),
                        ("hra", "HR A"),
                        ("hrb", "HR B"),
                    ],
                )
            )
        if r["most_lost"]:
            lines.append(f"most time lost (B) in sections: {', '.join(map(str, r['most_lost']))}")
        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)


# grades ---------------------------------------------------------------------------------------


GRADES_HELP = c.paragraphs(
    """How hilly a course is and how it climbs, from the gradient of every 100 m piece; up to
    four runs or GPX files side by side.""",
    """For example a race course from the organiser against the athlete's training courses:
    the distance per gradient band and class, the climbs, where the steep stretches are, and how
    alike the courses are.""",
    """COURSE is an activity (an id, a date YYYY-MM-DD for that day's longest run, or last) or
    a GPX file (a route from coach route, a file the athlete sent under inbox/, a race course
    from the organiser's site). Append @FROM-TO in km for a stretch: 123456@3-20.1, race.gpx@0-10,
    last@5- (km 5 to the end). Give 1 to 4 courses; every later one is compared with the first.
    A file without elevation is refused.""",
    """Method: each course is cut into pieces of --bin-m metres from the start of its stretch; a
    last piece shorter than half of that is dropped. The altitude at a piece's edge is taken
    where the distance first reaches it, so stops and watch pauses add nothing. Gradient =
    altitude change / length, rounded to 0.1 %. An activity uses the watch's distance and its
    altitude smoothed over 15 s; a file the distance along its positions and its elevation
    resampled every 10 m and smoothed over 70 m (as coach route). The output names the source
    per course: watch and file elevation differ in detail, so across sources compare the bands
    and classes, not single pieces.""",
    """Numbers: ascent and descent summed over the pieces (ups and downs inside a piece cancel,
    so this is lower than the watch's own total, which an activity shows for the whole run).
    Five bands, in km and % of each course's length: steep down, gentle down, flat (below
    --flat-pct either way), gentle up, steep up (from --steep-pct). Classes --class-pct wide,
    centred on 0, the outer ones collecting everything beyond --class-limit minus half a class
    (with the defaults: below -9 % and from +9 %). The steepest piece up and down. Climbs: the
    altitude at the piece edges cut at its turning points, a climb ending once it has fallen 5 m
    below its top (a short dip does not split it), flat pieces at either end trimmed; listed with
    at least --min-climb-m gain and an average of at least --flat-pct: km, length, gain, average
    and steepest piece, the --climbs largest. Steep stretches: consecutive steep pieces, up and
    down. Likeness of two courses: the overlap of their distributions of distance over the
    classes, each as a share of its own length (the sum over the classes of the smaller share):
    100 % = the same mix of gradients, 0 % = no class in common.""",
    """The words come first, built from the numbers with fixed thresholds. Per course: "flat"
    below 5 m up per km, "gently rolling" from 5, "hilly" from 12, "very hilly" from 25 (the
    words of coach route, here from the ascent over the pieces); the uphill km "mostly gentle"
    when under 25 % of them are steep, "partly steep" from 25 %, "mostly steep" from 50 %;
    "short steep ramps" are steep stretches under 0.5 km, never counted alone: their number
    comes with the km they add up to, their average gradient (gain over that length) and the
    range of the single ramps, then where they are; longer steep stretches get km, length and
    gradient; the climbs are "mostly long" when climbs of 1 km or more hold
    at least half of the climbing, "mostly short" when climbs under 0.5 km do, else "of mixed
    length", and "steep" rather than "gentle" when those climbs average --steep-pct or more.
    Each later course against the first: more or less climbing per km when the larger is at
    least 1.25 times the smaller and 2 m/km more, else "about as much"; steep uphill in km
    (more or less from 0.2 km) and as a share of the distance (from 2 points), both named when
    they disagree ("less in total but more as a share"); the km and average gradient of both
    courses' short steep ramps; likeness "very alike" from 85 %, "alike" from 70 %, "partly
    alike" from 50 %, else "different".""",
    """--labels names the courses, comma-separated in order (default: an activity's date and
    name, a file's name). --plot writes one panel per course (a bar per piece, the same scales
    in every panel, steep shaded) and below them the distance per class, the courses side by
    side; --share shows that panel in % of each course's length, better when lengths
    differ.""",
)


@catalog.evaluation(
    "coach analysis grades COURSE... [--labels L] [--share] [--plot]",
    question=(
        "How hilly is a course (a run or a GPX file such as a race course), and how alike are up"
        " to four courses in gradients, climbs and steep stretches?"
    ),
    group="fitness",
    sports=("run", "walk"),
    outputs=("courses", "ascent_m_per_km", "bands", "climbs", "likeness", "comparison"),
    doc="docs/analysis/fitness.md#grades",
)
@app.command("grades", help=GRADES_HELP)
def grades_cmd(
    courses: Annotated[
        list[str],
        typer.Argument(
            metavar="COURSE",
            help="1 to 4: an activity (id, date, last) or a GPX file, each optionally @FROM-TO km.",
            show_default=False,
        ),
    ],
    labels: Annotated[
        str | None,
        typer.Option("--labels", help="Names for the courses, comma-separated, in order."),
    ] = None,
    bin_m: Annotated[float, typer.Option("--bin-m", help="Piece length in metres.")] = 100,
    flat_pct: Annotated[
        float, typer.Option("--flat-pct", help="Below this gradient (either way) a piece is flat.")
    ] = 1.0,
    steep_pct: Annotated[
        float, typer.Option("--steep-pct", help="From this gradient (either way) it is steep.")
    ] = 5.0,
    class_pct: Annotated[
        float, typer.Option("--class-pct", help="Width of the gradient classes in %.")
    ] = 2.0,
    class_limit: Annotated[
        float,
        typer.Option("--class-limit", help="The outer classes start half a class below this %."),
    ] = 10.0,
    min_climb_m: Annotated[
        float, typer.Option("--min-climb-m", help="Smallest climb listed (gain, m).")
    ] = 10.0,
    n_climbs: Annotated[
        int, typer.Option("--climbs", help="Climbs listed per course (the largest by gain).")
    ] = 5,
    plot: PlotOption = False,
    share: Annotated[
        bool, typer.Option("--share", help="Plot the classes in % of each course's length.")
    ] = False,
    json_out: JsonOption = False,
) -> None:
    from contextlib import nullcontext

    from thresy.analysis import grades as gr
    from thresy.analysis.data import AnalysisError

    if len(courses) > gr.MAX_COURSES:
        raise fail(
            f"at most {gr.MAX_COURSES} courses, got {len(courses)}: compare them in groups with "
            "the reference first in each",
            as_json=json_out,
            code=2,
        )
    names = [x.strip() for x in labels.split(",")] if labels else []
    if len(names) > len(courses):
        raise fail(f"{len(names)} labels for {len(courses)} courses", as_json=json_out, code=2)
    th = gr.Thresholds(
        bin_m=bin_m,
        flat_pct=flat_pct,
        steep_pct=steep_pct,
        class_pct=class_pct,
        class_limit_pct=class_limit,
        min_climb_m=min_climb_m,
        climbs=n_climbs,
    )
    workspace = c.settings().workspace_dir.expanduser()
    try:
        th.check()
        refs = [gr.parse_spec(spec)[0] for spec in courses]
    except AnalysisError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    try:
        need_db = any(gr.is_file_ref(ref, workspace) is None for ref in refs)
    except AnalysisError as exc:
        raise fail(str(exc), as_json=json_out) from exc
    # The database only when an activity is among the courses: files work without one.
    with c.session(json_out) if need_db else nullcontext() as conn:
        try:
            loaded = [gr.load_course(conn, spec, workspace) for spec in courses]
            for course, name in zip(loaded, names, strict=False):
                if name:
                    course[0].label = name
            result = gr.compare([c for c, _, _ in loaded], th, [(lo, hi) for _, lo, hi in loaded])
        except (AnalysisError, ValueError) as exc:
            raise fail(str(exc), as_json=json_out) from exc
    path = None
    if plot:
        from thresy.analysis import plots

        path = plots.plot_grades(
            result,
            lang=c.settings().language,
            name=gr.plot_name(result["courses"]),
            share=share,
        )
        result["plot"] = str(path)
    c.out(result, json_out, lambda: gr.format_text(result) + c.plot_line(path))


# segments -------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis segments list",
    question="Which fixed segments (climbs, stretches) are defined, and how many efforts each?",
    group="fitness",
    sports=("run", "walk"),
    outputs=("segments", "cached_efforts"),
    doc="docs/analysis/fitness.md#segments",
)
@segments_app.command("list")
def segments_list(json_out: JsonOption = False) -> None:
    """Defined segments and their number of cached efforts."""
    from thresy.analysis import fmt
    from thresy.analysis import segments as sg

    with c.session(json_out) as conn:
        segs = sg.list_segments(conn)
        counts = {
            r["segment_key"]: r["n"]
            for r in conn.execute(
                "SELECT segment_key, count(*) AS n FROM segment_efforts GROUP BY 1"
            ).fetchall()
        }
    data = [{**s.as_dict(), "cached_efforts": counts.get(s.key, 0)} for s in segs]

    def text() -> str:
        if not segs:
            return "no segments defined (add some with: coach analysis segments import FILE)"
        return fmt.table(
            [
                {
                    "key": s.key,
                    "name": s.name,
                    "dist": f"{fmt.num(s.dist_min_m)}-{fmt.num(s.dist_max_m)}",
                    "tol": fmt.num(s.tol_m),
                    "up": "yes" if s.uphill else "no",
                    "n": counts.get(s.key, 0),
                }
                for s in segs
            ],
            [
                ("key", "key"),
                ("name", "name"),
                ("dist", "dist m"),
                ("tol", "tol m"),
                ("up", "uphill"),
                ("n", "cached"),
            ],
        )

    c.out({"segments": data}, json_out, text)


@catalog.evaluation(
    "coach analysis segments import FILE",
    question="How are segment definitions added or changed from a TOML or JSON file?",
    group="fitness",
    sports=("run", "walk"),
    outputs=("segments", "new", "updated", "unchanged"),
    doc="docs/analysis/fitness.md#segments",
)
@segments_app.command("import")
def segments_import(
    file: Annotated[Path, typer.Argument(help="TOML or JSON file with segment definitions.")],
    json_out: JsonOption = False,
) -> None:
    """Add or update segment definitions from a TOML or JSON file.

    The format is in docs/analysis/fitness.md. A changed definition clears that segment's cached
    efforts.
    """
    from thresy.analysis import segments as sg

    with c.session(json_out) as conn:
        segs = sg.load_segment_file(file)
        counts = sg.upsert_segments(conn, segs)
    data = {"file": str(file), "segments": [s.key for s in segs], **counts}
    c.out(
        data,
        json_out,
        lambda: (
            f"{c.quantity(len(segs), 'segment')}: new {counts['new']},"
            f" updated {counts['updated']}, unchanged {counts['unchanged']}"
        ),
    )


@catalog.evaluation(
    "coach analysis segments history KEY [--since D] [--hr-band LO-HI] [--at-hr HR] [--plot]",
    question=(
        "How has the time on a fixed segment or climb developed, what is the best effort, and"
        " what is the pace at a common heart rate?"
    ),
    group="fitness",
    sports=("run", "walk"),
    outputs=("efforts", "best", "fit", "per_year", "count"),
    doc="docs/analysis/fitness.md#segments",
)
@segments_app.command("history")
def segments_history(
    key: Annotated[str, typer.Argument(help="Segment key (see 'segments list').")],
    since: Annotated[str | None, typer.Option(help="Only efforts from this date on.")] = None,
    at_hr: Annotated[
        float | None,
        typer.Option("--at-hr", help="Heart rate for the pace-at-HR column (default: median)."),
    ] = None,
    hr_band: Annotated[
        str | None,
        typer.Option("--hr-band", help="Only efforts with average HR in this range, e.g. 145-155."),
    ] = None,
    refresh: Annotated[
        bool, typer.Option("--refresh", help="Recompute all efforts and rewrite the cache.")
    ] = False,
    no_cache: Annotated[
        bool, typer.Option("--no-cache", help="Compute without reading or writing the cache.")
    ] = False,
    plot: PlotOption = False,
    json_out: JsonOption = False,
) -> None:
    """Every effort on a segment over time, best effort, and pace at a common heart rate.

    Per effort: date, time, distance, gain, pace, HR (avg, max, last 60 s), metres per heartbeat
    and pace adjusted to a common heart rate. Efforts are cached in segment_efforts; on a
    read-only connection they are computed without the cache.
    """
    from thresy.analysis import fmt
    from thresy.analysis import segments as sg

    band = None
    if hr_band:
        try:
            lo, hi = (float(x) for x in hr_band.split("-"))
            band = (lo, hi)
        except ValueError as exc:
            raise fail("--hr-band must look like 145-155", as_json=json_out, code=2) from exc
    with c.session(json_out) as conn:
        seg = sg.get_segment(conn, key)
        if seg is None:
            raise fail(
                f"unknown segment {key!r} (see: coach analysis segments list)", as_json=json_out
            )
        found = sg.segment_efforts(conn, seg, refresh=refresh, use_cache=not no_cache)
        efforts = found["efforts"]
        result = sg.history(conn, seg, efforts, at_hr=at_hr, hr_band=band)
    start = c.parse_date(since)
    if start:
        result["efforts"] = [
            e for e in result["efforts"] if e["start_local"] and e["start_local"].date() >= start
        ]
        result["count"] = len(result["efforts"])
        result["best"] = min(result["efforts"], key=lambda e: e["duration_s"], default=None)
    result["cache"] = {k: v for k, v in found.items() if k != "efforts"}
    path = None
    if plot and result["efforts"]:
        from thresy.analysis import plots

        path = plots.plot_segment(
            seg.name, result["efforts"], lang=c.settings().language, name=f"segment-{seg.key}"
        )
        result["plot"] = str(path)

    def text() -> str:
        r = result
        lines = [
            f"{seg.name} ({seg.key}): {c.quantity(r['count'], 'effort')} in "
            f"{c.quantity(r['activities'], 'activity', 'activities')}"
            + (f", HR band {hr_band}" if band else "")
            + f" · cache {r['cache']['cache']} ({r['cache']['scanned']} scanned)"
        ]
        if r["best"]:
            b = r["best"]
            lines.append(
                f"best {fmt.duration(b['duration_s'])} on {fmt.when(b['start_local'])} "
                f"(pace {fmt.pace(b['pace_s_per_km'])}, HR {fmt.num(b['avg_hr'])})"
            )
        if r["fit"]:
            lines.append(
                f"pace at HR {fmt.num(r['at_hr'])}: fit over"
                f" {c.quantity(r['fit']['n'], 'effort')}, "
                f"{r['fit']['slope_s_per_bpm']} s/km per bpm, r² {r['fit']['r2']}"
            )
        lines.append(
            fmt.table(
                [
                    {
                        "date": fmt.when(e["start_local"]),
                        "id": e["activity_id"],
                        "time": fmt.duration(e["duration_s"]),
                        "dist": fmt.num(e["dist_m"]),
                        "gain": fmt.num(e["gain_m"]),
                        "pace": fmt.pace(e["pace_s_per_km"]),
                        "hr": fmt.num(e["avg_hr"]),
                        "max": fmt.num(e["max_hr"]),
                        "last60": fmt.num(e["hr_last60"]),
                        "mpb": fmt.num(e["m_per_beat"], 3),
                        "adj": fmt.pace(e["pace_at_hr"]),
                    }
                    for e in r["efforts"]
                ],
                [
                    ("date", "date"),
                    ("id", "id"),
                    ("time", "time"),
                    ("dist", "m"),
                    ("gain", "gain"),
                    ("pace", "pace"),
                    ("hr", "HR"),
                    ("max", "max"),
                    ("last60", "HR60"),
                    ("mpb", "m/beat"),
                    ("adj", "pace@HR"),
                ],
            )
        )
        if r["per_year"]:
            lines.append("per year:")
            lines.append(
                fmt.table(
                    [
                        {
                            "year": y["year"],
                            "n": y["efforts"],
                            "best": fmt.duration(y["best_s"]),
                            "median": fmt.duration(y["median_s"]),
                            "hr": fmt.num(y["avg_hr"]),
                            "adj": fmt.pace(y["median_pace_at_hr"]),
                        }
                        for y in r["per_year"]
                    ],
                    [
                        ("year", "year"),
                        ("n", "efforts"),
                        ("best", "best"),
                        ("median", "median"),
                        ("hr", "avg HR"),
                        ("adj", "pace@HR"),
                    ],
                )
            )
        return "\n".join(lines) + c.plot_line(path)

    c.out(result, json_out, text)


@catalog.evaluation(
    "coach analysis segments match [ACTIVITY]",
    question="Which defined segments did one activity pass, and in what time and heart rate?",
    group="fitness",
    sports=("run", "walk"),
    outputs=("activity", "efforts"),
    doc="docs/analysis/fitness.md#segments",
)
@segments_app.command("match")
def segments_match(
    ref: ActivityArg = None,
    last: LastOption = False,
    on_date: DateOption = None,
    json_out: JsonOption = False,
) -> None:
    """Efforts of one activity on every defined segment."""
    from thresy.analysis import fmt
    from thresy.analysis import segments as sg

    with c.session(json_out) as conn:
        sel = c.select(conn, ref, last, on_date, runs_only=False)
        found = sg.match_activity(conn, sel.activity, sg.list_segments(conn))
    for e in found:
        e["start_local"] = sel.activity.local(e["start_utc"])
    result = {"activity": sel.activity.as_dict(), "selected": sel.how, "efforts": found}

    def text() -> str:
        return (
            c.selected_line(sel)
            + "\n"
            + fmt.table(
                [
                    {
                        "seg": e["segment_key"],
                        "start": fmt.clock(e["start_local"]),
                        "time": fmt.duration(e["duration_s"]),
                        "dist": fmt.num(e["dist_m"]),
                        "gain": fmt.num(e["gain_m"]),
                        "pace": fmt.pace(e["pace_s_per_km"]),
                        "hr": fmt.num(e["avg_hr"]),
                        "last60": fmt.num(e["hr_last60"]),
                    }
                    for e in found
                ],
                [
                    ("seg", "segment"),
                    ("start", "start"),
                    ("time", "time"),
                    ("dist", "m"),
                    ("gain", "gain"),
                    ("pace", "pace"),
                    ("hr", "HR"),
                    ("last60", "HR60"),
                ],
            )
        )

    c.out(result, json_out, text)


# bests, records ------------------------------------------------------------------------------

SportArg = Annotated[
    str | None,
    typer.Option("--sport", help="Sport family (default: run).", show_default=False),
]
SinceOption = Annotated[
    str | None,
    typer.Option(
        "--since",
        help="Start of the period, YYYY-MM-DD (default: 1 January, the season so far).",
        show_default=False,
    ),
]


def _family(sport: str | None, allowed: tuple[str, ...], what: str, json_out: bool) -> str:
    """The sport family an evaluation runs for; a family it does not cover exits with code 2."""
    from thresy.analysis import shared
    from thresy.analysis.errors import AnalysisError

    try:
        return shared.check_sport(sport, allowed, what)
    except AnalysisError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc


BESTS_HELP = c.paragraphs(
    """Best efforts from Garmin's activity summaries: for runs the fastest 1 km, mile, 5 km,
    10 km, half marathon and marathon inside any run (fastestSplit_<m>), for rides the best
    average power over 1 s to 5 h (maxAvgPower_<s>).""",
    """For each distance or duration: the best of the period (--since to today; default the
    season so far, from 1 January), of last season (the calendar year before) and of all time,
    each with its date, and the change against last season. Times: lower is better; power:
    higher.""",
    """--activity ID: where that activity's own bests rank in the period and over all time (with
    the median and the 10-90 % range of all activities), and the rolling bests inside it from
    its per-second records: for runs the fastest time over --distances (default 400 m, 1 km,
    1 mile, 3, 5, 10 km, half and marathon, up to its length; timer time, the end interpolated),
    for rides the best average power over --durations (default 5 s to 1 h).""",
)


@catalog.evaluation(
    "coach analysis bests [--sport S] [--since D] [--activity ID] [--distances L] [--durations L]",
    question=(
        "What are the season's best efforts (fastest 1 km to marathon, best power 5 s to 1 h)"
        " against last season and all time, and where does one activity rank among them?"
    ),
    group="fitness",
    sports=("run", "ride"),
    outputs=("bests", "period", "last_season", "all_time", "vs_last_season_pct", "activity"),
    doc="docs/analysis/fitness.md#bests",
)
@app.command("bests", help=BESTS_HELP)
def bests_cmd(
    sport: SportArg = None,
    since: SinceOption = None,
    activity: Annotated[
        str | None,
        typer.Option(
            "--activity", help="An activity (id, date or last): its rank and rolling bests."
        ),
    ] = None,
    distances: Annotated[
        str | None,
        typer.Option(
            "--distances",
            help="With --activity, runs: distances for the rolling bests, e.g. 400,1k,3k,1mi.",
        ),
    ] = None,
    durations: Annotated[
        str | None,
        typer.Option(
            "--durations",
            help="With --activity, rides: durations for the best powers, e.g. 5s,1min,20min.",
        ),
    ] = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import bests as bs
    from thresy.analysis import shared

    if sport is not None:
        _family(sport, bs.SPORTS, "bests", json_out)
    with c.session(json_out) as conn:
        start = c.parse_date(since)
        dists = shared.parse_distances(distances)
        durs = shared.parse_durations(durations)
        today = c.today()
        sel = None
        family = sport
        if activity is not None:
            sel = c.select(conn, activity, False, None, runs_only=False, need_records=False)
            own = sel.activity.sport
            family = sport or own
            if family != own:
                raise fail(
                    f"activity {sel.activity.id} is a {own} activity, not {family}",
                    as_json=json_out,
                    code=2,
                )
        family = _family(family, bs.SPORTS, "bests", json_out)
        result = bs.season_bests(conn, family, since=start, until=today)
        if sel is not None:
            records: dict[str, Any] = {"bests": [], "note": "no per-second data"}
            if sel.activity.has_records:
                from thresy.analysis.data import load_records

                df = load_records(conn, sel.activity.id, ["dist", "speed", "hr", "power"])
                records = bs.record_bests(df, family, distances=dists, durations=durs)
            result["activity"] = {
                **sel.activity.as_dict(),
                "label": sel.activity.label,
                "selected": sel.how,
                "summary_bests": bs.activity_place(
                    conn, family, sel.activity.id, since=result["period"]["from"], until=today
                ),
                "record_bests": records,
            }
    c.out(result, json_out, lambda: bs.format_text(result))


@catalog.evaluation(
    "coach analysis records [--sport S]",
    question=(
        "What are the athlete's records: Garmin's personal records next to the best efforts in"
        " the data, this season's and last season's?"
    ),
    group="fitness",
    sports=("run", "ride"),
    outputs=("rows", "garmin_pr", "all_time", "season", "last_season", "other_records"),
    doc="docs/analysis/fitness.md#records",
)
@app.command("records")
def records_cmd(sport: SportArg = None, json_out: JsonOption = False) -> None:
    """One table of records: Garmin's personal records, the best efforts in the activity
    summaries over all time, this season and last season.

    Runs: per distance (1 km, mile, 5 km, 10 km, half, marathon) Garmin's record with its date,
    the fastest split in the data and the season bests (see coach analysis bests). Rides: the
    best average powers. Records that are no distance (longest run or ride, steps) are listed
    apart. Garmin keeps records from before the synced history, so its record can be faster
    than every best in the data.
    """
    from thresy.analysis import bests as bs
    from thresy.analysis import records_table as rt

    family = _family(sport, bs.SPORTS, "records", json_out)
    with c.session(json_out) as conn:
        result = rt.records(conn, family, c.today())
    c.out(result, json_out, lambda: rt.format_text(result))


# predict --------------------------------------------------------------------------------------

PREDICT_HELP = c.paragraphs(
    """A race time for DISTANCE (5k, 10k, 21.1, half, marathon, 400m, 1mi ...) as a range, from
    the athlete's own maximal efforts of the 365 days before --date (default today; never from
    the race day itself).""",
    """Candidates: the races in coach races with a time (official when given), and the best
    5 km, 10 km, half and marathon splits in Garmin's summaries of the other activities. Those
    with per-second data are put onto flat ground with the cost of their course (Minetti et al.
    2002; --no-terrain keeps their times).""",
    """Which count: like with like, so trail results and courses costing more than 5 % for
    their gradients count only for such a --course (and then the road results are left out).
    Races always count: a race is a maximal effort on its day, and the weights follow changes
    of form. A best is carried to DISTANCE with Riegel's 1.06 and compared with the fastest race
    within 90 days of it (without one, with the fastest candidate); more than 3 % slower (a
    little more between different distances) is left out as sub-maximal. Every one left out is
    listed with its reason. Weights halve every 90 days of age; a best counts half a race.""",
    """Riegel's t = a * d^b is fitted to the inputs (weighted, in logs); b is fitted when they
    span distances by a factor of 1.5 or more and it comes out between 1.02 and 1.15, else
    1.06. The range combines the weighted spread of what the inputs predict and the exponent's
    uncertainty (0.02 per unit of log distance from the inputs), at least 2 %.""",
    """--course: an activity or a GPX file (as in grades, @FROM-TO allowed): the prediction is
    multiplied by the cost factor of its gradients (100 m pieces, Minetti's energy cost against
    the flat). --temp C: plus 0.4 % per degree above 10 °C, an approximation after Ely et al.
    2007 (marathons slowed steadily as WBGT rose above 5-10 °C, more for slower runners).""",
)


@catalog.evaluation(
    "coach analysis predict DISTANCE [--course ACTIVITY|GPX] [--temp C] [--date D]",
    question=(
        "What finishing time can the athlete expect over a distance, as a range, from their own"
        " recent races and bests, adjusted for the course's gradients and the temperature?"
    ),
    group="fitness",
    sports=("run",),
    outputs=("time_s", "low_s", "high_s", "range_pct", "exponent", "inputs", "course", "heat"),
    doc="docs/analysis/fitness.md#predict",
)
@app.command("predict", help=PREDICT_HELP)
def predict_cmd(
    distance: Annotated[
        str, typer.Argument(help="Race distance: 5k, 10k, 21.1, half, marathon, 1mi, 3000m ...")
    ],
    course: Annotated[
        str | None,
        typer.Option(
            "--course", help="The race course: an activity (id, date, last) or a GPX file."
        ),
    ] = None,
    temp: Annotated[
        float | None,
        typer.Option("--temp", help="Expected air temperature at the race in °C."),
    ] = None,
    on_date: Annotated[
        str | None,
        typer.Option("--date", help="Race day, YYYY-MM-DD (default today): inputs before it."),
    ] = None,
    no_terrain: Annotated[
        bool,
        typer.Option("--no-terrain", help="Do not put the inputs onto flat ground."),
    ] = False,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import predict as pr
    from thresy.analysis import shared
    from thresy.analysis.errors import AnalysisError

    try:
        metres = shared.parse_distance(distance)
        day = c.parse_date(on_date)
    except AnalysisError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    with c.session(json_out) as conn:
        day = day or c.today()
        cost = None
        if course:
            workspace = c.settings().workspace_dir.expanduser()
            cost = pr.course_for(conn, course, workspace)
        result = pr.predict(conn, metres, day=day, course=cost, temp_c=temp, terrain=not no_terrain)
    c.out(result, json_out, lambda: pr.format_text(result))


# efficiency, heat, terrain --------------------------------------------------------------------

MonthsOption = Annotated[
    int, typer.Option("--months", help="Calendar months, the current one last.")
]
TempSourceOption = Annotated[
    str,
    typer.Option(
        "--temp-source",
        help=(
            "summary (Garmin's lowest watch reading, default), records (their median) or"
            " weather (the air, Garmin's activity weather)."
        ),
    ),
]


def _temp_source(value: str, json_out: bool) -> str:
    from thresy.analysis.heat import TEMP_SOURCES

    if value not in TEMP_SOURCES:
        raise fail(
            f"--temp-source takes summary, records or weather, not {value!r}",
            as_json=json_out,
            code=2,
        )
    return value


EFFICIENCY_HELP = c.paragraphs(
    """The efficiency factor (EF) of steady aerobic sessions by month, its trend and the
    latest month against the earlier ones. Runs: grade-adjusted speed (Garmin's, else the
    average) in metres per minute / average heart rate = metres per beat. Rides: normalized
    power (else average power) / average heart rate in W per bpm; rides without power are left
    out. From the activity summaries only.""",
    """Steady aerobic: at least 20 min moving; average heart rate at most 90 % of the LTHR in
    force today (without one: 80 % of the maximum heart rate in force, stored or observed); at
    most 10 % of the time in Garmin's zones 4-5 when the summary has zone times; runs not on a
    treadmill or indoors. The output counts what was left out and why.""",
    """Per month the median EF, heart rate and pace or power. Trend: the Theil-Sen slope of EF
    against the date (the median of the slopes between all pairs of sessions), per month in %
    of the median EF; improving or declining from 0.5 % per month. --heat-adjust first moves
    every EF to the median temperature with the athlete's own heat curve (coach analysis
    heat), so summer does not read as lost fitness.""",
)


@catalog.evaluation(
    "coach analysis efficiency [--sport S] [--months N] [--heat-adjust]",
    question=(
        "Is the athlete getting fitter: how has the efficiency factor (speed or power per"
        " heartbeat) of steady aerobic sessions developed by month?"
    ),
    group="fitness",
    sports=("run", "ride"),
    outputs=("months", "ef_median", "trend", "latest_month", "own_history", "filter"),
    doc="docs/analysis/fitness.md#efficiency",
)
@app.command("efficiency", help=EFFICIENCY_HELP)
def efficiency_cmd(
    sport: SportArg = None,
    months: MonthsOption = 12,
    heat_adjust: Annotated[
        bool, typer.Option("--heat-adjust", help="Move EF to a common temperature first.")
    ] = False,
    temp_source: TempSourceOption = "summary",
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import efficiency as ef

    family = _family(sport, ef.SPORTS, "efficiency", json_out)
    source = _temp_source(temp_source, json_out)
    with c.session(json_out) as conn:
        result = ef.efficiency(
            conn, family, today=c.today(), months=months, heat_adjust=heat_adjust,
            temp_source=source,
        )  # fmt: skip
    c.out(result, json_out, lambda: ef.format_text(result))


HEAT_HELP = c.paragraphs(
    """The athlete's own heat curve: the efficiency factor of steady aerobic sessions (as in
    coach analysis efficiency) in bins of 5 °C, with the number of sessions, the median EF and
    heart rate, and the pace (rides: power) at the athlete's common heart rate per bin. Against
    the best bin (the highest median EF among bins with at least 3 sessions) each bin's
    difference in %, and from the best bin up the slope in % EF per °C (Theil-Sen).""",
    """Temperature from the watch: --temp-source summary (default) takes Garmin's lowest
    reading of the session, records the median of the per-second readings. A watch on the
    wrist is warmed by the skin and reads above the air, by several degrees, most in the cold:
    the lowest reading is closest to the air. Compare the bins with each other, not with a
    weather report.""",
    """When the watch recorded no temperature at all, the air temperature of Garmin's activity
    weather (a station near the start) is used instead, and the output says so; --temp-source
    weather asks for it always. Watch and air degrees are never mixed in one curve.""",
)


@catalog.evaluation(
    "coach analysis heat [--sport S] [--months N] [--temp-source summary|records|weather]",
    question=(
        "How much does warm weather cost the athlete: pace (or power) at the same heart rate in"
        " bins of temperature?"
    ),
    group="fitness",
    sports=("run", "ride"),
    outputs=("bins", "ef_median", "pace_at_hr_s_per_km", "best_bin", "warm_slope"),
    doc="docs/analysis/fitness.md#heat",
)
@app.command("heat", help=HEAT_HELP)
def heat_cmd(
    sport: SportArg = None,
    months: MonthsOption = 24,
    temp_source: TempSourceOption = "summary",
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import heat as ht

    family = _family(sport, ("run", "ride"), "heat", json_out)
    source = _temp_source(temp_source, json_out)
    with c.session(json_out) as conn:
        result = ht.heat(conn, family, today=c.today(), months=months, temp_source=source)
    c.out(result, json_out, lambda: ht.format_text(result))


TERRAIN_HELP = c.paragraphs(
    """The athlete's own pace against gradient (a personal grade-adjusted pace) from the
    per-second records of recent runs, read one run at a time: the newest runs with records of
    the last --months, at most --limit, treadmill and indoor runs left out.""",
    """Each run is cut into 100 m pieces (altitude smoothed as in grades). A piece counts when it
    starts after the first 10 minutes, has no stop or pause, a speed between 1.5 and 7 m/s, a
    gradient within ±16 % and a mean heart rate inside --hr LO-HI (default 70-80 % of the
    maximum heart rate in force): at about the same heart rate the effort is about the same.
    Pieces go into gradient classes 2 % wide centred on 0, ±2, ±4 ... (0 is -1 to +1 %); per
    class the median pace and heart rate, the pace against the class 0 (own x) and the
    published energy cost against the flat (Minetti et al. 2002, J Appl Physiol 93:1039-1046),
    and the difference. Classes need 5 pieces for a ratio.""",
)


@catalog.evaluation(
    "coach analysis terrain [--months N] [--limit N] [--hr LO-HI]",
    question=(
        "How much do uphills and downhills slow or speed up this athlete at the same heart"
        " rate, against the published grade-adjusted pace model?"
    ),
    group="fitness",
    sports=("run",),
    outputs=("classes", "own_relative", "minetti_relative", "own_vs_minetti_pct", "hr_band"),
    doc="docs/analysis/fitness.md#terrain",
)
@app.command("terrain", help=TERRAIN_HELP)
def terrain_cmd(
    months: MonthsOption = 3,
    limit: Annotated[int, typer.Option("--limit", help="At most this many runs.")] = 30,
    hr: Annotated[
        str | None,
        typer.Option("--hr", help="Heart-rate band LO-HI, e.g. 135-150.", show_default=False),
    ] = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import terrain as tr
    from thresy.analysis import thresholds as th

    band = None
    if hr:
        try:
            lo, hi = (float(x) for x in hr.split("-"))
            band = (lo, hi)
        except ValueError as exc:
            raise fail("--hr must look like 135-150", as_json=json_out, code=2) from exc
        if not 0 < lo < hi:
            raise fail("--hr must look like 135-150", as_json=json_out, code=2)
    if limit < 1:
        raise fail("--limit must be at least 1", as_json=json_out, code=2)
    with c.session(json_out) as conn:
        today = c.today()
        basis = None
        if band is None:
            max_hr = th.resolve(conn, "max_hr", today, "run")
            if max_hr is None:
                raise fail(
                    "no maximum heart rate in force or observed: give --hr LO-HI",
                    as_json=json_out,
                    code=2,
                )
            lo_share, hi_share = tr.DEFAULT_HR_BAND
            band = (round(max_hr.value * lo_share), round(max_hr.value * hi_share))
            basis = {"max_hr": max_hr.value, "source": max_hr.source}
        result = tr.own_curve(conn, today=today, months=months, limit=limit, hr_band=band)
        result["hr_band"]["basis"] = basis
    c.out(result, json_out, lambda: tr.format_text(result))


# fitness ---------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis fitness [--sport S] [--months N]",
    question=(
        "How have the fitness markers developed month by month: Garmin's VO2max, the efficiency"
        " of steady sessions, the best efforts, and Garmin's endurance and hill score?"
    ),
    group="fitness",
    sports=("run", "ride"),
    outputs=(
        "months",
        "vo2max",
        "ef_trend",
        "bests",
        "own_history",
        "vo2max_precise",
        "endurance_score",
        "hill_score",
    ),
    doc="docs/analysis/fitness.md#fitness",
)
@app.command("fitness")
def fitness_cmd(
    sport: SportArg = None, months: MonthsOption = 12, json_out: JsonOption = False
) -> None:
    """Fitness markers by month: Garmin's VO2max, the EF of steady sessions, the best efforts.

    Per calendar month: Garmin's VO2max estimate (median and the newest value of the month,
    from the activities), the median efficiency factor of steady aerobic sessions (as coach
    analysis efficiency) and the month's best of Garmin's summary bests (runs: 1 km, 5 km,
    10 km, half; rides: best power over 1, 5, 20, 60 min). Then the VO2max of the first and the
    newest month with its rank among all values, and the EF trend. A month without a hard effort
    has a slow best, so the bests get no trend: read the best months. Next to them, where
    Garmin has them: its daily VO2max with one decimal, endurance score and (runs) hill score,
    the newest of each month (Garmin's own estimates).
    """
    from thresy.analysis import fitness_trend as ft

    family = _family(sport, ft.SPORTS, "fitness", json_out)
    with c.session(json_out) as conn:
        result = ft.fitness(conn, family, today=c.today(), months=months)
    c.out(result, json_out, lambda: ft.format_text(result))


# garmin-status ---------------------------------------------------------------------------------

GARMIN_STATUS_HELP = c.paragraphs(
    """Garmin's own numbers, each with its date: training status, acute and chronic load
    (ACWR), load balance, training readiness, VO2max, endurance and hill score, race
    predictions, lactate threshold and FTP. The newest value on or before --date, the value
    --days before for the change, and over the window the days per training status and the
    range of the readiness score.""",
    """Every line is Garmin's own estimate from Garmin's own models: thresy shows it as Garmin
    computed it and never mixes it into its own evaluations. Sections Garmin has nothing for are
    named at the end.""",
)


@catalog.evaluation(
    "coach analysis garmin-status [--days N] [--date D]",
    question=(
        "What do Garmin's own models say now: training status, load and ACWR, load balance,"
        " readiness, VO2max, race predictions, lactate threshold and FTP, and how did they move?"
    ),
    group="fitness",
    sports="all",
    outputs=(
        "training_status",
        "load",
        "load_balance",
        "readiness",
        "vo2max",
        "scores",
        "race_predictions",
        "thresholds",
        "missing",
    ),
    doc="docs/analysis/fitness.md#garmin-status",
)
@app.command("garmin-status", help=GARMIN_STATUS_HELP)
def garmin_status_cmd(
    days: Annotated[
        int, typer.Option("--days", help="Window in days, up to --date, for the changes.")
    ] = 28,
    on: Annotated[
        str | None, typer.Option("--date", help="The day YYYY-MM-DD (default: today).")
    ] = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import garmin_status as gs

    if days < 1:
        raise fail("--days must be at least 1", as_json=json_out, code=2)
    with c.session(json_out) as conn:
        day = c.parse_date(on) or c.today()
        result = gs.garmin_status(conn, day, days=days)
    c.out(result, json_out, lambda: gs.format_text(result))


# thresholds-estimate ---------------------------------------------------------------------------

THRESHOLDS_ESTIMATE_HELP = c.paragraphs(
    """Suggested thresholds from the data, each with its evidence, the value in force and the
    command that would store it (coach athlete thresholds set ... --source estimate). Nothing is
    stored: the coach or the athlete decides.""",
    """Runs, from races (races done with a linked run, runs Garmin marks as a race, and
    --activity ID for a time trial) of the last --days. LTHR: the mean heart rate of the last
    20 min of an effort of 30 to 60 min (Friel); without one, the mean from minute 10 of a race
    of 60 to 100 min, a lower estimate (lower confidence); the median over the efforts, those
    with an unreliable heart rate left out. Threshold pace: the newest maximal effort of 20 to
    100 min (these races and the bests predict keeps as maximal) on flat ground, carried to one
    hour with Riegel's 1.06, so it follows current form; the fastest of the window is shown as
    context; trail and hilly courses give none.""",
    """Rides: FTP = 95 % of the best 20-min power (Coggan). Swims: CSS = (T400 - T200) / 2 per
    100 m from the fastest continuous freestyle 200 m and 400 m in the pool.""",
)


@catalog.evaluation(
    "coach analysis thresholds-estimate [--sport S] [--days N] [--activity ID ...]",
    question=(
        "What do the athlete's recent races and bests say the thresholds (LTHR, threshold pace,"
        " FTP, CSS) should be, against the values stored?"
    ),
    group="fitness",
    sports=("run", "ride", "swim"),
    outputs=("suggestions", "value", "method", "confidence", "current", "command", "evidence"),
    doc="docs/analysis/fitness.md#thresholds-estimate",
)
@app.command("thresholds-estimate", help=THRESHOLDS_ESTIMATE_HELP)
def thresholds_estimate_cmd(
    sport: Annotated[
        str | None,
        typer.Option("--sport", help="run, ride or swim (default: all).", show_default=False),
    ] = None,
    days: Annotated[int, typer.Option("--days", help="Window in days, up to today.")] = 365,
    activity: Annotated[
        list[int] | None,
        typer.Option("--activity", help="Also read this run (a time trial); repeatable."),
    ] = None,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import thresholds_estimate as te

    family = None
    if sport is not None:
        family = _family(sport, te.SPORTS, "thresholds-estimate", json_out)
    if days < 1:
        raise fail("--days must be at least 1", as_json=json_out, code=2)
    with c.session(json_out) as conn:
        result = te.estimate(
            conn, today=c.today(), sport=family, days=days, given=list(activity or [])
        )
    c.out(result, json_out, lambda: te.format_text(result))


# race-review ------------------------------------------------------------------------------------

RACE_REVIEW_HELP = c.paragraphs(
    """A race looked at afterwards. RACE is the race date (the race in coach races on that day
    and its run; without a linked run the run Garmin marks as a race, else the longest run) or
    an activity id. The time is the official one where coach races result has it, else the
    watch's.""",
    """Pacing: 1 km splits against even pace and against even effort (the time spread by
    distance times the Minetti cost factor of each split's terrain), the pace each split implies
    on the flat and the halves on the flat (more than 2 % slower in the second half: a positive
    split). Heart rate: checked first, then average and maximum against the LTHR and maximum in
    force, the last 20 minutes and the drift. Prediction: coach analysis predict as it would
    have answered the day before (inputs up to then), with this course and the watch's lowest
    temperature, against the result. Earlier races within 10 % of the distance with their
    course cost and flat pace. Recovery: the nights after the race until overnight HRV was back
    in Garmin's balanced range.""",
)


@catalog.evaluation(
    "coach analysis race-review RACE_DATE|ACTIVITY",
    question=(
        "How did the race go: pacing against even effort on this course, heart rate, the result"
        " against a prediction from before, earlier races, and how long recovery took?"
    ),
    group="fitness",
    sports=("run",),
    outputs=(
        "pacing",
        "vs_even_effort_s",
        "heart_rate",
        "prediction",
        "result_vs_prediction_s",
        "comparable",
        "own_history",
        "recovery",
    ),
    doc="docs/analysis/fitness.md#race-review",
)
@app.command("race-review", help=RACE_REVIEW_HELP)
def race_review_cmd(
    race: Annotated[str, typer.Argument(help="Race date YYYY-MM-DD or activity id.")],
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import race_review as rr

    with c.session(json_out) as conn:
        result = rr.review(conn, race, today=c.today(), workspace=c.settings().workspace_dir)
    c.out(result, json_out, lambda: rr.format_text(result))
