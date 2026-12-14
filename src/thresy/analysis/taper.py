"""How the tapers before races went: load and volume before each race against the weeks before.

For each race in ``races``: the distance, time and Garmin training load of the
:data:`TAPER_DAYS` days before the race day (the taper) and of the :data:`BASE_DAYS` days before
those (the base), as weekly averages, and the drop from base to taper in percent; the last
:data:`FINAL_DAYS` days before the race also on their own. The race day itself is in neither.
Races side by side, with the result where ``coach races result`` stored one. Aggregated in SQL
per race. Definitions: docs/analysis/load.md#taper. Standard library and psycopg only.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from psycopg.rows import dict_row

from thresy.analysis.load_common import TOTALS_SQL, Conn, totals
from thresy.analysis.shared import sport_clause, sports_label

TAPER_DAYS = 21
"""The taper: the three weeks before the race day."""
BASE_DAYS = 42
"""The base: the six weeks before the taper."""
FINAL_DAYS = 7
"""The last week before the race day, shown on its own."""
DROP_KEYS: tuple[str, ...] = ("distance_km", "time_s", "training_load")
SKIPPED_STATUSES: tuple[str, ...] = ("dns",)
"""Races left out unless picked with ``--race``: did not start."""


def windows(race_day: date) -> dict[str, tuple[date, date]]:
    """The base, taper and final-week windows of a race (first and last day, included)."""
    taper_start = race_day - timedelta(days=TAPER_DAYS)
    return {
        "base": (taper_start - timedelta(days=BASE_DAYS), taper_start - timedelta(days=1)),
        "taper": (taper_start, race_day - timedelta(days=1)),
        "final_week": (race_day - timedelta(days=FINAL_DAYS), race_day - timedelta(days=1)),
    }


def _window(
    conn: Conn, start: date, end: date, today: date, sports: Sequence[str] | None
) -> dict[str, Any]:
    """Totals of a window up to today, and the weekly averages over the days that have been."""
    last = min(end, today)
    days = (last - start).days + 1
    out: dict[str, Any] = {"from": start, "to": end, "days": max(days, 0), "complete": last == end}
    if days <= 0:
        out.update(total=None, per_week=None)
        return out
    where, params = sport_clause(sports)
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            f"SELECT {TOTALS_SQL} FROM activities WHERE local_date BETWEEN %s AND %s AND {where}",
            [start, last, *params],
        ).fetchone()
    total = totals(row)
    out["total"] = total
    out["per_week"] = {
        "distance_km": round(total["distance_km"] / days * 7, 1),
        "time_s": round(total["time_s"] / days * 7),
        "training_load": round(total["training_load"] / days * 7),
        "activities": round(total["activities"] / days * 7, 1),
    }
    return out


def _drops(base: dict[str, Any] | None, other: dict[str, Any] | None) -> dict[str, float | None]:
    """How far the weekly averages of ``other`` lie below the base, in percent (negative: above
    the base)."""
    out: dict[str, float | None] = {}
    for key in DROP_KEYS:
        b = base[key] if base else None
        o = other[key] if other else None
        out[f"{key}_pct"] = round((b - o) / b * 100, 1) if b and o is not None else None
    return out


def taper(
    conn: Conn, today: date, *, race: date | None = None, sports: Sequence[str] | None = None
) -> dict[str, Any]:
    """Every race up to ``today`` (status ``dns`` left out), or the races on ``race``."""
    with conn.cursor(row_factory=dict_row) as cur:
        if race is not None:
            races = cur.execute(
                """SELECT id, date, name, distance_km, priority, status, goal, activity_id,
                          result FROM races WHERE date = %s ORDER BY id""",
                (race,),
            ).fetchall()
            if not races:
                raise ValueError(f"no race on {race.isoformat()} (see coach races list)")
        else:
            races = cur.execute(
                """SELECT id, date, name, distance_km, priority, status, goal, activity_id,
                          result FROM races WHERE date <= %s AND status <> ALL(%s)
                    ORDER BY date, id""",
                (today, list(SKIPPED_STATUSES)),
            ).fetchall()
    out = []
    for r in races:
        w = {
            name: _window(conn, lo, hi, today, sports)
            for name, (lo, hi) in windows(r["date"]).items()
        }
        base = w["base"]["per_week"]
        result = dict(r["result"] or {})
        out.append(
            {
                "race_id": r["id"],
                "date": r["date"],
                "name": r["name"],
                "distance_km": r["distance_km"],
                "priority": r["priority"],
                "status": r["status"],
                "goal": r["goal"],
                "activity_id": r["activity_id"],
                "result": {
                    "time": result.get("time"),
                    "time_s": result.get("time_s"),
                    "source": result.get("source"),
                    "place": result.get("place"),
                    "note": result.get("note"),
                }
                if result
                else None,
                **w,
                "taper_drop": _drops(base, w["taper"]["per_week"]),
                "final_week_drop": _drops(base, w["final_week"]["per_week"]),
            }
        )
    return {
        "today": today,
        "sport": sports_label(sports),
        "taper_days": TAPER_DAYS,
        "base_days": BASE_DAYS,
        "final_days": FINAL_DAYS,
        "races": out,
    }
