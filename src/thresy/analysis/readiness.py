"""Readiness on one day, in components against the athlete's own normal; no combined score.

Each component has its numbers and a plain verdict, ``low``, ``normal`` or ``high`` (None
when the data are missing). The verdict says where the value lies, not whether that is good.
Definitions (docs/analysis/recovery.md, ``readiness``):

* ``hrv``: last night's (wake date = the day) ln(rMSSD) against its 60-night baseline as in
  :mod:`thresy.analysis.hrv`: low below z -1, high above +1; ``trend_verdict`` is the 7-night
  mean against the normal range (± 0.5 SD).
* ``resting_hr``: the day's resting heart rate against its 60-day baseline of final values
  (:mod:`thresy.analysis.rhr`): high at z ≥ 1, low at z ≤ -1; ``provisional`` marks a value
  Garmin can still change.
* ``sleep``: last night's sleep time against the median of the 60 nights before: low below
  90 %, high above 110 % of it.
* ``acute_load``: the summed training load (Garmin's, every sport) of the 7 days before the
  day, against the athlete's own 7-day sums over the year before: low below their 10th, high
  above their 90th percentile.
* ``days_since_hard``: days since the last race or hard day
  (:func:`thresy.analysis.hard.hard_days`), today included: low at 0 or 1, high
  above the 90th percentile of the athlete's own gaps between hard days over the year.

``garmin_readiness`` is Garmin's own training readiness of the day, beside the components and
never part of them (:func:`garmin_readiness`): its score, level and factors from the
``garmin_training_readiness`` view (the wake-up calculation), against the athlete's own median
of Garmin's score over the 60 days before. None when Garmin's readiness of the day is not
stored.

Standard library only.
"""

from __future__ import annotations

import itertools
import statistics
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from thresy.analysis import hard as hard_rules
from thresy.analysis import hrv as hv
from thresy.analysis import recovery_common as rc
from thresy.analysis import rhr as rh
from thresy.analysis.own_history import own_history, percentile

SLEEP_LOW_SHARE = 0.9
"""Last night's sleep is low below 90 % of the own 60-night median."""
SLEEP_HIGH_SHARE = 1.1
"""... and high above 110 %."""
LOAD_DAYS = 7
"""The acute load is the sum of the 7 days before the day."""
LOAD_LOW_Q = 0.1
LOAD_HIGH_Q = 0.9
"""The acute load is low below the 10th and high above the 90th percentile of the own 7-day
sums of the year before."""
RECENT_HARD_DAYS = 1
"""Days since the last hard day at or below which the verdict is ``low``."""
GAP_HIGH_Q = 0.9
"""Days since the last hard day above this percentile of the own gaps are ``high``."""
MIN_GAPS = 5
"""Gaps between hard days needed for the ``high`` verdict."""
GARMIN_FACTORS: tuple[tuple[str, str, str], ...] = (
    ("sleep", "sleep_factor_pct", "sleep_factor"),
    ("sleep_history", "sleep_history_factor_pct", "sleep_history_factor"),
    ("recovery_time", "recovery_factor_pct", "recovery_factor"),
    ("hrv", "hrv_factor_pct", "hrv_factor"),
    ("acute_load", "acwr_factor_pct", "acwr_factor"),
    ("stress_history", "stress_history_factor_pct", "stress_history_factor"),
)
"""Garmin's readiness factors: name, percent column, feedback column (garmin_training_readiness)."""
GARMIN_SOURCE = "Garmin's own estimate (training readiness, the wake-up calculation)"


def hrv_component(rows: dict[date, dict[str, Any]], day: date) -> dict[str, Any]:
    n = hv.Nights(rows).night(day)
    return {
        "wake_date": day,
        "hrv_ms": n["hrv_ms"],
        "z": n["z"],
        "verdict": n["verdict"],
        "band": n["band"],
        "balanced_low": n["balanced_low"],
        "balanced_high": n["balanced_high"],
        "baseline_nights": n["baseline_nights"],
        "baseline_ms": hv.ms(n["baseline_ln_mean"]),
        "rolling7_ms": n["rolling7_ms"],
        "rolling7_nights": n["rolling7_nights"],
        "rolling7_z": n["rolling7_z"],
        "trend_verdict": n["rolling7_verdict"],
    }


def rhr_component(rows: dict[date, dict[str, Any]], pending: set[date], day: date) -> dict:
    d = rh.Days(rows, pending).day(day)
    return {
        "wake_date": day,
        "resting_hr": d["resting_hr"],
        "provisional": d["provisional"],
        "baseline_60_bpm": d["baseline_60_bpm"],
        "sd_60_bpm": d["sd_60_bpm"],
        "baseline_60_days": d["baseline_60_days"],
        "delta_60_bpm": d["delta_60_bpm"],
        "z": d["z"],
        "verdict": d["verdict"],
    }


