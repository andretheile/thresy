"""Session load: how hard one session was, or the sessions of a period.

Measures (constants below; docs/analysis/session.md#effort has the sources):

* **Garmin**: ``training_load`` (Garmin's EPOC-based load), aerobic and anaerobic training
  effect, and for power ``tss``, ``intensity_factor`` and ``norm_power_w`` when the summary has
  them.
* **Banister TRIMP** (Banister 1991; Morton, Fitz-Clarke & Banister 1990): with the heart-rate
  reserve fraction ``x = (HR - resting) / (max - resting)``, clipped to 0..1,
  ``TRIMP = sum(minutes * x * a * exp(b * x))`` with ``a, b`` = :data:`TRIMP_COEFFICIENTS`
  (0.64, 1.92 for men; 0.86, 1.67 for women). From the per-second heart rate when the activity
  has records (each sample stands for the timer time to the next), else from the average heart
  rate and the moving time (``method`` says which). Resting and maximum heart rate are the
  thresholds in force on the day (:func:`thresy.analysis.thresholds.resolve`); observed
  fallbacks are labelled ``observed``.
* **hrTSS**: TRIMP normalised to one hour at the lactate threshold heart rate,
  ``hrTSS = TRIMP / (60 * x_LT * a * exp(b * x_LT)) * 100`` with ``x_LT`` the reserve fraction of
  LTHR, so one hour at LTHR scores 100 like an hour at FTP in TSS. Needs a stored ``lthr``.
* **Power** (Coggan): normalised power NP = fourth root of the mean of the fourth power of the
  30 s rolling mean of power; IF = NP / FTP; TSS = timer hours * IF^2 * 100. Computed from the
  records with a stored ``ftp_w`` for the sport; Garmin's own figures are given alongside.

There is no session RPE in the data (no column or Garmin summary key holds one), so no sRPE.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd

from thresy.analysis import thresholds as th
from thresy.analysis.data import Activity, Conn
from thresy.analysis.own_history import own_history
from thresy.analysis.session_common import sample_durations
from thresy.sports import SPORTS

TRIMP_COEFFICIENTS: dict[str, tuple[float, float]] = {"m": (0.64, 1.92), "f": (0.86, 1.67)}
"""Banister's weighting ``a * exp(b * x)`` by sex (men, women)."""
NP_WINDOW_S = 30
"""Normalised power smooths power over this many seconds before the fourth power."""
HISTORY_DAYS = 365
"""own_history compares Garmin's training load with the same sport's sessions this far back."""


def _threshold(t: th.Threshold | None) -> dict[str, Any] | None:
    if t is None:
        return None
    return {"value": t.value, "source": t.source, "valid_from": t.valid_from, "basis": t.basis}


def hr_basis(conn: Conn, day: date, sport: str | None) -> dict[str, th.Threshold | None]:
    """Resting, maximum and lactate threshold heart rate in force on ``day``."""
    return {m: th.resolve(conn, m, day, sport) for m in ("resting_hr", "max_hr", "lthr")}


def _reserve(hr: np.ndarray, rest: float, top: float) -> np.ndarray:
    return np.clip((hr - rest) / (top - rest), 0.0, 1.0)


def trimp_from_samples(
    hr: np.ndarray, seconds: np.ndarray, rest: float, top: float, sex: str = "m"
) -> float | None:
    """Banister TRIMP from heart-rate samples and the seconds each stands for."""
    a, b = TRIMP_COEFFICIENTS[sex]
    ok = ~np.isnan(hr) & (seconds > 0)
    if not ok.any() or top <= rest:
        return None
    x = _reserve(hr[ok], rest, top)
    return float(np.sum(seconds[ok] / 60.0 * x * a * np.exp(b * x)))


def trimp_from_average(
    avg_hr: float | None, minutes: float | None, rest: float, top: float, sex: str = "m"
) -> float | None:
    """Banister TRIMP from the average heart rate and the duration (Banister's original form)."""
    if avg_hr is None or not minutes or top <= rest:
        return None
    a, b = TRIMP_COEFFICIENTS[sex]
    x = float(np.clip((avg_hr - rest) / (top - rest), 0.0, 1.0))
    return minutes * x * a * math.exp(b * x)


