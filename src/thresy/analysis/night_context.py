"""The context of a night: the facts that separate training from other causes of a poor night.

``coach analysis night`` and ``readiness`` add it as ``context``; the text shows it only when the
night is below normal. Definitions and sources: docs/analysis/recovery.md (night context).

For the night with wake date ``D`` (the evening is ``D - 1``), each fact with the athlete's own
normal:

* **Training** of the evening's date, and sessions of ``D`` that ended before sleep began: each
  session's strain (:mod:`thresy.analysis.hard`), its end and the hours from its end to sleep
  start; the day's load against the athlete's own training days of the 365 days before.
* **Sleep timing**: bedtime against the median of the 28 nights before; sleep length against
  the 60-night median (readiness' sleep component).
* **Stress**: Garmin's stress level in the 3 hours before sleep (the ``stress`` feed's time
  series) against the same window of the 60 evenings before; without that series, the day's
  average stress (``wellness_daily.stress_avg``) against the 60 days before.
* **The day** of the evening's date (:mod:`thresy.analysis.day`, Garmin's daily summary of that
  calendar day), against the athlete's days of the same kind (training or rest) in the 60 days
  before: unusually active (a rest day: steps or active time high; a training day: the steps
  outside the sessions high), high-stress minutes high, and the lowest Body Battery lower than
  usual.
* **Travel**: a change of the night's UTC offset within 3 nights (a clock change of
  ``COACH_TZ`` is told apart), and a stored ``jetlag_status`` payload.
* **Illness-watch**, the **cycle** phase (only with ``COACH_CYCLE_TRACKING``) and the evening's
  **lifestyle** entries (only with ``COACH_LIFESTYLE_TRACKING``).

The verdict: ``training_explains`` is true when the evening was a strain day, its load was at or
above the athlete's 90th percentile, or a vigorous session ended at most
:data:`LATE_VIGOROUS_HOURS` before sleep; false when none held; None without training data.
It names what is consistent with the night, never a cause. The day is one of the other facts
(``factors``): it never changes ``training_explains``, which is about training only.
"""

from __future__ import annotations

import bisect
import itertools
import math
import statistics
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from thresy.analysis import hard
from thresy.analysis import recovery_common as rc
from thresy.analysis.own_history import percentile

LATE_VIGOROUS_HOURS = 1.0
"""A vigorous session that ended at most this many hours before sleep start counts as late.
Stutz et al. 2019 (meta-analysis of 23 studies): evening exercise did not disturb sleep overall,
but sleep-onset latency, total sleep time and sleep efficiency "might be impaired after vigorous
exercise ending ≤ 1 h before bedtime"; ETH Zurich's press release quotes the senior author
calling it a preliminary observation based on one study. Sleep start stands in for bedtime."""
LOAD_HISTORY_DAYS = 365
"""The athlete's own training days (load > 0) of this many days before the evening."""
MIN_LOAD_DAYS = hard.MIN_LOAD_HISTORY
"""Fewer training days than this: the day's load is not judged."""
LOAD_HIGH_Q = 0.9
"""The day's load at or above this quantile of the own training days counts as high."""
TIMING_NIGHTS = 28
"""Bedtime against the median of this many nights before."""
MIN_TIMING_NIGHTS = 7
"""Fewer nights with a sleep start: bedtime is not judged."""
LATE_BEDTIME_MIN = 60
"""A bedtime at least this many minutes after the median is late."""
EVENING_STRESS_HOURS = 3
"""The evening window before sleep start whose stress level is averaged."""
MIN_STRESS_SAMPLES = 10
"""Fewer stress readings in the window (one per 3 minutes when worn): no evening value."""
STRESS_DAYS = rc.BASELINE_DAYS
"""Evening (or daily) stress against this many evenings (days) before."""
MIN_STRESS_VALUES = rc.MIN_BASELINE_VALUES
"""Fewer values to compare with: stress is not judged."""
STRESS_HIGH_Q = 0.9
"""Stress at or above this quantile of the own values (and above their median) is high."""
TRAVEL_NIGHTS = 3
"""A change of the night's UTC offset between the nights ``D - 3`` and ``D`` counts."""
OFFSET_CHANGE_MIN = 30
"""Offsets differing by less than this many minutes are the same."""

