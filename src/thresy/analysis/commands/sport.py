"""``coach analysis`` commands of the sport group: what only one sport has.

Rides: ``power-curve`` (mean-maximal power, critical power and the FTP estimate),
``ride-climbs`` (VAM, power and W/kg per climb), ``cadence`` (cadence bands and cadence against
power), ``indoor-outdoor`` (power per heartbeat on the trainer and on the road). Swims: ``swim``
(one pool swim length by length, sets, rests and drift), ``swim-trend`` (pace, SWOLF and stroke
rate of steady sets over months), ``css`` (critical swim speed from a test or the bests).
Climbing: ``finger-strength`` (hangboard tests, grip calibration, volume and plan, from
``coach hangboard``). Definitions: docs/analysis/sport.md.

Every command says so and exits 0 when the data it needs is missing (no power, no cadence, no
pool lengths); a bad option exits 2, an activity of another sport too.
"""

from __future__ import annotations

from typing import Annotated, Any

import typer

from thresy import catalog
from thresy.analysis.commands import common as c
from thresy.cli import JsonOption, fail

app = typer.Typer()

RideArg = Annotated[
    str | None,
    typer.Argument(
        metavar="[ACTIVITY]",
        help="Ride id, 'last', or a date YYYY-MM-DD (default: the last ride with records).",
        show_default=False,
    ),
]
SwimArg = Annotated[
    str | None,
    typer.Argument(
        metavar="[ACTIVITY]",
        help="Swim id, 'last', or a date YYYY-MM-DD (default: the last pool swim with lengths).",
        show_default=False,
    ),
]
DaysOption = Annotated[
    int | None,
    typer.Option(
        "--days", help="The period: this many days up to today (or --until).", show_default=False
    ),
]
SinceOption = Annotated[
    str | None,
    typer.Option(
        "--since",
        help="First day of the period, YYYY-MM-DD (instead of --days).",
        show_default=False,
    ),
]
UntilOption = Annotated[
    str | None,
    typer.Option(
        "--until", help="Last day of the period, YYYY-MM-DD (default: today).", show_default=False
    ),
]

NEEDS = {
    "records": "a.has_records",
    "lengths": "EXISTS (SELECT 1 FROM activity_lengths l WHERE l.activity_id = a.id)",
}
WHAT = {"records": "with per-second data", "lengths": "with pool lengths"}


def _select(conn: Any, ref: str | None, sport: str, need: str, json_out: bool) -> Any:
    """One activity of ``sport``: an id (another sport exits with code 2), ``last`` or nothing
    (the newest with the data ``need`` names), or a date (that day's longest). None when there
    is none: the caller says so and exits 0."""
    from thresy.analysis.data import Selected, get_activity, parse_date
    from thresy.analysis.errors import AnalysisError

    text = (ref or "").strip().lower()
    if text and text != "last" and not (len(text) == 10 and text[4] == "-"):
        try:
            activity_id = int(text)
        except ValueError as exc:
            raise AnalysisError(f"not an activity id, date or 'last': {ref!r}") from exc
        activity = get_activity(conn, activity_id)
        if activity is None:
            raise AnalysisError(f"no activity with id {activity_id}")
        if activity.sport != sport:
            raise fail(
                f"activity {activity_id} is a {activity.sport} activity, not a {sport}",
                as_json=json_out,
                code=2,
            )
        return Selected(activity, "id")
    where = ["a.sport = %s", NEEDS[need]]
    params: list[Any] = [sport]
    if text and text != "last":
        day = parse_date(text)
        where.append("a.local_date = %s")
        params.append(day)
        order = "a.distance_m DESC NULLS LAST, a.id"
    else:
        day = None
        order = "a.start_utc DESC NULLS LAST, a.id DESC"
    rows = conn.execute(
        f"SELECT a.id FROM activities a WHERE {' AND '.join(where)} ORDER BY {order}", params
    ).fetchall()
    if not rows:
        return None
    found = [get_activity(conn, r["id"]) for r in (rows if day else rows[:1])]
    if day is None:
        return Selected(found[0], f"last {sport}")
    how = f"longest {sport} on {day}" if len(found) > 1 else f"{sport} on {day}"
    return Selected(found[0], how, found[1:])


