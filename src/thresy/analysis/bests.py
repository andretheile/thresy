"""Best efforts: Garmin's fastest splits (runs) and best average powers (rides), over a season,
last season and all time; and the rolling bests inside one activity from its records.

**From the summary.** Garmin's activity summary (``activities.raw``) carries the athlete's best
efforts inside each activity:

* runs: ``fastestSplit_<metres>``, the fastest time in seconds over 1000, 1609 (a mile), 5000,
  10000, 21098 and 42195 m;
* rides with power: ``maxAvgPower_<seconds>``, the best average power in watts over 1, 2, 5,
  10, 20, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200, 18000 s (whichever the ride is long
  enough for).

The keys are parsed generically (:func:`parse_key`), so a distance or duration Garmin adds later
is picked up without a change. Everything is aggregated in SQL (one row per key and window), so
a season's bests cost one query however many activities there are.

**Windows.** The *period* runs from ``since`` (default: 1 January of the current year, the
season so far) to ``until`` (default today). *Last season* is the calendar year before the one
``since`` falls in; *all time* is everything up to ``until``. Each window's best names its
activity and date. Lower is better for times, higher for power.

**One activity** (``activity_place``): every summary key the activity has, its value, its rank in
the period and its place in the athlete's own distribution of that key over all activities
(:func:`thresy.analysis.own_history.own_history`).

**Inside one activity from the records** (``record_bests``):

* runs: the fastest time over a distance (:func:`best_over_distance`): for every sample as a
  start, the timer time until the distance has grown by ``d`` (the end interpolated between
  samples), the minimum over all starts. Timer time, so a watch pause inside does not count; a
  stop with the timer running does.
* rides: the best average power over a duration (:func:`best_power`): power integrated over
  timer time (a sample's power holds until the next sample; missing power counts as 0, as
  coasting does), the largest mean over any window of that length.

Pandas is not needed: the record functions take numpy arrays.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np

from thresy.analysis import periods, shared
from thresy.analysis.errors import AnalysisError
from thresy.analysis.output import speed_fields
from thresy.analysis.own_history import own_history

SPLIT_PREFIX = "fastestSplit_"
POWER_PREFIX = "maxAvgPower_"
_KEY = re.compile(r"^(fastestSplit|maxAvgPower)_(\d+)$")

SPORTS = ("run", "ride")
"""The families with summary bests: runs (fastest splits) and rides (best powers)."""

RUN_SPLITS_M: tuple[int, ...] = (1000, 1609, 5000, 10000, 21098, 42195)
"""The split distances Garmin reports on runs (``fastestSplit_<m>``), for reference; the code
reads whatever keys are there."""

RECORD_DISTANCES_M: tuple[float, ...] = (400, 1000, 1609.344, 3000, 5000, 10000, 21097.5, 42195)
"""Default distances for the rolling bests inside one run (those up to its length)."""
RECORD_DURATIONS_S: tuple[float, ...] = (5, 30, 60, 300, 600, 1200, 3600)
"""Default durations for the best powers inside one ride (those up to its length)."""
MIN_POWER_SHARE = 0.5
"""A ride needs power at this share of its samples for power bests from the records."""


@dataclass(frozen=True)
class Kind:
    """What a family's bests are: Garmin's key prefix, the unit and which way is better."""

    sport: str
    prefix: str
    value_key: str
    """``time_s`` or ``power_w``: the JSON key of a value."""
    size_key: str
    """``distance_m`` or ``duration_s``: the JSON key of what a best is over."""
    better: str
    """``lower`` (times) or ``higher`` (power)."""

    @property
    def order(self) -> str:
        return "ASC" if self.better == "lower" else "DESC"


KINDS: dict[str, Kind] = {
    "run": Kind("run", SPLIT_PREFIX, "time_s", "distance_m", "lower"),
    "ride": Kind("ride", POWER_PREFIX, "power_w", "duration_s", "higher"),
}


def parse_key(key: str) -> tuple[str, int] | None:
    """``("fastestSplit", 5000)`` or ``("maxAvgPower", 1200)``; ``None`` for other keys."""
    match = _KEY.match(key)
    if not match:
        return None
    return match[1], int(match[2])


def key_size(key: str) -> int:
    parsed = parse_key(key)
    if parsed is None:
        raise ValueError(f"not a best-effort key: {key!r}")
    return parsed[1]


def label(kind: Kind, size: float) -> str:
    """``5 km`` for a split, ``20 min`` for a power."""
    if kind.value_key == "time_s":
        return shared.distance_label(size)
    return shared.duration_label(size)


# SQL --------------------------------------------------------------------------------------------

EFFORTS_SQL = """
WITH e AS (
  SELECT a.id AS activity_id, a.local_date, a.name, kv.key, (kv.value)::text::float8 AS value
    FROM activities a CROSS JOIN LATERAL jsonb_each(a.raw) AS kv(key, value)
   WHERE a.sport = %(sport)s AND a.raw IS NOT NULL
     AND starts_with(kv.key, %(prefix)s) AND jsonb_typeof(kv.value) = 'number'
     AND (kv.value)::text::float8 > 0
     AND a.local_date <= %(until)s
)
"""


def effort_params(kind: Kind, until: date, **extra: Any) -> dict[str, Any]:
    return {"sport": kind.sport, "prefix": kind.prefix, "until": until, **extra}


def window_bests(
    conn: Any, kind: Kind, lo: date | None, hi: date, *, exclude: list[int] | None = None
) -> dict[str, dict[str, Any]]:
    """The best value per key between ``lo`` (None: from the start) and ``hi``, with its
    activity, and the number of activities with that key in the window; activities in
    ``exclude`` are left out."""
    sql = (
        EFFORTS_SQL
        + f"""