NOTE = (
    "a context, not a diagnosis: it lists what is consistent with the night and what was"
    " logged, not what caused it"
)

FACTOR_ORDER = (
    "illness_pattern",
    "time_zone_change",
    "jet_lag_adviser",
    "clock_change",
    "stress_high",
    "high_stress_day",
    "active_day",
    "body_battery_low",
    "late_bedtime",
    "short_sleep",
    "cycle_luteal",
)
"""The factors other than training, in the order they are listed (lifestyle kinds follow)."""


# Small helpers ----------------------------------------------------------------------------------


def _utc(ts: datetime | None) -> datetime | None:
    return ts.astimezone(UTC) if ts is not None else None


def _offset_min(ms: Any) -> int | None:
    return round(float(ms) / 60_000) if ms is not None else None


def _hm(minutes: int | None) -> str | None:
    """``120`` -> ``"+02:00"``."""
    if minutes is None:
        return None
    sign = "-" if minutes < 0 else "+"
    h, m = divmod(abs(minutes), 60)
    return f"{sign}{h:02d}:{m:02d}"


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


# Training ---------------------------------------------------------------------------------------

DAY_LOAD_SQL = """
SELECT local_date, sum(training_load) AS load FROM training_log
WHERE training_load > 0 AND local_date BETWEEN %s AND %s GROUP BY local_date
"""
END_SQL = """
SELECT id, start_utc, coalesce(elapsed_s, duration_s, moving_s) AS secs
FROM activities WHERE id = ANY(%s)
"""


def day_load(conn: Any, evening: date) -> dict[str, Any]:
    """The evening date's training load against the own training days of the year before."""
    first = evening - timedelta(days=LOAD_HISTORY_DAYS)
    rows = conn.execute(DAY_LOAD_SQL, (first, evening)).fetchall()
    daily = {r["local_date"]: float(r["load"]) for r in rows}
    value = daily.pop(evening, 0.0)
    xs = sorted(daily.values())
    p90 = percentile(xs, LOAD_HIGH_Q) if len(xs) >= MIN_LOAD_DAYS else None
    return {
        "date": evening,
        "load": rc.rounded(value, 1),
        "training_days": len(xs),
        "median": rc.rounded(percentile(xs, 0.5), 1),
        "p90": rc.rounded(p90, 1),
        "at_or_above_p90": value >= p90 if p90 is not None else None,
    }


def training(
    conn: Any,
    wake_date: date,
    sleep_start: datetime | None,
    offset_ms: Any,
    zone: ZoneInfo,
) -> dict[str, Any]:
    """The sessions of the evening (and of the wake date before sleep start), their strain and
    timing, and the evening's load against the own normal."""
    evening = wake_date - timedelta(days=1)
    sessions = hard.classify(conn, evening, wake_date, today=wake_date)
    ids = [s["activity_id"] for s in sessions if s["activity_id"] is not None]
    ends = {}
    for r in conn.execute(END_SQL, (ids,)).fetchall() if ids else []:
        if r["start_utc"] is not None:
            ends[r["id"]] = _utc(r["start_utc"]) + timedelta(seconds=float(r["secs"] or 0))
    start = _utc(sleep_start)
    out = []
    for s in sessions:
        end = ends.get(s["activity_id"])
        hours = (start - end).total_seconds() / 3600 if start and end else None
        if s["date"] != evening and (hours is None or hours < 0):
            continue  # a session of the wake date after the night
        strained = hard.strain(s)
        vigorous = s["type"] == "hard" or hard.intense(s["garmin_reasons"])
        out.append(
            {
                "date": s["date"],
                "activity_id": s["activity_id"],
                "sport": s["sport"],
                "name": s["name"],
                "race": s["race"],
                "kind": s["kind"],
                "type": s["type"],
                "strain": strained,
                "training_load": rc.rounded(s["training_load"], 1),
                "end_local": rc.local_time(end, offset_ms, zone),
                "hours_before_sleep": rc.rounded(hours, 1),
                "vigorous": vigorous,
                "late": bool(vigorous and hours is not None and hours <= LATE_VIGOROUS_HOURS),
            }
        )
    load = day_load(conn, evening)
    strain_reasons = list(dict.fromkeys(r for s in out for r in s["strain"]))
    return {
        "evening": evening,
        "sessions": out,
        "strain_day": bool(strain_reasons),
        "strain_reasons": strain_reasons,
        "day_load": load,
        "late_vigorous": any(s["late"] for s in out),
        "has_data": bool(out) or load["training_days"] > 0,
    }


