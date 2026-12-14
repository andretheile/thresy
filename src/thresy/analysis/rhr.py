"""Resting heart rate against its 7- and 60-day baselines.

The measure is Garmin's daily resting heart rate (``wellness_daily.resting_hr``, bpm) per
wake date. Definitions (docs/analysis/recovery.md, ``rhr``):

* A day's resting heart rate is **provisional** while Garmin can still change it (today's
  always; :mod:`thresy.analysis.provisional`). Provisional values are shown and marked, but
  left out of every baseline and of the 7-day trend.
* **60-day baseline**: mean and sample SD of the final values on the 60 days before the day
  (at least 14). ``z`` = (value - mean) / SD; the day is **elevated** when z ≥
  :data:`ELEVATED_Z`.
* **7-day baseline**: the mean of the final values on the 7 days before the day (at least
  three); ``delta_7_bpm`` is the value minus it.
* **Trend**: the mean of the final values of the last 7 days of the period against the
  60-day baseline of its last day, in bpm and in SDs.

Standard library only.
"""

from __future__ import annotations

import statistics
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from thresy.analysis import recovery_common as rc
from thresy.analysis.own_history import own_history

ELEVATED_Z = 1.0
"""A day is elevated when its resting heart rate lies at least 1 SD above the 60-day mean."""
LOW_Z = -1.0
"""A day is low when its resting heart rate lies at least 1 SD below the 60-day mean."""


def verdict(z: float | None) -> str | None:
    """``high`` at z ≥ :data:`ELEVATED_Z`, ``low`` at z ≤ :data:`LOW_Z`, else ``normal``."""
    if z is None:
        return None
    if z >= ELEVATED_Z:
        return "high"
    if z <= LOW_Z:
        return "low"
    return "normal"


class Days:
    """Resting heart rate per wake date, with the final (not provisional) values apart."""

    def __init__(self, days: dict[date, dict[str, Any]], pending: set[date]) -> None:
        self.values = rc.series(days, "resting_hr")
        self.pending = pending
        self.final = {d: v for d, v in self.values.items() if d not in pending}

    def day(self, day: date) -> dict[str, Any]:
        value = self.values.get(day)
        base60 = rc.baseline(self.final, day)
        week = day - timedelta(days=rc.ROLLING_DAYS)
        before7 = rc.window(self.final, week, day - timedelta(days=1))
        mean7 = statistics.fmean(before7) if len(before7) >= rc.MIN_ROLLING_VALUES else None
        z = base60.z(value) if base60 else None
        return {
            "wake_date": day,
            "resting_hr": value,
            "provisional": day in self.pending,
            "baseline_60_bpm": rc.rounded(base60.mean, 1) if base60 else None,
            "sd_60_bpm": rc.rounded(base60.sd, 2) if base60 else None,
            "baseline_60_days": base60.n if base60 else 0,
            "baseline_7_bpm": rc.rounded(mean7, 1),
            "delta_60_bpm": rc.rounded(value - base60.mean, 1)
            if value is not None and base60
            else None,
            "delta_7_bpm": rc.rounded(value - mean7, 1)
            if value is not None and mean7 is not None
            else None,
            "z": rc.rounded(z, 2),
            "verdict": verdict(z),
            "elevated": None if z is None else z >= ELEVATED_Z,
        }


def days_with_pending(
    conn: Any, start: date, end: date, zone: ZoneInfo, now: datetime | None
) -> tuple[dict[date, dict[str, Any]], set[date]]:
    """The wellness rows of ``start`` to ``end`` and the days whose resting HR is provisional."""
    rows = rc.load_days(conn, start, end)
    pending = rc.provisional_rhr(
        conn, [d for d, r in rows.items() if r.get("resting_hr") is not None], zone, now
    )
    return rows, pending


def analyze(
    conn: Any,
    end: date,
    days: int = 28,
    *,
    zone: ZoneInfo,
    now: datetime | None = None,
    cycle: Any = None,
) -> dict[str, Any]:
    """Resting heart rate of the wake dates ``end - days + 1`` to ``end`` (see the module
    docstring).

    ``cycle`` (a :class:`thresy.analysis.cycle.CycleModel` with a pattern, or None) adds the
    ``cycle`` object when the phase of the latest day is known: context only, no verdict
    changes."""
    start = end - timedelta(days=days - 1)
    history_start = end - timedelta(days=rc.OWN_HISTORY_DAYS)
    load_from = min(start - timedelta(days=rc.BASELINE_DAYS), history_start)
    rows, pending = days_with_pending(conn, load_from, end, zone, now)
    data = Days(rows, pending)
    period = rc.date_range(start, end)
    daily = [data.day(d) for d in period]
    by_day = {d["wake_date"]: d for d in daily}

    latest_day = max((d for d in data.values if d <= end), default=None)
    latest = None
    if latest_day is not None and latest_day >= start:
        latest = dict(by_day[latest_day])
        earlier = rc.window(data.final, history_start, latest_day - timedelta(days=1))
        latest["own_history"] = own_history(latest["resting_hr"], earlier, better="lower", digits=1)

    last7 = rc.window(data.final, end - timedelta(days=rc.ROLLING_DAYS - 1), end)
    base_end = rc.baseline(data.final, end)
    mean7 = statistics.fmean(last7) if len(last7) >= rc.MIN_ROLLING_VALUES else None
    trend = {
        "from": end - timedelta(days=rc.ROLLING_DAYS - 1),
        "to": end,
        "mean_7_bpm": rc.rounded(mean7, 1),
        "days": len(last7),
        "baseline_60_bpm": rc.rounded(base_end.mean, 1) if base_end else None,
        "sd_60_bpm": rc.rounded(base_end.sd, 2) if base_end else None,
        "baseline_60_days": base_end.n if base_end else 0,
        "delta_bpm": rc.rounded(mean7 - base_end.mean, 1)
        if mean7 is not None and base_end
        else None,
        "z": rc.rounded(base_end.z(mean7), 2) if mean7 is not None and base_end else None,
    }
    flags = {d["wake_date"]: d["elevated"] for d in daily}
    elevated = rc.streaks(period, flags)
    current_days = rc.date_range(elevated["current_from"], end) if elevated["current"] else []
    elevated["current_includes_provisional"] = any(d in pending for d in current_days)
    result = {
        "from": start,
        "to": end,
        "days": days,
        "latest": latest,
        "trend": trend,
        "streaks": {"elevated": elevated},
        "summary": {
            "days_with_value": sum(1 for d in daily if d["resting_hr"] is not None),
            "days_elevated": sum(1 for d in daily if d["elevated"]),
            "mean_bpm": rc.rounded(
                statistics.fmean(v for d in daily if (v := d["resting_hr"]) is not None), 1
            )
            if any(d["resting_hr"] is not None for d in daily)
            else None,
        },
        "provisional_resting_hr": sorted(d for d in pending if start <= d <= end),
        "daily": daily,
        "constants": {
            "baseline_days": rc.BASELINE_DAYS,
            "min_baseline_days": rc.MIN_BASELINE_VALUES,
            "rolling_days": rc.ROLLING_DAYS,
            "elevated_z": ELEVATED_Z,
        },
    }
    adj = cycle.adjustment(latest_day) if cycle is not None and latest is not None else None
    if adj is not None:
        from thresy.analysis import cycle as cy

        result["cycle"] = cy.rhr_context(adj, data.final, data.values.get(latest_day), latest_day)
    return result
