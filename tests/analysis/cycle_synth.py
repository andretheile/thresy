"""Synthetic menstrual-cycle data: Garmin's cycle payloads in the shapes that
:func:`thresy.analysis.cycle.parse_garmin` documents, and nights whose HRV, resting heart rate,
breathing rate and skin temperature follow the phase. All values are made up.

The phase here is defined on its own, not with the library: in a cycle of ``length`` days the
luteal nights are the last 14 (cycle days ``length - 13`` to ``length``).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from tests import synthetic
from thresy import store

D = date(2030, 3, 4)  # a Monday, as in tests.analysis.recovery_synth
UTC_NOON = datetime(2030, 3, 4, 12, tzinfo=UTC)


# Garmin payloads --------------------------------------------------------------------------------


def day_view(
    start: date,
    day: date,
    *,
    period: int | None = 5,
    phase: int | None = None,
    predicted_length: int | None = 28,
    predicted: bool = False,
) -> dict[str, Any]:
    """``get_menstrual_data_for_date(day)``: the day view of a cycle that started on ``start``.
    Keys with no value are left out, as Garmin does."""
    summary: dict[str, Any] = {
        "startDate": start.isoformat(),
        "dayInCycle": (day - start).days + 1,
        "periodLength": period,
        "currentPhase": phase,
        "lengthOfCurrentPhase": 6,
        "daysUntilNextPhase": 2,
        "predictedCycleLength": predicted_length,
        "cycleType": "REGULAR",
        "predictedCycle": predicted,
        "fertileWindowStart": 10,
        "lengthOfFertileWindow": 6,
    }
    return {
        "daySummary": {k: v for k, v in summary.items() if v is not None},
        "dayLog": {"calendarDate": day.isoformat(), "flow": "LIGHT", "symptoms": []},
    }


def pregnancy_view(start: date, day: date, due: date, week: int) -> dict[str, Any]:
    """A day view while Garmin's pregnancy tracking is on."""
    return {
        "daySummary": {
            "startDate": start.isoformat(),
            "dayInCycle": (day - start).days + 1,
            "currentPhase": 5,
            "predictedCycleLength": 280,
            "cycleType": "PREGNANT",
            "pregnancyCycle": True,
            "numberOfWeek": week,
            "dueDate": due.isoformat(),
            "predictedCycle": False,
        },
        "dayLog": None,
    }


def calendar(
    starts: Iterable[tuple[date, int | None]], predicted: Iterable[date] = ()
) -> dict[str, Any]:
    """``get_menstrual_calendar_data(start, end)``: the cycles of a chunk."""
    cycles: list[dict[str, Any]] = [
        {"startDate": s.isoformat(), "predictedCycle": False, "educationContentMod": 1}
        | ({"periodLength": n} if n else {})
        for s, n in starts
    ]
    cycles += [{"startDate": s.isoformat(), "predictedCycle": True} for s in predicted]
    return {
        "cycleSummaries": cycles,
        "loggedSymptomDays": [],
        "loggedOvulationDays": [],
        "loggedNoteDays": [],
    }


def put_view(conn: Any, day: date, payload: dict[str, Any]) -> None:
    store.upsert_garmin_payload(conn, "menstrual", day.isoformat(), payload, day=day)


def put_calendar(conn: Any, first: date, last: date, payload: dict[str, Any]) -> None:
    key = f"{first.isoformat()}/{last.isoformat()}"
    store.upsert_garmin_payload(conn, "menstrual_history", key, payload, day=first)


def put_snapshot(conn: Any, payload: dict[str, Any], fetched_at: datetime) -> None:
    store.upsert_garmin_payload(
        conn, "pregnancy_summary", "current", payload, fetched_at=fetched_at
    )


def log(conn: Any, day: date, kind: str = "period_start", note: str | None = None) -> int:
    row = conn.execute(
        "INSERT INTO cycle_log (date, kind, note) VALUES (%s, %s, %s) RETURNING id",
        (day, kind, note),
    ).fetchone()
    return int(row["id"])


# Nights -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Shift:
    """How the luteal nights differ from the others."""

    hrv_factor: float = 0.9
    rhr_bpm: float = 3.0
    resp: float = 0.5
    skin_c: float | None = 0.3