def _none(sport: str, need: str, ref: str | None, json_out: bool) -> None:
    where = f" on {ref}" if ref and ref.strip().lower() != "last" else ""
    note = f"no {sport} {WHAT[need]}{where}"
    c.out({"activity": None, "note": note}, json_out, lambda: note)


def _window(
    days: int | None, since: str | None, until: str | None, default_days: int, json_out: bool
) -> tuple[Any, Any]:
    from datetime import timedelta

    try:
        last, n = c.date_window(days, None, since, until, default_days=default_days)
    except ValueError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    return last - timedelta(days=n - 1), last


# power-curve ------------------------------------------------------------------------------------

POWER_CURVE_HELP = c.paragraphs(
    """The rides' mean-maximal power: the best average power held for 5 s, 15 s, 30 s, 1, 2, 5,
    10, 20, 30 and 60 min in the period (default the last 90 days), from the per-second records
    (timer time; a ride without power in its records counts with Garmin's own bests from its
    summary). Each best with its ride, date, indoor or outdoor and W/kg (with a weight stored
    as coach athlete thresholds set weight_kg, else Garmin's nearest weigh-in); the best indoors
    and outdoors apart in JSON.""",
    """FTP estimate: 95 % of the best 20 min (Coggan), never below the best hour (when the best
    60 min reach 95 % of the best 20, the best hour itself). Confidence low when the best 20 min
    look not all-out (short of what the 3-15 min bests predict, a curve flat from 20 to 30 min,
    or an hour that close); without a 20-min best, critical power (Monod & Scherrer, from the
    3-20 min bests), confidence low. The same function as thresholds-estimate --sport ride, with
    the critical power as the alternative, Garmin's own FTP beside it (never mixed in) and the
    command that would store the FTP.""",
    """--compare-last-season: the same dates a year earlier next to each best, with the
    change.""",
)


@catalog.evaluation(
    "coach analysis power-curve [--days N] [--since D] [--until D] [--compare-last-season]",
    question=(
        "What are the athlete's best powers from 5 s to 60 min (indoors and outdoors, W/kg)"
        " against the same period last season, and what FTP and critical power do they give?"
    ),
    group="sport",
    sports=("ride",),
    outputs=(
        "curve",
        "w_per_kg",
        "indoor_best",
        "outdoor_best",
        "last_season",
        "ftp",
        "garmin_ftp",
    ),
    doc="docs/analysis/sport.md#power-curve",
)
@app.command("power-curve", help=POWER_CURVE_HELP)
def power_curve_cmd(
    days: DaysOption = None,
    since: SinceOption = None,
    until: UntilOption = None,
    compare_last_season: Annotated[
        bool,
        typer.Option(
            "--compare-last-season", help="The same dates a year earlier, with the change."
        ),
    ] = False,
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import ride_power as rp

    lo, hi = _window(days, since, until, rp.DEFAULT_DAYS, json_out)
    with c.session(json_out) as conn:
        result = rp.power_curve(
            conn, since=lo, until=hi, today=c.today(), compare_last_season=compare_last_season
        )
    c.out(result, json_out, lambda: rp.format_text(result))


# ride-climbs ------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis ride-climbs [ACTIVITY] [--min-gain M]",
    question=(
        "How did the athlete climb on a ride: VAM, power, W/kg and heart rate on each climb?"
    ),
    group="sport",
    sports=("ride",),
    outputs=("climbs", "vam_m_per_h", "avg_power_w", "w_per_kg", "avg_hr", "weight"),
    doc="docs/analysis/sport.md#ride-climbs",
)
@app.command("ride-climbs")
@c.doc_help
def ride_climbs_cmd(
    ref: RideArg = None,
    min_gain: Annotated[
        float, typer.Option("--min-gain", help="Smallest climb, metres of net gain.")
    ] = 25.0,
    json_out: JsonOption = False,
) -> None:
    """The climbs of one ride (as coach analysis activity finds them: at least --min-gain metres
    at 2 % or steeper) with distance, gain, grade, time, km/h, VAM (metres climbed per hour),
    average power, W/kg (a stored weight_kg, else a Garmin weigh-in), share of the FTP in
    force, heart rate and cadence. Without altitude there are no climbs; without power, VAM and
    heart rate only."""
    from thresy.analysis import ride_climbs as rc
    from thresy.analysis.data import load_records

    if min_gain <= 0:
        raise fail("--min-gain must be positive", as_json=json_out, code=2)
    with c.session(json_out) as conn:
        sel = _select(conn, ref, "ride", "records", json_out)
        if sel is None:
            return _none("ride", "records", ref, json_out)
        df = load_records(conn, sel.activity.id, ["dist", "speed", "hr", "power", "alt", "cad_rpm"])
        result = rc.ride_climbs(conn, sel.activity, df, min_gain_m=min_gain)
        result["selected"] = sel.how
        if not sel.activity.has_records:
            result["note"] = "no per-second data (no FIT file): no climbs"
    c.out(result, json_out, lambda: rc.format_text(result, c.selected_line(sel)))


