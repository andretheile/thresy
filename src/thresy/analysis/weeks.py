"""Weekly training volume and year-to-date totals (from the activity summaries).

Weeks run Monday to Sunday by the activities' local date. Time is moving time, falling back to
the timer duration when Garmin reports no moving time; ascent is Garmin's elevation gain.

By default runs are counted (``runs_only=False``: every activity). With ``by_sport`` the
activities of the families in ``sports`` (None: every family) are counted, and each week and
year-to-date block also lists its totals per sport (``per_sport``), for multi-sport weeks.

Sessions the athlete logged without a watch (``manual_sessions``) count like activities of
their sport: in ``runs``, time, distance (when given) and the longest; ``manual_sessions`` says
how many of a block's sessions were logged, ``srpe_load`` sums their session RPE load (RPE x
minutes; None when none was rated) and ``without_rpe`` counts the unrated ones. They are
aggregated by their own queries, so blocks without them stay as they were.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from functools import reduce
from typing import Any

from thresy.analysis.data import Conn
from thresy.analysis.load_common import add_srpe
from thresy.analysis.periods import monday_of, same_day_last_year
from thresy.analysis.shared import sports_label

_AGG = """
SELECT count(*) AS runs,
       coalesce(sum(distance_m), 0) AS distance_m,
       coalesce(sum(coalesce(nullif(moving_s, 0), duration_s)), 0) AS time_s,
       coalesce(sum(elev_gain_m), 0) AS ascent_m,
       max(distance_m) AS longest_m
FROM activities
WHERE local_date BETWEEN %(from)s AND %(to)s AND (is_run OR NOT %(runs_only)s)
"""

_AGG_SPORT = """
SELECT sport,
       count(*) AS runs,
       coalesce(sum(distance_m), 0) AS distance_m,
       coalesce(sum(coalesce(nullif(moving_s, 0), duration_s)), 0) AS time_s,
       coalesce(sum(elev_gain_m), 0) AS ascent_m,
       max(distance_m) AS longest_m
FROM activities
WHERE local_date BETWEEN %(from)s AND %(to)s
  AND (%(sports)s::text[] IS NULL OR sport = ANY(%(sports)s::text[]))
GROUP BY sport
"""


_MANUAL_COLUMNS = """count(*) AS runs,
       coalesce(sum(distance_m), 0)::float8 AS distance_m,
       coalesce(sum(duration_s), 0)::float8 AS time_s,
       0::float8 AS ascent_m,
       max(distance_m) AS longest_m,
       count(*) AS manual_sessions,
       sum(rpe * duration_s / 60.0)::float8 AS srpe_load,
       count(*) FILTER (WHERE rpe IS NULL) AS without_rpe"""

_MANUAL = f"""
SELECT {_MANUAL_COLUMNS}
FROM manual_sessions
WHERE date BETWEEN %(from)s AND %(to)s AND (sport = 'run' OR NOT %(runs_only)s)
"""

_MANUAL_SPORT = f"""
SELECT sport, {_MANUAL_COLUMNS}
FROM manual_sessions
WHERE date BETWEEN %(from)s AND %(to)s
  AND (%(sports)s::text[] IS NULL OR sport = ANY(%(sports)s::text[]))
