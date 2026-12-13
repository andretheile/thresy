"""Shared pieces of the recovery evaluations (``hrv``, ``rhr``, ``sleep``, ``readiness``,
``illness-watch``): the wellness values per wake date, baselines over the days before a day,
rolling means, streaks, hard days and races. Definitions: docs/analysis/recovery.md.

What the wellness data holds (``wellness_daily``, one row per wake date, written by
:func:`thresy.store.upsert_wellness`): Garmin's sleep totals, score, sleep window, HRV night
average with its balanced range, 7-day average and status, resting heart rate, steps, stress
and body battery, plus the raw payloads ``raw_sleep`` (``get_sleep_data``), ``raw_hrv`` and
``raw_stats``. Two values are read from ``raw_sleep.dailySleepDTO`` because no column holds
them: the night's local offset (``sleepStartTimestampLocal`` minus ``sleepStartTimestampGMT``,
as :mod:`thresy.analysis.night` does) and the night's average breathing rate
(``averageRespirationValue``, breaths per minute). Either is None where the payload lacks it.

Standard library only.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from thresy.analysis import provisional

BASELINE_DAYS = 60
"""A day's baseline is taken over the wake dates before it: ``day - 60`` to ``day - 1``."""
MIN_BASELINE_VALUES = 14
"""Fewer values than this in the baseline window give no baseline (and no z-score)."""
ROLLING_DAYS = 7
"""The rolling mean of a day covers ``day - 6`` to ``day``."""
MIN_ROLLING_VALUES = 3
"""Fewer values than this in the rolling window give no rolling mean (Plews et al. 2014:
three values a week give results equivalent to a 7-day average)."""
OWN_HISTORY_DAYS = 365
"""A value's own history: the same measure on the 365 days before it."""

HARD_LOAD_QUANTILE = 0.9
"""An activity is hard when its training load is in the top decile of the athlete's own."""
HARD_LOAD_REFERENCE_DAYS = 365
"""The decile is taken over the activities with a training load in the 365 days up to the end
of the period."""
MIN_LOAD_ACTIVITIES = 10
"""Fewer activities with a load than this give no load threshold."""
HARD_KINDS = ("threshold", "intervals", "hills", "race")
"""Planned-workout kinds that make a day hard (when an activity was recorded that day)."""
SKIPPED_STATUSES = ("skipped", "moved")
"""Planned workouts with these statuses do not make a day hard."""
RACE_STATUSES = ("done", "dnf")
"""Races that count: run (done) or started (dnf), or with an activity linked."""

DAY_COLUMNS = (
    "wake_date",
    "sleep_s",
    "sleep_score",
    "deep_s",
    "light_s",
    "rem_s",
    "awake_s",
    "sleep_start_utc",
    "sleep_end_utc",
    "hrv_night_avg",
    "hrv_weekly_avg",
    "hrv_status",
    "hrv_balanced_low",
    "hrv_balanced_high",
    "resting_hr",
)

_DTO = "raw_sleep->'dailySleepDTO'"


def _json_number(key: str) -> str:
    return f"CASE WHEN jsonb_typeof({_DTO}->'{key}') = 'number' THEN ({_DTO}->>'{key}')::float8 END"


DAY_SQL = f"""
SELECT {", ".join(DAY_COLUMNS)},
       {_json_number("sleepStartTimestampLocal")} - {_json_number("sleepStartTimestampGMT")}
         AS offset_ms,
       CASE WHEN sleep_s > 0 THEN {_json_number("averageRespirationValue")} END AS resp_rate
FROM wellness_daily
WHERE wake_date BETWEEN %s AND %s
ORDER BY wake_date
"""


def load_days(conn: Any, start: date, end: date) -> dict[date, dict[str, Any]]:
    """The ``wellness_daily`` values of the wake dates ``start`` to ``end`` (the columns of
    :data:`DAY_COLUMNS` plus ``offset_ms`` and ``resp_rate``; see the module docstring), keyed
    by wake date. Days without a row are missing."""
    rows = conn.execute(DAY_SQL, (start, end)).fetchall()
    return {r["wake_date"]: dict(r) for r in rows}


