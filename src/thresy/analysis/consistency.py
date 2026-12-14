"""How regularly the athlete trains: training and rest days, gaps, streaks, weekdays, times of day.

Over the N local days ending with the end date: the days with at least one activity (training
days) and those without (rest days), the longest run of rest days (gap) and of training days
(streak), the current streak and the days since the last activity, and when the athlete trains:
per weekday and per time of day of the local start. In total and per sport. One row per
activity is read (summary columns only). A session the athlete logged without a watch
(``manual_sessions``) counts as an activity of its sport on its date, and its start counts
where the athlete gave one; ``manual_sessions`` says how many were logged. Definitions:
docs/analysis/load.md#consistency. Standard library and psycopg only.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from typing import Any

from psycopg.rows import dict_row

from thresy.analysis.load_common import TIME_SQL, Conn
from thresy.analysis.shared import sport_clause, sports_label

DEFAULT_DAYS = 84
"""``--days``: twelve weeks, so every weekday occurs equally often."""
TIME_OF_DAY: tuple[tuple[str, int, int], ...] = (
    ("morning", 5, 11),
    ("midday", 11, 14),
    ("afternoon", 14, 18),
    ("evening", 18, 22),
    ("night", 22, 5),
)
"""Buckets of the local start hour: name, first hour (included), last hour (excluded)."""
WEEKDAYS: tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def bucket(hour: int) -> str:
    for name, lo, hi in TIME_OF_DAY:
        if (lo <= hour < hi) if lo < hi else (hour >= lo or hour < hi):
            return name
    raise ValueError(f"hour out of range: {hour}")


def _runs(flags: Sequence[bool], start: date, value: bool) -> list[tuple[date, date, int]]:
    """Maximal runs of consecutive days whose flag equals ``value``: (first, last, days)."""
    out, begin = [], None
    for i, flag in enumerate([*flags, not value]):
        if flag == value and begin is None:
            begin = i
        elif flag != value and begin is not None:
            out.append((start + timedelta(days=begin), start + timedelta(days=i - 1), i - begin))
            begin = None
    return out


def _longest(runs: list[tuple[date, date, int]]) -> dict[str, Any]:
    if not runs:
        return {"days": 0, "from": None, "to": None}
    first, last, n = max(runs, key=lambda r: (r[2], r[0]))  # the most recent of equal length
    return {"days": n, "from": first, "to": last}


def _summary(rows: Iterable[dict[str, Any]], start: date, end: date) -> dict[str, Any]:
    rows = list(rows)
    n_days = (end - start).days + 1
    active = {r["local_date"] for r in rows}
    flags = [start + timedelta(days=i) in active for i in range(n_days)]
    streaks, gaps = _runs(flags, start, True), _runs(flags, start, False)
    current = 0
    last = end if flags[-1] else end - timedelta(days=1)
    i = (last - start).days
    while i >= 0 and flags[i]:
        current += 1
        i -= 1
    last_day = max(active) if active else None
    weekday_count = [0] * 7
    for k in range(n_days):
        weekday_count[(start + timedelta(days=k)).weekday()] += 1
    weekdays = []
    for wd, name in enumerate(WEEKDAYS):
        of_day = [r for r in rows if r["local_date"].weekday() == wd]
        days_on = len({r["local_date"] for r in of_day})
        weekdays.append(
            {
                "weekday": name,
                "activities": len(of_day),
                "training_days": days_on,
                "of_days": weekday_count[wd],
                "share_pct": round(days_on / weekday_count[wd] * 100)
                if weekday_count[wd]
                else None,
                "time_s": round(sum(float(r["time_s"] or 0) for r in of_day)),
            }
        )
    starts = [r["start_local"] for r in rows if r["start_local"] is not None]
    times = []
    for name, _, _ in TIME_OF_DAY:
        n = sum(bucket(s.hour) == name for s in starts)
        times.append(
            {
                "bucket": name,
                "activities": n,
                "share_pct": round(n / len(starts) * 100) if starts else None,
            }
        )
    minutes = [s.hour * 60 + s.minute for s in starts]
    median = statistics.median(minutes) if minutes else None
    return {
        "activities": len(rows),
        "manual_sessions": sum(bool(r.get("manual")) for r in rows),
        "days": n_days,
        "training_days": len(active),
        "rest_days": n_days - len(active),
        "training_days_per_week": round(len(active) / n_days * 7, 1),
        "longest_gap": _longest(gaps),
        "longest_streak": _longest(streaks),
        "current_streak_days": current,
        "last_activity": last_day,
        "days_since_last": (end - last_day).days if last_day else None,
        "weekdays": weekdays,
        "time_of_day": times,
        "median_start_local": f"{int(median) // 60:02d}:{int(median) % 60:02d}"
        if median is not None
        else None,
    }


def consistency(
    conn: Conn, end: date, days: int = DEFAULT_DAYS, *, sports: Sequence[str] | None = None
) -> dict[str, Any]:
    """Training regularity over the ``days`` local days ending ``end`` (see the module
    docstring), in total and per sport."""
    if days < 1:
        raise ValueError("--days must be at least 1")
    start = end - timedelta(days=days - 1)
    where, params = sport_clause(sports)
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            f"""SELECT local_date, start_local, sport, {TIME_SQL} AS time_s
                  FROM activities WHERE local_date BETWEEN %s AND %s AND {where}
                 ORDER BY start_utc NULLS LAST, id""",
            [start, end, *params],
        ).fetchall()
        rows += cur.execute(
            f"""SELECT date AS local_date, date + start_time AS start_local, sport,
                       duration_s::float8 AS time_s, true AS manual
                  FROM manual_sessions WHERE date BETWEEN %s AND %s AND {where}
                 ORDER BY date, start_time NULLS LAST, id""",
            [start, end, *params],
        ).fetchall()
    per_sport: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        per_sport.setdefault(r["sport"], []).append(r)
    ordered = sorted(per_sport.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    return {
        "from": start,
        "to": end,
        "sport": sports_label(sports),
        "total": _summary(rows, start, end),
        "per_sport": [{"sport": s, **_summary(rs, start, end)} for s, rs in ordered],
    }
