"""Small helpers every group of evaluations uses: sport selection, distances and durations from
the command line, numbers in Garmin's JSON, robust statistics.

* :func:`parse_sports` reads ``--sport`` (families separated by commas, or ``all``);
  :func:`sport_clause` turns the result into a WHERE condition, :func:`sports_label` into the
  JSON value. :func:`check_sport` checks one family against the families an evaluation covers.
* :func:`parse_distance` / :func:`parse_duration`: ``5k``, ``half``, ``1mi``, ``400`` and
  ``20min``, ``1h``, ``30s`` from the command line, with :func:`distance_label` and
  :func:`duration_label` for the text.
* :func:`raw_number` / :func:`json_number`: a SQL expression for a number in Garmin's JSON
  (``activities.raw``, the wellness payloads), NULL when the key is missing or not a number.
* :func:`median` and :func:`theil_sen`: statistics that a few wrong values do not move.

Dates and periods (weeks, months, seasons, year over year) are in
:mod:`thresy.analysis.periods`. Standard library only.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from statistics import median as _median
from typing import Any

from thresy.analysis.errors import AnalysisError
from thresy.sports import SPORTS

ALL = "all"
"""``--sport all``: every family."""


# Sport selection --------------------------------------------------------------------------------


def parse_sports(text: str | None) -> list[str] | None:
    """``--sport``: families separated by commas (``run,ride``), or ``all``.

    ``None`` (no option) and ``all`` mean every family and return ``None``; otherwise the
    families in the order given, each once. Raises ``ValueError`` (a bad option, exit code 2 in
    the commands) for an empty value or an unknown family."""
    if text is None:
        return None
    items = [s.strip().lower() for s in text.split(",") if s.strip()]
    if not items:
        raise ValueError("--sport is empty: give families such as run,ride or all")
    if items == [ALL]:
        return None
    unknown = [s for s in items if s not in SPORTS]
    if unknown:
        raise ValueError(
            f"unknown sport {', '.join(unknown)}; use one or more of {', '.join(SPORTS)} or all"
        )
    return list(dict.fromkeys(items))


def sports_label(sports: Sequence[str] | None) -> str | list[str]:
    """``"all"`` or the list of families, for the JSON output (``sport``)."""
    return ALL if sports is None else list(sports)


def sport_clause(sports: Sequence[str] | None, column: str = "sport") -> tuple[str, list[Any]]:
    """A WHERE condition on ``column`` and its parameters (``true`` for every family)."""
    if sports is None:
        return "true", []
    return f"{column} = ANY(%s)", [list(sports)]


def check_sport(sport: str | None, allowed: Sequence[str], what: str) -> str:
    """The one family an evaluation runs for: ``sport`` (lower case) when ``allowed`` has it,
    else an :class:`AnalysisError` that says which families the evaluation covers. ``None``
    means the first allowed family."""
    if sport is None:
        return allowed[0]
    value = sport.strip().lower()
    if value not in SPORTS:
        raise AnalysisError(f"unknown sport {sport!r}; use one of {', '.join(SPORTS)}")
    if value not in allowed:
        raise AnalysisError(
            f"{what} covers {', '.join(allowed)}, not {value}: Garmin's data for {value} has no"
            " such values"
        )
    return value


# Distances and durations ------------------------------------------------------------------------

DISTANCE_WORDS: dict[str, float] = {
    "mile": 1609.344,
    "mi": 1609.344,
    "1mi": 1609.344,
    "1mile": 1609.344,
    "half": 21097.5,
    "halfmarathon": 21097.5,
    "half-marathon": 21097.5,
    "half_marathon": 21097.5,
    "hm": 21097.5,
    "marathon": 42195.0,
    "full": 42195.0,
}
"""Words accepted as distances (metres)."""

_DISTANCE = re.compile(r"^(\d+(?:[.,]\d+)?)\s*(k|km|m|mi)?$")


def parse_distance(text: str) -> float:
    """A distance in metres from ``5k``, ``10km``, ``21.1``, ``400m``, ``400``, ``1mi``,
    ``half`` or ``marathon``. A bare number up to 100 is kilometres, above it metres."""
    value = text.strip().lower().replace(" ", "")
    if value in DISTANCE_WORDS:
        return DISTANCE_WORDS[value]
    match = _DISTANCE.match(value)
    if not match:
        raise AnalysisError(
            f"not a distance: {text!r} (use e.g. 400, 3k, 5k, 10km, 21.1, 1mi, half, marathon)"
        )
    number = float(match[1].replace(",", "."))
    unit = match[2]
    if unit in ("k", "km"):
        metres = number * 1000
    elif unit == "m":
        metres = number
    elif unit == "mi":
        metres = number * 1609.344
    else:
        metres = number * 1000 if number <= 100 else number
    if metres <= 0:
        raise AnalysisError(f"the distance must be positive: {text!r}")
    return metres


def parse_distances(text: str | None) -> list[float] | None:
    """A comma-separated list of :func:`parse_distance` values (``None`` stays ``None``)."""
    if text is None:
        return None
    items = [x for x in text.split(",") if x.strip()]
    if not items:
        raise AnalysisError("--distances is empty: give e.g. 400,1k,3k")
    return [parse_distance(x) for x in items]


_DURATION = re.compile(r"^(\d+(?:\.\d+)?)\s*(s|sec|m|min|h)?$")


def parse_duration(text: str) -> float:
    """Seconds from ``30s``, ``5min``, ``1h``, ``20m`` or a bare number of seconds."""
    value = text.strip().lower().replace(" ", "")
    match = _DURATION.match(value)
    if not match:
        raise AnalysisError(f"not a duration: {text!r} (use e.g. 5s, 1min, 20min, 1h)")
    number = float(match[1])
    factor = {"s": 1, "sec": 1, None: 1, "m": 60, "min": 60, "h": 3600}[match[2]]
    seconds = number * factor
    if seconds <= 0:
        raise AnalysisError(f"the duration must be positive: {text!r}")
    return seconds


def parse_durations(text: str | None) -> list[float] | None:
    """A comma-separated list of :func:`parse_duration` values (``None`` stays ``None``)."""
    if text is None:
        return None
    items = [x for x in text.split(",") if x.strip()]
    if not items:
        raise AnalysisError("--durations is empty: give e.g. 5s,1min,20min")
    return [parse_duration(x) for x in items]


def distance_label(metres: float) -> str:
    """``5 km``, ``400 m``, ``1 mile``, ``half marathon``, ``marathon``."""
    if abs(metres - 42195) < 30:
        return "marathon"
    if abs(metres - 21097.5) < 15:
        return "half marathon"
    if abs(metres - 1609.344) < 2:
        return "1 mile"
    if metres >= 1000:
        km = metres / 1000
        return f"{km:g} km" if abs(km - round(km, 1)) < 1e-9 else f"{km:.2f} km"
    return f"{metres:g} m"


def duration_label(seconds: float) -> str:
    """``5 s``, ``1 min``, ``20 min``, ``1 h``, ``1 h 30 min``."""
    s = round(seconds)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        minutes, rest = divmod(s, 60)
        return f"{minutes} min" if not rest else f"{minutes} min {rest} s"
    hours, rest = divmod(s, 3600)
    return f"{hours} h" if not rest else f"{hours} h {rest // 60} min"


# Numbers in Garmin's JSON -----------------------------------------------------------------------

_SQL_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def json_number(source: str, key: str) -> str:
    """SQL for the number under ``key`` in the JSON expression ``source`` (a ``jsonb`` column
    or path written in this code, such as ``raw_sleep->'dailySleepDTO'``): NULL when the key
    is missing or holds no JSON number (Garmin sends ``null`` for values it does not have, and
    a cast of a string would fail)."""
    if not _SQL_NAME.match(key):
        raise ValueError(f"not a plain key: {key!r}")
    return (
        f"CASE WHEN jsonb_typeof({source}->'{key}') = 'number'"
        f" THEN ({source}->>'{key}')::float8 END"
    )


def raw_number(key: str, alias: str | None = "a") -> str:
    """:func:`json_number` of ``key`` in an activity's Garmin summary, ``<alias>.raw`` (``raw``
    without an alias)."""
    if alias is not None and not _SQL_NAME.match(alias):
        raise ValueError(f"not a plain alias: {alias!r}")
    return json_number(f"{alias}.raw" if alias else "raw", key)


# Statistics -------------------------------------------------------------------------------------


def finite(values: Iterable[float | None]) -> list[float]:
    """The values that are numbers, without None, NaN and infinities."""
    return [float(v) for v in values if v is not None and math.isfinite(float(v))]


def median(values: Iterable[float | None]) -> float | None:
    """The median of the :func:`finite` values; None without any."""
    xs = finite(values)
    return float(_median(xs)) if xs else None


def theil_sen(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """The Theil-Sen slope: the median of the slopes between all pairs of points with different
    x. Robust to a few wrong values (a bad heart-rate trace), unlike least squares. ``None``
    with fewer than two distinct x."""
    slopes = []
    n = len(xs)
    for i in range(n):
        for j in range(i + 1, n):
            dx = xs[j] - xs[i]
            if dx != 0:
                slopes.append((ys[j] - ys[i]) / dx)
    return float(_median(slopes)) if slopes else None
