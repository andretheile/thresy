"""HRV, resting heart rate and sleep over the last N days (keyed by wake date).

Given the athlete's time zone, a day's resting heart rate is marked ``resting_hr_provisional``
while Garmin can still change it (today's always; see :mod:`thresy.analysis.provisional`).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

from thresy.analysis import provisional
from thresy.analysis.data import Conn

COLUMNS = (
    "wake_date",
    "sleep_s",
    "sleep_score",
    "hrv_night_avg",
    "hrv_weekly_avg",
    "hrv_status",
    "hrv_balanced_low",
    "hrv_balanced_high",
    "resting_hr",
    "steps",
    "stress_avg",
    "body_battery_charged",
)


def _mean(values: list[Any], digits: int = 1) -> float | None:
    vals = [float(v) for v in values if v is not None]
    return round(float(np.mean(vals)), digits) if vals else None


def trend(
    conn: Conn,
    end: date,
    days: int = 28,
    *,
    zone: ZoneInfo | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Daily rows from ``end - days + 1`` to ``end`` and a summary.

    ``below_range`` marks nights whose HRV is below Garmin's balanced range (``hrv_balanced_low``
    of the same row); ``above_range`` likewise. The summary compares the means of the last 7
    days with the 7 days before.

    With ``zone`` (the athlete's time zone; ``now`` is the current time) every day also gets
    ``resting_hr_provisional``, true for a resting heart rate Garmin can still change
    (:mod:`thresy.analysis.provisional`), and the summary ``provisional_resting_hr``, the wake
    dates with such a value. Without it the result keeps its older shape.
    """
    start = end - timedelta(days=days - 1)
    rows = conn.execute(
        f"SELECT {', '.join(COLUMNS)} FROM wellness_daily"
        " WHERE wake_date BETWEEN %s AND %s ORDER BY wake_date",
        (start, end),
    ).fetchall()
    keys: tuple[str, ...] = (*COLUMNS, "below_range", "above_range")
    pending: set[date] = set()
    if zone is not None:
        keys = (*keys, "resting_hr_provisional")
        state = conn.execute(provisional.STATE_SQL, (provisional.WELLNESS_FETCHED,)).fetchone()
        pending = provisional.provisional_days(
            state["value"] if state else None,
            [r["wake_date"] for r in rows if r["resting_hr"] is not None],
            today=(now or datetime.now(UTC)).astimezone(zone).date(),
            zone=zone,
        )
    by_day = {r["wake_date"]: dict(r) for r in rows}
    daily = []
    for n in range(days):
        day = start + timedelta(days=n)
        r = by_day.get(day, {"wake_date": day})
        hrv, low, high = (
            r.get("hrv_night_avg"),
            r.get("hrv_balanced_low"),
            r.get("hrv_balanced_high"),
        )
        r["below_range"] = bool(hrv is not None and low is not None and hrv < low)
        r["above_range"] = bool(hrv is not None and high is not None and hrv > high)
        r["resting_hr_provisional"] = day in pending
        daily.append({k: r.get(k) for k in keys})

    last7 = [d for d in daily if d["wake_date"] > end - timedelta(days=7)]
    prev7 = [
        d for d in daily if end - timedelta(days=14) < d["wake_date"] <= end - timedelta(days=7)
    ]

    def block(items: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "hrv": _mean([d["hrv_night_avg"] for d in items]),
            "resting_hr": _mean([d["resting_hr"] for d in items]),
            "sleep_s": _mean([d["sleep_s"] for d in items], 0),
            "sleep_score": _mean([d["sleep_score"] for d in items]),
            "nights": sum(1 for d in items if d["sleep_s"]),
        }

    latest = next((d for d in reversed(daily) if d["hrv_night_avg"] is not None), None)
    summary = {
        "last7": block(last7),
        "prev7": block(prev7),
        "period": block(daily),
        "nights_below_range": sum(d["below_range"] for d in daily),
        "nights_above_range": sum(d["above_range"] for d in daily),
        "days_without_sleep": sum(1 for d in daily if not d["sleep_s"]),
        "latest_hrv": latest,
    }
    if zone is not None:
        summary["provisional_resting_hr"] = sorted(pending)
    return {"from": start, "to": end, "days": days, "summary": summary, "daily": daily}