def hr_tss(
    trimp: float | None, lthr: float, rest: float, top: float, sex: str = "m"
) -> float | None:
    """TRIMP as a share of one hour at LTHR, times 100."""
    if trimp is None or top <= rest:
        return None
    a, b = TRIMP_COEFFICIENTS[sex]
    x = float(np.clip((lthr - rest) / (top - rest), 0.0, 1.0))
    hour = 60.0 * x * a * math.exp(b * x)
    return trimp / hour * 100 if hour > 0 else None


def normalized_power(df: pd.DataFrame) -> float | None:
    """Coggan's normalised power from the records (timer time, 30 s rolling mean)."""
    if "power" not in df or df["power"].notna().sum() < NP_WINDOW_S:
        return None
    power = df["power"].astype(float).fillna(0.0)
    power.index = pd.to_timedelta(df["timer"].to_numpy(), unit="s")
    rolled = power.rolling(f"{NP_WINDOW_S}s").mean()
    rolled = rolled[rolled.index >= pd.Timedelta(seconds=NP_WINDOW_S - 1)]
    if rolled.empty:
        return None
    return float(np.mean(rolled.to_numpy() ** 4) ** 0.25)


def _round(value: float | None, digits: int = 1) -> float | None:
    return None if value is None or not math.isfinite(value) else round(value, digits)


def session_effort(
    conn: Conn,
    activity: Activity,
    extras: dict[str, Any],
    df: pd.DataFrame | None,
    *,
    sex: str = "m",
) -> dict[str, Any]:
    """The load of one session (see the module docstring)."""
    sport = extras["sport"]
    day = activity.local_date
    basis = hr_basis(conn, day, sport)
    rest, top, lthr = basis["resting_hr"], basis["max_hr"], basis["lthr"]
    has_records = df is not None and len(df) > 0
    timer_s = float(df["timer"].iloc[-1]) if has_records else None
    out: dict[str, Any] = {
        "activity": activity.as_dict(),
        "sport": sport,
        "timer_s": _round(timer_s) if timer_s else activity.duration_s,
        "garmin": {
            "training_load": extras.get("training_load"),
            "aerobic_te": extras.get("aerobic_te"),
            "anaerobic_te": extras.get("anaerobic_te"),
            "tss": extras.get("tss"),
            "intensity_factor": extras.get("intensity_factor"),
            "norm_power_w": extras.get("norm_power_w"),
        },
    }
    trimp: dict[str, Any] = {
        "value": None,
        "method": None,
        "sex": sex,
        "resting_hr": _threshold(rest),
        "max_hr": _threshold(top),
    }
    value = None
    if rest is None or top is None:
        trimp["note"] = "needs resting_hr and max_hr (stored or observed)"
    elif has_records and "hr" in df and df["hr"].notna().any():
        value = trimp_from_samples(
            df["hr"].to_numpy(dtype="float64"), sample_durations(df), rest.value, top.value, sex
        )
        trimp["method"] = "samples"
    elif activity.avg_hr:
        minutes = (activity.moving_s or activity.duration_s or 0) / 60
        value = trimp_from_average(activity.avg_hr, minutes, rest.value, top.value, sex)
        trimp["method"] = "average_hr"
    else:
        trimp["note"] = "no heart rate"
    trimp["value"] = _round(value)
    out["trimp"] = trimp
    hrtss: dict[str, Any] = {"value": None, "lthr": _threshold(lthr)}
    if lthr is None:
        hrtss["note"] = "no lthr stored"
    elif value is not None and rest is not None and top is not None:
        hrtss["value"] = _round(hr_tss(value, lthr.value, rest.value, top.value, sex))
    out["hr_tss"] = hrtss
    out["power"] = _power(conn, day, sport, df if has_records else None, timer_s)
    history = conn.execute(
        """SELECT training_load FROM activities
            WHERE sport = %s AND training_load IS NOT NULL AND id <> %s
              AND local_date BETWEEN %s AND %s""",
        (sport, activity.id, day - timedelta(days=HISTORY_DAYS), day),
    ).fetchall()
    out["own_history"] = {
        "training_load": own_history(
            extras.get("training_load"),
            [r["training_load"] for r in history],
            better="higher",
            digits=1,
        )
    }
    return out


