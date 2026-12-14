"""Athlete thresholds: dated reference values in ``athlete_thresholds``.

A threshold is a metric (:data:`METRICS`: maximum and resting heart rate, lactate threshold
heart rate, threshold pace, FTP, CSS, ...), a value in the unit its name or :class:`Metric`
gives, the day it applies from, an optional sport family (``NULL``: every sport) and where it
came from (:data:`SOURCES`).

**The value for a day** is the newest row with ``valid_from <= day``; a row for the sport asked
about comes before a row for every sport, whatever their dates; among rows with the same
``valid_from`` the newest id wins (:func:`resolve`). So a correction is a new row, and the
history keeps what was in force when.

**Observed fallbacks.** When nothing is stored, two heart-rate values are taken from the data,
always labelled ``source: "observed"`` and never treated as measured:

* ``max_hr``: the 98th percentile of the per-activity maximum heart rate (``activities.max_hr``)
  over the activities with heart rate in the 365 days up to the day (at least
  :data:`MIN_OBSERVED_ACTIVITIES`), so one spike from a faulty sensor does not set it;
* ``resting_hr``: the median of Garmin's daily resting heart rate over the 28 wake dates up to
  the day (at least :data:`MIN_OBSERVED_NIGHTS`).

The coach writes the table with its own role (``coach_agent`` may INSERT, UPDATE and DELETE,
like ``planned_workouts``) through ``coach athlete thresholds``. Standard library and psycopg
only, so the bridge and the zones (:mod:`thresy.analysis.zones`) can use it without pandas.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import psycopg

from thresy.analysis.fmt import quantity
from thresy.sports import SPORTS


class ThresholdError(ValueError):
    """A request that cannot be carried out; the message says what to do instead."""


@dataclass(frozen=True)
class Metric:
    name: str
    unit: str
    """``bpm``, ``s_per_km``, ``w``, ``s_per_100m``, ``ml_per_kg_min`` or ``kg``."""
    label: str
    low: float
    """Smallest plausible value: anything below is refused as a unit mistake."""
    high: float
    """Largest plausible value."""
    pace_per: str | None = None
    """``km`` or ``100m`` for a pace: accepted as ``m:ss`` too, shown as ``m:ss/<per>``."""
    default_sport: str | None = None
    """The family a value is stored for when no sport is given (``None``: every sport)."""
    sports: tuple[str, ...] | None = None
    """The families it may be stored for (``None``: any, or every sport)."""


METRICS: dict[str, Metric] = {
    m.name: m
    for m in (
        Metric("max_hr", "bpm", "maximum heart rate", 100, 240),
        Metric("resting_hr", "bpm", "resting heart rate", 25, 120),
        Metric("lthr", "bpm", "lactate threshold heart rate", 80, 230),
        Metric(
            "threshold_pace_s_per_km",
            "s_per_km",
            "threshold pace (about one hour race pace)",
            120,
            900,
            pace_per="km",
            default_sport="run",
            sports=("run", "walk"),
        ),
        Metric("ftp_w", "w", "functional threshold power", 30, 700, default_sport="ride"),
        Metric(
            "css_s_per_100m",
            "s_per_100m",
            "critical swim speed as pace per 100 m",
            45,
            360,
            pace_per="100m",
            default_sport="swim",
            sports=("swim",),
        ),
        Metric("vo2max", "ml_per_kg_min", "VO2max estimate", 10, 95),
        Metric("weight_kg", "kg", "body weight", 25, 250),
    )
}
"""Known metrics, in the order they are shown. A new one needs no migration, only an entry."""

SOURCES: tuple[str, ...] = ("manual", "garmin", "estimate")
"""Where a stored value comes from: ``manual`` (the athlete said it or a test measured it),
``garmin`` (copied from Garmin, e.g. a feed of ``coach sync feed``), ``estimate`` (the coach
derived it from sessions or races)."""
OBSERVED = "observed"
"""The source of a fallback taken from the data (never stored)."""

OBSERVED_MAX_HR_DAYS = 365
OBSERVED_MAX_HR_PERCENTILE = 0.98
MIN_OBSERVED_ACTIVITIES = 5
OBSERVED_RESTING_HR_DAYS = 28
MIN_OBSERVED_NIGHTS = 7

ALL_SPORTS = "all"
"""``--sport all``: store a value for every sport (``sport`` NULL)."""

COLUMNS = "id, sport, metric, value, valid_from, source, note, created_at"
_PACE = re.compile(r"^(\d{1,2}):([0-5]\d(?:\.\d+)?)(?:\s*/\s*(km|100\s*m))?$")


@dataclass(frozen=True)
class Threshold:
    """A value: a stored row, or an observed fallback (``id`` None, ``basis`` set)."""

    metric: str
    value: float
    sport: str | None
    valid_from: date | None
    source: str
    note: str | None = None
    id: int | None = None
    created_at: datetime | None = None
    basis: str | None = None
    """How an observed value was found, e.g. ``p98 of 143 activities, 2029-05-02..2030-05-01``."""
    n: int | None = None
    """Activities or nights an observed value is based on."""

    @property
    def unit(self) -> str:
        return METRICS[self.metric].unit if self.metric in METRICS else ""

    @property
    def text(self) -> str:
        return format_value(self.metric, self.value)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "metric": self.metric,
            "value": self.value,
            "unit": self.unit,
            "text": self.text,
            "sport": self.sport,
            "valid_from": self.valid_from,
            "source": self.source,
            "note": self.note,
            "basis": self.basis,
            "n": self.n,
        }


def _row(row: dict[str, Any]) -> Threshold:
    return Threshold(
        metric=row["metric"],
        value=float(row["value"]),
        sport=row["sport"],
        valid_from=row["valid_from"],
        source=row["source"],
        note=row["note"],
        id=row["id"],
        created_at=row["created_at"],
    )


# Checking and formatting ------------------------------------------------------------------------


def check_metric(name: str) -> Metric:
    metric = METRICS.get(name.strip().lower())
    if metric is None:
        raise ThresholdError(f"unknown metric {name!r}; use one of: {', '.join(METRICS)}")
    return metric


def check_sport(metric: Metric, sport: str | None) -> str | None:
    """The family to store ``metric`` for: ``sport``, ``all`` (every sport: ``None``) or, when
    not given, the metric's default."""
    if sport is None:
        return metric.default_sport
    value = sport.strip().lower()
    if value == ALL_SPORTS:
        if metric.sports is not None:
            raise ThresholdError(
                f"{metric.name} belongs to {', '.join(metric.sports)}; give one of them"
            )
        return None
    if value not in SPORTS:
        raise ThresholdError(f"unknown sport {sport!r}; use one of {', '.join(SPORTS)} or all")
    if metric.sports is not None and value not in metric.sports:
        raise ThresholdError(f"{metric.name} is for {', '.join(metric.sports)}, not {value}")
    return value