, w AS (SELECT * FROM e WHERE (%(lo)s::date IS NULL OR local_date >= %(lo)s::date)
                          AND NOT (activity_id = ANY(%(exclude)s)))
SELECT b.key, b.value, b.activity_id, b.local_date, b.name, n.n
  FROM (SELECT DISTINCT ON (key) key, value, activity_id, local_date, name
          FROM w ORDER BY key, value {kind.order}, local_date, activity_id) b
  JOIN (SELECT key, count(*) AS n FROM w GROUP BY key) n USING (key)
"""
    )
    rows = conn.execute(sql, effort_params(kind, hi, lo=lo, exclude=list(exclude or []))).fetchall()
    return {r["key"]: dict(r) for r in rows if parse_key(r["key"])}


def key_values(conn: Any, kind: Kind, key: str, until: date) -> list[float]:
    """Every activity's value of ``key`` up to ``until`` (one number per activity)."""
    rows = conn.execute(
        EFFORTS_SQL + "SELECT value FROM e WHERE key = %(key)s", effort_params(kind, until, key=key)
    ).fetchall()
    return [float(r["value"]) for r in rows]


# Season bests -----------------------------------------------------------------------------------


def _value(kind: Kind, size: float, row: dict[str, Any] | None) -> dict[str, Any] | None:
    """One best as JSON: the value, a pace for splits, and the activity it was set in."""
    if row is None:
        return None
    value = float(row["value"])
    out: dict[str, Any] = {kind.value_key: round(value, 1)}
    if kind.value_key == "time_s":
        out.update(speed_fields(size / value, kind.sport))
    out.update(activity_id=row["activity_id"], local_date=row["local_date"], name=row["name"])
    return out


def _change(kind: Kind, now: dict[str, Any] | None, then: dict[str, Any] | None) -> Any:
    """``(difference, percent)`` of ``now`` against ``then`` in the value's own unit (time: a
    negative difference is faster; power: a positive one is stronger)."""
    if now is None or then is None:
        return None, None
    a, b = now[kind.value_key], then[kind.value_key]
    return round(a - b, 1), round((a - b) / b * 100, 1)