# Sleep timing -----------------------------------------------------------------------------------


def _bedtime(row: Mapping[str, Any], wake_date: date, zone: ZoneInfo) -> float | None:
    from thresy.analysis.sleep import minutes_from_noon

    local = rc.local_time(row.get("sleep_start_utc"), row.get("offset_ms"), zone)
    return minutes_from_noon(local, wake_date)


def sleep_timing(
    rows: Mapping[date, Mapping[str, Any]],
    wake_date: date,
    zone: ZoneInfo,
    sleep: Mapping[str, Any],
) -> dict[str, Any]:
    """Bedtime against the 28 nights before, and the sleep component's length verdict."""
    from thresy.analysis.sleep import clock

    bed = _bedtime(rows.get(wake_date, {}), wake_date, zone)
    before = []
    for k in range(1, TIMING_NIGHTS + 1):
        d = wake_date - timedelta(days=k)
        row = rows.get(d)
        if row and row.get("sleep_s"):
            value = _bedtime(row, d, zone)
            if value is not None:
                before.append(value)
    median = _median(before) if len(before) >= MIN_TIMING_NIGHTS else None
    diff = bed - median if bed is not None and median is not None else None
    return {
        "bedtime_local": clock(bed),
        "median_bedtime_local": clock(median),
        "nights": len(before),
        "diff_min": round(diff) if diff is not None else None,
        "late": diff >= LATE_BEDTIME_MIN if diff is not None else None,
        "sleep_s": sleep.get("sleep_s"),
        "sleep_median_60_s": sleep.get("median_60_s"),
        "sleep_pct_of_median": sleep.get("pct_of_median"),
        "short": sleep.get("verdict") == "low" if sleep.get("verdict") else None,
    }


# Stress -----------------------------------------------------------------------------------------

STRESS_SQL = """
SELECT day, raw FROM garmin_payloads
WHERE feed = 'stress' AND day BETWEEN %s AND %s ORDER BY day
"""
STRESS_DAY_SQL = """
SELECT wake_date, stress_avg FROM wellness_daily
WHERE wake_date BETWEEN %s AND %s AND stress_avg IS NOT NULL
"""


def stress_samples(raw: Any) -> list[tuple[int, int]]:
    """``(epoch ms UTC, level)`` of a stored ``stress`` payload (``get_stress_data``); the only
    place that knows its shape::

        {"calendarDate": "YYYY-MM-DD", "avgStressLevel": int, "maxStressLevel": int,
         "stressValueDescriptorsDTOList": [{"key": "timestamp", "index": 0},
                                           {"key": "stressLevel", "index": 1}],
         "stressValuesArray": [[epoch_ms, level], ...], ...}

    One reading per 3 minutes while the watch is worn; a gap is left out, not filled. A
    negative level is no reading (off wrist, too much motion) and is dropped, as is anything
    above 100 or of an unexpected type."""
    if not isinstance(raw, Mapping):
        return []
    at, level = 0, 1
    for d in raw.get("stressValueDescriptorsDTOList") or []:
        if isinstance(d, Mapping) and isinstance(d.get("index"), int):
            if d.get("key") == "timestamp":
                at = d["index"]
            elif d.get("key") == "stressLevel":
                level = d["index"]
    out = []
    values = raw.get("stressValuesArray")
    for item in values if isinstance(values, list) else []:
        if not isinstance(item, list) or len(item) <= max(at, level):
            continue
        ts, value = item[at], item[level]
        if isinstance(ts, bool) or isinstance(value, bool):
            continue
        numbers = isinstance(ts, int | float) and isinstance(value, int | float)
        if numbers and math.isfinite(value) and 0 <= value <= 100:
            out.append((int(ts), int(value)))
    return out


