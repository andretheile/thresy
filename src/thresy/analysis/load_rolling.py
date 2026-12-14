"""How high the load of the last N days is, against what is usual for this athlete.

For each window (the N local days ending with the end date, included): activities, distance,
time, ascent and Garmin's training load, in total and per sport; the same distance and load
against every window of the same length that ended on a day from ``since`` to the day before
(:func:`thresy.analysis.own_history.own_history`, plus the largest with its end date); the hard
sessions and long runs of the window by the rules every group shares
(:mod:`thresy.analysis.hard`).

For the end date also: the acute:chronic workload ratio as rolling means (7 against 28 days)
and as exponentially weighted moving averages (Williams et al. 2017, N = 7 and 28 days), and
Foster's monotony and strain over the last 7 days.

Garmin's ``training_load`` (``activityTrainingLoad``, an EPOC-based value) is the load; an
activity without one counts as 0 and is counted. A session the athlete logged without a watch
counts as such an activity (its time, its distance when given), and its session RPE load goes
into ``srpe_load`` apart (:mod:`thresy.analysis.load_common`); the acute:chronic ratios,
monotony and strain use Garmin's load only. Everything is aggregated per day in SQL; the
rolling sums run over those daily totals. Definitions and sources: docs/analysis/load.md#load.
Standard library and psycopg only.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from psycopg.rows import dict_row

from thresy.analysis.hard import HARD_KINDS, classify
from thresy.analysis.load_common import (
    TOTALS_SQL,
    Conn,
    add_totals,
    empty_totals,
    manual_totals,
    merge_rows,
    totals,
)
from thresy.analysis.own_history import own_history
from thresy.analysis.shared import sport_clause, sports_label

DEFAULT_WINDOWS: tuple[int, ...] = (7, 28)
"""``--windows``: the window lengths in days."""
DEFAULT_HISTORY_DAYS = 365
"""Without ``--since``, windows are compared with those that ended in the year before."""
MAX_WINDOW_DAYS = 366

ACUTE_DAYS = 7
CHRONIC_DAYS = 28
"""The acute and chronic periods of both acute:chronic ratios (rolling and EWMA)."""
MONOTONY_DAYS = 7
"""Foster's monotony and strain are taken over this many days ending with the end date."""
PLOT_DAYS = 120
"""The days ``--plot`` shows."""


def ewma_lambda(n_days: int) -> float:
    """The decay of an exponentially weighted moving average with time decay constant N:
    ``2 / (N + 1)`` (Williams et al. 2017)."""
    return 2 / (n_days + 1)


def _daily(
    conn: Conn, end: date, sports: Sequence[str] | None
) -> tuple[date | None, dict[date, dict[str, dict[str, Any]]]]:
    """Per local date and sport the totals of :data:`TOTALS_SQL` with the logged sessions
    added, up to ``end``; and the date of the first activity or logged session of the
    selection."""
    where, params = sport_clause(sports)
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            f"""SELECT local_date, sport, {TOTALS_SQL}
                  FROM activities WHERE local_date <= %s AND {where}
                 GROUP BY local_date, sport ORDER BY local_date, sport""",
            [end, *params],
        ).fetchall()
    days: dict[date, dict[str, dict[str, Any]]] = {}
    for r in rows:
        days.setdefault(r["local_date"], {})[r["sport"]] = r
    by_day = (("date", "local_date"), ("sport", "sport"))
    for r in manual_totals(conn, None, end, sports, by_day):
        sports_of_day = days.setdefault(r["local_date"], {})
        sports_of_day[r["sport"]] = merge_rows(sports_of_day.get(r["sport"]), r)
    return (min(days) if days else None), days