# cadence --------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis cadence [ACTIVITY] [--days N] [--since D] [--until D]",
    question=(
        "What cadence does the athlete ride at: time in rpm bands, coasting, and cadence at each"
        " power zone, for one ride or a period?"
    ),
    group="sport",
    sports=("ride",),
    outputs=("bands", "by_power", "avg_cadence_rpm", "coasting_share", "ride_list"),
    doc="docs/analysis/sport.md#cadence",
)
@app.command("cadence")
@c.doc_help
def cadence_cmd(
    ref: RideArg = None,
    days: DaysOption = None,
    since: SinceOption = None,
    until: UntilOption = None,
    json_out: JsonOption = False,
) -> None:
    """Pedalling cadence of one ride (ACTIVITY), or of every ride of a period (--days, or
    --since and --until); without either, the last ride. The pedalling time in bands of 10 rpm
    (below 60 to 110 and more) with the mean, the coasting time (moving without cadence), and
    the mean cadence in each power zone of the FTP in force (Coggan), else in 50 W bands. From
    the records, timer time; rides without a cadence sensor are left out."""
    from thresy.analysis import ride_cadence as rcad

    window = days is not None or since is not None or until is not None
    if window and ref is not None:
        raise fail("give an activity or a period (--days, --since/--until), not both",
                   as_json=json_out, code=2)  # fmt: skip
    with c.session(json_out) as conn:
        if window:
            lo, hi = _window(days, since, until, rcad.DEFAULT_DAYS, json_out)
            rides = conn.execute(
                """SELECT id, local_date, name, type FROM activities
                    WHERE sport = 'ride' AND has_records AND local_date BETWEEN %s AND %s
                    ORDER BY local_date, start_utc, id""",
                (lo, hi),
            ).fetchall()
            result = rcad.cadence(conn, [dict(r) for r in rides], ftp_day=hi, since=lo, until=hi)
            header = f"ride cadence {lo} to {hi}: {c.quantity(len(rides), 'ride')} with records"
        else:
            sel = _select(conn, ref, "ride", "records", json_out)
            if sel is None:
                return _none("ride", "records", ref, json_out)
            a = sel.activity
            ride = {"id": a.id, "local_date": a.local_date, "name": a.name, "type": a.type}
            day = a.local_date
            result = rcad.cadence(conn, [ride], ftp_day=day, since=day, until=day)
            result["activity"] = a.as_dict()
            result["selected"] = sel.how
            if not a.has_records:
                result["note"] = "no per-second data (no FIT file): no cadence"
            header = c.selected_line(sel)
    c.out(result, json_out, lambda: rcad.format_text(result, header))