class _Series:
    """Stress readings of several days, for window means."""

    def __init__(self, payloads: list[Mapping[str, Any]]) -> None:
        merged: dict[int, int] = {}
        for p in payloads:
            merged.update(stress_samples(p["raw"]))
        self.ts = sorted(merged)
        self.values = [merged[t] for t in self.ts]

    def mean(self, end: datetime | None) -> tuple[float | None, int]:
        """The mean level of the :data:`EVENING_STRESS_HOURS` before ``end``, and the readings."""
        if end is None:
            return None, 0
        hi = int(end.timestamp() * 1000)
        lo = hi - EVENING_STRESS_HOURS * 3_600_000
        a, b = bisect.bisect_left(self.ts, lo), bisect.bisect_left(self.ts, hi)
        values = self.values[a:b]
        if len(values) < MIN_STRESS_SAMPLES:
            return None, len(values)
        return sum(values) / len(values), len(values)


def _judged(value: float | None, history: list[float]) -> dict[str, Any]:
    """``high``: at or above the own 90th percentile and above the median (a flat history has
    both equal)."""
    xs = sorted(history)
    enough = len(xs) >= MIN_STRESS_VALUES
    p90 = percentile(xs, STRESS_HIGH_Q) if enough else None
    median = percentile(xs, 0.5)
    high = None
    if value is not None and p90 is not None and median is not None:
        high = value >= p90 and value > median
    return {
        "value": rc.rounded(value, 0),
        "n": len(xs),
        "median": rc.rounded(median, 0),
        "p90": rc.rounded(p90, 0),
        "high": high,
    }


def stress(
    conn: Any, rows: Mapping[date, Mapping[str, Any]], wake_date: date
) -> dict[str, Any] | None:
    """The evening's stress against the own normal (see the module docstring); None when
    neither the time series nor the day's average is stored."""
    first = wake_date - timedelta(days=STRESS_DAYS + 2)
    series = _Series(conn.execute(STRESS_SQL, (first, wake_date)).fetchall())
    start = _utc(rows.get(wake_date, {}).get("sleep_start_utc"))
    value, samples = series.mean(start)
    if value is not None:
        history = []
        for k in range(1, STRESS_DAYS + 1):
            row = rows.get(wake_date - timedelta(days=k))
            if row and row.get("sleep_s"):
                v, _ = series.mean(_utc(row.get("sleep_start_utc")))
                if v is not None:
                    history.append(v)
        return {
            "source": "evening",
            "hours_before_sleep": EVENING_STRESS_HOURS,
            "samples": samples,
            **_judged(value, history),
        }
    evening = wake_date - timedelta(days=1)
    days = {
        r["wake_date"]: float(r["stress_avg"])
        for r in conn.execute(
            STRESS_DAY_SQL, (evening - timedelta(days=STRESS_DAYS), evening)
        ).fetchall()
        if r["stress_avg"] is not None and r["stress_avg"] >= 0
    }
    if evening not in days:
        return None
    day_value = days.pop(evening)
    return {"source": "day", "date": evening, **_judged(day_value, list(days.values()))}


# The day ---------------------------------------------------------------------------------------


def evening_day(
    conn: Any, wake_date: date, zone: ZoneInfo, now: datetime | None = None
) -> dict[str, Any] | None:
    """The evening's day (``wake_date - 1``) as :func:`thresy.analysis.day.night_fact` has it;
    None without a daily summary."""
    from thresy.analysis import day as dy

    found = dy.days(conn, wake_date - timedelta(days=1), 1, zone=zone, now=now)
    return dy.night_fact(found["days"][0])


# Travel -----------------------------------------------------------------------------------------

JETLAG_SQL = """
SELECT day, raw FROM garmin_payloads
WHERE feed = 'jetlag_status' AND day BETWEEN %s AND %s ORDER BY day
"""


def _has_content(raw: Any) -> bool:
    """Whether a payload holds anything: not empty, not only nulls, empty lists or false."""
    if isinstance(raw, Mapping):
        return any(_has_content(v) for v in raw.values())
    if isinstance(raw, list):
        return any(_has_content(v) for v in raw)
    return raw not in (None, False, "", 0)