def series(days: Mapping[date, Mapping[str, Any]], key: str) -> dict[date, float]:
    """``{wake_date: value}`` of one column, without the days where it is missing."""
    out: dict[date, float] = {}
    for day, row in days.items():
        value = row.get(key)
        if value is not None and math.isfinite(float(value)):
            out[day] = float(value)
    return out


def date_range(start: date, end: date) -> list[date]:
    return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def window(values: Mapping[date, float], first: date, last: date) -> list[float]:
    """The values of the days ``first`` to ``last`` (inclusive), in date order."""
    return [values[d] for d in date_range(first, last) if d in values]


@dataclass(frozen=True)
class Baseline:
    """Mean and sample SD of a measure over the days before a day."""

    mean: float
    sd: float | None
    n: int

    def z(self, value: float | None) -> float | None:
        if value is None or not self.sd:
            return None
        return (value - self.mean) / self.sd


def baseline(
    values: Mapping[date, float],
    day: date,
    *,
    days: int = BASELINE_DAYS,
    min_n: int = MIN_BASELINE_VALUES,
) -> Baseline | None:
    """The baseline of ``day``: mean and sample SD of ``values`` on ``day - days`` to
    ``day - 1`` (the day itself left out), None with fewer than ``min_n`` values."""
    xs = window(values, day - timedelta(days=days), day - timedelta(days=1))
    if len(xs) < max(min_n, 1):
        return None
    sd = statistics.stdev(xs) if len(xs) > 1 else None
    return Baseline(mean=statistics.fmean(xs), sd=sd, n=len(xs))


def rolling(
    values: Mapping[date, float],
    day: date,
    *,
    days: int = ROLLING_DAYS,
    min_n: int = MIN_ROLLING_VALUES,
) -> list[float] | None:
    """The values of ``day - days + 1`` to ``day``, None with fewer than ``min_n``."""
    xs = window(values, day - timedelta(days=days - 1), day)
    return xs if len(xs) >= min_n else None


def verdict(z: float | None, limit: float) -> str | None:
    """``low`` below ``-limit``, ``high`` above ``limit``, else ``normal``; None without z."""
    if z is None:
        return None
    if z < -limit:
        return "low"
    if z > limit:
        return "high"
    return "normal"


def rounded(value: float | None, digits: int = 1) -> float | None:
    """``value`` rounded, None if missing; a value that rounds to zero is ``0.0``, never
    ``-0.0``."""
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), digits) + 0.0


def streaks(days: Iterable[date], flags: Mapping[date, bool | None]) -> dict[str, Any]:
    """Runs of consecutive wake dates whose flag is true. A day whose flag is false or missing
    (no value that day) ends a run.

    Returns ``runs`` (every run: ``from``, ``to``, ``days``), ``longest`` (days of the longest
    run), ``current`` (days of the run that ends on the last day with a value, 0 if that day is
    not flagged) and ``current_from``."""
    ordered = sorted(days)
    runs: list[dict[str, Any]] = []
    for day in ordered:
        if not flags.get(day):
            continue
        if runs and runs[-1]["to"] == day - timedelta(days=1):
            runs[-1]["to"] = day
            runs[-1]["days"] += 1
        else:
            runs.append({"from": day, "to": day, "days": 1})
    last = next((d for d in reversed(ordered) if flags.get(d) is not None), None)
    current = next((r for r in runs if last is not None and r["to"] == last), None)
    return {
        "current": current["days"] if current else 0,
        "current_from": current["from"] if current else None,
        "longest": max((r["days"] for r in runs), default=0),
        "runs": runs,
    }


def local_time(ts: datetime | None, offset_ms: float | None, zone: ZoneInfo) -> datetime | None:
    """A UTC timestamp as naive local time: with the night's own offset from Garmin's sleep
    payload, else in ``zone``."""
    if ts is None:
        return None
    if offset_ms is not None:
        return ts.astimezone(UTC).replace(tzinfo=None) + timedelta(milliseconds=offset_ms)
    return ts.astimezone(zone).replace(tzinfo=None)


def provisional_rhr(
    conn: Any, days: Iterable[date], zone: ZoneInfo, now: datetime | None = None
) -> set[date]:
    """The days among ``days`` whose resting heart rate is still provisional
    (:mod:`thresy.analysis.provisional`)."""
    state = conn.execute(provisional.STATE_SQL, (provisional.WELLNESS_FETCHED,)).fetchone()
    return provisional.provisional_days(
        state["value"] if state else None,
        list(days),
        today=(now or datetime.now(UTC)).astimezone(zone).date(),
        zone=zone,
    )


