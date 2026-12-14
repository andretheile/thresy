"""Shared pieces of the load group's library modules: totals in SQL, the planned-workout kinds
that count as hard, and the hours of the text tables. Sport selection is
:mod:`thresy.analysis.shared`, dates and periods :mod:`thresy.analysis.periods`.

Every module of the group aggregates in SQL over ``activities`` (its summary columns and
``raw`` keys), ``planned_workouts`` and ``races``; none reads per-second samples. Definitions:
docs/analysis/load.md. Standard library and psycopg only.
"""

from __future__ import annotations

from collections.abc import Mapping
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

TOTAL_KEYS: tuple[str, ...] = (
    "activities",
    "distance_km",
    "time_s",
    "ascent_m",
    "training_load",
    "without_load",
)
"""The keys of :func:`totals`, in order."""

HARD_KINDS: tuple[str, ...] = ("threshold", "intervals", "hills", "tempo", "fartlek", "race")
"""Planned-workout kinds (``coach plan --kind``) that count as hard sessions."""
LONG_KIND = "long"
"""The kind of a long run, counted apart from the hard sessions."""


def totals(row: Mapping[str, Any] | None) -> dict[str, Any]:
    """A row of :data:`TOTALS_SQL` as the JSON object every command of the group uses."""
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
    }


def add_totals(a: Mapping[str, Any], b: Mapping[str, Any]) -> dict[str, Any]:
    """The sum of two :func:`totals` objects."""
    out = {k: a[k] + b[k] for k in TOTAL_KEYS}
    out["distance_km"] = round(out["distance_km"], 1)
    return out


def empty_totals() -> dict[str, Any]:
    return totals(None)


def hours(seconds: float | None) -> str:
    """``5400`` -> ``"1.5"`` (hours with one decimal) for the text tables."""
    return "-" if seconds is None else f"{seconds / 3600:.1f}"
