"""Whether a day's resting heart rate is still provisional.

Garmin recomputes a day's resting heart rate during that day: a value read in the morning can
be several bpm off by the afternoon. The sync fetches today's daily stats on every pass and
fetches a past day's again until it has done so late enough after the day ended, namely
``COACH_SYNC_STEPS_FINAL_AFTER_H`` hours (default 12) after local midnight
(``stats_final`` in :mod:`thresy.sync.passes`). It records the time of the last successful
fetch per wake date in ``sync_state`` under the key ``wellness_fetched`` (``stats_at``).

A day's resting heart rate counts as provisional when

* the sync recorded when it last fetched the day's stats, and that was before they count as
  final; or
* there is no such record (older days are pruned from it, imported days never had one) and the
  day is today or later in the athlete's time zone.

This module needs only the standard library and the sync's settings class, so the bridge can
use it without the analysis extras.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

WELLNESS_FETCHED = "wellness_fetched"
"""The ``sync_state`` key the sync keeps its per-day fetch times under
(:data:`thresy.sync.state.WELLNESS`)."""

STATE_SQL = "SELECT value FROM sync_state WHERE key = %s"


def final_after_h() -> float:
    """Hours after a day's local midnight from which a fetch of its stats is final, as the sync
    has it (``COACH_SYNC_STEPS_FINAL_AFTER_H``)."""
    from thresy.sync.config import SyncSettings

    return float(SyncSettings().sync_steps_final_after_h)


def stats_at(state: Any, day: date) -> datetime | None:
    """When the sync last fetched the stats of ``day``, from the ``wellness_fetched`` value."""
    if not isinstance(state, Mapping):
        return None
    info = state.get(day.isoformat())
    raw = info.get("stats_at") if isinstance(info, Mapping) else None
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=ZoneInfo("UTC"))


def is_provisional(
    day: date,
    *,
    today: date,
    fetched_at: datetime | None,
    zone: ZoneInfo,
    after_h: float | None = None,
) -> bool:
    """Whether the resting heart rate of ``day`` can still change (see the module docstring).

    ``today`` is the athlete's local date, ``fetched_at`` the sync's last fetch of the day's
    stats (:func:`stats_at`), ``after_h`` defaults to :func:`final_after_h`."""
    if fetched_at is None:
        return day >= today
    hours = final_after_h() if after_h is None else after_h
    day_end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=zone)
    return fetched_at < day_end + timedelta(hours=hours)


def provisional_days(
    state: Any, days: list[date], *, today: date, zone: ZoneInfo, after_h: float | None = None
) -> set[date]:
    """The days among ``days`` whose resting heart rate is provisional."""
    hours = final_after_h() if after_h is None else after_h
    return {
        d
        for d in days
        if is_provisional(d, today=today, fetched_at=stats_at(state, d), zone=zone, after_h=hours)
    }
