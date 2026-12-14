"""Nightly HRV against Garmin's balanced range and against the athlete's own baseline.

The measure is Garmin's night average (``wellness_daily.hrv_night_avg``, rMSSD in ms), keyed
by wake date. Definitions (docs/analysis/recovery.md, ``hrv``):

* **Garmin's band**: a night is ``below``, ``in`` or ``above`` the balanced range of its own
  row (``hrv_balanced_low`` to ``hrv_balanced_high``).
* **Own baseline**: mean and sample SD of ln(rMSSD) over the 60 wake dates before the night
  (:func:`thresy.analysis.recovery_common.baseline`, at least 14 nights). A night's ``z`` is
  (ln(rMSSD) - mean) / SD; it is ``below_baseline`` when z < -:data:`NIGHT_Z_LIMIT`.
* **7-night mean**: the mean of ln(rMSSD) over the night and the six before (at least three
  nights), against the **normal range**, baseline mean ± :data:`NORMAL_RANGE_SD` x SD (the
  smallest worthwhile change of Plews et al. and of the HRV-guided training studies). Shown in
  ms as exp() of the ln values.
* **CV**: SD / mean x 100 of ln(rMSSD) over the same seven nights.
* **First 3 hours**: the mean of the 5-minute readings in the first three hours after sleep
  start, awake periods left out, as :mod:`thresy.analysis.night` defines it.
* **Back in band after races and hard days**
  (:func:`thresy.analysis.hard.hard_days`): calendar nights after the day until the
  first night that is not below the band (0 = the first night after was not below), and
  likewise until the first night not below the own baseline.

Standard library only.
"""

from __future__ import annotations

import math
import statistics
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from thresy.analysis import hard as hard_rules
from thresy.analysis import recovery_common as rc
from thresy.analysis.own_history import own_history

NORMAL_RANGE_SD = 0.5
"""The 7-night mean is normal within baseline mean ± 0.5 SD of ln(rMSSD)."""
NIGHT_Z_LIMIT = 1.0
"""A single night is low (below the baseline) when its z is below -1, high above +1."""
FIRST_HOURS = 3
"""Hours after sleep start for the early-night HRV (:data:`thresy.analysis.night.FIRST_HOURS`)."""

FIRST_HOURS_SQL = """
WITH nights AS (
  SELECT d.wake_date,
         coalesce(w.sleep_start_utc,
                  (SELECT min(l.start_utc) FROM sleep_levels l WHERE l.wake_date = d.wake_date),
                  (SELECT min(r.ts) FROM hrv_readings r WHERE r.wake_date = d.wake_date)) AS t0
  FROM (SELECT DISTINCT wake_date FROM hrv_readings WHERE wake_date BETWEEN %(start)s AND %(end)s) d
  LEFT JOIN wellness_daily w ON w.wake_date = d.wake_date
)
SELECT n.wake_date, avg(r.value_ms) AS avg_ms, count(*) AS n
FROM nights n JOIN hrv_readings r ON r.wake_date = n.wake_date
WHERE r.ts >= n.t0 AND r.ts < n.t0 + make_interval(hours => %(hours)s)
  AND NOT EXISTS (SELECT 1 FROM sleep_levels l
                  WHERE l.wake_date = r.wake_date AND l.stage = 'awake'
                    AND l.start_utc <= r.ts AND r.ts < l.end_utc)
GROUP BY n.wake_date
"""


def first_hours(
    conn: Any, start: date, end: date, hours: int = FIRST_HOURS
) -> dict[date, dict[str, Any]]:
    """Per wake date from ``start`` to ``end``: the mean HRV reading (``avg_ms``) and the number
    of readings (``n``) in the first ``hours`` after sleep start, awake periods left out.

    Sleep start is ``wellness_daily.sleep_start_utc``, else the first sleep level, else the
    first reading, as in :func:`thresy.analysis.night.night`; aggregated in the database."""
    rows = conn.execute(FIRST_HOURS_SQL, {"start": start, "end": end, "hours": hours}).fetchall()
    return {
        r["wake_date"]: {"avg_ms": round(float(r["avg_ms"]), 1), "n": int(r["n"])} for r in rows
    }


def band_position(hrv: float | None, low: float | None, high: float | None) -> str | None:
    """``below``, ``in`` or ``above`` Garmin's balanced range; None without HRV or range."""
    if hrv is None or low is None or high is None:
        return None
    if hrv < low:
        return "below"
    if hrv > high:
        return "above"
    return "in"


def ms(ln_value: float | None) -> float | None:
    return None if ln_value is None else round(math.exp(ln_value), 1)


def cv_pct(values: list[float] | None) -> float | None:
    if not values or len(values) < 2:
        return None
    mean = statistics.fmean(values)
    return round(statistics.stdev(values) / mean * 100, 2) if mean else None