PLAUSIBLE = Shift()
"""Of the size the studies report (docs/analysis/recovery.md, cycle)."""
STRONG = Shift(hrv_factor=0.7, rhr_bpm=14.0, resp=2.5, skin_c=None)
"""Exaggerated, so that the phase alone matches the illness watch."""


def put_night(
    conn: Any,
    day: date,
    *,
    hrv: float,
    rhr: float,
    resp: float,
    skin: float | None = None,
) -> None:
    sleep = synthetic.sleep(day, levels=[(1, 420)])
    sleep["dailySleepDTO"]["averageRespirationValue"] = resp
    if skin is not None:
        sleep.update(
            skinTempDataExists=True,
            avgSkinTempDeviationC=skin,
            avgSkinTempDeviationF=round(skin * 1.8, 2),
        )
    else:
        sleep["skinTempDataExists"] = False
    store.upsert_wellness(
        conn,
        day,
        sleep=sleep,
        hrv=synthetic.hrv(day, night_avg=hrv),  # type: ignore[arg-type]
        stats=synthetic.stats(day, resting_hr=rhr),  # type: ignore[arg-type]
    )


def luteal(day: date, starts: list[date]) -> bool:
    """Whether ``day`` lies in the last 14 days of its cycle (``starts`` sorted, the last one
    followed by a cycle as long as the one before it)."""
    for k, start in enumerate(starts):
        nxt = starts[k + 1] if k + 1 < len(starts) else start + (start - starts[k - 1])
        if start <= day < nxt:
            return (nxt - day).days <= 14
    return False


def put_nights(
    conn: Any,
    first: date,
    last: date,
    starts: list[date],
    shift: Shift = PLAUSIBLE,
    *,
    extra: dict[date, dict[str, float]] | None = None,
) -> None:
    """Nights from ``first`` to ``last``: HRV 58/62 ms, resting HR 49/51 bpm, breathing
    13.9/14.1 per minute and skin temperature -0.05/+0.05 °C, alternating; luteal nights
    shifted by ``shift``; ``extra`` adds to single nights (``hrv_factor``, ``rhr_bpm``,
    ``resp``)."""
    day, k = first, 0
    while day <= last:
        lu = luteal(day, starts)
        hrv = (58.0 if k % 2 == 0 else 62.0) * (shift.hrv_factor if lu else 1.0)
        rhr = (49.0 if k % 2 == 0 else 51.0) + (shift.rhr_bpm if lu else 0.0)
        resp = (13.9 if k % 2 == 0 else 14.1) + (shift.resp if lu else 0.0)
        skin = None
        if shift.skin_c is not None:
            skin = (-0.05 if k % 2 == 0 else 0.05) + (shift.skin_c if lu else 0.0)
        more = (extra or {}).get(day, {})
        hrv *= more.get("hrv_factor", 1.0)
        rhr += more.get("rhr_bpm", 0.0)
        resp += more.get("resp", 0.0)
        put_night(conn, day, hrv=round(hrv, 1), rhr=rhr, resp=round(resp, 2), skin=skin)
        day += timedelta(days=1)
        k += 1


def regular_starts(n: int, *, length: int = 28, current_day: int = 22, end: date = D) -> list[date]:
    """``n`` starts ``length`` days apart, the last on the day that makes ``end`` its
    ``current_day``-th day; oldest first."""
    last = end - timedelta(days=current_day - 1)
    return [last - timedelta(days=length * (n - 1 - k)) for k in range(n)]


def athlete(
    conn: Any,
    *,
    cycles: int = 4,
    shift: Shift = PLAUSIBLE,
    source: str = "garmin",
    extra: dict[date, dict[str, float]] | None = None,
) -> list[date]:
    """``cycles`` complete 28-day cycles and the current one, ``D`` its day 22 (luteal), with 60
    nights before the first. Starts from Garmin's day views (``source="garmin"``) or the log
    (``"manual"``). Returns the starts the athlete knows of, oldest first."""
    starts = regular_starts(cycles + 1)
    # The phase pattern runs on before the first known start too.
    every = regular_starts(cycles + 4)
    put_nights(conn, starts[0] - timedelta(days=60), D, every, shift, extra=extra)
    for start in starts:
        if source == "garmin":
            # One stored day view per cycle (its first day), as the sync keeps them.
            put_view(conn, start, day_view(start, start, phase=1))
        else:
            log(conn, start)
    return starts