GROUP BY sport
"""


def _values(row: Any) -> dict[str, Any]:
    return {
        "runs": int(row["runs"]),
        "distance_km": round(float(row["distance_m"]) / 1000, 1),
        "time_s": round(float(row["time_s"])),
        "ascent_m": round(float(row["ascent_m"])),
        "longest_km": round(float(row["longest_m"]) / 1000, 1) if row["longest_m"] else None,
        "manual_sessions": int(row.get("manual_sessions") or 0),
        "srpe_load": round(float(srpe)) if (srpe := row.get("srpe_load")) is not None else None,
        "without_rpe": int(row.get("without_rpe") or 0),
    }


def _add(row: dict[str, Any] | None, logged: dict[str, Any]) -> dict[str, Any]:
    """An activity row of ``_AGG`` with a row of logged sessions added (None: none)."""
    if row is None:
        return dict(logged)
    if not logged["runs"]:
        return row
    longest = [float(x) for x in (row["longest_m"], logged["longest_m"]) if x]
    return {
        **row,
        "runs": int(row["runs"]) + int(logged["runs"]),
        "distance_m": float(row["distance_m"]) + float(logged["distance_m"]),
        "time_s": float(row["time_s"]) + float(logged["time_s"]),
        "longest_m": max(longest) if longest else None,
        "manual_sessions": logged["manual_sessions"],
        "srpe_load": logged["srpe_load"],
        "without_rpe": logged["without_rpe"],
    }


def _totals(conn: Conn, start: date, end: date, runs_only: bool) -> dict[str, Any]:
    params = {"from": start, "to": end, "runs_only": runs_only}
    row = dict(conn.execute(_AGG, params).fetchone())
    row = _add(row, dict(conn.execute(_MANUAL, params).fetchone()))
    return {"from": start, "to": end, **_values(row)}


def _sport_totals(
    conn: Conn, start: date, end: date, sports: Sequence[str] | None
) -> dict[str, Any]:
    """Totals of the selected families plus ``activities`` and ``per_sport``."""
    params = {"from": start, "to": end, "sports": list(sports) if sports is not None else None}
    by_sport = {r["sport"]: dict(r) for r in conn.execute(_AGG_SPORT, params).fetchall()}
    for logged in conn.execute(_MANUAL_SPORT, params).fetchall():
        by_sport[logged["sport"]] = _add(by_sport.get(logged["sport"]), dict(logged))
    rows = list(by_sport.values())
    rows.sort(key=lambda r: (-float(r["time_s"]), r["sport"]))
    longest = [float(r["longest_m"]) for r in rows if r["longest_m"]]
    total = {
        "runs": sum(int(r["runs"]) for r in rows),
        "distance_m": sum(float(r["distance_m"]) for r in rows),
        "time_s": sum(float(r["time_s"]) for r in rows),
        "ascent_m": sum(float(r["ascent_m"]) for r in rows),
        "longest_m": max(longest) if longest else None,
        "manual_sessions": sum(int(r.get("manual_sessions") or 0) for r in rows),
        "srpe_load": reduce(add_srpe, (r.get("srpe_load") for r in rows), None),
        "without_rpe": sum(int(r.get("without_rpe") or 0) for r in rows),
    }
    values = _values(total)
    per_sport = []
    for r in rows:
        v = _values(r)
        per_sport.append({"sport": r["sport"], "activities": v.pop("runs"), **v})
    return {
        "from": start,
        "to": end,
        **values,
        "activities": values["runs"],
        "per_sport": per_sport,
    }


def weeks(
    conn: Conn,
    today: date,
    n_weeks: int = 12,
    *,
    runs_only: bool = True,
    by_sport: bool = False,
    sports: Sequence[str] | None = None,
) -> dict[str, Any]:
    """The last ``n_weeks`` weeks (the current one included, possibly partial) and the totals
    of this year and of the same period last year.

    ``by_sport``: count the families in ``sports`` (None: all) instead of runs, and add
    ``activities`` and ``per_sport`` to every block (``runs`` then counts those activities)."""

    def block(start: date, end: date) -> dict[str, Any]:
        if by_sport:
            return _sport_totals(conn, start, end, sports)
        return _totals(conn, start, end, runs_only)

    monday = monday_of(today)
    out = []
    for k in range(n_weeks - 1, -1, -1):
        start = monday - timedelta(weeks=k)
        end = min(start + timedelta(days=6), today)
        out.append({"week": start.isocalendar().week, **block(start, end)})
    year_start = date(today.year, 1, 1)
    result: dict[str, Any] = {
        "today": today,
        "runs_only": runs_only and not by_sport,
        "weeks": out,
        "ytd": block(year_start, today),
        "ytd_last_year": block(date(today.year - 1, 1, 1), same_day_last_year(today)),
    }
    if by_sport:
        result["sport"] = sports_label(sports)
    return result
