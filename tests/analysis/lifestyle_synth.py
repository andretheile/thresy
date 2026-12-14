"""Synthetic Garmin lifestyle-logging and stress payloads, and lifestyle log rows.

The payloads have the shapes of real ones (docs/analysis/recovery.md, lifestyle and night
context): ``get_lifestyle_logging_data`` and ``get_stress_data``. All values are made up.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from thresy import store

ALCOHOL = (1, "Alcohol", "LIFESTYLE")
LATE_CAFFEINE = (42, "Late Caffeine", "LIFESTYLE")
LATE_MEALS = (6, "Late Meals", "LIFESTYLE")
HEAVY_MEALS = (5, "Heavy Meals", "LIFESTYLE")
TRAVEL = (41, "Traveling/Vacation", "LIFE_STATUS")
ILLNESS = (35, "Illness", "LIFE_STATUS")
HEALTHY_MEALS = (4, "Healthy Meals", "LIFESTYLE")
MORNING_CAFFEINE = (2, "Morning Caffeine", "LIFESTYLE")


def behaviour(
    spec: tuple[int, str, str],
    status: str | None = "YES",
    amounts: Iterable[tuple[str, int]] = (),
    *,
    sleep_related: bool = False,
) -> dict[str, Any]:
    """One entry of ``dailyLogsReport``; ``amounts`` as (sub-type name, amount) makes it a
    counted behaviour."""
    ident, name, category = spec
    amounts = list(amounts)
    item: dict[str, Any] = {
        "behaviourId": ident,
        "measurementType": "QUANTITY" if amounts else "NONE",
        "name": name,
        "category": category,
        "sleepRelated": sleep_related,
    }
    if status is not None:
        item["logStatus"] = status
    if amounts:
        item["details"] = [
            {"subTypeId": k + 1, "subTypeName": sub, "amount": n}
            for k, (sub, n) in enumerate(amounts)
        ]
    return item


def day_log(day: date, *items: dict[str, Any]) -> dict[str, Any]:
    """get_lifestyle_logging_data(day)."""
    return {
        "calendarDate": day.isoformat(),
        "dailyLogsReport": [{**i, "calendarDate": day.isoformat()} for i in items] or None,
        "completionStats": [
            {"calendarDate": day.isoformat(), "totalTracking": len(items), "completedTracking": 1}
        ],
    }


def put_garmin(conn: Any, day: date, *items: dict[str, Any]) -> None:
    store.upsert_garmin_payload(
        conn, "lifestyle_logging", day.isoformat(), day_log(day, *items), day=day
    )


def log(
    conn: Any,
    day: date,
    kind: str,
    amount: float | None = None,
    at: time | None = None,
    note: str | None = None,
) -> int:
    row = conn.execute(
        "INSERT INTO lifestyle_log (date, kind, amount, time, note) VALUES (%s, %s, %s, %s, %s)"
        " RETURNING id",
        (day, kind, amount, at, note),
    ).fetchone()
    return int(row["id"])


def stress_day(day: date, levels: dict[time, int], *, default: int = 25) -> dict[str, Any]:
    """get_stress_data(day) in UTC: a level every 3 minutes from 00:00 to 24:00; ``levels``
    sets the level from a time of day on (until the next one), ``-1`` and ``-2`` are no
    reading."""
    start = datetime.combine(day, time(0), tzinfo=UTC)
    marks = sorted(levels.items())
    values = []
    for k in range(480):
        ts = start + timedelta(minutes=3 * k)
        level = default
        for at, value in marks:
            if ts.time() >= at:
                level = value
        values.append([int(ts.timestamp() * 1000), level])
    return {
        "calendarDate": day.isoformat(),
        "startTimestampGMT": start.strftime("%Y-%m-%dT%H:%M:%S.0"),
        "endTimestampGMT": (start + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S.0"),
        "startTimestampLocal": start.strftime("%Y-%m-%dT%H:%M:%S.0"),
        "maxStressLevel": max(v for _, v in values),
        "avgStressLevel": default,
        "stressChartValueOffset": 1,
        "stressChartYAxisOrigin": -1,
        "stressValueDescriptorsDTOList": [
            {"key": "timestamp", "index": 0},
            {"key": "stressLevel", "index": 1},
        ],
        "stressValuesArray": values,
        "bodyBatteryValueDescriptorsDTOList": [
            {"bodyBatteryValueDescriptorIndex": 0, "bodyBatteryValueDescriptorKey": "timestamp"}
        ],
        "bodyBatteryValuesArray": [[values[0][0], "MEASURED", 50, 2.0]],
    }


def put_stress(conn: Any, day: date, levels: dict[time, int], *, default: int = 25) -> None:
    store.upsert_garmin_payload(
        conn, "stress", day.isoformat(), stress_day(day, levels, default=default), day=day
    )
