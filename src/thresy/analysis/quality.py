"""Hard sessions of the last days, and how far apart they were.

Each activity of the period is matched to the plan as :mod:`thresy.analysis.adherence` does.
An activity matched to a planned workout takes the workout's kind: hard for the kinds of
:data:`thresy.analysis.load_common.HARD_KINDS`, a long run for ``long``, otherwise not hard
(the plan said what the session was for). An activity without a planned workout (before the
plan started, or an extra) is hard when Garmin's aerobic training effect is at least
:data:`AEROBIC_TE_HARD`, its anaerobic training effect at least :data:`ANAEROBIC_TE_HARD`, or
its training load in the top decile of the same sport's activities of the year up to the end
date (above their 90th percentile). A workout marked done without an activity counts by its
kind. Every session says where its "hard" came from. The number of hard sessions in the last
7 days is put against the same count of every 7-day window of the year before, judged by the
same rules (``own_history``), and the first session's distance to the one before is measured
across the start of the period. Summary columns only. Definitions:
docs/analysis/load.md#quality. Standard library and psycopg only.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from psycopg.rows import dict_row

from thresy.analysis import adherence
from thresy.analysis.load_common import HARD_KINDS, LONG_KIND, Conn
from thresy.analysis.own_history import own_history
from thresy.analysis.shared import sport_clause, sports_label

DEFAULT_DAYS = 14
SHORT_DAYS = 7
"""Hard sessions are counted over the last 7 days and over ``--days``."""
AEROBIC_TE_HARD = 3.5
"""Garmin's aerobic training effect from which an unplanned session counts as hard (3.5 is
the lower bound of Garmin's "improving" band; 3.0-3.9 "improving", 4.0-4.9 "highly
improving")."""
ANAEROBIC_TE_HARD = 2.0
"""Garmin's anaerobic training effect from which an unplanned session counts as hard (2.0 is
the lower bound of Garmin's "maintaining" band for anaerobic capacity)."""
LOAD_QUANTILE = 0.9
"""Training load above this quantile of the sport's activities counts as hard (strictly above,
so that many equal loads, such as a sport Garmin gives 0, do not all count)."""
LOAD_HISTORY_DAYS = 365
MIN_LOAD_HISTORY = 20
"""Fewer activities with a load than this in the year: the load rule is not used."""
HISTORY_DAYS = 365
"""The hard sessions of the last 7 days are compared with every 7-day window that ended in
this many days before (``own_history.hard_7d``)."""


def load_thresholds(conn: Conn, end: date) -> dict[str, dict[str, Any]]:
    """Per sport the :data:`LOAD_QUANTILE` quantile of the training load of the activities in
    the :data:`LOAD_HISTORY_DAYS` days up to ``end``, with the number of activities."""
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            """SELECT sport, count(*) AS n,
                      percentile_cont(%s) WITHIN GROUP (ORDER BY training_load) AS q
                 FROM activities
                WHERE training_load IS NOT NULL AND local_date BETWEEN %s AND %s
                GROUP BY sport""",
            (LOAD_QUANTILE, end - timedelta(days=LOAD_HISTORY_DAYS - 1), end),
        ).fetchall()
    return {
        r["sport"]: {
            "n": int(r["n"]),
            "p90": round(float(r["q"]), 1) if r["q"] is not None else None,
        }
        for r in rows
    }


def garmin_reasons(a: dict[str, Any], thresholds: dict[str, dict[str, Any]]) -> list[str]:
    """Why an activity without a planned workout counts as hard (empty: it does not)."""
    reasons = []
    if a["aerobic_te"] is not None and a["aerobic_te"] >= AEROBIC_TE_HARD:
        reasons.append("aerobic_te")
    if a["anaerobic_te"] is not None and a["anaerobic_te"] >= ANAEROBIC_TE_HARD:
        reasons.append("anaerobic_te")
    t = thresholds.get(a["sport"])
    if (
        t
        and t["n"] >= MIN_LOAD_HISTORY
        and t["p90"] is not None
        and a["training_load"] is not None
        and a["training_load"] > t["p90"]
    ):
        reasons.append("load_top_decile")
    return reasons


