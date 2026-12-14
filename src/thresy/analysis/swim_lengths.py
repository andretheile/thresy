"""One pool swim length by length, its sets and rests, and continuous efforts in the lengths.

Pool swims are read from ``activity_lengths`` (one row per length from the FIT file: ``active``
or ``idle``, the stroke, the stroke count and the timer time), not from per-second records.

**Per length** (:func:`length_rows`): the time, the pace per 100 m (time / pool length · 100),
the strokes, SWOLF (the length's time in seconds plus its strokes, as Garmin counts it; none
without a stroke count) and the stroke rate in strokes per minute (the file's, else strokes /
time · 60). An ``idle`` length is a rest.

**Sets** (:func:`sets`): consecutive active lengths between rests. A set's stroke is the stroke
of all its lengths, else ``mixed``; its pace is its time over its distance; its rest is the time
of the idle lengths that follow it.

**Drift** (:func:`drift`): the active lengths of the session's main stroke (the one with the
most lengths) in order, split into a first and a second half by count; the median pace and
SWOLF of each half and the change. It needs :data:`DRIFT_MIN_LENGTHS` lengths. Sets of
different intent (an easy warm-up, a hard main set) move it as much as fatigue does, so read it
together with the sets.

**Continuous efforts** (:func:`continuous_bests`): the fastest time over a distance swum without
a rest and in one stroke: consecutive active lengths whose stroke is freestyle or unknown (by
default), a rest or another stroke ends the run; the pool length must divide the distance
(within 0.5 m). The CSS evaluations read the 200 m and 400 m from here.

Standard library only.
"""

from __future__ import annotations

from datetime import date
from statistics import median
from typing import Any

from thresy.analysis import fmt
from thresy.analysis.output import speed_fields
from thresy.sports import SWIM

FREESTYLE = "freestyle"
FREESTYLE_LIKE: tuple[str | None, ...] = (FREESTYLE, None)
"""Strokes that count as freestyle in continuous efforts: unknown strokes are usually
freestyle (older watches record none)."""
DRIFT_MIN_LENGTHS = 4
LENGTH_COLUMNS = (
    "length_no, start_utc, duration_s, elapsed_s, length_type, stroke, strokes, avg_speed_mps,"
    " avg_stroke_rate"
)