# Hard days and races ---------------------------------------------------------------------------


def hard_load_threshold(conn: Any, end: date) -> dict[str, Any]:
    """The training load from which an activity counts as hard: the 90th percentile
    (:data:`HARD_LOAD_QUANTILE`) of the loads of the activities in the 365 days up to ``end``.
    ``value`` is None with fewer than :data:`MIN_LOAD_ACTIVITIES` activities."""
    row = conn.execute(
        "SELECT percentile_cont(%s) WITHIN GROUP (ORDER BY training_load) AS p, count(*) AS n"
        " FROM training_log WHERE training_load > 0 AND local_date BETWEEN %s AND %s",
        (HARD_LOAD_QUANTILE, end - timedelta(days=HARD_LOAD_REFERENCE_DAYS - 1), end),
    ).fetchone()
    n = int(row["n"]) if row else 0
    value = float(row["p"]) if row and row["p"] is not None and n >= MIN_LOAD_ACTIVITIES else None
    return {
        "training_load": rounded(value, 1),
        "quantile": HARD_LOAD_QUANTILE,
        "activities": n,
        "from": end - timedelta(days=HARD_LOAD_REFERENCE_DAYS - 1),
        "to": end,
    }


def hard_days(
    conn: Any, start: date, end: date, *, threshold: float | None = None
) -> dict[date, dict[str, Any]]:
    """Races and hard days from ``start`` to ``end``, keyed by local date.

    A day is hard when an activity on it has a training load at or above ``threshold``
    (default :func:`hard_load_threshold` of ``end``), when a planned workout of a kind in
    :data:`HARD_KINDS` that was not skipped or moved lies on it and an activity was recorded
    that day, or when a race was run on it (status done or dnf, or an activity linked). Each
    day: ``date``, ``reasons`` (``race``, ``load``, ``planned``), ``race`` (its name),
    ``planned`` (the kinds) and ``training_load`` (the day's largest)."""
    if threshold is None:
        threshold = hard_load_threshold(conn, end)["training_load"]
    out: dict[date, dict[str, Any]] = {}

    def entry(day: date) -> dict[str, Any]:
        return out.setdefault(
            day, {"date": day, "reasons": [], "race": None, "planned": [], "training_load": None}
        )

    loads = conn.execute(
        "SELECT local_date, max(training_load) AS load FROM training_log"
        " WHERE local_date BETWEEN %s AND %s AND training_load > 0 GROUP BY local_date",
        (start, end),
    ).fetchall()
    max_load = {r["local_date"]: float(r["load"]) for r in loads}
    if threshold is not None:
        for day, load in max_load.items():
            if load >= threshold:
                entry(day)["reasons"].append("load")
    planned = conn.execute(
        "SELECT p.date, p.kind FROM planned_workouts p"
        " WHERE p.date BETWEEN %s AND %s AND p.kind = ANY(%s) AND NOT (p.status = ANY(%s))"
        " AND EXISTS (SELECT 1 FROM training_log a WHERE a.local_date = p.date)"
        " ORDER BY p.date, p.id",
        (start, end, list(HARD_KINDS), list(SKIPPED_STATUSES)),
    ).fetchall()
    for r in planned:
        e = entry(r["date"])
        if "planned" not in e["reasons"]:
            e["reasons"].append("planned")
        if r["kind"] not in e["planned"]:
            e["planned"].append(r["kind"])
    races = conn.execute(
        "SELECT date, name FROM races WHERE date BETWEEN %s AND %s"
        " AND (status = ANY(%s) OR activity_id IS NOT NULL) ORDER BY date, id",
        (start, end, list(RACE_STATUSES)),
    ).fetchall()
    for r in races:
        e = entry(r["date"])
        if "race" not in e["reasons"]:
            e["reasons"].insert(0, "race")
        e["race"] = e["race"] or r["name"]
    for day, e in out.items():
        e["training_load"] = rounded(max_load.get(day), 1)
    return dict(sorted(out.items()))
