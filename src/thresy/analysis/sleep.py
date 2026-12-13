"""Sleep over N nights: duration, score, stages, timing consistency and sleep debt.

Nights are keyed by wake date and come from ``wellness_daily`` (Garmin's totals; a night
counts when ``sleep_s`` > 0). Definitions (docs/analysis/recovery.md, ``sleep``):

* **Stage shares**: deep, light and REM as shares of the sleep time (``sleep_s``, which is
  their sum); awake as a share of sleep plus awake time.
* **Timing**: sleep start and end in local time (the night's own offset from Garmin's sleep
  payload, else ``COACH_TZ``), counted in minutes from noon of the day before the wake date so
  that times around midnight average correctly. Consistency is the sample SD of start, end and
  mid-sleep over the nights (at least :data:`MIN_TIMING_NIGHTS`).
* **Social jet lag** (Wittmann et al. 2006): mid-sleep on free days minus mid-sleep on work
  days, where a night counts as free when its wake date is a Saturday or Sunday (the night
  before a day off). Holidays and shift work are not known.
* **Sleep debt**: the sum over the last 7 and 14 nights of (yardstick - sleep time), nights
  without data left out; positive is a debt, negative a surplus. The **yardstick** is the
  athlete's own median sleep time over the 60 nights before the 14-night window, so a run of
  short nights does not lower its own yardstick. It is not a sleep need.

Standard library only.
"""

from __future__ import annotations

import statistics
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from thresy.analysis import recovery_common as rc
from thresy.analysis.own_history import own_history

MIN_TIMING_NIGHTS = 5
"""Fewer nights with a start and an end than this give no timing SDs."""
MIN_GROUP_NIGHTS = 2
"""Work-day and free-day nights needed each for the social jet lag."""
FREE_WEEKDAYS = (5, 6)
"""Wake dates on Saturday (5) and Sunday (6) end a night before a day off."""
DEBT_WINDOWS = (7, 14)
"""Nights over which the sleep debt is summed."""
YARDSTICK_DAYS = 60
"""Nights before the longest debt window whose median sleep time is the yardstick."""


def minutes_from_noon(local: datetime | None, wake_date: date) -> float | None:
    """Minutes from noon of the day before ``wake_date`` to ``local``."""
    if local is None:
        return None
    ref = datetime.combine(wake_date - timedelta(days=1), time(12, 0))
    return (local - ref).total_seconds() / 60


def clock(minutes: float | None) -> str | None:
    """Minutes from noon as a local clock time ``HH:MM``."""
    if minutes is None:
        return None
    total = round(12 * 60 + minutes) % (24 * 60)
    return f"{total // 60:02d}:{total % 60:02d}"


def _share(part: Any, whole: Any) -> float | None:
    if part is None or not whole:
        return None
    return round(float(part) / float(whole), 3)


def night(row: dict[str, Any], zone: ZoneInfo) -> dict[str, Any]:
    """One night's sleep with its timing in local time and minutes from noon."""
    day = row["wake_date"]
    start = rc.local_time(row.get("sleep_start_utc"), row.get("offset_ms"), zone)
    end = rc.local_time(row.get("sleep_end_utc"), row.get("offset_ms"), zone)
    start_min = minutes_from_noon(start, day)
    end_min = minutes_from_noon(end, day)
    mid_min = (start_min + end_min) / 2 if start_min is not None and end_min is not None else None
    sleep_s = row.get("sleep_s")
    awake_s = row.get("awake_s")
    return {
        "wake_date": day,
        "start_local": start,
        "end_local": end,
        "mid_local": clock(mid_min),
        "sleep_s": sleep_s,
        "score": row.get("sleep_score"),
        "deep_share": _share(row.get("deep_s"), sleep_s),
        "light_share": _share(row.get("light_s"), sleep_s),
        "rem_share": _share(row.get("rem_s"), sleep_s),
        "awake_s": awake_s,
        "awake_share": _share(awake_s, (sleep_s or 0) + (awake_s or 0)),
        "_start_min": start_min,
        "_end_min": end_min,
        "_mid_min": mid_min,
    }


def _sd(values: list[float]) -> float | None:
    return round(statistics.stdev(values), 1) if len(values) >= MIN_TIMING_NIGHTS else None


def _mean(values: list[float]) -> float | None:
    return statistics.fmean(values) if values else None


def _group(nights: list[dict[str, Any]]) -> dict[str, Any]:
    start = _mean([n["_start_min"] for n in nights if n["_start_min"] is not None])
    end = _mean([n["_end_min"] for n in nights if n["_end_min"] is not None])
    mid = _mean([n["_mid_min"] for n in nights if n["_mid_min"] is not None])
    return {
        "nights": len(nights),
        "start_local": clock(start),
        "end_local": clock(end),
        "mid_local": clock(mid),
        "sleep_s": rc.rounded(_mean([float(n["sleep_s"]) for n in nights]), 0),
        "_start": start,
        "_end": end,
        "_mid": mid,
    }