# indoor-outdoor ---------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis indoor-outdoor [--days N] [--since D] [--until D]",
    question=(
        "Does the athlete get as much power per heartbeat on the trainer as on the road, from"
        " steady rides?"
    ),
    group="sport",
    sports=("ride",),
    outputs=("indoor", "outdoor", "ef_median", "indoor_vs_outdoor_pct", "few"),
    doc="docs/analysis/sport.md#indoor-outdoor",
)
@app.command("indoor-outdoor")
@c.doc_help
def indoor_outdoor_cmd(
    days: DaysOption = None,
    since: SinceOption = None,
    until: UntilOption = None,
    json_out: JsonOption = False,
) -> None:
    """Power per heartbeat (W per bpm: normalized power, else average power, over the average
    heart rate) of steady rides indoors against outdoors, with the number of rides, the median
    and its 10-90 % range, and the median power and heart rate of each side. Steady as in
    coach analysis efficiency (20 min or more, heart rate under the cap, little time in zones 4
    and 5); indoor = an indoor or virtual ride type, or a ride without GPS. Default: the last
    365 days."""
    from thresy.analysis import ride_indoor as ri

    lo, hi = _window(days, since, until, ri.DEFAULT_DAYS, json_out)
    with c.session(json_out) as conn:
        result = ri.indoor_outdoor(conn, lo, hi)
    c.out(result, json_out, lambda: ri.format_text(result))


# swim -----------------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis swim [ACTIVITY]",
    question=(
        "How did one pool swim go length by length: pace per 100 m, strokes, SWOLF, stroke, the"
        " sets and rests, and did pace and SWOLF drift?"
    ),
    group="sport",
    sports=("swim",),
    outputs=("lengths", "sets", "totals", "drift", "swolf", "pace_s_per_100m"),
    doc="docs/analysis/sport.md#swim",
)
@app.command("swim")
@c.doc_help
def swim_cmd(ref: SwimArg = None, json_out: JsonOption = False) -> None:
    """One pool swim from its lengths: per length the stroke, time, pace per 100 m, strokes,
    SWOLF (time + strokes) and stroke rate; the sets (consecutive lengths between rests) with
    their distance, pace, stroke, SWOLF and the rest after them; totals by stroke; and the drift
    of pace and SWOLF from the first to the second half of the main stroke's lengths. An open
    water swim has no lengths: coach analysis activity covers it."""
    from thresy.analysis import swim_lengths as sl
    from thresy.analysis.session_common import activity_extras

    with c.session(json_out) as conn:
        sel = _select(conn, ref, "swim", "lengths", json_out)
        if sel is None:
            return _none("swim", "lengths", ref, json_out)
        lengths = sl.load_lengths(conn, sel.activity.id)
        result = sl.analyze(sel.activity, activity_extras(conn, sel.activity.id), lengths)
        result["selected"] = sel.how
    c.out(result, json_out, lambda: sl.format_text(result, c.selected_line(sel)))


# swim-trend -----------------------------------------------------------------------------------


@catalog.evaluation(
    "coach analysis swim-trend [--days N] [--stroke S]",
    question=(
        "Is the athlete's swimming getting faster and more efficient: pace per 100 m, SWOLF,"
        " strokes per length and stroke rate of steady sets by month?"
    ),
    group="sport",
    sports=("swim",),
    outputs=("months", "trend", "latest", "sets", "swolf", "stroke_rate_rpm"),
    doc="docs/analysis/sport.md#swim-trend",
)
@app.command("swim-trend")
@c.doc_help
def swim_trend_cmd(
    days: DaysOption = None,
    since: SinceOption = None,
    until: UntilOption = None,
    stroke: Annotated[
        str, typer.Option("--stroke", help="freestyle, backstroke, breaststroke or butterfly.")
    ] = "freestyle",
    json_out: JsonOption = False,
) -> None:
    """Pace per 100 m, SWOLF, strokes per length, distance per stroke and stroke rate of the
    steady sets of one stroke (4 lengths and 100 m or more without a rest, length times within
    10 %) in the pool swims of the period (default 365 days), by month, with the Theil-Sen trend
    of each (6 sets over two months or more) and the latest set against all. The pool length
    with the most sets is used; other pool lengths are counted apart."""
    from thresy.analysis import swim_trend as st

    strokes = ("freestyle", "backstroke", "breaststroke", "butterfly")
    if stroke.strip().lower() not in strokes:
        raise fail(f"--stroke: use one of {', '.join(strokes)}", as_json=json_out, code=2)
    lo, hi = _window(days, since, until, st.DEFAULT_DAYS, json_out)
    with c.session(json_out) as conn:
        result = st.swim_trend(conn, since=lo, until=hi, stroke=stroke.strip().lower())
    c.out(result, json_out, lambda: st.format_text(result))


