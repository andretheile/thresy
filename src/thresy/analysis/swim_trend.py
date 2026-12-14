"""Swim technique and pace over months, from steady sets of one stroke.

**Steady sets** (:func:`steady_sets`) from the pool lengths of the window: runs of consecutive
active lengths of the stroke (``freestyle`` by default, and lengths without a stroke with it;
a rest or another stroke ends a run) of at least :data:`MIN_LENGTHS` lengths and
:data:`MIN_METRES` metres, whose length times vary by at most :data:`MAX_CV` (10 %, the
coefficient of variation): swum through at an even pace, not a drill or a set of sprints with
easy lengths between. Per set:

* the pace per 100 m (its time over its distance);
* SWOLF (time plus strokes per length, the mean over its lengths with a stroke count), the
  strokes per length and the distance per stroke (``dps_m``, pool length / strokes);
* the stroke rate in strokes per minute (the file's per length, else strokes / time · 60).

SWOLF and stroke counts depend on the pool length, so the months and the trend use the pool
length with the most sets (``pool_length_m``); sets in other pools are counted in ``pools``.

**By month**: the medians of the month's sets. **Trend**: the Theil-Sen slope of each measure
against the date over all sets (:func:`thresy.analysis.shared.theil_sen`), per month and as a
percent of the median; it needs :data:`MIN_TREND_SETS` sets over at least two months. Pace and
SWOLF are better when lower; a change under :data:`TREND_FLAT_PCT_PER_MONTH` % per month is
``flat``. **Latest**: the newest set against every set of the window
(:mod:`thresy.analysis.own_history`).

Standard library only; the lengths of the window are read with one query.
"""

from __future__ import annotations

from datetime import date
from statistics import mean, pstdev
from typing import Any

from thresy.analysis import fmt, periods, shared
from thresy.analysis.output import speed_fields
from thresy.analysis.own_history import own_history
from thresy.analysis.swim_lengths import (
    FREESTYLE,
    LENGTH_COLUMNS,
    stroke_rate,
    stroke_runs,
    swolf,
)
from thresy.sports import SWIM

MIN_LENGTHS = 4
MIN_METRES = 100.0
MAX_CV = 0.10
MIN_TREND_SETS = 6
TREND_FLAT_PCT_PER_MONTH = 0.5
DAYS_PER_MONTH = 30.44
DEFAULT_DAYS = 365
MEASURES = {
    "pace_s_per_100m": ("lower", "faster", "slower"),
    "swolf": ("lower", "better", "worse"),
    "stroke_rate_rpm": (None, "rising", "falling"),
    "strokes_per_length": ("lower", "fewer", "more"),
}
"""Measure -> (which way is better, word for a falling value, word for a rising one) for the
trend; pace and SWOLF are better lower, the stroke rate is neither."""


def strokes_for(stroke: str) -> tuple[str | None, ...]:
    return (FREESTYLE, None) if stroke == FREESTYLE else (stroke,)


def steady_sets(
    conn: Any, since: date, until: date, stroke: str = FREESTYLE
) -> list[dict[str, Any]]:
    """Every steady set of ``stroke`` in the pool swims of the window (module docstring)."""
    rows = conn.execute(
        f"""SELECT l.activity_id, a.local_date, a.name, a.pool_length_m,
                   {", ".join("l." + c.strip() for c in LENGTH_COLUMNS.split(","))}
              FROM activity_lengths l JOIN activities a ON a.id = l.activity_id
             WHERE a.sport = %s AND a.pool_length_m > 0 AND a.local_date BETWEEN %s AND %s
             ORDER BY a.local_date, a.start_utc, l.activity_id, l.length_no""",
        (SWIM, since, until),
    ).fetchall()
    by_activity: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        by_activity.setdefault(r["activity_id"], []).append(dict(r))
    out = []
    for activity_id, lengths in by_activity.items():
        pool = float(lengths[0]["pool_length_m"])
        for run in stroke_runs(lengths, strokes_for(stroke)):
            times = [float(x["duration_s"]) for x in run]
            metres = pool * len(run)
            if len(run) < MIN_LENGTHS or metres < MIN_METRES:
                continue
            cv = pstdev(times) / mean(times)
            if cv > MAX_CV:
                continue
            swolfs = [s for s in (swolf(x) for x in run) if s is not None]
            counts = [float(x["strokes"]) for x in run if x.get("strokes")]
            rates = [r for r in (stroke_rate(x) for x in run) if r is not None]
            per_length = mean(counts) if counts else None
            total = sum(times)
            out.append(
                {
                    "activity_id": activity_id,
                    "local_date": lengths[0]["local_date"],
                    "name": lengths[0]["name"],
                    "pool_length_m": pool,
                    "first_length": run[0]["length_no"],
                    "lengths": len(run),
                    "distance_m": round(metres, 1),
                    "time_s": round(total, 1),
                    **speed_fields(metres / total, SWIM),
                    "cv": round(cv, 3),
                    "swolf": round(mean(swolfs), 1) if swolfs else None,
                    "strokes_per_length": round(per_length, 1) if per_length else None,
                    "dps_m": round(pool / per_length, 2) if per_length else None,
                    "stroke_rate_rpm": round(mean(rates), 1) if rates else None,
                }
            )
    return out


