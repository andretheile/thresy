"""Month and year totals per sport, year over year.

For every calendar month of the last N years (the current month up to today): activities,
distance, time (moving time, else timer duration), ascent and Garmin's training load, in total
and per sport, against the same month a year earlier (for the current month: the same days of
that month). Then the totals per calendar year, and the year to date against the same period
last year. Aggregated in SQL per month and sport. Sessions the athlete logged without a watch
count as activities without Garmin numbers, with their session RPE load in ``srpe_load``
(:mod:`thresy.analysis.load_common`). Definitions: docs/analysis/load.md#months. Standard
library and psycopg only.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from psycopg.rows import dict_row

from thresy.analysis.load_common import (
    TOTALS_SQL,
    Conn,
    add_totals,
    empty_totals,
    manual_totals,
    totals,
)
from thresy.analysis.periods import change_pct, month_end, same_day_last_year
from thresy.analysis.shared import sport_clause, sports_label

DEFAULT_YEARS = 2
"""``--years``: this year and the one before."""
CHANGE_KEYS: tuple[str, ...] = ("distance_km", "time_s", "training_load")
"""The totals compared year over year (``change_pct``)."""


def _by_month(
    conn: Conn, start: date, end: date, sports: Sequence[str] | None
) -> dict[date, dict[str, dict[str, Any]]]:
    where, params = sport_clause(sports)
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            f"""SELECT date_trunc('month', local_date)::date AS month, sport, {TOTALS_SQL}
                  FROM activities WHERE local_date BETWEEN %s AND %s AND {where}
                 GROUP BY 1, 2""",
            [start, end, *params],
        ).fetchall()
    out: dict[date, dict[str, dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(r["month"], {})[r["sport"]] = totals(r)
    by_month = (("date_trunc('month', date)::date", "month"), ("sport", "sport"))
    for r in manual_totals(conn, start, end, sports, by_month):
        month = out.setdefault(r["month"], {})
        month[r["sport"]] = add_totals(month.get(r["sport"], empty_totals()), totals(r))
    return out


def period(conn: Conn, start: date, end: date, sports: Sequence[str] | None) -> dict[str, Any]:
    """Totals and per-sport totals from ``start`` to ``end`` (local dates, included)."""
    where, params = sport_clause(sports)
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            f"""SELECT sport, {TOTALS_SQL} FROM activities
                 WHERE local_date BETWEEN %s AND %s AND {where} GROUP BY sport""",
            [start, end, *params],
        ).fetchall()
    per_sport = {r["sport"]: totals(r) for r in rows}
    for r in manual_totals(conn, start, end, sports, (("sport", "sport"),)):
        per_sport[r["sport"]] = add_totals(per_sport.get(r["sport"], empty_totals()), totals(r))
    return _combine(per_sport, start, end)


def _combine(per_sport: dict[str, dict[str, Any]], start: date, end: date) -> dict[str, Any]:
    total = empty_totals()
    for t in per_sport.values():
        total = add_totals(total, t)
    ordered = sorted(per_sport.items(), key=lambda kv: (-kv[1]["time_s"], kv[0]))
    return {
        "from": start,
        "to": end,
        "total": total,
        "per_sport": [{"sport": s, **t} for s, t in ordered],
    }


def _changes(now: dict[str, Any], before: dict[str, Any]) -> dict[str, float | None]:
    return {f"{k}_pct": change_pct(now[k], before[k]) for k in CHANGE_KEYS}


def months(
    conn: Conn, today: date, n_years: int = DEFAULT_YEARS, *, sports: Sequence[str] | None = None
) -> dict[str, Any]:
    """The months of the last ``n_years`` calendar years up to ``today`` (see the module
    docstring)."""
    if n_years < 1:
        raise ValueError("--years must be at least 1")
    first_shown = date(today.year - n_years + 1, 1, 1)
    data = _by_month(conn, same_day_last_year(first_shown), today, sports)
    out_months = []
    month = first_shown
    current = date(today.year, today.month, 1)
    while month <= current:
        partial = month == current
        end = today if partial else month_end(month)
        this = _combine(data.get(month, {}), month, end)
        before_start = same_day_last_year(month)
        if partial:
            before = period(conn, before_start, same_day_last_year(today), sports)
        else:
            before = _combine(data.get(before_start, {}), before_start, month_end(before_start))
        out_months.append(
            {
                "month": month.strftime("%Y-%m"),
                "partial": partial,
                **this,
                "last_year": before,
                "change": _changes(this["total"], before["total"]),
            }
        )
        month = month_end(month) + timedelta(days=1)
    year_totals = []
    for year in range(first_shown.year, today.year + 1):
        per_sport: dict[str, dict[str, Any]] = {}
        for m, sports_of_month in data.items():
            if m.year != year:
                continue
            for sport, t in sports_of_month.items():
                per_sport[sport] = add_totals(per_sport.get(sport, empty_totals()), t)
        end = today if year == today.year else date(year, 12, 31)
        year_totals.append(
            {
                "year": year,
                "partial": year == today.year,
                **_combine(per_sport, date(year, 1, 1), end),
            }
        )
    ytd = period(conn, date(today.year, 1, 1), today, sports)
    ytd_last = period(conn, date(today.year - 1, 1, 1), same_day_last_year(today), sports)
    return {
        "today": today,
        "sport": sports_label(sports),
        "years": n_years,
        "months": out_months,
        "year_totals": year_totals,
        "ytd": ytd,
        "ytd_last_year": ytd_last,
        "ytd_change": _changes(ytd["total"], ytd_last["total"]),
    }