def timing(nights: list[dict[str, Any]]) -> dict[str, Any]:
    """Timing consistency and the weekday/weekend shift of ``nights`` (with sleep)."""
    timed = [n for n in nights if n["_start_min"] is not None and n["_end_min"] is not None]
    work = [n for n in timed if n["wake_date"].weekday() not in FREE_WEEKDAYS]
    free = [n for n in timed if n["wake_date"].weekday() in FREE_WEEKDAYS]
    all_ = _group(timed)
    work_g, free_g = _group(work), _group(free)
    both = len(work) >= MIN_GROUP_NIGHTS and len(free) >= MIN_GROUP_NIGHTS

    def shift(key: str) -> float | None:
        if not both or work_g[key] is None or free_g[key] is None:
            return None
        return rc.rounded(free_g[key] - work_g[key], 0)

    mid_shift = shift("_mid")
    return {
        "nights": len(timed),
        "start_sd_min": _sd([n["_start_min"] for n in timed]),
        "end_sd_min": _sd([n["_end_min"] for n in timed]),
        "mid_sd_min": _sd([n["_mid_min"] for n in timed]),
        "mean_start_local": all_["start_local"],
        "mean_end_local": all_["end_local"],
        "mean_mid_local": all_["mid_local"],
        "work_days": work_g,
        "free_days": free_g,
        "start_shift_min": shift("_start"),
        "end_shift_min": shift("_end"),
        "mid_shift_min": mid_shift,
        "social_jet_lag_min": abs(mid_shift) if mid_shift is not None else None,
    }


def debt(durations: dict[date, float], end: date) -> dict[str, Any]:
    """Sleep debt over the last 7 and 14 nights against the athlete's own median."""
    longest = max(DEBT_WINDOWS)
    ref_to = end - timedelta(days=longest)
    ref_from = ref_to - timedelta(days=YARDSTICK_DAYS - 1)
    ref = rc.window(durations, ref_from, ref_to)
    yardstick = statistics.median(ref) if len(ref) >= rc.MIN_BASELINE_VALUES else None
    out: dict[str, Any] = {
        "yardstick_s": rc.rounded(yardstick, 0),
        "yardstick_nights": len(ref),
        "yardstick_from": ref_from,
        "yardstick_to": ref_to,
    }
    for n in DEBT_WINDOWS:
        first = end - timedelta(days=n - 1)
        values = rc.window(durations, first, end)
        total = sum(yardstick - v for v in values) if yardstick is not None else None
        out[f"last{n}"] = {
            "from": first,
            "to": end,
            "nights": len(values),
            "missing_nights": n - len(values),
            "debt_s": rc.rounded(total, 0),
            "mean_deficit_s": rc.rounded(total / len(values), 0)
            if total is not None and values
            else None,
        }
    return out


def analyze(
    conn: Any,
    end: date,
    days: int = 28,
    *,
    zone: ZoneInfo,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Sleep of the wake dates ``end - days + 1`` to ``end`` (see the module docstring)."""
    del now
    start = end - timedelta(days=days - 1)
    history_start = end - timedelta(days=rc.OWN_HISTORY_DAYS)
    debt_from = end - timedelta(days=max(DEBT_WINDOWS) + YARDSTICK_DAYS - 1)
    rows = rc.load_days(conn, min(history_start, debt_from, start), end)
    slept = {d: r for d, r in rows.items() if r.get("sleep_s")}
    durations = {d: float(r["sleep_s"]) for d, r in slept.items()}
    scores = rc.series(slept, "sleep_score")

    nights = [night(slept[d], zone) for d in rc.date_range(start, end) if d in slept]
    total = sum(float(n["sleep_s"]) for n in nights)

    def stage_share(key: str) -> float | None:
        part = sum(float(slept[n["wake_date"]].get(key) or 0) for n in nights)
        return round(part / total, 3) if total else None

    summary = {
        "nights": len(nights),
        "days_without_sleep": days - len(nights),
        "mean_sleep_s": rc.rounded(_mean([float(n["sleep_s"]) for n in nights]), 0),
        "median_sleep_s": rc.rounded(statistics.median(n["sleep_s"] for n in nights), 0)
        if nights
        else None,
        "mean_score": rc.rounded(
            _mean([float(n["score"]) for n in nights if n["score"] is not None]), 1
        ),
        "deep_share": stage_share("deep_s"),
        "light_share": stage_share("light_s"),
        "rem_share": stage_share("rem_s"),
    }
    latest = None
    if end in slept:
        n = night(slept[end], zone)
        earlier = rc.window(durations, history_start, end - timedelta(days=1))
        earlier_scores = rc.window(scores, history_start, end - timedelta(days=1))
        latest = {
            "wake_date": end,
            "start_local": n["start_local"],
            "end_local": n["end_local"],
            "sleep_s": n["sleep_s"],
            "score": n["score"],
            "own_history": own_history(n["sleep_s"], earlier, better="higher", digits=0),
            "score_own_history": own_history(n["score"], earlier_scores, better="higher"),
        }
    return {
        "from": start,
        "to": end,
        "days": days,
        "latest": latest,
        "latest_synced": max((d for d in slept if d <= end), default=None),
        "summary": summary,
        "timing": timing(nights),
        "debt": debt(durations, end),
        "nights": nights,
        "constants": {
            "min_timing_nights": MIN_TIMING_NIGHTS,
            "free_weekdays": ["Saturday", "Sunday"],
            "debt_windows": list(DEBT_WINDOWS),
            "yardstick_days": YARDSTICK_DAYS,
        },
    }
