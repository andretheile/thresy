"""Pace against gradient: the published energy cost of running on slopes (Minetti et al. 2002),
the cost of a whole course, and the athlete's own curve from the records of recent runs.

**Energy cost on a slope.** Minetti AE, Moia C, Roi GS, Susta D, Ferretti G (2002), "Energy cost
of walking and running at extreme uphill and downhill slopes", J Appl Physiol 93:1039-1046,
fitted the metabolic cost of running per kg and metre to the gradient i (a fraction, measured
from -0.45 to +0.45)::

    C(i) = 155.4 i^5 - 30.4 i^4 - 43.3 i^3 + 46.3 i^2 + 19.5 i + 3.6   (J / kg / m)

At the same rate of energy use, pace scales with the cost: a stretch at gradient i takes
C(i) / C(0) times as long as on the flat (:func:`relative_cost`). The cost is lowest near -20 %
(about half the flat cost) and rises again below that, where braking costs more than gravity
gives. It was measured on a treadmill at moderate speeds; runners rarely gain on long or steep
downhills as much as it credits, so read it as a model, not a measurement.

**Cost of a course** (:func:`course_cost`): the course cut into pieces of 100 m
(:func:`thresy.analysis.grades.cut`, altitude smoothed as in ``grades``), the factor
``sum(length * C(grade)) / (length * C(0))``: 1.00 is as costly as the flat, 1.03 means 3 %
more time at the same effort. Ups and downs do not cancel: C is curved, so a rolling course
costs more than a flat one even when it ends where it started.

**The athlete's own curve** (:func:`own_curve`): from the records of recent runs (one activity
at a time, newest first, up to ``limit``), every 100 m piece (the same cut) with its gradient,
timer time and mean heart rate. A piece counts when it starts after the first
:data:`WARMUP_S` seconds (heart rate still rising), has no stop or pause in it, a speed between
:data:`MIN_SPEED_MPS` and :data:`MAX_SPEED_MPS`, a gradient within ±:data:`GRADE_LIMIT_PCT` and
a mean heart rate inside the band. Within one heart-rate band the effort is about the same, so
the pace per gradient class is the athlete's own grade-adjusted pace. Pieces go into classes
:data:`CLASS_PCT` wide centred on 0, ±2, ±4 … (the class 0 is -1 to +1 %, as in ``grades``);
per class the median pace and heart rate and the number of pieces, the pace relative to the
class 0 (``own_relative``) and Minetti's relative cost at the class centre
(``minetti_relative``). Heart rate lags the effort by 20-30 s, about one piece, so the pieces
right after a change of gradient are read at the heart rate of the one before; the medians
over many pieces make this small.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np

from thresy.analysis import fmt, periods
from thresy.analysis.errors import AnalysisError

MINETTI = (155.4, -30.4, -43.3, 46.3, 19.5, 3.6)
"""Coefficients of i^5 … i^0 of the energy cost of running in J/kg/m (Minetti et al. 2002)."""
MINETTI_LIMIT = 0.45
"""The model holds for gradients from -45 % to +45 %; steeper ones are clipped to it."""
FLAT_COST = MINETTI[-1]
PIECE_M = 100.0
"""Length of the pieces a course is cut into for its cost and for the own curve."""

# The own curve
WARMUP_S = 600.0
"""Pieces starting in the first 10 minutes of timer time are left out (heart rate still
rising)."""
MIN_SPEED_MPS = 1.5
MAX_SPEED_MPS = 7.0
GRADE_LIMIT_PCT = 16.0
CLASS_PCT = 2.0
MIN_CLASS_PIECES = 5
"""A class with fewer pieces is listed but has no relative pace."""
DEFAULT_HR_BAND = (0.70, 0.80)
"""Without ``--hr``: 70-80 % of the maximum heart rate in force, an easy aerobic band."""
MAX_STOP_S = 2.0
"""A piece with more stopped time than this is left out."""
INDOOR_TYPES = ("treadmill_running", "indoor_running", "virtual_run")
"""Run types without real gradients (a treadmill's incline is not recorded)."""


def minetti_cost(grade: float | np.ndarray) -> float | np.ndarray:
    """Energy cost of running in J/kg/m at ``grade`` (a fraction: 0.05 for 5 %)."""
    i = np.clip(np.asarray(grade, dtype="float64"), -MINETTI_LIMIT, MINETTI_LIMIT)
    value = np.polyval(MINETTI, i)
    return float(value) if np.ndim(value) == 0 else value


def relative_cost(grade_pct: float | np.ndarray) -> float | np.ndarray:
    """Minetti's cost at ``grade_pct`` (in %) relative to the flat: the time factor at the same
    effort."""
    return minetti_cost(np.asarray(grade_pct, dtype="float64") / 100) / FLAT_COST


def course_cost(
    dist: np.ndarray,
    alt: np.ndarray,
    *,
    from_m: float | None = None,
    to_m: float | None = None,
    bin_m: float = PIECE_M,
) -> dict[str, Any]:
    """The cost factor of a course (see the module docstring), with its length, ascent and
    descent over the pieces."""
    from thresy.analysis.grades import cut

    p = cut(dist, alt, bin_m=bin_m, from_m=from_m, to_m=to_m)
    length = p.length_m
    grade = p.change_m / length
    cost = minetti_cost(grade)
    change = p.change_m
    return {
        "cost_factor": round(float((length * cost).sum() / (length.sum() * FLAT_COST)), 4),
        "length_km": round(float(length.sum()) / 1000, 2),
        "ascent_m": round(float(change[change > 0].sum())),
        "descent_m": round(float(-change[change < 0].sum())),
        "pieces": len(p),
    }


def activity_cost(
    conn: Any, activity_id: int, *, from_m: float | None = None, to_m: float | None = None
) -> dict[str, Any] | None:
    """:func:`course_cost` of an activity (or a stretch of it) from its records; ``None`` without
    records, altitude or distance."""
    from thresy.analysis.data import load_records, smooth_altitude

    df = load_records(conn, activity_id, ["dist", "alt", "speed"])
    if df.empty:
        return None
    alt = smooth_altitude(df)
    if np.isnan(alt).all():
        return None
    try:
        return course_cost(df["dist"].to_numpy(dtype="float64"), alt, from_m=from_m, to_m=to_m)
    except AnalysisError:
        return None


# The own curve ----------------------------------------------------------------------------------


def class_of(grade_pct: np.ndarray) -> np.ndarray:
    """The class centre (0, ±2, ±4 …) of each gradient; +1 % belongs to the class above, -1 % to
    the one below, as in ``grades``."""
    g = np.asarray(grade_pct, dtype="float64")
    return np.sign(g) * np.floor(np.abs(g) / CLASS_PCT + 0.5) * CLASS_PCT + 0.0


def pieces(df: Any) -> dict[str, np.ndarray]:
    """Every :data:`PIECE_M` piece of a prepared record frame: gradient (%), speed (m/s), mean
    heart rate, timer time at its start and stopped time in it. Empty arrays when the activity
    has no altitude or is too short."""
    from thresy.analysis.data import first_reach, smooth_altitude
    from thresy.analysis.grades import cut

    empty = {k: np.array([]) for k in ("grade_pct", "speed", "hr", "start_s", "stop_s")}
    if df is None or len(df) < 2 or "dist" not in df:
        return empty
    alt = smooth_altitude(df)
    dist = df["dist"].to_numpy(dtype="float64")
    if np.isnan(alt).all() or dist[-1] - dist[0] < PIECE_M:
        return empty
    try:
        p = cut(dist, alt, bin_m=PIECE_M)
    except AnalysisError:
        return empty
    timer = df["timer"].to_numpy(dtype="float64")
    hr = df["hr"].to_numpy(dtype="float64") if "hr" in df else np.full(len(df), np.nan)
    stopped = np.r_[0.0, np.cumsum(df["stop_s"].to_numpy(dtype="float64"))[:-1]]
    paused = df["paused"].to_numpy(dtype=bool)
    edges = p.edges_m
    t_edge = np.array([first_reach(dist, timer, e) for e in edges])
    s_edge = np.array([first_reach(dist, stopped, e) for e in edges])
    idx = np.searchsorted(dist, edges, side="left")
    idx = np.clip(idx, 0, len(dist) - 1)
    hr_mean = np.full(len(edges) - 1, np.nan)
    pause_in = np.zeros(len(edges) - 1, dtype=bool)
    for k in range(len(edges) - 1):
        a, b = idx[k], max(idx[k + 1], idx[k] + 1)
        part = hr[a:b]
        part = part[~np.isnan(part)]
        if part.size:
            hr_mean[k] = part.mean()
        pause_in[k] = bool(paused[a + 1 : b + 1].any())
    seconds = np.diff(t_edge)
    with np.errstate(divide="ignore", invalid="ignore"):
        speed = p.length_m / seconds
    stop = np.diff(s_edge)
    stop[pause_in] = np.inf
    return {
        "grade_pct": p.change_m / p.length_m * 100,
        "speed": speed,
        "hr": hr_mean,
        "start_s": t_edge[:-1],
        "stop_s": stop,
    }


def keep(piece: dict[str, np.ndarray], hr_band: tuple[float, float]) -> np.ndarray:
    """Which pieces count for the own curve (see the module docstring)."""
    lo, hi = hr_band
    with np.errstate(invalid="ignore"):
        return (
            (piece["start_s"] >= WARMUP_S)
            & (piece["stop_s"] <= MAX_STOP_S)
            & (piece["speed"] >= MIN_SPEED_MPS)
            & (piece["speed"] <= MAX_SPEED_MPS)
            & (np.abs(piece["grade_pct"]) <= GRADE_LIMIT_PCT + CLASS_PCT / 2)
            & (piece["hr"] >= lo)
            & (piece["hr"] <= hi)
        )


def curve(
    grades: np.ndarray, speeds: np.ndarray, hrs: np.ndarray, activities: np.ndarray
) -> list[dict[str, Any]]:
    """Per class: pieces, activities, median pace and heart rate, own and Minetti's relative
    pace (see the module docstring)."""
    classes = class_of(grades) if len(grades) else np.array([])
    rows = []
    flat_pace = None
    centres = np.arange(-GRADE_LIMIT_PCT, GRADE_LIMIT_PCT + 1e-9, CLASS_PCT)
    for centre in centres:
        sel = classes == centre
        n = int(sel.sum())
        pace = float(np.median(1000 / speeds[sel])) if n else None
        row = {
            "grade_pct": float(centre),
            "from_pct": float(centre - CLASS_PCT / 2),
            "to_pct": float(centre + CLASS_PCT / 2),
            "pieces": n,
            "activities": len(set(activities[sel].tolist())) if n else 0,
            "pace_s_per_km": fmt.rounded(pace),
            "avg_hr": fmt.rounded(float(np.median(hrs[sel]))) if n else None,
            "minetti_relative": round(float(relative_cost(centre)), 3),
        }
        if centre == 0 and n >= MIN_CLASS_PIECES:
            flat_pace = pace
        rows.append(row)
    for row in rows:
        ok = flat_pace and row["pace_s_per_km"] and row["pieces"] >= MIN_CLASS_PIECES
        row["own_relative"] = round(row["pace_s_per_km"] / flat_pace, 3) if ok else None
        row["own_vs_minetti_pct"] = (
            round((row["own_relative"] / row["minetti_relative"] - 1) * 100, 1)
            if row["own_relative"]
            else None
        )
    return rows


def _cat(parts: list[np.ndarray]) -> np.ndarray:
    return np.concatenate(parts) if parts else np.array([])


def own_curve(
    conn: Any,
    *,
    today: date,
    months: int,
    limit: int,
    hr_band: tuple[float, float],
) -> dict[str, Any]:
    """The athlete's own pace per gradient class from the recent runs with records, one
    activity at a time (see the module docstring)."""
    from thresy.analysis.data import load_records

    since = periods.months_back(today, months)
    rows = conn.execute(
        """SELECT id, local_date FROM activities
            WHERE sport = 'run' AND has_records AND local_date BETWEEN %s AND %s
              AND NOT (type = ANY(%s))
            ORDER BY start_utc DESC NULLS LAST, id DESC LIMIT %s""",
        (since, today, list(INDOOR_TYPES), limit),
    ).fetchall()
    grades, speeds, hrs, acts = [], [], [], []
    used = 0
    for row in rows:
        df = load_records(conn, row["id"], ["dist", "speed", "hr", "alt"])
        piece = pieces(df)
        del df
        if not len(piece["grade_pct"]):
            continue
        ok = keep(piece, hr_band)
        if ok.any():
            used += 1
            grades.append(piece["grade_pct"][ok])
            speeds.append(piece["speed"][ok])
            hrs.append(piece["hr"][ok])
            acts.append(np.full(int(ok.sum()), row["id"]))
    g, s, h, a = (_cat(x) for x in (grades, speeds, hrs, acts))
    classes = curve(g, s, h, a)
    first = rows[-1]["local_date"] if rows else None
    last = rows[0]["local_date"] if rows else None
    return {
        "from": since,
        "to": today,
        "hr_band": {"low_bpm": hr_band[0], "high_bpm": hr_band[1]},
        "activities_read": len(rows),
        "activities_used": used,
        "first_date": first,
        "last_date": last,
        "pieces": len(g),
        "piece_m": PIECE_M,
        "classes": classes,
        "flat_pace_s_per_km": next(
            (c["pace_s_per_km"] for c in classes if c["grade_pct"] == 0 and c["own_relative"]),
            None,
        ),
        "model": "Minetti et al. 2002",
    }


def format_text(result: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    band = result["hr_band"]
    lines = [
        f"pace against gradient: {result['pieces']} pieces of {result['piece_m']:g} m from "
        f"{result['activities_used']} of {fmt.quantity(result['activities_read'], 'run')}"
        " with records "
        f"({result['from']} to {result['to']}), heart rate {band['low_bpm']:.0f}-"
        f"{band['high_bpm']:.0f}",
    ]
    if not result["flat_pace_s_per_km"]:
        lines.append(
            f"too few flat pieces (needs {MIN_CLASS_PIECES} in -1..+1 %) to compare: widen --hr"
            " or --months"
        )
    shown = [c for c in result["classes"] if c["pieces"]]
    if shown:
        lines.append(
            fmt.table(
                [
                    {
                        "g": f"{c['grade_pct']:+.0f}%" if c["grade_pct"] else "0%",
                        "n": c["pieces"],
                        "pace": fmt.pace(c["pace_s_per_km"]),
                        "hr": fmt.num(c["avg_hr"]),
                        "own": fmt.num(c["own_relative"], 2),
                        "min": fmt.num(c["minetti_relative"], 2),
                        "d": "-"
                        if c["own_vs_minetti_pct"] is None
                        else f"{c['own_vs_minetti_pct']:+.0f}%",
                    }
                    for c in shown
                ],
                [
                    ("g", "grade"),
                    ("n", "n"),
                    ("pace", "pace"),
                    ("hr", "HR"),
                    ("own", "own x"),
                    ("min", "Minetti x"),
                    ("d", "own vs model"),
                ],
            )
        )
        lines.append(
            "own x = pace / pace on the flat at the same heart rate; Minetti x = the published"
            " cost / the flat cost (Minetti et al. 2002); own vs model > 0: slower than the model"
        )
    return "\n".join(lines)