class Nights:
    """ln(rMSSD) per wake date with the baseline, 7-night mean and CV of any night."""

    def __init__(self, days: dict[date, dict[str, Any]]) -> None:
        self.days = days
        self.hrv = rc.series(days, "hrv_night_avg")
        self.ln = {d: math.log(v) for d, v in self.hrv.items() if v > 0}

    def night(self, day: date) -> dict[str, Any]:
        row = self.days.get(day, {})
        hrv = self.hrv.get(day)
        ln = self.ln.get(day)
        base = rc.baseline(self.ln, day)
        z = base.z(ln) if base else None
        window = rc.rolling(self.ln, day)
        mean7 = statistics.fmean(window) if window else None
        z7 = base.z(mean7) if base and mean7 is not None else None
        low = high = None
        if base and base.sd:
            low = base.mean - NORMAL_RANGE_SD * base.sd
            high = base.mean + NORMAL_RANGE_SD * base.sd
        return {
            "wake_date": day,
            "hrv_ms": hrv,
            "ln_rmssd": rc.rounded(ln, 3),
            "balanced_low": row.get("hrv_balanced_low"),
            "balanced_high": row.get("hrv_balanced_high"),
            "band": band_position(hrv, row.get("hrv_balanced_low"), row.get("hrv_balanced_high")),
            "z": rc.rounded(z, 2),
            "verdict": rc.verdict(z, NIGHT_Z_LIMIT),
            "below_baseline": None if z is None else z < -NIGHT_Z_LIMIT,
            "rolling7_ms": ms(mean7),
            "rolling7_nights": len(window) if window else 0,
            "rolling7_z": rc.rounded(z7, 2),
            "rolling7_verdict": rc.verdict(z7, NORMAL_RANGE_SD),
            "normal_low_ms": ms(low),
            "normal_high_ms": ms(high),
            "cv_pct": cv_pct(window),
            "baseline_ln_mean": rc.rounded(base.mean, 3) if base else None,
            "baseline_ln_sd": rc.rounded(base.sd, 3) if base else None,
            "baseline_nights": base.n if base else 0,
            "_z": z,
        }


def _back(
    nights: dict[date, dict[str, Any]], event: date, end: date, below: str
) -> tuple[int | None, date | None]:
    """Nights after ``event`` until the first night whose ``below`` flag is false."""
    day = event + timedelta(days=1)
    while day <= end:
        n = nights.get(day)
        flag = n.get(below) if n else None
        if flag is False:
            return (day - event).days - 1, day
        day += timedelta(days=1)
    return None, None


def recovery_after(
    events: dict[date, dict[str, Any]], nights: dict[date, dict[str, Any]], end: date
) -> list[dict[str, Any]]:
    """For each race and hard day, the nights until HRV was back in Garmin's band and back to
    the own baseline (see the module docstring); ``None`` when it was not back by ``end``."""
    out = []
    for day, e in events.items():
        n_band, back_band = _back(nights, day, end, "_below_band")
        n_base, back_base = _back(nights, day, end, "below_baseline")
        before = nights.get(day, {})
        out.append(
            {
                **e,
                "night_before_band": before.get("band"),
                "night_before_z": before.get("z"),
                "nights_below_band": n_band,
                "back_in_band": back_band,
                "nights_below_baseline": n_base,
                "back_to_baseline": back_base,
            }
        )
    return out


def _median(values: list[int | None]) -> float | None:
    xs = [v for v in values if v is not None]
    return statistics.median(xs) if xs else None