def season_bests(conn: Any, sport: str, *, since: date | None, until: date) -> dict[str, Any]:
    """Bests per key in the period, last season and all time (see the module docstring)."""
    kind = KINDS[sport]
    lo = since or periods.season(until)[0]
    if lo > until:
        raise AnalysisError(f"--since {lo} lies after {until}")
    last_lo, last_hi = periods.season(date(lo.year - 1, 1, 1))
    period = window_bests(conn, kind, lo, until)
    last = window_bests(conn, kind, last_lo, min(last_hi, until))
    ever = window_bests(conn, kind, None, until)
    rows = []
    for key in sorted(ever, key=key_size):
        size = key_size(key)
        p = _value(kind, size, period.get(key))
        ls = _value(kind, size, last.get(key))
        at = _value(kind, size, ever.get(key))
        d_last, pct_last = _change(kind, p, ls)
        d_ever, pct_ever = _change(kind, p, at)
        unit = "s" if kind.value_key == "time_s" else "w"
        rows.append(
            {
                "key": key,
                kind.size_key: size,
                "label": label(kind, size),
                "period": p,
                "last_season": ls,
                "all_time": at,
                f"vs_last_season_{unit}": d_last,
                "vs_last_season_pct": pct_last,
                f"vs_all_time_{unit}": d_ever,
                "vs_all_time_pct": pct_ever,
                "period_is_all_time_best": bool(p and at and p["activity_id"] == at["activity_id"]),
                "n_period": period[key]["n"] if key in period else 0,
                "n_all_time": ever[key]["n"],
            }
        )
    return {
        "sport": sport,
        "kind": "fastest splits" if kind.value_key == "time_s" else "best average power",
        "better": kind.better,
        "period": {"from": lo, "to": until},
        "last_season": {"from": last_lo, "to": last_hi},
        "bests": rows,
    }


# One activity -----------------------------------------------------------------------------------


def activity_raw_bests(conn: Any, kind: Kind, activity_id: int) -> dict[str, float]:
    """The activity's own summary bests, key -> value."""
    row = conn.execute("SELECT raw FROM activities WHERE id = %s", (activity_id,)).fetchone()
    raw = (row or {}).get("raw") or {}
    out = {}
    for key, value in raw.items():
        if (
            key.startswith(kind.prefix)
            and parse_key(key)
            and isinstance(value, int | float)
            and not isinstance(value, bool)
            and value > 0
        ):
            out[key] = float(value)
    return dict(sorted(out.items(), key=lambda kv: key_size(kv[0])))


def activity_place(
    conn: Any, sport: str, activity_id: int, *, since: date, until: date
) -> list[dict[str, Any]]:
    """Each summary best of one activity: its value, rank in the period and own history over
    all activities up to ``until``."""
    kind = KINDS[sport]
    own = activity_raw_bests(conn, kind, activity_id)
    out = []
    for key, value in own.items():
        size = key_size(key)
        every = key_values(conn, kind, key, until)
        in_period = conn.execute(
            EFFORTS_SQL + "SELECT value FROM e WHERE key = %(key)s AND local_date >= %(lo)s",
            effort_params(kind, until, key=key, lo=since),
        ).fetchall()
        period_values = [float(r["value"]) for r in in_period]
        hist = own_history(value, every, better=kind.better, digits=1)
        period_hist = own_history(value, period_values, better=kind.better, digits=1)
        item: dict[str, Any] = {
            "key": key,
            kind.size_key: size,
            "label": label(kind, size),
            kind.value_key: round(value, 1),
        }
        if kind.value_key == "time_s":
            item.update(speed_fields(size / value, sport))
        item.update(
            rank_period=period_hist["rank"],
            n_period=period_hist["n"],
            rank_all_time=hist["rank"],
            n_all_time=hist["n"],
            own_history=hist,
        )
        out.append(item)
    return out


# Records ----------------------------------------------------------------------------------------


