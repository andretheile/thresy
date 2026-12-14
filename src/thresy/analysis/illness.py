"""Illness watch: the early-warning pattern of a raised resting heart rate, a low HRV and a
raised night breathing rate. A training signal, not a diagnosis.

Per wake date, three components (docs/analysis/recovery.md, ``illness-watch``):

* ``resting_hr`` fires when the day's resting heart rate is at least :data:`RHR_UP_BPM` above
  the mean of the final values of the 60 days before, on at least :data:`RHR_MIN_DAYS`
  consecutive days ending that day (a provisional value counts and is marked);
* ``hrv`` fires when the night's ln(rMSSD) lies below its 60-night baseline by more than
  :data:`HRV_Z` SD (as ``below_baseline`` in :mod:`thresy.analysis.hrv`);
* ``resp_rate`` fires when the night's average breathing rate (Garmin's
  ``averageRespirationValue`` in the stored sleep payload) is at least
  :data:`RESP_RATE_UP` breaths per minute above the mean of the 60 nights before. The
  component is left out when no night in the data has a breathing rate.

A day **matches** when at least :data:`MIN_COMPONENTS` components fire on it.

With a menstrual-cycle model (``cycle``: tracking on and the athlete's own pattern from 3
cycles; :mod:`thresy.analysis.cycle`), a day whose phase is known has the usual shift of its
phase taken out of the three deltas before the thresholds: ``fired`` and ``match`` are after
the adjustment, ``fired_unadjusted`` and ``match_unadjusted`` before it, and the raw values stay.

Standard library only.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from thresy.analysis import hrv as hv
from thresy.analysis import recovery_common as rc
from thresy.analysis import rhr as rh

RHR_UP_BPM = 5.0
"""Resting heart rate at least 5 bpm above its baseline ..."""
RHR_MIN_DAYS = 2
"""... on at least 2 consecutive days."""
HRV_Z = hv.NIGHT_Z_LIMIT
"""The night's ln(rMSSD) more than 1 SD below its baseline."""
RESP_RATE_UP = 1.0
"""The night's breathing rate at least 1 breath per minute above its baseline."""
MIN_COMPONENTS = 2
"""Components that must fire on the same day for a match."""
NOTE = (
    "a training signal, not a diagnosis: it says the body is under more strain than usual,"
    " for whatever reason (illness, poor sleep, alcohol, heat, a hard block, travel)"
)
COMPONENTS = ("resting_hr", "hrv", "resp_rate")


def watch(
    conn: Any,
    end: date,
    days: int = 14,
    *,
    zone: ZoneInfo,
    now: datetime | None = None,
    cycle: Any = None,
) -> dict[str, Any]:
    """The components of every wake date from ``end - days + 1`` to ``end`` and the days that
    match (see the module docstring)."""
    start = end - timedelta(days=days - 1)
    load_from = start - timedelta(days=rc.BASELINE_DAYS + rc.ROLLING_DAYS)
    rows, pending = rh.days_with_pending(conn, load_from, end, zone, now)
    rhr = rh.Days(rows, pending)
    nights = hv.Nights(rows)
    resp = rc.series(rows, "resp_rate")
    with_resp = bool(resp)
    available = [c for c in COMPONENTS if c != "resp_rate" or with_resp]

    def rhr_up(day: date) -> tuple[bool | None, float | None, float | None]:
        value = rhr.values.get(day)
        base = rc.baseline(rhr.final, day)
        if value is None or base is None:
            return None, None, None
        delta = value - base.mean
        return delta >= RHR_UP_BPM, base.mean, delta

    def fire(up_run: int, hrv_z: float | None, r_delta: float | None) -> list[str]:
        fired = []
        if up_run >= RHR_MIN_DAYS:
            fired.append("resting_hr")
        if hrv_z is not None and hrv_z < -HRV_Z:
            fired.append("hrv")
        if r_delta is not None and r_delta >= RESP_RATE_UP:
            fired.append("resp_rate")
        return fired

    out = []
    run = run_adj = 0
    for day in rc.date_range(start - timedelta(days=RHR_MIN_DAYS - 1), end):
        up, base_mean, delta = rhr_up(day)
        adj = cycle.adjustment(day) if cycle is not None else None
        delta_adj = delta - adj.resting_hr_bpm if adj and delta is not None else delta
        run = run + 1 if up else 0
        run_adj = run_adj + 1 if delta_adj is not None and delta_adj >= RHR_UP_BPM else 0
        if day < start:
            continue
        n = nights.night(day)
        rb = rc.baseline(resp, day)
        r_value = resp.get(day)
        r_delta = r_value - rb.mean if r_value is not None and rb else None
        fired = fire(run, n["_z"], r_delta)
        row: dict[str, Any] = {}
        if adj is not None:
            base_ln = rc.baseline(nights.ln, day)
            z_adj = n["_z"]
            if z_adj is not None and base_ln is not None and base_ln.sd:
                z_adj -= adj.hrv_ln / base_ln.sd
            r_adj = r_delta - adj.resp_rate if r_delta is not None else None
            row = {
                "cycle_day": adj.cycle_day,
                "cycle_phase": adj.phase,
                "resting_hr_delta_adjusted_bpm": rc.rounded(delta_adj, 1),
                "resting_hr_up_days_adjusted": run_adj,
                "hrv_z_adjusted": rc.rounded(z_adj, 2),
                "resp_rate_delta_adjusted": rc.rounded(r_adj, 1),
                "fired_unadjusted": fired,
                "match_unadjusted": len(fired) >= MIN_COMPONENTS,
            }
            fired = fire(run_adj, z_adj, r_adj)
        out.append(
            {
                "wake_date": day,
                "resting_hr": rhr.values.get(day),
                "resting_hr_baseline_bpm": rc.rounded(base_mean, 1),
                "resting_hr_delta_bpm": rc.rounded(delta, 1),
                "resting_hr_up_days": run,
                "provisional": day in pending,
                "hrv_ms": n["hrv_ms"],
                "hrv_z": n["z"],
                "resp_rate": rc.rounded(r_value, 1),
                "resp_rate_baseline": rc.rounded(rb.mean, 1) if rb else None,
                "resp_rate_delta": rc.rounded(r_delta, 1),
                "fired": fired,
                "match": len(fired) >= MIN_COMPONENTS,
                **row,
            }
        )
    matches = [d["wake_date"] for d in out if d["match"]]
    result = {
        "from": start,
        "to": end,
        "days": days,
        "components": available,
        "resp_rate_available": with_resp,
        "matches": matches,
        "latest": out[-1] if out else None,
        "daily": out,
        "thresholds": {
            "rhr_up_bpm": RHR_UP_BPM,
            "rhr_min_days": RHR_MIN_DAYS,
            "hrv_z": -HRV_Z,
            "resp_rate_up": RESP_RATE_UP,
            "min_components": MIN_COMPONENTS,
            "baseline_days": rc.BASELINE_DAYS,
        },
        "note": NOTE,
    }
    adjusted = [d for d in out if "match_unadjusted" in d]
    if adjusted:  # the phase of the newest adjusted day, and the days the shift changed
        newest = adjusted[-1]["wake_date"]
        result["cycle"] = {
            **cycle.adjustment(newest).as_dict(),
            "wake_date": newest,
            "adjusted_days": len(adjusted),
            "changed": [d["wake_date"] for d in adjusted if d["match"] != d["match_unadjusted"]],
        }
    return result
