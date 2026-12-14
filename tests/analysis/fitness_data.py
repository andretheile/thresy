"""Synthetic activities, races and nights for the fitness evaluations. All values are made up.

Every helper writes through :mod:`thresy.store` (or plain SQL for races), as the sync would, and
dates lie in 2029-2030 so they never meet real data.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from tests import synthetic
from tests.analysis.synth import Phase, put_activity, records
from thresy import store
from thresy.analysis.commands import common

TODAY = date(2030, 6, 15)
"""The day the commands see as today in these tests (``common.today`` is patched)."""

RIDE = "road_biking"


def summary(
    conn: Any,
    activity_id: int,
    day: date,
    *,
    type_key: str = "running",
    distance: float = 10000.0,
    duration: float = 3000.0,
    hour: int = 7,
    **raw: Any,
) -> None:
    """An activity from its Garmin summary only (no per-second data). ``raw`` adds or overrides
    summary keys (``fastestSplit_5000=1200.0``, ``averageHR=150.0``, ...)."""
    payload = synthetic.activity(
        activity_id,
        type_key=type_key,
        start_local=f"{day.isoformat()} {hour:02d}:00:00",
        start_gmt=f"{day.isoformat()} {hour - 1:02d}:00:00",
        distance=distance,
        duration=duration,
        moving=duration,
        **raw,
    )
    if type_key != "running":
        payload["averageRunningCadenceInStepsPerMinute"] = None
    store.upsert_activity(conn, payload, source="test")


def recorded(
    conn: Any,
    activity_id: int,
    day: date,
    phases: list[Phase],
    *,
    type_key: str = "running",
    alt0: float = 100.0,
    **raw: Any,
) -> None:
    """An activity with per-second records built from ``phases`` (see tests.analysis.synth) and
    its summary from the records, plus ``raw`` keys."""
    t0 = datetime(day.year, day.month, day.day, 8, 0, tzinfo=UTC)
    recs = records(phases, t0=t0, alt0=alt0)
    put_activity(conn, activity_id, recs, t0=t0, type_key=type_key)
    if raw:
        row = conn.execute("SELECT raw FROM activities WHERE id = %s", (activity_id,)).fetchone()
        payload = dict(row["raw"]) | raw
        store.upsert_activity(conn, payload, source="test")


def race(
    conn: Any,
    day: date,
    name: str,
    distance_km: float,
    *,
    time_s: float | None = None,
    activity_id: int | None = None,
    status: str = "done",
    source: str = "official",
) -> int:
    result = None
    if time_s is not None:
        result = {"time_s": time_s, "source": source}
    row = conn.execute(
        """INSERT INTO races (date, name, distance_km, status, activity_id, result)
           VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
        (day, name, distance_km, status, activity_id, json.dumps(result) if result else None),
    ).fetchone()
    return int(row["id"])


def night(
    conn: Any, wake: date, hrv: float, *, low: float = 50.0, high: float = 70.0, rhr: int = 50
) -> None:
    payload = synthetic.hrv(wake, night_avg=round(hrv))
    payload["hrvSummary"]["baseline"] = {"balancedLow": low, "balancedUpper": high}
    store.upsert_wellness(
        conn,
        wake,
        sleep=synthetic.sleep(wake),
        hrv=payload,
        stats=synthetic.stats(wake, resting_hr=rhr),
    )


def steady(seconds: int, speed: float, hr: float, grade: float = 0.0) -> list[Phase]:
    return [Phase(seconds, speed=speed, hr=hr, grade=grade)]


@pytest.fixture
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> date:
    monkeypatch.setattr(common, "today", lambda: TODAY)
    return TODAY


def days_before(n: int) -> date:
    return TODAY - timedelta(days=n)


ROAD_10K_S = 2400.0
ROAD_HALF_S = round(ROAD_10K_S * 2.10975**1.06)
"""The road half of :func:`polluted`, at Riegel 1.06 from its road 10 km: 1:28:16."""


def polluted(conn: Any) -> None:
    """A season with two road races, a hilly trail race and a slow best inside a training run:
    the road races say 10 km in 40:00 (Riegel 1.06 between them), the others are slower than
    that for other reasons."""
    speed = 10000 / ROAD_10K_S
    road_10k = [
        Phase(1200, speed=speed, hr=(158.0, 170.0), cad=182.0),
        Phase(1200, speed=speed, hr=(170.0, 174.0), cad=182.0),
    ]
    recorded(conn, 101, days_before(20), road_10k)
    race(conn, days_before(20), "Road 10k", 10.0, time_s=ROAD_10K_S, activity_id=101)
    speed = 21097.5 / ROAD_HALF_S
    road_half = [
        Phase(600, speed=speed, hr=(145.0, 163.0), cad=180.0),
        Phase(ROAD_HALF_S - 600, speed=speed, hr=(163.0, 168.0), cad=180.0),
    ]
    recorded(conn, 102, days_before(60), road_half)
    race(conn, days_before(60), "Road half", 21.0975, time_s=ROAD_HALF_S, activity_id=102)
    # 30 km of 8 % climbs and descents on technical ground: slower than the gradients explain
    trail = [
        Phase(seconds, speed=v, hr=150.0, cad=165.0, grade=g)
        for _ in range(6)
        for seconds, v, g in ((1250, 2.0, 0.08), (1000, 2.5, -0.08))
    ]
    recorded(conn, 103, days_before(40), trail, type_key="trail_running")
    race(conn, days_before(40), "Mountain trail 30k", 30.0, time_s=13500.0, activity_id=103)
    # a long training run whose fastest half and 10 km are far from all-out
    summary(conn, 104, days_before(10), distance=28000.0, duration=9000.0, averageHR=145.0,
            fastestSplit_21098=6300.0, fastestSplit_10000=2900.0)  # fmt: skip
