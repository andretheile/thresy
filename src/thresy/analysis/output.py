"""Output conventions of the ``coach`` evaluations, with the helpers that keep them.

docs/analysis.md ("Output conventions") states them; in short:

* Text for the chat by default, ``--json`` for everything, with keys that stay stable once
  published (add keys, do not rename them).
* Units are in the key names (:data:`UNIT_SUFFIXES`): ``time_s``, ``dist_m``,
  ``distance_km``, ``drift_bpm``, ``power_w``, ``pace_s_per_km``, ``speed_mps``, ``hrv_ms``.
  Keys named after a database column keep its name (``avg_hr``, ``max_hr`` are bpm,
  ``resp_rate`` breaths per minute).
* Dates are the athlete's local dates (``local_date``, ``wake_date``, :func:`local_date`);
  times are naive local ISO strings in keys ending ``_local``, UTC only in keys ending
  ``_utc``.
* ``--plot`` writes a PNG to ``COACH_WORKSPACE_DIR/out/`` (:mod:`thresy.analysis.plots`) and
  adds ``plot`` to the JSON.
* Speed is shown per sport as :func:`thresy.sports.display_metric` says: pace per km for runs
  and walks, km/h for rides, skiing and paddling, pace per 100 m for swims, per 500 m for
  rowing (:func:`speed_fields` for JSON, :func:`speed_cell` and :func:`speed_unit_text` for
  text tables).

Standard library only.
"""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from thresy.sports import (
    PACE_PER_100M,
    PACE_PER_500M,
    PACE_PER_KM,
    SPEED_KMH,
    display_metric,
    format_speed,
)

UNIT_SUFFIXES: dict[str, str] = {
    "_s": "seconds",
    "_ms": "milliseconds (HRV as rMSSD, time offsets)",
    "_min": "minutes",
    "_m": "metres",
    "_km": "kilometres",
    "_bpm": "beats per minute",
    "_w": "watts",
    "_s_per_km": "seconds per kilometre (pace)",
    "_s_per_100m": "seconds per 100 m (swim pace)",
    "_s_per_500m": "seconds per 500 m (rowing pace)",
    "_mps": "metres per second",
    "_kmh": "kilometres per hour",
    "_m_per_km": "metres per kilometre (ascent per distance)",
    "_pct": "percent (0-100)",
    "_spm": "steps per minute",
    "_rpm": "revolutions or strokes per minute (cadence and stroke rate)",
    "_per_min": "events per minute other than beats, steps, revolutions and strokes (breaths)",
}
"""Unit suffixes of JSON keys. A fraction from 0 to 1 is a ``share`` (``flagged_share``).

Rates per minute: heart rate is ``_bpm``, steps ``_spm``, revolutions and strokes ``_rpm``
(``cadence_rpm`` of a ride or a swim), anything else ``_per_min`` (``resp_per_min``, breaths).
``_per_min`` ends like ``_min`` but is not a duration: read the longer suffix first."""

SPEED_KEYS: dict[str, str] = {
    PACE_PER_KM: "pace_s_per_km",
    SPEED_KMH: "speed_kmh",
    PACE_PER_100M: "pace_s_per_100m",
    PACE_PER_500M: "pace_s_per_500m",
}
"""The JSON key of each display metric (:data:`thresy.sports.DISPLAY_METRICS`)."""
_PER_METRES = {PACE_PER_KM: 1000.0, PACE_PER_100M: 100.0, PACE_PER_500M: 500.0}


def speed_fields(speed_mps: float | None, sport: str) -> dict[str, Any]:
    """A speed as the sport shows it, ready to merge into a JSON object.

    ``{"pace_s_per_km": 275.0, "speed_text": "4:35/km"}`` for a run,
    ``{"speed_kmh": 28.4, "speed_text": "28.4 km/h"}`` for a ride, ``pace_s_per_100m`` for a
    swim, ``pace_s_per_500m`` for rowing; the values None when the speed is missing or zero.
    Sports shown by time only (strength, yoga, ...) get ``{}``."""
    metric = display_metric(sport)
    key = SPEED_KEYS.get(metric)
    if key is None:
        return {}
    ok = speed_mps is not None and math.isfinite(speed_mps) and speed_mps > 0
    if not ok:
        return {key: None, "speed_text": None}
    assert speed_mps is not None
    if metric == SPEED_KMH:
        value = round(speed_mps * 3.6, 1)
    else:
        value = round(_PER_METRES[metric] / speed_mps, 1)
    return {key: value, "speed_text": format_speed(speed_mps, sport)}


def speed_cell(speed_mps: float | None, sport: str) -> str:
    """A speed for a text table: ``4:35`` (per km), ``28.4`` (km/h), ``1:45`` (per 100 m),
    ``-`` when missing or for sports shown by time only. Paces round to whole seconds."""
    if speed_mps is None or not math.isfinite(speed_mps) or speed_mps <= 0:
        return "-"
    metric = display_metric(sport)
    if metric == SPEED_KMH:
        return f"{speed_mps * 3.6:.1f}"
    per = _PER_METRES.get(metric)
    if per is None:
        return "-"
    seconds = round(per / speed_mps)
    if seconds > 3600:
        return "-"
    return f"{seconds // 60}:{seconds % 60:02d}"


SPEED_HEADERS: dict[str, str] = {
    PACE_PER_KM: "pace",
    SPEED_KMH: "km/h",
    PACE_PER_100M: "/100m",
    PACE_PER_500M: "/500m",
}
"""The column header of :func:`speed_cell` per display metric."""


def speed_unit_text(sport: str) -> str:
    """Column header for the sport's speed: ``pace``, ``km/h``, ``/100m``, ``/500m`` (``speed``
    for sports shown by time only)."""
    return SPEED_HEADERS.get(display_metric(sport), "speed")


def local_date(ts: datetime, zone: ZoneInfo) -> date:
    """The athlete's local date of a timestamp (a naive one counts as UTC)."""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=ZoneInfo("UTC"))
    return ts.astimezone(zone).date()