def _power(
    conn: Conn, day: date, sport: str, df: pd.DataFrame | None, timer_s: float | None
) -> dict[str, Any] | None:
    np_w = normalized_power(df) if df is not None else None
    if np_w is None:
        return None
    ftp = th.resolve(conn, "ftp_w", day, sport)
    out: dict[str, Any] = {
        "np_w": round(np_w),
        "ftp": _threshold(ftp),
        "intensity_factor": None,
        "tss": None,
    }
    if ftp is None:
        out["note"] = f"no ftp_w stored for {sport}"
        return out
    intensity = np_w / ftp.value
    out["intensity_factor"] = round(intensity, 3)
    if timer_s:
        out["tss"] = round(timer_s / 3600 * intensity**2 * 100, 1)
    return out


# A period -------------------------------------------------------------------------------------


def period_effort(
    conn: Conn, *, days: int, end: date, sport: str | None = "run", sex: str = "m"
) -> dict[str, Any]:
    """Every session of the ``days`` days up to ``end`` with Garmin's load and power figures and
    TRIMP and hrTSS from the average heart rate and the moving time (no records are read), plus
    the totals."""
    if days < 1:
        raise ValueError("--days must be at least 1")
    start = end - timedelta(days=days - 1)
    sports = None
    if sport and sport != "all":
        sports = [s.strip().lower() for s in sport.split(",") if s.strip()]
        unknown = [s for s in sports if s not in SPORTS]
        if unknown:
            raise ValueError(f"unknown sport {', '.join(unknown)}; use {', '.join(SPORTS)} or all")
    rows = conn.execute(
        """SELECT id, local_date, sport, type, name, avg_hr,
                  coalesce(moving_s, duration_s) AS time_s, distance_m, training_load, tss,
                  intensity_factor, norm_power_w
             FROM activities
            WHERE local_date BETWEEN %(start)s AND %(end)s
              AND (%(sports)s::text[] IS NULL OR sport = ANY(%(sports)s::text[]))
            ORDER BY start_utc, id""",
        {"start": start, "end": end, "sports": sports},
    ).fetchall()
    cache: dict[tuple[date, str], dict[str, th.Threshold | None]] = {}
    sessions = []
    for r in rows:
        key = (r["local_date"], r["sport"])
        if key not in cache:
            cache[key] = hr_basis(conn, *key)
        b = cache[key]
        rest, top, lthr = b["resting_hr"], b["max_hr"], b["lthr"]
        trimp = None
        if rest is not None and top is not None and r["avg_hr"]:
            trimp = trimp_from_average(
                float(r["avg_hr"]), (r["time_s"] or 0) / 60, rest.value, top.value, sex
            )
        tss_hr = None
        if trimp is not None and lthr is not None and rest is not None and top is not None:
            tss_hr = hr_tss(trimp, lthr.value, rest.value, top.value, sex)
        sessions.append(
            {
                "id": r["id"],
                "local_date": r["local_date"],
                "sport": r["sport"],
                "name": r["name"],
                "time_s": _round(r["time_s"]),
                "avg_hr": r["avg_hr"],
                "training_load": r["training_load"],
                "trimp": _round(trimp),
                "hr_tss": _round(tss_hr),
                "tss": r["tss"],
                "intensity_factor": r["intensity_factor"],
            }
        )

    def total(key: str) -> float | None:
        values = [s[key] for s in sessions if s[key] is not None]
        return round(float(sum(values)), 1) if values else None

    sources = {
        m: sorted({t.source for b in cache.values() if (t := b[m]) is not None})
        for m in ("resting_hr", "max_hr", "lthr")
    }
    return {
        "period": {"start": start, "end": end, "days": days},
        "sport": sport or "all",
        "sex": sex,
        "trimp_method": "average_hr",
        "threshold_sources": sources,
        "sessions": sessions,
        "totals": {
            "n": len(sessions),
            "time_s": total("time_s"),
            "training_load": total("training_load"),
            "trimp": total("trimp"),
            "hr_tss": total("hr_tss"),
            "tss": total("tss"),
        },
    }