def trend(sets: list[dict[str, Any]], key: str) -> dict[str, Any]:
    """The Theil-Sen slope of ``key`` against the date (module docstring)."""
    better, falling, rising = MEASURES[key]
    points = [(s["local_date"].toordinal(), s[key]) for s in sets if s.get(key) is not None]
    if len(points) < MIN_TREND_SETS:
        return {"n": len(points), "note": f"needs {MIN_TREND_SETS} sets"}
    days = [d for d, _ in points]
    if max(days) - min(days) < 2 * DAYS_PER_MONTH:
        return {"n": len(points), "note": "needs sets over at least two months"}
    values = [v for _, v in points]
    slope = shared.theil_sen(days, values)
    mid = shared.median(values)
    if slope is None or not mid:
        return {"n": len(points), "note": "no slope"}
    per_month = slope * DAYS_PER_MONTH
    pct = per_month / mid * 100
    word = "flat"
    if pct >= TREND_FLAT_PCT_PER_MONTH:
        word = rising
    elif pct <= -TREND_FLAT_PCT_PER_MONTH:
        word = falling
    return {
        "n": len(points),
        "slope_per_month": round(per_month, 3),
        "slope_pct_per_month": round(pct, 2),
        "direction": word,
        "better": better,
        "method": "Theil-Sen",
    }


def swim_trend(conn: Any, *, since: date, until: date, stroke: str = FREESTYLE) -> dict[str, Any]:
    """``coach analysis swim-trend`` (module docstring)."""
    found = steady_sets(conn, since, until, stroke)
    pools: dict[float, int] = {}
    for s in found:
        pools[s["pool_length_m"]] = pools.get(s["pool_length_m"], 0) + 1
    pool = max(pools, key=lambda p: (pools[p], -p)) if pools else None
    sets = [s for s in found if s["pool_length_m"] == pool]
    months = []
    by_month: dict[str, list[dict[str, Any]]] = {}
    for s in sets:
        by_month.setdefault(periods.month_key(s["local_date"]), []).append(s)
    for month in periods.month_list(since, until):
        items = by_month.get(month, [])
        pace = shared.median(s["pace_s_per_100m"] for s in items)
        months.append(
            {
                "month": month,
                "sets": len(items),
                "distance_m": round(sum(s["distance_m"] for s in items)),
                **speed_fields(100 / pace if pace else None, SWIM),
                "swolf": fmt.rounded(shared.median(s["swolf"] for s in items)),
                "stroke_rate_rpm": fmt.rounded(shared.median(s["stroke_rate_rpm"] for s in items)),
                "strokes_per_length": fmt.rounded(
                    shared.median(s["strokes_per_length"] for s in items)
                ),
            }
        )
    latest = None
    if sets:
        last = sets[-1]
        latest = {
            **last,
            "own_history": {
                "pace_s_per_100m": own_history(
                    last["pace_s_per_100m"],
                    [s["pace_s_per_100m"] for s in sets],
                    better="lower",
                    digits=1,
                ),
                "swolf": own_history(
                    last["swolf"], [s["swolf"] for s in sets], better="lower", digits=1
                ),
            },
        }
    result: dict[str, Any] = {
        "sport": SWIM,
        "stroke": stroke,
        "period": {"from": since, "to": until},
        "pool_length_m": pool,
        "pools": {f"{p:g}": n for p, n in sorted(pools.items())},
        "rules": {"min_lengths": MIN_LENGTHS, "min_m": MIN_METRES, "max_cv": MAX_CV},
        "months": months,
        "trend": {key: trend(sets, key) for key in MEASURES},
        "latest": latest,
        "sets": sets,
    }
    if not sets:
        result["note"] = (
            f"no steady {stroke} sets of {MIN_LENGTHS} lengths or more in the pool swims of the"
            " period (no pool lengths, or no even sets)"
        )
    return result


def format_text(result: dict[str, Any]) -> str:
    p = result["period"]
    lines = [f"{result['stroke']} in steady sets, {p['from']} to {p['to']}"]
    if result.get("note"):
        lines.append(result["note"])
        return "\n".join(lines)
    others = {k: v for k, v in result["pools"].items() if float(k) != result["pool_length_m"]}
    lines[0] += (
        f": {fmt.quantity(len(result['sets']), 'set')} in the {result['pool_length_m']:g} m pool"
    )
    if others:
        lines[0] += " (" + ", ".join(f"{n} in {k} m" for k, n in others.items()) + " left out)"
    lines.append(
        fmt.table(
            [
                {
                    "month": m["month"],
                    "sets": m["sets"],
                    "m": m["distance_m"],
                    "pace": (m.get("speed_text") or "-").removesuffix("/100m"),
                    "swolf": fmt.num(m["swolf"], 1),
                    "spl": fmt.num(m["strokes_per_length"], 1),
                    "rate": fmt.num(m["stroke_rate_rpm"], 0),
                }
                for m in result["months"]
                if m["sets"]
            ],
            [
                ("month", "month"),
                ("sets", "sets"),
                ("m", "m"),
                ("pace", "/100m"),
                ("swolf", "SWOLF"),
                ("spl", "strokes/length"),
                ("rate", "strokes/min"),
            ],
        )
    )
    parts = []
    for key, label in (
        ("pace_s_per_100m", "pace"),
        ("swolf", "SWOLF"),
        ("stroke_rate_rpm", "stroke rate"),
        ("strokes_per_length", "strokes per length"),
    ):
        t = result["trend"][key]
        if "direction" in t:
            parts.append(f"{label} {t['direction']} ({t['slope_pct_per_month']:+.1f} %/month)")
    if parts:
        lines.append("trend: " + ", ".join(parts))
    else:
        note = result["trend"]["pace_s_per_100m"].get("note")
        lines.append(f"trend: {note}")
    last = result["latest"]
    if last:
        h = last["own_history"]["pace_s_per_100m"]
        lines.append(
            f"latest set {last['local_date']}: {last['lengths']} x {last['pool_length_m']:g} m at"
            f" {last.get('speed_text') or '-'}, SWOLF {fmt.num(last['swolf'], 1)};"
            f" pace rank {h['rank']} of {h['n']} sets"
        )
    return "\n".join(lines)