# css ------------------------------------------------------------------------------------------

CSS_HELP = c.paragraphs(
    """Critical swim speed: CSS = (400 - 200) / (T400 - T200) in m/s, as a pace (T400 - T200) /
    2 per 100 m (Wakayoshi et al. 1992).""",
    """From a test: --t400 and --t200 (times as m:ss or seconds), or --test400 ID and --test200
    ID (the fastest continuous 400 m and 200 m of freestyle in that swim's lengths; one swim may
    hold both); a time and a swim can be mixed. Without a test: the fastest continuous 400 m and
    200 m freestyle in the pool swims of the last --days (default 365), as thresholds-estimate
    --sport swim does.""",
    """Confidence low when the pair does not look like two all-out efforts (the 400 m no more
    than twice the 200 m, or more than 2.4 times; the fastest 200 m inside the fastest 400 m);
    lower for bests from two sessions. Prints the command that would store it; nothing is
    stored.""",
)


@catalog.evaluation(
    "coach analysis css [--test400 ID] [--test200 ID] [--t400 T] [--t200 T] [--days N]",
    question=(
        "What is the athlete's critical swim speed (CSS) from a 400/200 m test or from the best"
        " 400 m and 200 m in the pool?"
    ),
    group="sport",
    sports=("swim",),
    outputs=("css", "value", "css_mps", "confidence", "evidence", "command"),
    doc="docs/analysis/sport.md#css",
)
@app.command("css", help=CSS_HELP)
def css_cmd(
    test400: Annotated[
        int | None,
        typer.Option("--test400", help="The swim with the 400 m test.", show_default=False),
    ] = None,
    test200: Annotated[
        int | None,
        typer.Option("--test200", help="The swim with the 200 m test.", show_default=False),
    ] = None,
    t400: Annotated[
        str | None,
        typer.Option("--t400", help="The 400 m time, m:ss or seconds.", show_default=False),
    ] = None,
    t200: Annotated[
        str | None,
        typer.Option("--t200", help="The 200 m time, m:ss or seconds.", show_default=False),
    ] = None,
    days: Annotated[int, typer.Option("--days", help="Window for the bests, up to today.")] = 365,
    json_out: JsonOption = False,
) -> None:
    from datetime import timedelta

    from thresy.analysis import swim_css as sc
    from thresy.analysis import thresholds_estimate as te
    from thresy.analysis.errors import AnalysisError

    if (test400 is not None and t400 is not None) or (test200 is not None and t200 is not None):
        raise fail("give each distance once: --test400 or --t400, --test200 or --t200",
                   as_json=json_out, code=2)  # fmt: skip
    has400 = test400 is not None or t400 is not None
    has200 = test200 is not None or t200 is not None
    if has400 != has200:
        raise fail("a test needs both: the 400 m and the 200 m", as_json=json_out, code=2)
    if days < 1:
        raise fail("--days must be at least 1", as_json=json_out, code=2)
    try:
        s400 = sc.parse_time(t400) if t400 is not None else None
        s200 = sc.parse_time(t200) if t200 is not None else None
    except AnalysisError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    today = c.today()
    since = today - timedelta(days=days)
    with c.session(json_out) as conn:
        from thresy.analysis.data import get_activity

        for activity_id in {test400, test200} - {None}:
            activity = get_activity(conn, activity_id)
            if activity is not None and activity.sport != "swim":
                raise fail(
                    f"activity {activity_id} is a {activity.sport} activity, not a swim",
                    as_json=json_out,
                    code=2,
                )
        if has400:
            found = sc.from_tests(
                conn, today=today, test400=test400, test200=test200, t400=s400, t200=s200
            )
        else:
            found = sc.from_bests(conn, since, today)
        suggestion = None
        if found is not None and found.get("pace_s_per_100m") is not None:
            suggestion = te.css_suggestion(conn, since, today, today, found=found)
    result: dict[str, Any] = {
        "source": "test" if has400 else "bests",
        "from": None if has400 else since,
        "to": today,
        "css": suggestion,
    }
    if suggestion is None:
        result["note"] = (found or {}).get(
            "note"
        ) or f"no continuous 200 m and 400 m of freestyle in the pool swims since {since}"
        if found and found.get("evidence"):
            result["evidence"] = found["evidence"]
    c.out(result, json_out, lambda: sc.format_text(result))


