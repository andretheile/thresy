"""Shared pieces of the load group's library modules: totals in SQL and the hours of the text
tables. Sport selection is :mod:`thresy.analysis.shared`, dates and periods
:mod:`thresy.analysis.periods`, hard sessions :mod:`thresy.analysis.hard`.

Every module of the group aggregates in SQL over ``activities`` (its summary columns and
``raw`` keys), ``manual_sessions``, ``planned_workouts`` and ``races``; none reads per-second
samples. Definitions: docs/analysis/load.md. Standard library and psycopg only.

A *logged session* (``manual_sessions``, ``coach manual``) counts as an activity without Garmin
numbers: in ``activities``, its time in ``time_s``, its distance (when given) in
``distance_km``, and in ``without_load``, since it has no Garmin training load. Its session RPE
load (RPE x minutes, Foster et al. 2001) goes into ``srpe_load``, never into
``training_load``: the two are different scales. ``manual_sessions`` counts the logged sessions
of a total and ``without_rpe`` those the athlete did not rate; ``srpe_load`` is None when none
of them was rated (no logged session, or none with an RPE), so that a missing rating never reads
as a session without effort (:func:`srpe_text`). The activities are aggregated by
the same queries as before logged sessions existed, and the logged sessions by their own
(:data:`MANUAL_TOTALS_SQL`), so that totals without them stay exactly as they were.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

import psycopg

Conn = psycopg.Connection[Any]

TIME_SQL = "coalesce(nullif(moving_s, 0), duration_s)"
"""The time of an activity: moving time, else the timer duration (as ``weeks`` counts it)."""

TOTALS_SQL = f"""count(*) AS activities,
       coalesce(sum(distance_m), 0) AS distance_m,
       coalesce(sum({TIME_SQL}), 0) AS time_s,
       coalesce(sum(elev_gain_m), 0) AS ascent_m,
       coalesce(sum(training_load), 0) AS training_load,
       count(*) FILTER (WHERE training_load IS NULL) AS without_load"""
"""Select list of :func:`totals`: an activity without a training load counts as 0 and is
counted in ``without_load``."""

MANUAL_TOTALS_SQL = """count(*) AS activities,
       coalesce(sum(distance_m), 0)::float8 AS distance_m,
       coalesce(sum(duration_s), 0)::float8 AS time_s,
       0::float8 AS ascent_m,
       0::float8 AS training_load,
       count(*) AS without_load,
       count(*) AS manual_sessions,
       sum(rpe * duration_s / 60.0)::float8 AS srpe_load,
       count(*) FILTER (WHERE rpe IS NULL) AS without_rpe"""
"""Select list over ``manual_sessions`` with the columns of :data:`TOTALS_SQL` and the three
of logged sessions (``srpe_load`` NULL when none is rated); :func:`totals` reads both."""

TOTAL_KEYS: tuple[str, ...] = (
    "activities",
    "distance_km",
    "time_s",
    "ascent_m",
    "training_load",
    "without_load",
    "manual_sessions",
    "srpe_load",
    "without_rpe",
)
"""The keys of :func:`totals`, in order."""

ROW_KEYS: tuple[str, ...] = (
    "activities",
    "distance_m",
    "time_s",
    "ascent_m",
    "training_load",
    "without_load",
    "manual_sessions",
    "srpe_load",
    "without_rpe",
)
"""The columns of :data:`TOTALS_SQL` and :data:`MANUAL_TOTALS_SQL` that :func:`merge_rows`
adds."""


def totals(row: Mapping[str, Any] | None) -> dict[str, Any]:
    """A row of :data:`TOTALS_SQL` or :data:`MANUAL_TOTALS_SQL` (or :func:`merge_rows` of
    both) as the JSON object every command of the group uses."""
    row = row or {}

    def f(key: str) -> float:
        value = row.get(key)
        return float(value) if value is not None else 0.0

    return {
        "activities": int(row.get("activities") or 0),
        "distance_km": round(f("distance_m") / 1000, 1),
        "time_s": round(f("time_s")),
        "ascent_m": round(f("ascent_m")),
        "training_load": round(f("training_load")),
        "without_load": int(row.get("without_load") or 0),
        "manual_sessions": int(row.get("manual_sessions") or 0),
        "srpe_load": round(float(row["srpe_load"])) if row.get("srpe_load") is not None else None,
        "without_rpe": int(row.get("without_rpe") or 0),
    }


def merge_rows(a: Mapping[str, Any] | None, b: Mapping[str, Any]) -> dict[str, Any]:
    """Two rows of :data:`TOTALS_SQL` / :data:`MANUAL_TOTALS_SQL` added column by column
    (other columns of ``a`` kept); ``a`` None gives a copy of ``b``."""
    if a is None:
        return dict(b)
    out = dict(a)
    for key in ROW_KEYS:
        x, y = a.get(key), b.get(key)
        out[key] = y if x is None else x if y is None else x + y
    return out


def manual_totals(
    conn: Conn,
    start: date | None,
    end: date,
    sports: Sequence[str] | None,
    group: Sequence[tuple[str, str]] = (),
) -> list[dict[str, Any]]:
    """Rows of :data:`MANUAL_TOTALS_SQL` over the logged sessions from ``start`` (None: the
    first) to ``end`` (local dates, both included) of the families ``sports`` (None: every
    one), grouped by ``group``: pairs of a SQL expression over ``manual_sessions`` and its name
    in the rows, e.g. ``(("date", "local_date"), ("sport", "sport"))``."""
    from psycopg.rows import dict_row

    where = "date <= %s"
    params: list[Any] = [end]
    if start is not None:
        where += " AND date >= %s"
        params.append(start)
    if sports is not None:
        where += " AND sport = ANY(%s)"
        params.append(list(sports))
    keys = ", ".join(f"{expr} AS {name}" for expr, name in group)
    select = f"{keys}, {MANUAL_TOTALS_SQL}" if group else MANUAL_TOTALS_SQL
    group_by = " GROUP BY " + ", ".join(str(i + 1) for i in range(len(group))) if group else ""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            f"SELECT {select} FROM manual_sessions WHERE {where}{group_by}", params
        ).fetchall()


def add_srpe(a: float | None, b: float | None) -> float | None:
    """Two session RPE loads added; None only when both are None (nothing rated)."""
    return None if a is None and b is None else (a or 0) + (b or 0)


def srpe_text(t: Mapping[str, Any]) -> str:
    """The session RPE load of a total for the text: ``sRPE 720``, ``sRPE 720 (1 without
    RPE)`` when some logged sessions are unrated, ``no RPE`` when none is rated."""
    if t.get("srpe_load") is None:
        return "no RPE"
    unrated = t.get("without_rpe") or 0
    return f"sRPE {t['srpe_load']}" + (f" ({unrated} without RPE)" if unrated else "")


def add_totals(a: Mapping[str, Any], b: Mapping[str, Any]) -> dict[str, Any]:
    """The sum of two :func:`totals` objects."""
    out = {k: a.get(k, 0) + b.get(k, 0) for k in TOTAL_KEYS if k != "srpe_load"}
    out["srpe_load"] = add_srpe(a.get("srpe_load"), b.get("srpe_load"))
    out = {k: out[k] for k in TOTAL_KEYS}
    out["distance_km"] = round(out["distance_km"], 1)
    return out


def empty_totals() -> dict[str, Any]:
    return totals(None)


def hours(seconds: float | None) -> str:
    """``5400`` -> ``"1.5"`` (hours with one decimal) for the text tables."""
    return "-" if seconds is None else f"{seconds / 3600:.1f}"