def check_source(source: str) -> str:
    value = source.strip().lower()
    if value not in SOURCES:
        raise ThresholdError(f"unknown source {source!r}; use one of: {', '.join(SOURCES)}")
    return value


def parse_value(metric: Metric, text: str) -> float:
    """A value from the command line. Paces also as ``m:ss`` (``4:05``, ``4:05/km``,
    ``1:45/100m``); everything else as a number in the metric's unit. Implausible values are
    refused (they are usually a unit mistake: minutes instead of seconds, a speed for a pace)."""
    raw = text.strip().lower()
    match = _PACE.match(raw)
    if match:
        if metric.pace_per is None:
            raise ThresholdError(f"{metric.name} is not a pace; give a number in {metric.unit}")
        per = match.group(3)
        if per and per.replace(" ", "") != metric.pace_per:
            raise ThresholdError(f"{metric.name} is a pace per {metric.pace_per}, not per {per}")
        value = int(match.group(1)) * 60 + float(match.group(2))
    else:
        try:
            value = float(raw.removesuffix(metric.unit).strip())
        except ValueError:
            hint = " or m:ss" if metric.pace_per else ""
            raise ThresholdError(
                f"not a value for {metric.name}: {text!r} (a number in {metric.unit}{hint})"
            ) from None
    if not math.isfinite(value) or not metric.low <= value <= metric.high:
        shown = format_value(metric.name, value) if math.isfinite(value) else text
        raise ThresholdError(
            f"{metric.name} {shown} is outside {format_value(metric.name, metric.low)} to"
            f" {format_value(metric.name, metric.high)}: check the unit ({metric.unit})"
        )
    return value