def _window_totals(
    days: dict[date, dict[str, dict[str, Any]]], start: date, end: date
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    total = empty_totals()
    per_sport: dict[str, dict[str, Any]] = {}
    day = start
    while day <= end:
        for sport, row in days.get(day, {}).items():
            t = totals(row)
            total = add_totals(total, t)
            per_sport[sport] = add_totals(per_sport.get(sport, empty_totals()), t)
        day += timedelta(days=1)
    ordered = sorted(per_sport.items(), key=lambda kv: (-kv[1]["time_s"], kv[0]))
    return total, [{"sport": s, **t} for s, t in ordered]


def _series(
    days: dict[date, dict[str, dict[str, Any]]], first: date, end: date
) -> tuple[list[float], list[float]]:
    """Daily distance (km) and load from ``first`` to ``end``, zero on days without activity."""
    n = (end - first).days + 1
    km, load = [0.0] * n, [0.0] * n
    for day, sports in days.items():
        i = (day - first).days
        if 0 <= i < n:
            km[i] = sum(float(r["distance_m"] or 0) for r in sports.values()) / 1000
            load[i] = sum(float(r["training_load"] or 0) for r in sports.values())
    return km, load


def _prefix(values: Sequence[float]) -> list[float]:
    out = [0.0]
    for v in values:
        out.append(out[-1] + v)
    return out


def _history(
    prefix: list[float],
    first: date,
    end: date,
    n: int,
    since: date,
    digits: int,
) -> dict[str, Any]:
    """The window sum ending at ``end`` against every window of ``n`` days ending on a day from
    ``since`` to the day before ``end`` that starts on or after ``first``."""

    def window_sum(last: date) -> float:
        i = (last - first).days + 1
        return prefix[max(i, 0)] - prefix[max(i - n, 0)]

    value = window_sum(end)
    earliest = max(since, first + timedelta(days=n - 1))
    series: list[tuple[date, float]] = []
    day = earliest
    while day < end:
        series.append((day, window_sum(day)))
        day += timedelta(days=1)
    h = own_history(value, [v for _, v in series], better="higher", digits=digits)
    best = max(series, key=lambda dv: (dv[1], dv[0])) if series else None
    h["max"] = round(best[1], digits) if best else None
    h["max_to"] = best[0] if best else None
    h["from"] = earliest if series else None
    h["to"] = end - timedelta(days=1) if series else None
    return h


def _ratio(acute: float | None, chronic: float | None) -> float | None:
    if acute is None or not chronic:
        return None
    return round(acute / chronic, 2)


def acwr(load: Sequence[float], first: date, end: date) -> dict[str, Any]:
    """Both acute:chronic ratios on ``end`` from the daily loads ``load`` (``load[0]`` is the
    load of ``first``)."""
    idx = (end - first).days

    def mean_last(n: int) -> float:
        lo = idx - n + 1
        values = [load[i] if 0 <= i < len(load) else 0.0 for i in range(lo, idx + 1)]
        return sum(values) / n

    acute_mean, chronic_mean = mean_last(ACUTE_DAYS), mean_last(CHRONIC_DAYS)
    la, lc = ewma_lambda(ACUTE_DAYS), ewma_lambda(CHRONIC_DAYS)
    ea = ec = 0.0
    for x in load[: idx + 1]:
        ea = la * x + (1 - la) * ea
        ec = lc * x + (1 - lc) * ec
    history_days = idx + 1
    return {
        "history_days": history_days,
        "chronic_complete": history_days >= CHRONIC_DAYS,
        "rolling": {
            "acute_days": ACUTE_DAYS,
            "chronic_days": CHRONIC_DAYS,
            "acute_mean": round(acute_mean, 1),
            "chronic_mean": round(chronic_mean, 1),
            "ratio": _ratio(acute_mean, chronic_mean),
        },
        "ewma": {
            "acute_days": ACUTE_DAYS,
            "chronic_days": CHRONIC_DAYS,
            "acute_lambda": round(la, 4),
            "chronic_lambda": round(lc, 4),
            "acute": round(ea, 1),
            "chronic": round(ec, 1),
            "ratio": _ratio(ea, ec),
        },
    }


def daily_series(load: Sequence[float], first: date, end: date, days: int) -> dict[str, Any]:
    """The last ``days`` days up to ``end``: daily load, acute and chronic EWMA, and both
    acute:chronic ratios per day (for the plot)."""
    la, lc = ewma_lambda(ACUTE_DAYS), ewma_lambda(CHRONIC_DAYS)
    prefix = _prefix(load)
    ea = ec = 0.0
    out: dict[str, list[Any]] = {
        k: [] for k in ("dates", "load", "acute", "chronic", "ratio_rolling", "ratio_ewma")
    }
    begin = len(load) - days
    for i, x in enumerate(load):
        ea = la * x + (1 - la) * ea
        ec = lc * x + (1 - lc) * ec
        if i < begin:
            continue
        acute = (prefix[i + 1] - prefix[max(i + 1 - ACUTE_DAYS, 0)]) / ACUTE_DAYS
        chronic = (prefix[i + 1] - prefix[max(i + 1 - CHRONIC_DAYS, 0)]) / CHRONIC_DAYS
        out["dates"].append(first + timedelta(days=i))
        out["load"].append(x)
        out["acute"].append(ea)
        out["chronic"].append(ec)
        out["ratio_rolling"].append(_ratio(acute, chronic))
        out["ratio_ewma"].append(_ratio(ea, ec))
    return out


def monotony(load: Sequence[float], first: date, end: date) -> dict[str, Any]:
    """Foster's monotony (mean / standard deviation of the daily loads, rest days as 0) and
    strain (the week's load times monotony) over the :data:`MONOTONY_DAYS` days ending ``end``."""
    idx = (end - first).days
    days = [load[i] if 0 <= i < len(load) else 0.0 for i in range(idx - MONOTONY_DAYS + 1, idx + 1)]
    mean = sum(days) / len(days)
    sd = statistics.pstdev(days)
    mono = mean / sd if sd > 0 else None
    week = sum(days)
    return {
        "days": MONOTONY_DAYS,
        "from": end - timedelta(days=MONOTONY_DAYS - 1),
        "to": end,
        "daily_load": [round(x, 1) for x in days],
        "load": round(week),
        "mean": round(mean, 1),
        "sd": round(sd, 1),
        "monotony": round(mono, 2) if mono is not None else None,
        "strain": round(week * mono) if mono is not None else None,
    }


def hard_sessions(
    sessions: Sequence[dict[str, Any]], start: date, end: date, plan_first: date | None
) -> dict[str, Any]:
    """The hard sessions and long runs from ``start`` to ``end`` among ``sessions``
    (:func:`thresy.analysis.hard.classify` of the longest window)."""

    def item(s: dict[str, Any]) -> dict[str, Any]:
        return {
            "date": s["date"],
            "kind": s["kind"],
            "title": s["title"],
            "workout_id": s["workout_id"],
            "activity_id": s["activity_id"],
            "how": s["how"],
            "source": s["source"],
            "reasons": s["reasons"],
            "garmin_reasons": s["garmin_reasons"],
            "sport": s["sport"],
            "training_load": s["training_load"],
            "manual_id": s["manual_id"],
            "rpe": s["rpe"],
        }

    window = [s for s in sessions if start <= s["date"] <= end]
    hard = [item(s) for s in window if s["type"] == "hard"]
    long_runs = [item(s) for s in window if s["type"] == "long"]
    note = None
    covers = plan_first is not None and plan_first <= start
    if plan_first is None:
        note = "no planned workouts are stored: every session is judged by Garmin's numbers"
    elif not covers:
        note = (
            f"the plan starts on {plan_first.isoformat()}, after the window starts: earlier"
            " sessions are judged by Garmin's numbers"
        )
    return {
        "count": len(hard),
        "long_runs": len(long_runs),
        "plan_first_date": plan_first,
        "plan_covers_window": covers,
        "note": note,
        "sessions": hard,
        "long": long_runs,
        "kinds": list(HARD_KINDS),
    }


def evaluate(
    conn: Conn,
    end: date,
    *,
    today: date,
    windows: Sequence[int] = DEFAULT_WINDOWS,
    since: date | None = None,
    sports: Sequence[str] | None = None,
) -> dict[str, Any]:
    """The load of the windows ending ``end`` (see the module docstring)."""
    windows = list(dict.fromkeys(int(n) for n in windows))
    if not windows or any(n < 1 or n > MAX_WINDOW_DAYS for n in windows):
        raise ValueError(f"--windows takes day counts from 1 to {MAX_WINDOW_DAYS}, like 7,28")
    since = since or end - timedelta(days=DEFAULT_HISTORY_DAYS)
    if since >= end:
        raise ValueError("--since must lie before --date")
    first, days = _daily(conn, end, sports)
    row = conn.execute("SELECT min(date) AS d FROM planned_workouts").fetchone()
    plan_first = row["d"] if row else None
    km, load = _series(days, first, end) if first else ([], [])
    km_prefix, load_prefix = _prefix(km), _prefix(load)
    sessions = classify(conn, end - timedelta(days=max(windows) - 1), end, today=today,
                        sports=sports)  # fmt: skip
    out_windows = []
    for n in windows:
        start = end - timedelta(days=n - 1)
        total, per_sport = _window_totals(days, start, end)
        history: dict[str, Any] = {}
        if first is not None:
            history = {
                "distance_km": _history(km_prefix, first, end, n, since, 1),
                "training_load": _history(load_prefix, first, end, n, since, 0),
            }
        out_windows.append(
            {
                "days": n,
                "from": start,
                "to": end,
                "total": total,
                "per_sport": per_sport,
                "own_history": history,
                "hard_sessions": hard_sessions(sessions, start, end, plan_first),
            }
        )
    return {
        "date": end,
        "sport": sports_label(sports),
        "since": since,
        "first_activity": first,
        "windows": out_windows,
        "acwr": acwr(load, first, end) if first else None,
        "monotony": monotony(load, first, end) if first else None,
        "_series": daily_series(load, first, end, PLOT_DAYS) if first else None,
    }
