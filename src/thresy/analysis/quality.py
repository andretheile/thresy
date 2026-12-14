"""Hard sessions of the last days, and how far apart they were.

Every session of the period is typed hard, long or easy by the rules every group shares
(:mod:`thresy.analysis.hard`: a race, the planned workout's kind, or for an unplanned activity
Garmin's intensity signals, and its load for a long one), and says where its type came from; a
planned easy session with an intensity signal is ``harder_than_planned``. The number of hard
sessions in the last 7 days is put against the same count of every 7-day window of the year
before, judged by the same rules (``own_history``), and the first session's distance to the
one before is measured across the start of the period. Sessions the athlete logged without a
watch count too: hard when rated RPE 7 or more, unless a planned workout says otherwise.
Summary columns only. Definitions:
docs/analysis/load.md#quality and docs/analysis.md#hard-sessions. Standard library and psycopg
only.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from thresy.analysis import hard as hard_rules
from thresy.analysis.load_common import Conn
from thresy.analysis.own_history import own_history
from thresy.analysis.shared import sport_clause, sports_label

DEFAULT_DAYS = 14
SHORT_DAYS = 7
"""Hard sessions are counted over the last 7 days and over ``--days``."""
HISTORY_DAYS = 365
"""The hard sessions of the last 7 days are compared with every 7-day window that ended in
this many days before (``own_history.hard_7d``)."""


def _history(
    conn: Conn,
    key: list[dict[str, Any]],
    end: date,
    value: int,
    sports: Sequence[str] | None,
) -> dict[str, Any]:
    """The hard sessions of the last :data:`SHORT_DAYS` days against the same count of every
    such window that ended in the :data:`HISTORY_DAYS` days before ``end`` and does not reach
    before the first activity or logged session of the selection."""
    where, params = sport_clause(sports)
    row = conn.execute(
        f"SELECT min(local_date) AS d FROM activities WHERE local_date <= %s AND {where}",
        [end, *params],
    ).fetchone()
    first = row["d"] if row else None
    logged = conn.execute(
        f"SELECT min(date) AS d FROM manual_sessions WHERE date <= %s AND {where}",
        [end, *params],
    ).fetchone()
    if logged and logged["d"] is not None and (first is None or logged["d"] < first):
        first = logged["d"]
    series: list[float] = []
    if first is not None:
        hard_days = [s["date"] for s in key if s["type"] == "hard"]
        day = max(end - timedelta(days=HISTORY_DAYS), first + timedelta(days=SHORT_DAYS - 1))
        while day < end:
            lo = day - timedelta(days=SHORT_DAYS - 1)
            series.append(sum(lo <= d <= day for d in hard_days))
            day += timedelta(days=1)
    return own_history(value, series, better="higher")


def quality(
    conn: Conn,
    end: date,
    *,
    today: date,
    days: int = DEFAULT_DAYS,
    sports: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Hard sessions and long runs of the ``days`` local days ending ``end`` (see the module
    docstring), and the hard sessions of the last 7 days against the athlete's year before."""
    if days < 1:
        raise ValueError("--days must be at least 1")
    start = end - timedelta(days=days - 1)
    history_start = end - timedelta(days=HISTORY_DAYS + SHORT_DAYS - 1)
    threshold = hard_rules.load_threshold(conn, end)
    plan_first = conn.execute("SELECT min(date) AS d FROM planned_workouts").fetchone()
    plan_first_date = plan_first["d"] if plan_first else None
    every = hard_rules.classify(
        conn,
        min(start, history_start),
        end,
        today=today,
        sports=sports,
        threshold=threshold["training_load"],
    )
    key_all = [s for s in every if s["type"] in ("hard", "long")]
    previous: date | None = None
    for s in key_all:
        s["days_since_previous"] = (s["date"] - previous).days if previous else None
        previous = s["date"]
    sessions = [s for s in every if s["date"] >= start]
    key = [s for s in key_all if s["date"] >= start]
    short_start = end - timedelta(days=SHORT_DAYS - 1)
    gaps = [s["days_since_previous"] for s in key if s["days_since_previous"] is not None]

    def count(kind: str, since: date) -> int:
        return sum(s["type"] == kind and s["date"] >= since for s in key)

    hard_7d = count("hard", short_start)
    return {
        "from": start,
        "to": end,
        "sport": sports_label(sports),
        "days": days,
        "plan_first_date": plan_first_date,
        "plan_covers_period": plan_first_date is not None and plan_first_date <= start,
        "hard_7d": hard_7d,
        "long_7d": count("long", short_start),
        "hard": count("hard", start),
        "long": count("long", start),
        "min_days_apart": min(gaps) if gaps else None,
        "own_history": {"hard_7d": _history(conn, key_all, end, hard_7d, sports)},
        "key_sessions": key,
        "sessions": sessions,
        "hard_load_threshold": threshold,
        "rules": hard_rules.rules(),
    }