def format_value(metric: str, value: float | None) -> str:
    """``185 bpm``, ``4:05/km``, ``1:45/100m``, ``250 W``, ``52.5 ml/kg/min``, ``70.2 kg``."""
    if value is None or not math.isfinite(value):
        return "-"
    spec = METRICS.get(metric)
    if spec is None:
        return f"{value:g}"
    if spec.pace_per:
        total = round(value)
        return f"{total // 60}:{total % 60:02d}/{spec.pace_per}"
    if spec.unit == "bpm":
        return f"{value:.0f} bpm"
    if spec.unit == "w":
        return f"{value:.0f} W"
    if spec.unit == "ml_per_kg_min":
        return f"{value:.1f} ml/kg/min"
    return f"{value:.1f} {spec.unit}"


# Reading and writing --------------------------------------------------------------------------


def add(
    conn: psycopg.Connection[Any],
    metric: str,
    value: float,
    *,
    valid_from: date,
    sport: str | None = None,
    source: str = "manual",
    note: str | None = None,
) -> Threshold:
    """Store a value (already checked with :func:`parse_value` and :func:`check_sport`)."""
    spec = check_metric(metric)
    row = conn.execute(
        f"""INSERT INTO athlete_thresholds (sport, metric, value, valid_from, source, note)
            VALUES (%s, %s, %s, %s, %s, %s) RETURNING {COLUMNS}""",
        (
            sport,
            spec.name,
            float(value),
            valid_from,
            check_source(source),
            note.strip() if note and note.strip() else None,
        ),
    ).fetchone()
    assert row is not None
    return _row(row)


def delete(conn: psycopg.Connection[Any], threshold_id: int) -> Threshold:
    row = conn.execute(
        f"DELETE FROM athlete_thresholds WHERE id = %s RETURNING {COLUMNS}", (threshold_id,)
    ).fetchone()
    if row is None:
        raise ThresholdError(
            f"there is no threshold #{threshold_id} (see coach athlete thresholds history)"
        )
    return _row(row)


def history(
    conn: psycopg.Connection[Any], metric: str | None = None, sport: str | None = None
) -> list[Threshold]:
    """Every stored row, newest ``valid_from`` first. ``sport`` keeps that family's rows and
    those for every sport (``all``: only those for every sport)."""
    where, params = ["true"], []
    if metric is not None:
        where.append("metric = %s")
        params.append(check_metric(metric).name)
    if sport is not None:
        value = sport.strip().lower()
        if value == ALL_SPORTS:
            where.append("sport IS NULL")
        elif value in SPORTS:
            where.append("(sport = %s OR sport IS NULL)")
            params.append(value)
        else:
            raise ThresholdError(f"unknown sport {sport!r}; use one of {', '.join(SPORTS)} or all")
    rows = conn.execute(
        f"""SELECT {COLUMNS} FROM athlete_thresholds WHERE {" AND ".join(where)}
            ORDER BY valid_from DESC, id DESC""",
        params,
    ).fetchall()
    return [_row(r) for r in rows]


def stored(
    conn: psycopg.Connection[Any], metric: str, day: date, sport: str | None
) -> Threshold | None:
    """The stored value in force on ``day`` for ``sport`` (``None``: only rows for every
    sport): the sport's own row first, then the newest ``valid_from``, then the newest id."""
    spec = check_metric(metric)
    row = conn.execute(
        f"""SELECT {COLUMNS} FROM athlete_thresholds
            WHERE metric = %s AND valid_from <= %s
              AND (sport IS NULL OR sport = %s)
            ORDER BY (sport IS NULL), valid_from DESC, id DESC
            LIMIT 1""",
        (spec.name, day, sport),
    ).fetchone()
    return None if row is None else _row(row)


