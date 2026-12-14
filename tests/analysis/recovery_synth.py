"""Synthetic wellness histories, activities, plans and races for the recovery evaluations.

Everything goes through :mod:`thresy.store` with payloads shaped like Garmin's
(:mod:`tests.synthetic`). All values are made up.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from tests import synthetic
from thresy import store

D = date(2030, 3, 4)  # a Monday


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def put_day(
    conn: Any,
    day: date,
    *,
    hrv: float | None = None,
    band: tuple[float, float] = (50, 70),
    rhr: float | None = None,
    sleep_min: int | None = None,
    levels: list[tuple[int, int]] | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    offset_min: int | None = None,
    score: int = 80,
    resp: float | None = None,
) -> None:
    """One wake date: HRV night average with its balanced range, resting heart rate, sleep.

    ``sleep_min`` gives a night of light sleep only; ``levels`` (activityLevel, minutes) any
    night. ``start``/``end`` (UTC) move the sleep window, ``offset_min`` sets the payload's
    local offset, ``resp`` the night's average breathing rate."""
    sleep = None
    if sleep_min is not None or levels is not None:
        sleep = synthetic.sleep(day, levels=levels or [(1, sleep_min or 0)], score=score)
        dto = sleep["dailySleepDTO"]
        if start is not None:
            dto["sleepStartTimestampGMT"] = _ms(start)
        if end is not None:
            dto["sleepEndTimestampGMT"] = _ms(end)
        if offset_min is not None:
            dto["sleepStartTimestampLocal"] = dto["sleepStartTimestampGMT"] + offset_min * 60_000
        if resp is not None:
            dto["averageRespirationValue"] = resp
    payload = None
    if hrv is not None:
        payload = synthetic.hrv(day, night_avg=hrv)  # type: ignore[arg-type]
        payload["hrvSummary"]["baseline"].update(balancedLow=band[0], balancedUpper=band[1])
    stats = synthetic.stats(day, resting_hr=rhr) if rhr is not None else None  # type: ignore[arg-type]
    store.upsert_wellness(conn, day, sleep=sleep, hrv=payload, stats=stats)


def alternating(a: float, b: float, n: int) -> list[float]:
    return [a if k % 2 == 0 else b for k in range(n)]


def put_history(
    conn: Any,
    days: Iterable[date],
    *,
    hrv: Iterable[float] | None = None,
    rhr: Iterable[float] | None = None,
    sleep_min: Iterable[int] | None = None,
    resp: Iterable[float] | None = None,
) -> None:
    """Several wake dates at once; each series is zipped with ``days``."""
    days = list(days)

    def values(series: Iterable[Any] | None) -> list[Any]:
        return list(series) if series is not None else [None] * len(days)

    for day, h, r, s, br in zip(
        days, values(hrv), values(rhr), values(sleep_min), values(resp), strict=True
    ):
        put_day(conn, day, hrv=h, rhr=r, sleep_min=s, resp=br)


def before(day: date, n: int) -> list[date]:
    """The ``n`` dates before ``day``, oldest first."""
    return [day - timedelta(days=n - k) for k in range(n)]


def put_activity(
    conn: Any,
    activity_id: int,
    day: date,
    load: float | None,
    *,
    type_key: str = "running",
    **raw: Any,
) -> None:
    """A summary-only activity at 07:00 UTC on ``day`` with Garmin's training load (and the
    summary keys in ``raw``)."""
    start = datetime.combine(day, time(7, 0), tzinfo=UTC)
    payload = synthetic.activity(
        activity_id,
        type_key=type_key,
        start_local=start.strftime("%Y-%m-%d %H:%M:%S"),
        start_gmt=start.strftime("%Y-%m-%d %H:%M:%S"),
        activityTrainingLoad=load,
        **raw,
    )
    store.upsert_activity(conn, payload, source="test")


def put_planned(conn: Any, day: date, kind: str, status: str = "planned") -> None:
    conn.execute(
        "INSERT INTO planned_workouts (date, title, kind, status) VALUES (%s, %s, %s, %s)",
        (day, f"synthetic {kind}", kind, status),
    )


def put_race(
    conn: Any, day: date, name: str = "Sample 10k", status: str = "done", activity_id: Any = None
) -> None:
    conn.execute(
        "INSERT INTO races (date, name, status, activity_id) VALUES (%s, %s, %s, %s)",
        (day, name, status, activity_id),
    )


def stats_final(conn: Any, *days: date) -> None:
    """Record that the sync read the stats of ``days`` late enough to be final."""
    value = {d.isoformat(): {"stats_at": f"{d + timedelta(days=1)}T13:00:00+00:00"} for d in days}
    store.set_sync_state(conn, "wellness_fetched", value)


def readiness_history(conn: Any, *, with_resp: bool = False) -> None:
    """60 ordinary nights before ``D`` and a poor night to ``D``; a year of training.

    Nights D-60 .. D-1: HRV 58/62 ms, resting HR 49/51 bpm, 7 h of sleep (breathing 13.9/14.1
    per minute with ``with_resp``). Night to D: HRV 45, resting HR 56 (provisional on D),
    5 h of sleep. Activities on every day of the year before D: load 50, every seventh day
    (D-2, D-9, ...) 150, and 100 on D-7 .. D-3."""
    nights = before(D, 60)
    resp = alternating(13.9, 14.1, 60) if with_resp else [None] * 60
    for day, hrv, rhr, br in zip(
        nights, alternating(58, 62, 60), alternating(49, 51, 60), resp, strict=True
    ):
        put_day(conn, day, hrv=hrv, rhr=rhr, sleep_min=420, resp=br)
    put_day(conn, D, hrv=45, rhr=56, sleep_min=300, resp=14.0 if with_resp else None)
    for k in range(1, 366):
        day = D - timedelta(days=k)
        load = 150.0 if (k - 2) % 7 == 0 else 100.0 if k <= 7 else 50.0
        put_activity(conn, 10_000 + k, day, load)