def load_lengths(conn: Any, activity_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {LENGTH_COLUMNS} FROM activity_lengths WHERE activity_id = %s ORDER BY length_no",
        (activity_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def is_active(length: dict[str, Any]) -> bool:
    return length.get("length_type") == "active" and bool(length.get("duration_s"))


def pool_length(extras: dict[str, Any], lengths: list[dict[str, Any]]) -> float | None:
    """The pool length in metres: the summary's, else the median of speed · time of the active
    lengths."""
    pool = extras.get("pool_length_m")
    if pool:
        return float(pool)
    guesses = [
        float(x["avg_speed_mps"]) * float(x["duration_s"])
        for x in lengths
        if is_active(x) and x.get("avg_speed_mps")
    ]
    return round(median(guesses), 1) if guesses else None


def pace_100m(seconds: float | None, metres: float | None) -> float | None:
    if not seconds or not metres:
        return None
    return seconds / metres * 100


def swolf(length: dict[str, Any]) -> float | None:
    strokes = length.get("strokes")
    if not is_active(length) or not strokes:
        return None
    return float(length["duration_s"]) + float(strokes)


def stroke_rate(length: dict[str, Any]) -> float | None:
    if not is_active(length):
        return None
    if length.get("avg_stroke_rate"):
        return float(length["avg_stroke_rate"])
    if length.get("strokes"):
        return float(length["strokes"]) / float(length["duration_s"]) * 60
    return None


def _mean(values: list[float | None], digits: int = 1) -> float | None:
    xs = [float(v) for v in values if v is not None]
    return round(sum(xs) / len(xs), digits) if xs else None


def length_rows(lengths: list[dict[str, Any]], pool: float | None) -> list[dict[str, Any]]:
    """Every length as JSON (module docstring); ``set`` is the set number of active lengths."""
    out, set_no, in_set = [], 0, False
    for x in lengths:
        active = is_active(x)
        if active and not in_set:
            set_no += 1
        in_set = active
        seconds = float(x["duration_s"]) if x.get("duration_s") is not None else None
        row: dict[str, Any] = {
            "n": x["length_no"],
            "kind": "active" if active else "rest",
            "set": set_no if active else None,
            "stroke": x.get("stroke") if active else None,
            "time_s": fmt.rounded(seconds),
        }
        if active:
            speed = pool / seconds if pool and seconds else None
            row.update(speed_fields(speed, SWIM))
            row.update(
                strokes=x.get("strokes"),
                swolf=fmt.rounded(swolf(x)),
                stroke_rate_rpm=fmt.rounded(stroke_rate(x)),
            )
        out.append(row)
    return out


def sets(lengths: list[dict[str, Any]], pool: float | None) -> list[dict[str, Any]]:
    """The sets of a swim: consecutive active lengths between rests (module docstring)."""
    groups: list[list[dict[str, Any]]] = []
    rests: list[float] = []
    current: list[dict[str, Any]] = []
    for x in lengths:
        if is_active(x):
            if not current:
                groups.append(current)
                rests.append(0.0)
            current.append(x)
        else:
            if current:
                current = []
            if groups:
                rests[-1] += float(x.get("duration_s") or 0.0)
    out = []
    for n, (group, rest) in enumerate(zip(groups, rests, strict=True), start=1):
        time_s = sum(float(x["duration_s"]) for x in group)
        metres = pool * len(group) if pool else None
        strokes = {x.get("stroke") or "unknown" for x in group}
        out.append(
            {
                "n": n,
                "first_length": group[0]["length_no"],
                "last_length": group[-1]["length_no"],
                "lengths": len(group),
                "distance_m": fmt.rounded(metres),
                "time_s": round(time_s, 1),
                **speed_fields(metres / time_s if metres and time_s else None, SWIM),
                "stroke": strokes.pop() if len(strokes) == 1 else "mixed",
                "avg_swolf": _mean([swolf(x) for x in group]),
                "avg_strokes": _mean([x.get("strokes") for x in group]),
                "stroke_rate_rpm": _mean([stroke_rate(x) for x in group]),
                "rest_after_s": round(rest, 1) if rest else None,
            }
        )
    return out


def main_stroke(lengths: list[dict[str, Any]]) -> str | None:
    counts: dict[str, int] = {}
    for x in lengths:
        if is_active(x):
            key = x.get("stroke") or "unknown"
            counts[key] = counts.get(key, 0) + 1
    if not counts:
        return None
    return max(counts, key=lambda k: (counts[k], k == FREESTYLE))


def drift(lengths: list[dict[str, Any]], pool: float | None) -> dict[str, Any]:
    """Pace and SWOLF of the first against the second half of the main stroke's lengths."""
    stroke = main_stroke(lengths)
    own = [x for x in lengths if is_active(x) and (x.get("stroke") or "unknown") == stroke]
    out: dict[str, Any] = {"stroke": stroke, "lengths": len(own)}
    if len(own) < DRIFT_MIN_LENGTHS or not pool:
        out["note"] = (
            f"needs {DRIFT_MIN_LENGTHS} lengths of one stroke"
            if pool
            else "no pool length: no pace per length"
        )
        return out
    half = len(own) // 2
    parts = []
    for part in (own[:half], own[len(own) - half :]):
        times = [float(x["duration_s"]) for x in part]
        swolfs = [s for s in (swolf(x) for x in part) if s is not None]
        parts.append(
            {
                "lengths": len(part),
                "pace_s_per_100m": round(median(times) / pool * 100, 1),
                "swolf": round(median(swolfs), 1) if swolfs else None,
            }
        )
    first, second = parts
    change = second["pace_s_per_100m"] - first["pace_s_per_100m"]
    out.update(
        first=first,
        second=second,
        pace_change_s_per_100m=round(change, 1),
        pace_change_pct=round(change / first["pace_s_per_100m"] * 100, 1),
        swolf_change=(
            round(second["swolf"] - first["swolf"], 1)
            if first["swolf"] is not None and second["swolf"] is not None
            else None
        ),
    )
    return out


def analyze(activity: Any, extras: dict[str, Any], lengths: list[dict[str, Any]]) -> dict[str, Any]:
    """``coach analysis swim``: lengths, sets, totals and drift of one pool swim."""
    pool = pool_length(extras, lengths)
    active = [x for x in lengths if is_active(x)]
    result: dict[str, Any] = {
        "activity": activity.as_dict(),
        "sport": SWIM,
        "pool_length_m": pool,
        "pool_length_unit": extras.get("pool_length_unit"),
    }
    if not active:
        result.update(
            lengths=[],
            sets=[],
            totals=None,
            drift=None,
            note="no pool lengths (an open-water swim, or a file without lengths):"
            " see coach analysis activity",
        )
        return result
    swim_s = sum(float(x["duration_s"]) for x in active)
    rest_s = sum(float(x.get("duration_s") or 0.0) for x in lengths if not is_active(x))
    metres = pool * len(active) if pool else None
    by_stroke: dict[str, dict[str, Any]] = {}
    for x in active:
        key = x.get("stroke") or "unknown"
        item = by_stroke.setdefault(key, {"lengths": 0, "time_s": 0.0, "_swolf": []})
        item["lengths"] += 1
        item["time_s"] += float(x["duration_s"])
        item["_swolf"].append(swolf(x))
    for item in by_stroke.values():
        dist = pool * item["lengths"] if pool else None
        item.update(
            distance_m=fmt.rounded(dist),
            time_s=round(item["time_s"], 1),
            **speed_fields(dist / item["time_s"] if dist else None, SWIM),
            avg_swolf=_mean(item.pop("_swolf")),
        )
    result.update(
        totals={
            "active_lengths": len(active),
            "rest_lengths": len(lengths) - len(active),
            "distance_m": fmt.rounded(metres),
            "swim_s": round(swim_s, 1),
            "rest_s": round(rest_s, 1),
            **speed_fields(metres / swim_s if metres else None, SWIM),
            "avg_swolf": _mean([swolf(x) for x in active]),
            "avg_strokes": _mean([x.get("strokes") for x in active]),
            "stroke_rate_rpm": _mean([stroke_rate(x) for x in active]),
            "by_stroke": by_stroke,
            "garmin_avg_swolf": extras.get("avg_swolf"),
        },
        sets=sets(lengths, pool),
        lengths=length_rows(lengths, pool),
        drift=drift(lengths, pool),
    )
    if not pool:
        result["note"] = "no pool length in the summary: no pace per length"
    return result


def format_text(result: dict[str, Any], header: str) -> str:
    lines = [header]
    if result.get("totals") is None:
        lines.append(result["note"])
        return "\n".join(lines)
    t = result["totals"]
    pool = result["pool_length_m"]
    lines.append(
        f"{t['active_lengths']} lengths of {pool:g} m" if pool else f"{t['active_lengths']} lengths"
    )
    lines[-1] += (
        f" = {fmt.num(t['distance_m'])} m in {fmt.duration(t['swim_s'])}"
        f" ({t.get('speed_text') or '-'}), rest {fmt.duration(t['rest_s'])},"
        f" SWOLF {fmt.num(t['avg_swolf'], 1)}, {fmt.num(t['stroke_rate_rpm'], 0)} strokes/min"
    )
    strokes = ", ".join(
        f"{k} {v['lengths']} ({v.get('speed_text') or '-'})" for k, v in t["by_stroke"].items()
    )
    lines.append(f"strokes: {strokes}")
    lines.append("sets:")
    lines.append(
        fmt.table(
            [
                {
                    "n": s["n"],
                    "len": f"{s['first_length']}-{s['last_length']}",
                    "dist": fmt.num(s["distance_m"]),
                    "time": fmt.duration(s["time_s"]),
                    "pace": (s.get("speed_text") or "-").removesuffix("/100m"),
                    "stroke": s["stroke"],
                    "swolf": fmt.num(s["avg_swolf"], 1),
                    "strokes": fmt.num(s["avg_strokes"], 1),
                    "rate": fmt.num(s["stroke_rate_rpm"], 0),
                    "rest": fmt.duration(s["rest_after_s"]) if s["rest_after_s"] else "-",
                }
                for s in result["sets"]
            ],
            [
                ("n", "set"),
                ("len", "lengths"),
                ("dist", "m"),
                ("time", "time"),
                ("pace", "/100m"),
                ("stroke", "stroke"),
                ("swolf", "SWOLF"),
                ("strokes", "strokes"),
                ("rate", "rate"),
                ("rest", "rest"),
            ],
        )
    )
    d = result["drift"]
    if d and d.get("first"):
        f, s = d["first"], d["second"]
        swolf_part = (
            f", SWOLF {f['swolf']:.1f} -> {s['swolf']:.1f} ({d['swolf_change']:+.1f})"
            if d["swolf_change"] is not None
            else ""
        )
        lines.append(
            f"drift ({d['stroke']}, first against second half of {d['lengths']} lengths):"
            f" pace {fmt.pace(f['pace_s_per_100m'])} -> {fmt.pace(s['pace_s_per_100m'])}/100m"
            f" ({d['pace_change_s_per_100m']:+.1f} s, {d['pace_change_pct']:+.1f} %){swolf_part}"
        )
    elif d:
        lines.append(f"drift: {d.get('note')}")
    if result.get("note"):
        lines.append(result["note"])
    return "\n".join(lines)


# Continuous efforts -------------------------------------------------------------------------------


def stroke_runs(
    lengths: list[dict[str, Any]], strokes: tuple[str | None, ...] = FREESTYLE_LIKE
) -> list[list[dict[str, Any]]]:
    """Runs of consecutive active lengths whose stroke is in ``strokes``; a rest or another
    stroke ends a run."""
    runs: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for x in lengths:
        if is_active(x) and (x.get("stroke") or None) in strokes:
            current.append(x)
        elif current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    return runs


def fastest(
    lengths: list[dict[str, Any]],
    pool: float,
    metres: float,
    strokes: tuple[str | None, ...] = FREESTYLE_LIKE,
) -> dict[str, Any] | None:
    """The fastest continuous ``metres`` in one swim's lengths: ``{time_s, from_length,
    to_length}``, or None (module docstring)."""
    k = round(metres / pool)
    if k < 1 or abs(k * pool - metres) > 0.5:
        return None
    found = None
    for run in stroke_runs(lengths, strokes):
        times = [float(x["duration_s"]) for x in run]
        for i in range(len(run) - k + 1):
            seconds = sum(times[i : i + k])
            if found is None or seconds < found["time_s"]:
                found = {
                    "time_s": round(seconds, 1),
                    "from_length": run[i]["length_no"],
                    "to_length": run[i + k - 1]["length_no"],
                }
    return found


def continuous_bests(
    conn: Any,
    since: date,
    until: date,
    distances: tuple[float, ...],
    strokes: tuple[str | None, ...] = FREESTYLE_LIKE,
) -> dict[float, dict[str, Any]]:
    """The fastest continuous effort over each distance in the pool swims of the window, with
    its activity: ``{metres: {time_s, activity_id, local_date, name, pool_length_m,
    from_length, to_length}}``. Of equal times the first found wins (the lowest activity id,
    then the earliest length)."""
    rows = conn.execute(
        f"""SELECT l.activity_id, a.local_date, a.name, a.pool_length_m,
                   {", ".join("l." + c.strip() for c in LENGTH_COLUMNS.split(","))}
              FROM activity_lengths l JOIN activities a ON a.id = l.activity_id
             WHERE a.sport = 'swim' AND a.pool_length_m > 0
               AND a.local_date BETWEEN %s AND %s
             ORDER BY l.activity_id, l.length_no""",
        (since, until),
    ).fetchall()
    by_activity: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        by_activity.setdefault(r["activity_id"], []).append(dict(r))
    best: dict[float, dict[str, Any]] = {}
    for activity_id, lengths in by_activity.items():
        pool = float(lengths[0]["pool_length_m"])
        for metres in distances:
            found = fastest(lengths, pool, metres, strokes)
            if found is None:
                continue
            if metres not in best or found["time_s"] < best[metres]["time_s"]:
                best[metres] = {
                    "time_s": found["time_s"],
                    "activity_id": activity_id,
                    "local_date": lengths[0]["local_date"],
                    "name": lengths[0]["name"],
                    "pool_length_m": pool,
                    "from_length": found["from_length"],
                    "to_length": found["to_length"],
                }
    return best
