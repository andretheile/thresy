"""Helpers the ride evaluations share: indoor or outdoor, the athlete's weight, sample times.

* **Indoor** (:func:`indoor_sql`): a ride is indoor when its Garmin type is one of
  :data:`INDOOR_TYPES` (``indoor_cycling``, ``virtual_ride``, ``indoor_hand_cycling``), or when
  it has per-second data without a single GPS position (a trainer or rollers recorded as an
  ordinary ride). An outdoor ride recorded with GPS switched off therefore counts as indoor.
* **Weight** (:func:`weight_on`): the ``weight_kg`` stored with ``coach athlete thresholds``
  that is in force on the day (any source, never observed). Garmin's weigh-ins and user profile
  are stored raw in ``garmin_payloads`` and not read here; without a stored weight the W/kg
  values are left out.
* **Sample times** in SQL (:func:`sample_seconds_sql`): each record stands for the time to the
  next one, 0 before a gap of more than :data:`PAUSE_GAP_S` (a watch pause) and for the last
  record, as :func:`thresy.analysis.session_common.sample_durations` counts them.

Standard library only.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from thresy.sports import RIDE

INDOOR_TYPES: tuple[str, ...] = ("indoor_cycling", "virtual_ride", "indoor_hand_cycling")
"""Garmin types of rides on a trainer or in a virtual world."""
PAUSE_GAP_S = 10.0
"""A gap between two records longer than this is a watch pause (as
:data:`thresy.analysis.data.PAUSE_GAP_S`)."""
MOVING_SPEED_MPS = 1.0
"""Riding, not standing (as :data:`thresy.analysis.data.MOVING_SPEED_MPS`)."""


def indoor_sql(alias: str = "a") -> str:
    """SQL for whether the activity ``alias`` was ridden indoors (see the module docstring)."""
    return (
        f"({alias}.type = ANY(ARRAY{list(INDOOR_TYPES)!r}::text[])"
        f" OR ({alias}.has_records AND NOT EXISTS (SELECT 1 FROM activity_records gps"
        f" WHERE gps.activity_id = {alias}.id AND gps.lat IS NOT NULL)))"
    )


def is_indoor(conn: Any, activity_id: int) -> bool:
    row = conn.execute(
        f"SELECT {indoor_sql()} AS indoor FROM activities a WHERE a.id = %s", (activity_id,)
    ).fetchone()
    return bool(row and row["indoor"])


def setting(indoor: bool | None) -> str | None:
    """``indoor`` or ``outdoor`` (None stays None)."""
    if indoor is None:
        return None
    return "indoor" if indoor else "outdoor"


def sample_seconds_sql(elapsed: str = "r.elapsed_s", partition: str = "r.activity_id") -> str:
    """SQL for the seconds a record stands for (see the module docstring)."""
    nxt = f"lead({elapsed}) OVER (PARTITION BY {partition} ORDER BY {elapsed})"
    return (
        f"CASE WHEN {nxt} - {elapsed} BETWEEN 0 AND {PAUSE_GAP_S}"
        f" THEN ({nxt} - {elapsed})::float8 ELSE 0 END"
    )


class Weights:
    """The weight in force per day, read once per day."""

    def __init__(self, conn: Any) -> None:
        self.conn = conn
        self._cache: dict[date, dict[str, Any] | None] = {}

    def on(self, day: date) -> dict[str, Any] | None:
        if day not in self._cache:
            self._cache[day] = weight_on(self.conn, day)
        return self._cache[day]

    def w_per_kg(self, power_w: float | None, day: date) -> float | None:
        found = self.on(day)
        if power_w is None or found is None:
            return None
        return round(power_w / found["weight_kg"], 2)


def weight_on(conn: Any, day: date) -> dict[str, Any] | None:
    """``{weight_kg, source, valid_from}`` in force on ``day``, or None (module docstring)."""
    from thresy.analysis import thresholds as th

    found = th.resolve(conn, "weight_kg", day, RIDE, observe=False)
    if found is None:
        return None
    return {"weight_kg": found.value, "source": found.source, "valid_from": found.valid_from}


def weight_text(weight: dict[str, Any] | None) -> str:
    if weight is None:
        return "no weight stored (coach athlete thresholds set weight_kg ...): no W/kg"
    return f"weight {weight['weight_kg']:g} kg ({weight['source']}, from {weight['valid_from']})"


def ftp_on(conn: Any, day: date) -> dict[str, Any] | None:
    """The FTP in force on ``day`` for rides: ``{ftp_w, source, valid_from}`` or None."""
    from thresy.analysis import thresholds as th

    found = th.resolve(conn, "ftp_w", day, RIDE, observe=False)
    if found is None:
        return None
    return {"ftp_w": found.value, "source": found.source, "valid_from": found.valid_from}