def best_over_distance(
    dist: np.ndarray, timer: np.ndarray, metres: float
) -> tuple[float, int, int] | None:
    """The fastest timer time over ``metres``: ``(seconds, start index, end index)``, or
    ``None`` when the activity is shorter. ``dist`` must not decrease."""
    dist = np.asarray(dist, dtype="float64")
    timer = np.asarray(timer, dtype="float64")
    ok = ~(np.isnan(dist) | np.isnan(timer))
    idx = np.flatnonzero(ok)
    d, t = dist[ok], timer[ok]
    n = len(d)
    if n < 2 or d[-1] - d[0] < metres:
        return None
    targets = d + metres
    j = np.searchsorted(d, targets, side="left")
    valid = (j < n) & (j > 0)
    starts = np.flatnonzero(valid)
    jj = j[valid]
    x0, x1 = d[jj - 1], d[jj]
    t0, t1 = t[jj - 1], t[jj]
    span = np.where(x1 > x0, x1 - x0, 1.0)
    frac = np.where(x1 > x0, (targets[valid] - x0) / span, 1.0)
    end_t = t0 + (t1 - t0) * frac
    times = end_t - t[starts]
    k = int(np.argmin(times))
    return float(times[k]), int(idx[starts[k]]), int(idx[jj[k]])


def best_power(
    timer: np.ndarray, power: np.ndarray, seconds: float
) -> tuple[float, int, int] | None:
    """The best average power over ``seconds`` of timer time: ``(watts, start index, end
    index)``, or ``None`` when the activity is shorter or has no power."""
    timer = np.asarray(timer, dtype="float64")
    power = np.asarray(power, dtype="float64")
    if len(timer) < 2 or np.isnan(power).all() or timer[-1] - timer[0] < seconds:
        return None
    p = np.nan_to_num(power, nan=0.0)
    dt = np.diff(timer)
    energy = np.r_[0.0, np.cumsum(p[:-1] * dt)]
    ends = timer + seconds
    valid = ends <= timer[-1] + 1e-9
    starts = np.flatnonzero(valid)
    at_end = np.interp(ends[valid], timer, energy)
    means = (at_end - energy[valid]) / seconds
    k = int(np.argmax(means))
    end_index = int(np.searchsorted(timer, ends[starts[k]], side="left"))
    return float(means[k]), int(starts[k]), min(end_index, len(timer) - 1)


def record_bests(
    df: Any,
    sport: str,
    *,
    distances: list[float] | None = None,
    durations: list[float] | None = None,
) -> dict[str, Any]:
    """Rolling bests inside one activity from its prepared record frame (``dist``, ``timer``,
    ``hr``, ``power``). Runs: fastest time per distance; rides: best power per duration."""
    if df is None or len(df) == 0:
        return {"bests": [], "note": "no per-second data"}
    timer = df["timer"].to_numpy(dtype="float64")
    hr = df["hr"].to_numpy(dtype="float64") if "hr" in df else None
    out = []

    def mean_hr(i: int, j: int) -> float | None:
        if hr is None:
            return None
        part = hr[i : j + 1]
        part = part[~np.isnan(part)]
        return round(float(part.mean()), 1) if part.size else None

    if sport == "run":
        dist = df["dist"].to_numpy(dtype="float64")
        total = float(np.nanmax(dist)) if len(dist) else 0.0
        wanted = distances or [d for d in RECORD_DISTANCES_M if d <= total]
        for metres in wanted:
            found = best_over_distance(dist, timer, metres)
            item: dict[str, Any] = {
                "distance_m": round(metres, 1),
                "label": shared.distance_label(metres),
            }
            if found is None:
                item.update(time_s=None, note="longer than the activity")
            else:
                seconds, i, j = found
                item.update(
                    time_s=round(seconds, 1),
                    **speed_fields(metres / seconds, sport),
                    start_km=round(float(dist[i]) / 1000, 2),
                    avg_hr=mean_hr(i, j),
                )
            out.append(item)
        return {"bests": out}
    power = df["power"].to_numpy(dtype="float64") if "power" in df else np.full(len(df), np.nan)
    if np.isfinite(power).mean() < MIN_POWER_SHARE:
        return {"bests": [], "note": "no power in the per-second data"}
    total_s = float(timer[-1] - timer[0])
    wanted = durations or [s for s in RECORD_DURATIONS_S if s <= total_s]
    for seconds in wanted:
        found = best_power(timer, power, seconds)
        item = {"duration_s": seconds, "label": shared.duration_label(seconds)}
        if found is None:
            item.update(power_w=None, note="longer than the activity")
        else:
            watts, i, j = found
            item.update(
                power_w=round(watts, 1), start_s=round(float(timer[i])), avg_hr=mean_hr(i, j)
            )
        out.append(item)
    return {"bests": out}


