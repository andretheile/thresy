"""Synthetic rides and pool swims for the sport evaluations. All values are made up.

A ride is a list of :class:`tests.analysis.synth.Phase` objects (``cad`` is the cadence in rpm
here, ``power`` in watts) stored with per-second records; ``indoor=True`` makes it an
``indoor_cycling`` ride without positions. A pool swim is a list of lengths built with
:func:`swim_lengths` from blocks such as ``("freestyle", 8, 30.0, 15)`` (8 lengths of 30 s
with 15 strokes each) and ``("rest", 30.0)``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from tests import synthetic
from tests.analysis.synth import Phase, records
from thresy import store
from thresy.fit import Length


def critical_power_effort(seconds: int, cp: float = 250.0, w_prime: float = 20000.0) -> float:
    """The power a maximal effort of ``seconds`` holds on the line P = CP + W' / t."""
    return cp + w_prime / seconds


def ride(
    conn: Any,
    activity_id: int,
    day: date,
    phases: list[Phase],
    *,
    indoor: bool = False,
    type_key: str | None = None,
    name: str = "Synthetic Ride",
    hour: int = 8,
    **raw: Any,
) -> None:
    """A ride with per-second records from ``phases`` (cadence in rpm), plus summary ``raw``
    keys (``averageHR``, ``avgPower``, ``normPower`` ...)."""
    t0 = datetime(day.year, day.month, day.day, hour, 0, tzinfo=UTC)
    recs = [replace(r, cadence_spm=None, cadence_rpm=r.cadence_spm) for r in records(phases, t0=t0)]
    if indoor:
        recs = [replace(r, lat=None, lon=None) for r in recs]
    payload = synthetic.activity(
        activity_id,
        type_key=type_key or ("indoor_cycling" if indoor else "road_biking"),
        start_local=(t0 + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"),
        start_gmt=t0.strftime("%Y-%m-%d %H:%M:%S"),
        distance=recs[-1].dist_m if recs else 0.0,
        duration=recs[-1].elapsed_s if recs else 0.0,
        moving=recs[-1].elapsed_s if recs else 0.0,
        name=name,
        averageRunningCadenceInStepsPerMinute=None,
        **raw,
    )
    store.upsert_activity(conn, payload, source="test")
    store.replace_activity_records(conn, activity_id, recs, [])


def summary_ride(
    conn: Any,
    activity_id: int,
    day: date,
    *,
    type_key: str = "road_biking",
    duration: float = 3600.0,
    name: str = "Summary Ride",
    **raw: Any,
) -> None:
    """A ride from its Garmin summary only (no records)."""
    payload = synthetic.activity(
        activity_id,
        type_key=type_key,
        start_local=f"{day.isoformat()} 09:00:00",
        start_gmt=f"{day.isoformat()} 08:00:00",
        distance=duration * 8.0,
        duration=duration,
        moving=duration,
        name=name,
        averageRunningCadenceInStepsPerMinute=None,
        **raw,
    )
    store.upsert_activity(conn, payload, source="test")


def cp_session(cp: float = 250.0, w_prime: float = 20000.0) -> list[Phase]:
    """Warm-up, then maximal efforts of 3, 5, 7, 10, 15 and 20 min on the line P = CP + W'/t,
    each followed by 15 min easy at 100 W, at 9 m/s and 90 rpm."""
    phases = [Phase(600, speed=8.0, hr=120.0, cad=85.0, power=150.0)]
    for minutes in (3, 5, 7, 10, 15, 20):
        seconds = minutes * 60
        power = critical_power_effort(seconds, cp, w_prime)
        phases.append(Phase(seconds, speed=10.0, hr=165.0, cad=92.0, power=power))
        phases.append(Phase(900, speed=7.0, hr=125.0, cad=85.0, power=100.0))
    return phases


def steady_rider(conn: Any) -> None:
    """Rides of an athlete who rides steadily and seldom all-out: best 20 min 248 W, 30 min
    246 W, 60 min 239 W (from one long ride on 2030-05-20), 5 min 290 W and 10 min 262 W
    (from shorter efforts on 2030-05-13), all indoors."""
    efforts = [
        Phase(600, speed=0.0, hr=125.0, cad=88.0, power=150.0),
        Phase(300, speed=0.0, hr=165.0, cad=95.0, power=290.0),
        Phase(600, speed=0.0, hr=125.0, cad=88.0, power=150.0),
        Phase(600, speed=0.0, hr=160.0, cad=92.0, power=262.0),
        Phase(300, speed=0.0, hr=125.0, cad=88.0, power=150.0),
    ]
    ride(conn, 101, date(2030, 5, 13), efforts, indoor=True, name="Short Efforts")
    long_ride = [
        Phase(300, speed=0.0, hr=125.0, cad=88.0, power=150.0),
        Phase(1200, speed=0.0, hr=155.0, cad=90.0, power=248.0),
        Phase(600, speed=0.0, hr=157.0, cad=90.0, power=242.0),
        Phase(1800, speed=0.0, hr=158.0, cad=89.0, power=232.0),
        Phase(300, speed=0.0, hr=130.0, cad=85.0, power=120.0),
    ]
    ride(conn, 102, date(2030, 5, 20), long_ride, indoor=True, name="Steady Hour")


def swim_lengths(blocks: list[tuple[Any, ...]], start: datetime | None = None) -> list[Length]:
    """Lengths from blocks: ``(stroke, n, seconds, strokes)`` for ``n`` active lengths (seconds
    may be a list, one per length) and ``("rest", seconds)`` for an idle length."""
    t = start or datetime(2030, 3, 4, 17, 0, tzinfo=UTC)
    out: list[Length] = []
    for block in blocks:
        if block[0] == "rest":
            seconds = float(block[1])
            out.append(Length(len(out) + 1, t, seconds, seconds, "idle", None, None, None, None))
            t += timedelta(seconds=seconds)
            continue
        stroke, n, seconds, strokes = block
        times = seconds if isinstance(seconds, list) else [seconds] * n
        for s in times:
            out.append(
                Length(
                    len(out) + 1,
                    t,
                    float(s),
                    float(s),
                    "active",
                    stroke,
                    strokes,
                    None,
                    strokes / s * 60 if strokes else None,
                )
            )
            t += timedelta(seconds=s)
    return out


def swim(
    conn: Any,
    activity_id: int,
    day: date,
    lengths: list[Length],
    *,
    pool_m: float = 25.0,
    name: str = "Pool Swim",
) -> None:
    """A pool swim with its lengths (no per-second records)."""
    active = [x for x in lengths if x.length_type == "active"]
    payload = synthetic.activity(
        activity_id,
        type_key="lap_swimming",
        start_local=f"{day.isoformat()} 18:00:00",
        start_gmt=f"{day.isoformat()} 17:00:00",
        distance=pool_m * len(active),
        duration=sum(x.duration_s or 0.0 for x in lengths),
        moving=sum(x.duration_s or 0.0 for x in active),
        name=name,
        poolLength=pool_m * 100,
        unitOfPoolLength={"unitKey": "meter"},
        activeLengths=len(active),
        averageRunningCadenceInStepsPerMinute=None,
    )
    store.upsert_activity(conn, payload, source="test")
    store.replace_activity_records(conn, activity_id, [], [], lengths=lengths)