# finger-strength ------------------------------------------------------------------------------

FINGER_HELP = c.paragraphs(
    """The athlete's finger strength over time, from coach hangboard test and coach hangboard
    log: every test with its raw result, S20 (the two-arm 10 s maximum on a 20 mm edge, % of
    body weight) and the grade it suggests in --scale (approximate, about +-3 grades); the
    change since the previous and the first test; days since the last test and whether a
    retest is due (after 6 weeks); per grip the model's load factor, the athlete's personal
    factor and the efforts behind it; weekly volume (sessions, sets, hangs, time under tension)
    over --weeks; and the planned hangboard workouts done, skipped, missed and to come.""",
    """--json: {today, scale, weeks, from, tests: [{date, set_id, board, test, grip, hands,
    seconds, added_kg, body_weight_kg, load_pct, s20_pct, grade: {ircra, label, band, s20_pct},
    counts, change_previous_pct, change_first_pct}], latest: {date, test, board, s20_pct, grade,
    grade_sd_ircra, change_previous_pct, change_first_pct, first_date} or null, retest:
    {last_test, days_since, due, due_on, max_age_days}, calibration: [{board, grip, hands,
    prior, personal, efforts, observed, without_test, last}], volume: [{week, sessions, groups,
    sets, hangs, time_under_tension_s, tests}], plan: {planned, done, skipped, missed, to_come,
    workouts}, hangs_logged}. Definitions: docs/analysis/sport.md and docs/hangboard.md.""",
)


@catalog.evaluation(
    "coach analysis finger-strength [--weeks N] [--scale S]",
    question=(
        "How strong are the athlete's fingers and how has it changed: hangboard tests (S20 and"
        " grade), grip calibration, weekly hangboard volume, retest due, plan adherence?"
    ),
    group="sport",
    sports=("climb",),
    outputs=("tests", "latest", "retest", "calibration", "volume", "plan"),
    doc="docs/analysis/sport.md#finger-strength",
)
@app.command("finger-strength", help=FINGER_HELP)
def finger_strength_cmd(
    weeks: Annotated[
        int, typer.Option("--weeks", help="Weeks of volume and plan, up to this week.", min=1)
    ] = 12,
    scale: Annotated[
        str, typer.Option("--scale", help="Grade scale: font, v, french, uiaa or yds.")
    ] = "font",
    json_out: JsonOption = False,
) -> None:
    from thresy.analysis import finger_strength as fs
    from thresy.hangboard import grades

    try:
        scale = grades.check_scale(scale)
    except grades.GradeError as exc:
        raise fail(str(exc), as_json=json_out, code=2) from exc
    with c.session(json_out) as conn:
        result = fs.finger_strength(conn, today=c.today(), weeks=weeks, scale=scale)
    c.out(result, json_out, lambda: fs.format_text(result))