# Text -------------------------------------------------------------------------------------------


def value_text(kind: Kind, item: dict[str, Any] | None, *, with_pace: bool = True) -> str:
    from thresy.analysis import fmt

    if not item or item.get(kind.value_key) is None:
        return "-"
    if kind.value_key == "time_s":
        text = fmt.duration(item["time_s"])
        if with_pace and item.get("speed_text"):
            text += f" ({item['speed_text']})"
        return text
    return f"{item['power_w']:.0f} W"


def change_text(kind: Kind, diff: float | None) -> str:
    from thresy.analysis import fmt

    if diff is None:
        return "-"
    if kind.value_key == "time_s":
        return fmt.signed_duration(diff)
    return f"{diff:+.0f} W"


def format_text(result: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    kind = KINDS[result["sport"]]
    p, ls = result["period"], result["last_season"]
    unit = "s" if kind.value_key == "time_s" else "w"
    lines = [
        f"{result['sport']}: {result['kind']} {p['from']} to {p['to']}, against {ls['from'].year}"
        " and all time"
        + (" (times: lower is better)" if kind.better == "lower" else " (higher is better)")
    ]
    if not result["bests"]:
        lines.append(f"no {result['sport']}s with Garmin's {result['kind']} in the data")
    else:
        lines.append(
            fmt.table(
                [
                    {
                        "what": b["label"],
                        "period": value_text(kind, b["period"], with_pace=False),
                        "date": fmt.when(b["period"]["local_date"]) if b["period"] else "-",
                        "vs": change_text(kind, b[f"vs_last_season_{unit}"]),
                        "last": value_text(kind, b["last_season"], with_pace=False),
                        "ever": value_text(kind, b["all_time"], with_pace=False),
                        "edate": fmt.when(b["all_time"]["local_date"]) if b["all_time"] else "-",
                        "n": b["n_period"],
                    }
                    for b in result["bests"]
                ],
                [
                    ("what", "best"),
                    ("period", "period"),
                    ("date", "date"),
                    ("vs", f"vs {ls['from'].year}"),
                    ("last", str(ls["from"].year)),
                    ("ever", "all time"),
                    ("edate", "date"),
                    ("n", "n"),
                ],
            )
        )
    act = result.get("activity")
    if act:
        lines.append(f"\n{act['label']}:")
        if act["summary_bests"]:
            lines.append(
                fmt.table(
                    [
                        {
                            "what": b["label"],
                            "value": value_text(kind, b),
                            "rp": f"{b['rank_period']}/{b['n_period']}"
                            if b["rank_period"]
                            else "-",
                            "ra": f"{b['rank_all_time']}/{b['n_all_time']}"
                            if b["rank_all_time"]
                            else "-",
                        }
                        for b in act["summary_bests"]
                    ],
                    [
                        ("what", "Garmin best"),
                        ("value", "value"),
                        ("rp", "rank period"),
                        ("ra", "rank all time"),
                    ],
                )
            )
        else:
            lines.append("no Garmin bests in its summary")
        rec = act["record_bests"]
        if rec.get("bests"):
            lines.append("from the records:")
            lines.append(
                fmt.table(
                    [
                        {
                            "what": b["label"],
                            "value": value_text(kind, b),
                            "at": (
                                f"km {b['start_km']:.2f}"
                                if b.get("start_km") is not None
                                else (
                                    fmt.duration(b["start_s"])
                                    if b.get("start_s") is not None
                                    else "-"
                                )
                            ),
                            "hr": fmt.num(b.get("avg_hr")),
                        }
                        for b in rec["bests"]
                    ],
                    [("what", "best over"), ("value", "value"), ("at", "from"), ("hr", "HR")],
                )
            )
        elif rec.get("note"):
            lines.append(f"from the records: {rec['note']}")
    return "\n".join(lines)