def observed_max_hr(conn: psycopg.Connection[Any], day: date) -> Threshold | None:
    """The 98th percentile of per-activity maximum heart rate over the activities with heart
    rate in the 365 days up to ``day`` (None with fewer than 5 such activities)."""
    row = conn.execute(
        """SELECT percentile_cont(%(p)s) WITHIN GROUP (ORDER BY max_hr) AS value,
                  count(*) AS n, min(local_date) AS first, max(local_date) AS last
             FROM activities
            WHERE max_hr > 0 AND local_date <= %(day)s
              AND local_date > %(day)s::date - %(days)s::integer""",
        {"p": OBSERVED_MAX_HR_PERCENTILE, "day": day, "days": OBSERVED_MAX_HR_DAYS},
    ).fetchone()
    if row is None or row["value"] is None or row["n"] < MIN_OBSERVED_ACTIVITIES:
        return None
    return Threshold(
        metric="max_hr",
        value=float(round(row["value"])),
        sport=None,
        valid_from=None,
        source=OBSERVED,
        basis=(
            f"p{OBSERVED_MAX_HR_PERCENTILE * 100:.0f} of the maximum heart rate of {row['n']}"
            f" activities, {row['first']} to {row['last']}"
        ),
        n=int(row["n"]),
    )


def observed_resting_hr(conn: psycopg.Connection[Any], day: date) -> Threshold | None:
    """The median of Garmin's daily resting heart rate over the 28 wake dates up to ``day``
    (None with fewer than 7 such days)."""
    row = conn.execute(
        """SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY resting_hr) AS value,
                  count(*) AS n, min(wake_date) AS first, max(wake_date) AS last
             FROM wellness_daily
            WHERE resting_hr > 0 AND wake_date <= %(day)s
              AND wake_date > %(day)s::date - %(days)s::integer""",
        {"day": day, "days": OBSERVED_RESTING_HR_DAYS},
    ).fetchone()
    if row is None or row["value"] is None or row["n"] < MIN_OBSERVED_NIGHTS:
        return None
    return Threshold(
        metric="resting_hr",
        value=float(round(row["value"])),
        sport=None,
        valid_from=None,
        source=OBSERVED,
        basis=f"median of {quantity(row['n'], 'day')} of Garmin's resting heart rate,"
        f" {row['first']} to {row['last']}",
        n=int(row["n"]),
    )


OBSERVERS = {"max_hr": observed_max_hr, "resting_hr": observed_resting_hr}
"""The metrics with an observed fallback."""


def resolve(
    conn: psycopg.Connection[Any],
    metric: str,
    day: date,
    sport: str | None = None,
    *,
    observe: bool = True,
) -> Threshold | None:
    """The value in force on ``day`` for ``sport``: stored (:func:`stored`), else observed
    (``max_hr`` and ``resting_hr`` only, when ``observe``), else None."""
    found = stored(conn, metric, day, sport)
    if found is None and observe and metric in OBSERVERS:
        found = OBSERVERS[metric](conn, day)
    return found


def for_sport(
    conn: psycopg.Connection[Any], day: date, sport: str | None
) -> dict[str, Threshold | None]:
    """Every metric's value in force on ``day`` for ``sport`` (None: for every sport)."""
    return {name: resolve(conn, name, day, sport) for name in METRICS}


def all_in_force(conn: psycopg.Connection[Any], day: date) -> list[Threshold]:
    """Every stored value in force on ``day``, one per metric and sport (rows for every sport
    included), plus the observed fallbacks where no row for every sport is stored."""
    rows = conn.execute(
        f"""SELECT DISTINCT ON (metric, coalesce(sport, '')) {COLUMNS}
              FROM athlete_thresholds WHERE valid_from <= %s
             ORDER BY metric, coalesce(sport, ''), valid_from DESC, id DESC""",
        (day,),
    ).fetchall()
    found = [_row(r) for r in rows]
    generic = {t.metric for t in found if t.sport is None}
    for metric, observe in OBSERVERS.items():
        if metric not in generic:
            fallback = observe(conn, day)
            if fallback is not None:
                found.append(fallback)
    order = list(METRICS)
    return sorted(
        found,
        key=lambda t: (
            order.index(t.metric) if t.metric in order else len(order),
            t.sport is not None,
            t.sport or "",
        ),
    )
