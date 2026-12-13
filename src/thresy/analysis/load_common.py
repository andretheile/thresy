"""Shared pieces of the load group's library modules: sport selection, totals in SQL, the
planned-workout kinds that count as hard, and small number helpers.

Every module of the group aggregates in SQL over ``activities`` (its summary columns and
``raw`` keys), ``planned_workouts`` and ``races``; none reads per-second samples. Definitions:
docs/analysis/load.md. Standard library and psycopg only.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any

import psycopg

from thresy.sports import SPORTS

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


def parse_sports(text: str | None) -> list[str] | None:
    """``--sport``: families separated by commas, or ``all``. ``None`` (no option) and ``all``
    mean every family and return ``None``."""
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


def sports_label(sports: Sequence[str] | None) -> str | list[str]:
    """``"all"`` or the list of families, for the JSON output."""
    return "all" if sports is None else list(sports)


def sport_clause(sports: Sequence[str] | None) -> tuple[str, list[Any]]:
    """A WHERE condition on ``sport`` and its parameters (``true`` for every family)."""
    if sports is None:
        return "true", []
    return "sport = ANY(%s)", [list(sports)]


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


def change_pct(now: float | None, before: float | None) -> float | None:
    """``(now - before) / before`` in percent, one decimal; None without a base."""
    if now is None or not before:
        return None
    return round((now - before) / before * 100, 1)


def same_day_last_year(day: date) -> date:
    """The same calendar day a year earlier (28 February for 29 February)."""
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def hours(seconds: float | None) -> str:
    """``5400`` -> ``"1.5"`` (hours with one decimal) for the text tables."""
    return "-" if seconds is None else f"{seconds / 3600:.1f}"