def sleep_component(rows: dict[date, dict[str, Any]], day: date) -> dict[str, Any]:
    slept = {d: r for d, r in rows.items() if r.get("sleep_s")}
    durations = {d: float(r["sleep_s"]) for d, r in slept.items()}
    scores = rc.series(slept, "sleep_score")
    first, last = day - timedelta(days=rc.BASELINE_DAYS), day - timedelta(days=1)
    ref = rc.window(durations, first, last)
    ref_scores = rc.window(scores, first, last)
    median = statistics.median(ref) if len(ref) >= rc.MIN_BASELINE_VALUES else None
    value = durations.get(day)
    share = value / median if value is not None and median else None
    verdict = None
    if share is not None:
        verdict = (
            "low" if share < SLEEP_LOW_SHARE else "high" if share > SLEEP_HIGH_SHARE else "normal"
        )
    return {
        "wake_date": day,
        "sleep_s": rows.get(day, {}).get("sleep_s") or None,
        "median_60_s": rc.rounded(median, 0),
        "baseline_nights": len(ref),
        "pct_of_median": rc.rounded(share * 100, 0) if share is not None else None,
        "diff_s": rc.rounded(value - median, 0) if value is not None and median else None,
        "verdict": verdict,
        "score": scores.get(day),
        "score_median_60": statistics.median(ref_scores) if ref_scores else None,
    }


def acute_load(conn: Any, day: date) -> dict[str, Any]:
    """The 7-day load before ``day`` against the athlete's own 7-day sums of the year before."""
    lo = day - timedelta(days=rc.OWN_HISTORY_DAYS + LOAD_DAYS)
    hi = day - timedelta(days=1)
    rows = conn.execute(
        "SELECT local_date, sum(training_load) AS load FROM training_log"
        " WHERE local_date BETWEEN %s AND %s AND training_load > 0 GROUP BY local_date",
        (lo, hi),
    ).fetchall()
    daily = {r["local_date"]: float(r["load"]) for r in rows}
    first = conn.execute(
        "SELECT min(local_date) AS d FROM training_log WHERE training_load > 0"
    ).fetchone()
    first_day = first["d"] if first else None

    def sum7(last: date) -> float:
        return sum(daily.get(last - timedelta(days=k), 0.0) for k in range(LOAD_DAYS))

    value = sum7(hi)
    history: list[float] = []
    if first_day is not None:
        start = max(
            day - timedelta(days=rc.OWN_HISTORY_DAYS), first_day + timedelta(days=LOAD_DAYS - 1)
        )
        history = [sum7(e) for e in rc.date_range(start, hi - timedelta(days=1))]
    xs = sorted(history)
    low = percentile(xs, LOAD_LOW_Q)
    high = percentile(xs, LOAD_HIGH_Q)
    verdict = None
    if xs and len(xs) >= rc.MIN_BASELINE_VALUES and first_day is not None:
        verdict = "low" if value < low else "high" if value > high else "normal"
    return {
        "from": day - timedelta(days=LOAD_DAYS),
        "to": hi,
        "load_7d": round(value, 1),
        "verdict": verdict,
        "own_history": own_history(value, history, better="higher", digits=1),
    }


def days_since_hard(conn: Any, day: date) -> dict[str, Any]:
    """Days since the last race or hard day up to ``day``, against the own gaps between them."""
    first = day - timedelta(days=rc.OWN_HISTORY_DAYS)
    threshold = hard_rules.load_threshold(conn, day)
    hard = hard_rules.hard_days(conn, first, day, threshold=threshold["training_load"])
    dates = sorted(hard)
    gaps = sorted(float((b - a).days) for a, b in itertools.pairwise(dates))
    last = dates[-1] if dates else None
    days = (day - last).days if last else None
    p90 = percentile(gaps, GAP_HIGH_Q)
    verdict = None
    if days is not None:
        if days <= RECENT_HARD_DAYS:
            verdict = "low"
        elif len(gaps) >= MIN_GAPS and p90 is not None and days > p90:
            verdict = "high"
        else:
            verdict = "normal"
    return {
        "last_hard": hard[last] if last else None,
        "days": days,
        "verdict": verdict,
        "hard_days_365": len(dates),
        "gap_median_days": percentile(gaps, 0.5),
        "gap_p90_days": rc.rounded(p90, 1),
        "hard_load_threshold": threshold,
    }