def travel(
    conn: Any, rows: Mapping[date, Mapping[str, Any]], wake_date: date, zone: ZoneInfo
) -> dict[str, Any]:
    """A change of the night's UTC offset in the last nights, and Garmin's jet lag adviser."""
    nights = []
    for k in range(TRAVEL_NIGHTS, -1, -1):
        d = wake_date - timedelta(days=k)
        row = rows.get(d) or {}
        start, offset = _utc(row.get("sleep_start_utc")), _offset_min(row.get("offset_ms"))
        if start is not None and offset is not None:
            nights.append((d, start, offset))
    change = None
    for (_, s0, o0), (d1, s1, o1) in itertools.pairwise(nights):
        delta = o1 - o0
        if abs(delta) < OFFSET_CHANGE_MIN:
            continue
        z0, z1 = s0.astimezone(zone).utcoffset(), s1.astimezone(zone).utcoffset()
        home = round((z1 - z0).total_seconds() / 60) if z0 is not None and z1 is not None else 0
        change = {
            "wake_date": d1,
            "from_utc_offset": _hm(o0),
            "to_utc_offset": _hm(o1),
            "hours": round(delta / 60, 1),
            "kind": "clock_change" if home == delta else "time_zone",
        }
    jetlag = [
        r["day"]
        for r in conn.execute(JETLAG_SQL, (wake_date - timedelta(days=1), wake_date)).fetchall()
        if _has_content(r["raw"])
    ]
    return {
        "nights": TRAVEL_NIGHTS,
        "utc_offset": _hm(nights[-1][2]) if nights and nights[-1][0] == wake_date else None,
        "change": change,
        "jet_lag_adviser_days": jetlag,
    }


# Cycle and lifestyle ---------------------------------------------------------------------------


def cycle_part(conn: Any, wake_date: date, zone: ZoneInfo, model: Any) -> dict[str, Any] | None:
    """The phase of the wake date (None without one, or in a pregnancy). ``model`` is the
    recovery model when the pattern is known (its shift is then already taken out)."""
    from thresy.analysis import cycle as cy

    m = model if model is not None else cy.load(conn, wake_date, zone=zone, wellness=False)
    if m.pregnancy(wake_date).active:
        return None
    on = m.phase_on(wake_date)
    if on is None:
        return None
    adjusted = model is not None and model.adjustment(wake_date) is not None
    return {"day": on["cycle_day"], "phase": on["phase"], "adjusted": adjusted}


def lifestyle_part(conn: Any, wake_date: date) -> dict[str, Any]:
    """What is logged for the evening before the night (both sources)."""
    from thresy.analysis import lifestyle as ls

    evening = wake_date - timedelta(days=1)
    found = ls.evenings(conn, evening, evening).get(evening) or ls.Evening(evening)
    shown = [b for b in found.garmin_other if b.category in ls.GARMIN_SHOWN_CATEGORIES]
    return {
        **found.as_dict(),
        "kinds": found.kinds,
        "garmin_other_shown": [b.name or str(b.behaviour_id) for b in shown],
        "_entries": found.entries,
    }


# The context ------------------------------------------------------------------------------------


def components(
    conn: Any,
    rows: dict[date, dict[str, Any]],
    pending: set[date],
    wake_date: date,
    cycle: Any = None,
) -> dict[str, dict[str, Any]]:
    """readiness' HRV, resting-HR and sleep components of the wake date (with the cycle's usual
    shift taken out, as readiness does)."""
    from thresy.analysis import readiness as rd

    comps = {
        "hrv": rd.hrv_component(rows, wake_date),
        "resting_hr": rd.rhr_component(rows, pending, wake_date),
        "sleep": rd.sleep_component(rows, wake_date),
    }
    adj = cycle.adjustment(wake_date) if cycle is not None else None
    if adj is not None:
        from thresy.analysis import cycle as cy

        cy.adjust_readiness(comps, rows, pending, adj, wake_date)
    return comps


BELOW = (("hrv", "low"), ("resting_hr", "high"), ("sleep", "low"))
"""The judgements that make a night below normal."""


