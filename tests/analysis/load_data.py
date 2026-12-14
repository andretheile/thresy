"""Synthetic summary-only activities and planned workouts for the load group's tests.

Every value is made up. Activities carry no per-second records: the load group reads summaries
only.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from psycopg.types.json import Jsonb

from tests import synthetic
from thresy import store


def act(
    conn: Any,
    activity_id: int,
    day: date,
    *,
    type_key: str = "running",
    km: float = 10.0,
    minutes: float = 50.0,
    load: float | None = 100.0,
    hour: int = 7,
    minute: int = 0,
    ascent: float = 50.0,
    aerobic_te: float = 2.5,
    anaerobic_te: float = 0.5,
    name: str = "Synthetic",
    **raw: Any,
) -> None:
    """One activity on the local ``day`` (UTC = local time), from a Garmin-shaped summary."""
    clock = f"{day.isoformat()} {hour:02d}:{minute:02d}:00"
    payload = synthetic.activity(
        activity_id,
        type_key=type_key,
        start_local=clock,
        start_gmt=clock,
        distance=km * 1000,
        duration=minutes * 60,
        moving=minutes * 60,
        name=name,
        elevationGain=ascent,
        activityTrainingLoad=load,
        aerobicTrainingEffect=aerobic_te,
        anaerobicTrainingEffect=anaerobic_te,
        **raw,
    )
    store.upsert_activity(conn, payload, source="test")


def hr_zones(minutes_4: float, minutes_5: float = 0.0) -> dict[str, float]:
    """Garmin's heart-rate zone times of a summary in seconds, zones 1 to 3 20 min each: extra
    keys for :func:`act`."""
    zones = {f"hrTimeInZone_{k}": 1200.0 for k in (1, 2, 3)}
    return zones | {"hrTimeInZone_4": minutes_4 * 60, "hrTimeInZone_5": minutes_5 * 60}


def workout(
    conn: Any,
    day: date,
    kind: str | None,
    title: str = "Workout",
    *,
    status: str = "planned",
    activity_id: int | None = None,
    distance_km: float | None = None,
    duration_min: float | None = None,
) -> int:
    """A row of ``planned_workouts``; returns its id."""
    target = {}
    if distance_km is not None:
        target["distance_km"] = distance_km
    if duration_min is not None:
        target["duration_min"] = duration_min
    row = conn.execute(
        """INSERT INTO planned_workouts (date, title, kind, status, activity_id, target)
           VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
        (day, title, kind, status, activity_id, Jsonb(target) if target else None),
    ).fetchone()
    return int(row["id"])


def race(
    conn: Any,
    day: date,
    name: str = "Synthetic Race",
    *,
    status: str = "done",
    result: dict[str, Any] | None = None,
    distance_km: float | None = 10.0,
) -> int:
    row = conn.execute(
        """INSERT INTO races (date, name, distance_km, status, result, priority)
           VALUES (%s, %s, %s, %s, %s, 'A') RETURNING id""",
        (day, name, distance_km, status, Jsonb(result) if result else None),
    ).fetchone()
    return int(row["id"])