def garmin_readiness(conn: Any, day: date) -> dict[str, Any] | None:
    """Garmin's own training readiness of ``day``, or None when it is not stored.

    Score, level, Garmin's feedback and its factors (each with Garmin's percent and word,
    lowest percent first), against the median of Garmin's score over the
    :data:`thresy.analysis.recovery_common.BASELINE_DAYS` days before (at least
    ``MIN_BASELINE_VALUES`` scores, else no median)."""
    from thresy.analysis import garmin_views as gv

    row = gv.readiness(conn, day)
    if row is None:
        return None
    first = day - timedelta(days=rc.BASELINE_DAYS)
    history = list(gv.readiness_scores(conn, first, day - timedelta(days=1)).values())
    enough = len(history) >= rc.MIN_BASELINE_VALUES
    median = statistics.median(history) if enough else None
    factors = [
        {"factor": name, "pct": rc.rounded(row[pct], 0), "feedback": row[word]}
        for name, pct, word in GARMIN_FACTORS
        if row[pct] is not None or row[word] is not None
    ]
    factors.sort(key=lambda f: (f["pct"] is None, f["pct"] if f["pct"] is not None else 0))
    score = row["score"]
    return {
        "date": day,
        "score": score,
        "level": row["level"],
        "feedback": row["feedback_short"],
        "feedback_long": row["feedback_long"],
        "context": row["input_context"],
        "time_local": row["timestamp_local"],
        "factors": factors,
        "sleep_score": row["sleep_score"],
        "recovery_time_min": row["recovery_time_min"],
        "hrv_weekly_avg": row["hrv_weekly_avg"],
        "acute_load": row["acute_load"],
        "median_60": rc.rounded(median, 1),
        "baseline_days": len(history),
        "diff": rc.rounded(score - median, 1) if median is not None and score is not None else None,
        "own_history": own_history(score, history, better="higher", digits=1) if enough else None,
        "source": GARMIN_SOURCE,
    }


def readiness(
    conn: Any, day: date, *, zone: ZoneInfo, now: datetime | None = None, cycle: Any = None
) -> dict[str, Any]:
    """The components of ``day`` (see the module docstring).

    ``cycle`` (a :class:`thresy.analysis.cycle.CycleModel` with a pattern, or None): when the
    phase of ``day`` is known, the usual shift of the phase is taken out of HRV and resting
    heart rate before their thresholds (:func:`thresy.analysis.cycle.adjust_readiness`), and
    ``cycle`` says so."""
    load_from = day - timedelta(days=rc.BASELINE_DAYS + rc.ROLLING_DAYS)
    rows, pending = rh.days_with_pending(conn, load_from, day, zone, now)
    components = {
        "hrv": hrv_component(rows, day),
        "resting_hr": rhr_component(rows, pending, day),
        "sleep": sleep_component(rows, day),
        "acute_load": acute_load(conn, day),
        "days_since_hard": days_since_hard(conn, day),
    }
    adj = cycle.adjustment(day) if cycle is not None else None
    changed: list[str] = []
    if adj is not None:
        from thresy.analysis import cycle as cy

        changed = cy.adjust_readiness(components, rows, pending, adj, day)
    deviations = [
        f"{name} {c['verdict']}"
        for name, c in components.items()
        if c["verdict"] not in (None, "normal")
    ]
    row = rows.get(day, {})
    result = {
        "date": day,
        "synced": bool(row.get("sleep_s")),
        "latest_synced": max((d for d, r in rows.items() if r.get("sleep_s")), default=None),
        "components": components,
        "deviations": deviations,
        "missing": [name for name, c in components.items() if c["verdict"] is None],
        "garmin_readiness": garmin_readiness(conn, day),
        "constants": {
            "baseline_days": rc.BASELINE_DAYS,
            "hrv_night_z_limit": hv.NIGHT_Z_LIMIT,
            "hrv_normal_range_sd": hv.NORMAL_RANGE_SD,
            "rhr_elevated_z": rh.ELEVATED_Z,
            "sleep_low_share": SLEEP_LOW_SHARE,
            "sleep_high_share": SLEEP_HIGH_SHARE,
            "load_days": LOAD_DAYS,
            "load_low_quantile": LOAD_LOW_Q,
            "load_high_quantile": LOAD_HIGH_Q,
            "recent_hard_days": RECENT_HARD_DAYS,
            "gap_high_quantile": GAP_HIGH_Q,
        },
    }
    if adj is not None:
        result["cycle"] = {**adj.as_dict(), "changed": changed}
    return result