def context(
    conn: Any,
    wake_date: date,
    *,
    zone: ZoneInfo,
    now: datetime | None = None,
    comps: Mapping[str, Mapping[str, Any]] | None = None,
    cycle: Any = None,
    cycle_tracking: bool = False,
    lifestyle_tracking: bool = False,
) -> dict[str, Any] | None:
    """The context of the night with wake date ``wake_date`` (see the module docstring); None
    when the night is not synced.

    ``comps``: readiness' components of the night, when the caller has them; ``cycle``: the
    cycle model of the recovery evaluations (``cycle.recovery_context``) or None. The cycle and
    lifestyle parts are left out unless their tracking is on."""
    from thresy.analysis import illness, rhr

    load_from = wake_date - timedelta(days=rc.BASELINE_DAYS + rc.ROLLING_DAYS)
    rows, pending = rhr.days_with_pending(conn, load_from, wake_date, zone, now)
    night = rows.get(wake_date) or {}
    if not night.get("sleep_s"):
        return None
    if comps is None:
        comps = components(conn, rows, pending, wake_date, cycle)
    judgements = {name: comps[name]["verdict"] for name, _ in BELOW}
    below = [f"{name} {value}" for name, value in BELOW if judgements[name] == value]

    train = training(conn, wake_date, night.get("sleep_start_utc"), night.get("offset_ms"), zone)
    explained_by = []
    if train["strain_day"]:
        explained_by.append("strain_day")
    if train["day_load"]["at_or_above_p90"]:
        explained_by.append("load_p90")
    if train["late_vigorous"]:
        explained_by.append("late_vigorous")
    explains = True if explained_by else False if train["has_data"] else None

    timing = sleep_timing(rows, wake_date, zone, comps["sleep"])
    stressed = stress(conn, rows, wake_date)
    the_day = evening_day(conn, wake_date, zone, now)
    moved = travel(conn, rows, wake_date, zone)
    watch = illness.watch(conn, wake_date, days=1, zone=zone, now=now, cycle=cycle)["latest"]
    ill = {"fired": watch["fired"], "match": watch["match"]} if watch else None

    present = set()
    if ill and ill["match"]:
        present.add("illness_pattern")
    if moved["change"]:
        present.add(
            "clock_change" if moved["change"]["kind"] == "clock_change" else "time_zone_change"
        )
    if moved["jet_lag_adviser_days"]:
        present.add("jet_lag_adviser")
    if stressed and stressed["high"]:
        present.add("stress_high")
    if the_day and the_day["high_stress"]:
        present.add("high_stress_day")
    if the_day and the_day["unusually_active"]:
        present.add("active_day")
    if the_day and the_day["bb_lower_than_usual"]:
        present.add("body_battery_low")
    if timing["late"]:
        present.add("late_bedtime")
    if timing["short"]:
        present.add("short_sleep")
    out: dict[str, Any] = {
        "wake_date": wake_date,
        "evening": wake_date - timedelta(days=1),
        "judgements": judgements,
        "below": below,
        "below_normal": bool(below),
        "training_explains": explains,
        "explained_by": explained_by,
        "wording": (
            "consistent with training"
            if explains
            else "not explained by training"
            if explains is False
            else "no training data"
        ),
        "factors": [],
        "training": train,
        "sleep_timing": timing,
        "stress": stressed,
        "day": the_day,
        "travel": moved,
        "illness": ill,
    }
    if cycle_tracking:
        cyc = cycle_part(conn, wake_date, zone, cycle)
        out["cycle"] = cyc
        if cyc and cyc["phase"] == "luteal" and not cyc["adjusted"]:
            present.add("cycle_luteal")
    factors = [f for f in FACTOR_ORDER if f in present]
    if lifestyle_tracking:
        out["lifestyle"] = lifestyle_part(conn, wake_date)
        factors += out["lifestyle"]["kinds"]
    out["factors"] = factors
    out["constants"] = {
        "late_vigorous_hours": LATE_VIGOROUS_HOURS,
        "load_history_days": LOAD_HISTORY_DAYS,
        "min_load_days": MIN_LOAD_DAYS,
        "load_high_quantile": LOAD_HIGH_Q,
        "timing_nights": TIMING_NIGHTS,
        "late_bedtime_min": LATE_BEDTIME_MIN,
        "evening_stress_hours": EVENING_STRESS_HOURS,
        "stress_days": STRESS_DAYS,
        "stress_high_quantile": STRESS_HIGH_Q,
        "travel_nights": TRAVEL_NIGHTS,
    }
    out["note"] = NOTE
    return out