def analyze(
    conn: Any,
    end: date,
    days: int = 28,
    *,
    zone: ZoneInfo,
    now: datetime | None = None,
    cycle: Any = None,
) -> dict[str, Any]:
    """HRV of the wake dates ``end - days + 1`` to ``end`` (see the module docstring).

    ``cycle`` (a :class:`thresy.analysis.cycle.CycleModel` with a pattern, or None) adds the
    ``cycle`` object when the phase of ``end`` is known: context only, no verdict changes."""
    del zone, now  # HRV is final once synced; kept for the common signature
    start = end - timedelta(days=days - 1)
    history_start = end - timedelta(days=rc.OWN_HISTORY_DAYS)
    load_from = min(start - timedelta(days=rc.BASELINE_DAYS + rc.ROLLING_DAYS), history_start)
    rows = rc.load_days(conn, load_from, end)
    nights_obj = Nights(rows)
    early = first_hours(conn, min(start, history_start), end)

    period = rc.date_range(start, end)
    nights: dict[date, dict[str, Any]] = {}
    for day in period:
        n = nights_obj.night(day)
        n["first_3h_ms"] = early.get(day, {}).get("avg_ms")
        n["_below_band"] = None if n["band"] is None else n["band"] == "below"
        nights[day] = n

    band_flags = {d: n["_below_band"] for d, n in nights.items()}
    base_flags = {d: n["below_baseline"] for d, n in nights.items()}

    latest = None
    last = nights[end]
    if last["hrv_ms"] is not None:
        row = rows.get(end, {})
        earlier = rc.window(nights_obj.hrv, history_start, end - timedelta(days=1))
        earlier_3h = [
            v["avg_ms"] for d, v in early.items() if history_start <= d < end and v["avg_ms"]
        ]
        latest = {
            "wake_date": end,
            "hrv_ms": last["hrv_ms"],
            "band": last["band"],
            "balanced_low": last["balanced_low"],
            "balanced_high": last["balanced_high"],
            "z": last["z"],
            "verdict": last["verdict"],
            "first_3h_ms": last["first_3h_ms"],
            "first_3h_readings": early.get(end, {}).get("n", 0),
            "garmin_weekly_avg": row.get("hrv_weekly_avg"),
            "garmin_status": row.get("hrv_status"),
            "own_history": own_history(last["hrv_ms"], earlier, better="higher", digits=1),
            "first_3h_own_history": own_history(
                last["first_3h_ms"], earlier_3h, better="higher", digits=1
            ),
        }
    latest_with_hrv = max((d for d in nights_obj.hrv if d <= end), default=None)

    cvs_before = [
        c
        for d in rc.date_range(end - timedelta(days=rc.BASELINE_DAYS), end - timedelta(days=1))
        if (c := cv_pct(rc.rolling(nights_obj.ln, d))) is not None
    ]
    rolling7 = {
        "wake_date": end,
        "mean_ms": last["rolling7_ms"],
        "nights": last["rolling7_nights"],
        "z": last["rolling7_z"],
        "verdict": last["rolling7_verdict"],
        "normal_low_ms": last["normal_low_ms"],
        "normal_high_ms": last["normal_high_ms"],
        "cv_pct": last["cv_pct"],
        "cv_median_60_pct": rc.rounded(statistics.median(cvs_before), 2) if cvs_before else None,
    }
    base = rc.baseline(nights_obj.ln, end)
    baseline = {
        "nights": base.n if base else 0,
        "from": end - timedelta(days=rc.BASELINE_DAYS),
        "to": end - timedelta(days=1),
        "ln_mean": rc.rounded(base.mean, 3) if base else None,
        "ln_sd": rc.rounded(base.sd, 3) if base and base.sd else None,
        "mean_ms": ms(base.mean) if base else None,
    }

    threshold = hard_rules.load_threshold(conn, end)
    events = hard_rules.hard_days(conn, start, end, threshold=threshold["training_load"])
    recovery = recovery_after(events, nights, end)
    races = [r for r in recovery if "race" in r["reasons"]]
    hard = [r for r in recovery if "race" not in r["reasons"]]

    with_hrv = [n for n in nights.values() if n["hrv_ms"] is not None]
    summary = {
        "nights": len(period),
        "nights_with_hrv": len(with_hrv),
        "nights_below_band": sum(1 for n in with_hrv if n["band"] == "below"),
        "nights_above_band": sum(1 for n in with_hrv if n["band"] == "above"),
        "nights_below_baseline": sum(1 for n in with_hrv if n["below_baseline"]),
        "mean_ms": rc.rounded(statistics.fmean(n["hrv_ms"] for n in with_hrv), 1)
        if with_hrv
        else None,
    }
    result = {
        "from": start,
        "to": end,
        "days": days,
        "latest": latest,
        "latest_with_hrv": latest_with_hrv,
        "rolling7": rolling7,
        "baseline": baseline,
        "summary": summary,
        "streaks": {
            "below_band": rc.streaks(period, band_flags),
            "below_baseline": rc.streaks(period, base_flags),
        },
        "recovery": recovery,
        "recovery_summary": {
            "races": len(races),
            "races_median_nights_below_band": _median([r["nights_below_band"] for r in races]),
            "hard_days": len(hard),
            "hard_median_nights_below_band": _median([r["nights_below_band"] for r in hard]),
        },
        "hard_load_threshold": threshold,
        "nights": [nights[d] for d in period],
        "constants": {
            "baseline_days": rc.BASELINE_DAYS,
            "min_baseline_nights": rc.MIN_BASELINE_VALUES,
            "rolling_days": rc.ROLLING_DAYS,
            "min_rolling_nights": rc.MIN_ROLLING_VALUES,
            "normal_range_sd": NORMAL_RANGE_SD,
            "night_z_limit": NIGHT_Z_LIMIT,
            "first_hours": FIRST_HOURS,
        },
    }
    adj = cycle.adjustment(end) if cycle is not None else None
    if adj is not None:
        from thresy.analysis import cycle as cy

        result["cycle"] = cy.hrv_context(adj, nights_obj.ln, end)
    return result