def _sessions(
    conn: Conn,
    start: date,
    end: date,
    today: date,
    thresholds: dict[str, dict[str, Any]],
    keep: set[str] | None,
) -> list[dict[str, Any]]:
    """Every activity from ``start`` to ``end`` with its type (hard, long, easy), source and
    reasons, plus the hard and long workouts marked done without an activity; by date."""
    matched = adherence.match(conn, start, end, today)
    workouts = {w["id"]: w for w in matched["workouts"]}
    sessions = []
    for a in matched["activities"]:
        if keep is not None and a["sport"] not in keep:
            continue
        item = {
            "date": a["local_date"],
            "activity_id": a["id"],
            "sport": a["sport"],
            "name": a["name"],
            "distance_km": round(float(a["distance_m"] or 0) / 1000, 1),
            "time_s": round(float(a["time_s"] or 0)),
            "training_load": a["training_load"],
            "aerobic_te": a["aerobic_te"],
            "anaerobic_te": a["anaerobic_te"],
            "workout_id": a["workout_id"],
            "kind": None,
        }
        w = workouts.get(a["workout_id"]) if a["workout_id"] is not None else None
        if w is not None:
            item["kind"] = w["kind"]
            item["source"] = "plan"
            item["type"] = (
                "hard" if w["kind"] in HARD_KINDS else "long" if w["kind"] == LONG_KIND else "easy"
            )
            item["reasons"] = [f"plan:{w['kind']}"]
        else:
            reasons = garmin_reasons(a, thresholds)
            item["source"] = "garmin" if reasons else "none"
            item["type"] = "hard" if reasons else "easy"
            item["reasons"] = reasons
        sessions.append(item)
    for w in matched["workouts"]:
        if (
            w["state"] == "done"
            and w["activity"] is None
            and (w["kind"] in HARD_KINDS or w["kind"] == LONG_KIND)
        ):
            sessions.append(
                {
                    "date": w["date"],
                    "activity_id": None,
                    "sport": None,
                    "name": w["title"],
                    "distance_km": None,
                    "time_s": None,
                    "training_load": None,
                    "aerobic_te": None,
                    "anaerobic_te": None,
                    "workout_id": w["id"],
                    "kind": w["kind"],
                    "source": "plan",
                    "type": "hard" if w["kind"] in HARD_KINDS else "long",
                    "reasons": [f"plan:{w['kind']}"],
                }
            )
    sessions.sort(key=lambda s: (s["date"], s["activity_id"] or 0))
    return sessions


def _history(
    conn: Conn,
    key: list[dict[str, Any]],
    end: date,
    value: int,
    sports: Sequence[str] | None,
) -> dict[str, Any]:
    """The hard sessions of the last :data:`SHORT_DAYS` days against the same count of every
    such window that ended in the :data:`HISTORY_DAYS` days before ``end`` and does not reach
    before the first activity of the selection."""
    where, params = sport_clause(sports)
    row = conn.execute(
        f"SELECT min(local_date) AS d FROM activities WHERE local_date <= %s AND {where}",
        [end, *params],
    ).fetchone()
    first = row["d"] if row else None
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
    thresholds = load_thresholds(conn, end)
    plan_first = conn.execute("SELECT min(date) AS d FROM planned_workouts").fetchone()
    plan_first_date = plan_first["d"] if plan_first else None
    keep = set(sports) if sports is not None else None
    every = _sessions(conn, min(start, history_start), end, today, thresholds, keep)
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
        "load_thresholds": thresholds,
        "rules": {
            "hard_kinds": list(HARD_KINDS),
            "long_kind": LONG_KIND,
            "aerobic_te_min": AEROBIC_TE_HARD,
            "anaerobic_te_min": ANAEROBIC_TE_HARD,
            "load_quantile": LOAD_QUANTILE,
            "load_history_days": LOAD_HISTORY_DAYS,
            "min_load_history": MIN_LOAD_HISTORY,
        },
    }
