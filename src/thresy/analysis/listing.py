"""``coach analysis list``: find activities by date, sport, distance, hilliness and load.

One SQL query over ``activities``: filters, sort and limit all run in the database, and no
per-second samples are read, so the command stays cheap however long the history is. Standard
library and psycopg only.

Each row has the columns the command always printed (those of
:class:`thresy.analysis.data.Activity` plus ``distance_km``), then ``sport``,
``training_load``, ``moving_min`` (moving time, else timer time, in minutes),
``ascent_m_per_km`` (Garmin's elevation gain over the distance) and ``avg_speed_mps``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import psycopg
from psycopg.rows import dict_row

from thresy.sports import SPORTS

SORTS: dict[str, str] = {
    "date": "start_utc DESC NULLS LAST, id",
    "distance": "distance_m DESC NULLS LAST, start_utc DESC NULLS LAST, id",
    "load": "training_load DESC NULLS LAST, start_utc DESC NULLS LAST, id",
    "duration": "coalesce(nullif(moving_s, 0), duration_s) DESC NULLS LAST,"
    " start_utc DESC NULLS LAST, id",
}
"""``--sort`` keys: newest first, or the largest first (ties newest first)."""

_SQL = """
SELECT id, start_utc, start_local, local_date, type, is_run, name, distance_m, duration_s,
       moving_s, avg_hr, max_hr, elev_gain_m, elev_loss_m, avg_cadence_spm, avg_power_w,
       has_records, sport, training_load, avg_speed_mps
FROM activities
"""


def _row(r: dict[str, Any]) -> dict[str, Any]:
    """The listed columns, then the derived ones (computed as ``Activity.as_dict`` does)."""
    out = {k: v for k, v in r.items() if k not in ("sport", "training_load", "avg_speed_mps")}
    dist, time_s, gain = r["distance_m"], r["moving_s"] or r["duration_s"], r["elev_gain_m"]
    out["distance_km"] = round(dist / 1000, 3) if dist else None
    out["sport"] = r["sport"]
    out["training_load"] = r["training_load"]
    out["moving_min"] = round(time_s / 60, 1) if time_s else None
    out["ascent_m_per_km"] = round(gain / (dist / 1000), 1) if dist and gain is not None else None
    out["avg_speed_mps"] = r["avg_speed_mps"]
    return out


@dataclass(frozen=True)
class Filters:
    since: date | None = None
    until: date | None = None
    sports: Sequence[str] | None = None
    """Families to keep; ``None`` keeps every family."""
    runs_only: bool = False
    types: Sequence[str] | None = None
    name: str | None = None
    with_records: bool = False
    min_km: float | None = None
    max_km: float | None = None
    min_gain_per_km: float | None = None
    max_gain_per_km: float | None = None


def parse_sports(text: str | None) -> list[str] | None:
    """``--sport``: a comma-separated list of families, or ``all`` (``None``: every family)."""
    if text is None:
        return None
    items = [s.strip().lower() for s in text.split(",") if s.strip()]
    if not items:
        raise ValueError("--sport is empty: give families such as run,ride or all")
    if items == ["all"]:
        return None
    unknown = [s for s in items if s not in SPORTS]
    if unknown:
        raise ValueError(
            f"unknown sport {', '.join(unknown)}; use one or more of {', '.join(SPORTS)} or all"
        )
    return list(dict.fromkeys(items))


def list_activities(
    conn: psycopg.Connection[Any], filters: Filters, *, sort: str = "date", limit: int = 20
) -> list[dict[str, Any]]:
    """Activities matching ``filters``, sorted by ``sort`` (:data:`SORTS`), at most ``limit``."""
    if sort not in SORTS:
        raise ValueError(f"unknown sort {sort!r}; use one of {', '.join(SORTS)}")
    f = filters
    where, params = ["true"], []
    if f.since:
        where.append("local_date >= %s")
        params.append(f.since)
    if f.until:
        where.append("local_date <= %s")
        params.append(f.until)
    if f.runs_only:
        where.append("is_run")
    if f.sports is not None:
        where.append("sport = ANY(%s)")
        params.append(list(f.sports))
    if f.with_records:
        where.append("has_records")
    if f.types:
        where.append("type = ANY(%s)")
        params.append(list(f.types))
    if f.name:
        where.append("name ILIKE %s")
        params.append(f"%{f.name}%")
    for value, clause in (
        (f.min_km, "distance_m >= %s * 1000"),
        (f.max_km, "distance_m <= %s * 1000"),
        (f.min_gain_per_km, "elev_gain_m >= %s * distance_m / 1000 AND distance_m > 0"),
        (f.max_gain_per_km, "elev_gain_m <= %s * distance_m / 1000 AND distance_m > 0"),
    ):
        if value is not None:
            where.append(clause)
            params.append(value)
    sql = f"{_SQL} WHERE {' AND '.join(where)} ORDER BY {SORTS[sort]} LIMIT {int(limit)}"
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return [_row(r) for r in cur.fetchall()]
