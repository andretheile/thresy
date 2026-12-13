"""Heart-rate plausibility: cadence lock, level shifts, surges, impossible jumps, spikes and
dropouts.

A wrist sensor sometimes locks onto the arm swing and then reports the step cadence as heart
rate. Definitions (all thresholds are module constants):

* **Cadence lock.** A sample is *cadence-like* when cadence >= :data:`LOCK_MIN_CADENCE` and
  ``|hr - cadence| <= LOCK_TOL_BPM``. Over a centred window of :data:`LOCK_WINDOW_S` seconds the
  share of cadence-like samples is computed; stretches where it is at least
  :data:`LOCK_SHARE` and that last at least :data:`LOCK_MIN_S` are reported. A stretch is
  ``high`` confidence when heart rate follows cadence (Pearson r >= 0.6), matches it tightly
  (mean ``|hr - cadence|`` <= 1.5 bpm), or jumps by at least :data:`JUMP_BPM` within 15 s at
  either edge; otherwise ``possible`` (a hard effort can put heart rate and cadence close
  together by coincidence).
* **Jump.** Heart rate changes by at least :data:`JUMP_BPM` between two samples at most 3 s
  apart (a real heart cannot do that).
* **Spike.** Heart rate at least :data:`SPIKE_BPM` above its centred 61 s median for at most
  :data:`SPIKE_MAX_S` seconds (a short excursion such as a false maximum).
* **Dropout.** No heart rate for at least :data:`DROPOUT_S` seconds while moving.
* **Level shift.** The median heart rate over the :data:`SHIFT_SAMPLES` samples after a
  moment differs by at least :data:`SHIFT_BPM` from the median over as many samples before it
  (the :data:`SHIFT_GAP_SAMPLES` samples on either side left out, so a dropout in between does
  not hide it), while the effort (median power, else speed) changed by at most
  :data:`SHIFT_EFFORT_TOL`. A heart cannot
  settle that far from where it was at the same effort within a minute or two, so one side is
  wrong. For both sides the share of samples within 5 bpm of the cadence over 10 minutes is
  reported: a side near 1 is probably the sensor reading the step rate. The first 5 minutes
  are not checked (heart rate still rising). The same comparison runs a second time with
  windows of :data:`SHIFT_SLOW_SAMPLES` samples that end and start :data:`SHIFT_SLOW_GAP_SAMPLES`
  samples away from the moment, for a jump that takes up to a minute: a sensor that reads far
  too low for the first many minutes of a hard run and then catches up within a minute moves
  only part of the way between the short windows. Both comparisons also need the gradient
  (median of :func:`grade_pct` over each window) to differ by at most
  :data:`SHIFT_GRADE_TOL_PCT` percentage points, because at the same speed a climb is a harder
  effort (an unknown gradient, without altitude, does not stop the check). Flagged moments
  less than :data:`SHIFT_MERGE_SAMPLES` samples apart are one shift, reported at the moment
  with the largest difference; a shift within a surge (from :data:`SURGE_BASE_S` seconds before
  its start to its end) is left to the surge.
* **Surge.** Heart rate rises at least :data:`SURGE_ONSET_BPM` within :data:`SURGE_ONSET_S`
  seconds above its median over the :data:`SURGE_BASE_S` seconds before (the baseline), peaks
  at least :data:`SURGE_RISE_BPM` above the baseline within :data:`SURGE_PEAK_S` seconds, and
  falls back to within :data:`SURGE_RETURN_SHARE` of the rise within :data:`SURGE_DECAY_MAX_S`
  seconds after the peak, while the effort (the centred :data:`SURGE_EFFORT_S` s median of
  power, else speed) stays within :data:`SURGE_EFFORT_TOL` of its baseline median and the
  gradient (:func:`grade_pct`) within :data:`SURGE_GRADE_TOL_PCT` percentage points of its
  baseline median, without a pause or standing still from the baseline to the end. A real heart
  at a constant effort rises with a time constant of tens of seconds and then drifts slowly up;
  it does not overshoot and fall back over minutes, so the sensor is wrong from the start of the
  rise to the end of the fall. Heart rate is smoothed with a centred median over
  :data:`SURGE_SMOOTH_SAMPLES` samples first. A surge inside a cadence-lock stretch is left to
  the lock, and one that is over within :data:`SPIKE_MAX_S` seconds is a spike. Reported with
  start, peak and end, the rise and the fall (bpm and seconds), and the largest change of effort
  and gradient.

The verdict is ``unreliable`` with a high-confidence lock of 5 minutes or more, a level
shift, or more than 15 % of the moving time flagged; ``suspect`` when anything else is
reported (a surge included); ``none`` without heart rate; else ``ok``.
``avg_hr_clean`` and ``max_hr_clean`` leave flagged samples out (high-confidence locks, spikes
and surges; ``possible`` locks are reported but not removed).
"""

from __future__ import annotations

import warnings
from typing import Any

import numpy as np
import pandas as pd

from thresy.analysis.data import (
    MOVING_SPEED_MPS,
    Activity,
    max_or_none,
    mean_or_none,
    smooth_altitude,
)

LOCK_MIN_CADENCE = 100.0
LOCK_TOL_BPM = 3.0
LOCK_WINDOW_S = 120
LOCK_SHARE = 0.75
LOCK_MIN_S = 120.0
JUMP_BPM = 20.0
SPIKE_BPM = 20.0
SPIKE_MAX_S = 30.0
DROPOUT_S = 30.0
UNRELIABLE_LOCK_S = 300.0
UNRELIABLE_SHARE = 0.15
SHIFT_BPM = 30.0
SHIFT_SAMPLES = 30
SHIFT_GAP_SAMPLES = 10
SHIFT_EFFORT_TOL = 0.10
SHIFT_STEADY_SAMPLES = 240
SHIFT_STEADY_CV = 0.20
SHIFT_MAX_DROPOUT_S = 300.0
SHIFT_SKIP_S = 300.0
SHIFT_SLOW_SAMPLES = 60
SHIFT_SLOW_GAP_SAMPLES = 30
SHIFT_MERGE_SAMPLES = 60
SHIFT_GRADE_TOL_PCT = 2.0
NEAR_CADENCE_BPM = 5.0
SURGE_ONSET_BPM = 12.0
SURGE_ONSET_S = 10.0
SURGE_BASE_S = 60.0
SURGE_RISE_BPM = 20.0
SURGE_PEAK_S = 180.0
SURGE_RETURN_SHARE = 1 / 3
SURGE_DECAY_MAX_S = 600.0
SURGE_SMOOTH_SAMPLES = 9
SURGE_EFFORT_S = 30
SURGE_EFFORT_TOL = 0.10
SURGE_GRADE_TOL_PCT = 2.0
GRADE_HALF_SAMPLES = 15
GRADE_MIN_DIST_M = 20.0


def _near_cadence_share(df: pd.DataFrame, lo: float, hi: float) -> float | None:
    if "cad" not in df:
        return None
    part = df[(df["t"] >= lo) & (df["t"] < hi) & df["hr"].notna() & (df["cad"] >= LOCK_MIN_CADENCE)]
    if len(part) < 30:
        return None
    return round(float((np.abs(part["hr"] - part["cad"]) <= NEAR_CADENCE_BPM).mean()), 2)


def _effort_column(df: pd.DataFrame) -> str | None:
    """``power`` when at least 80 % of the samples have it, else ``speed`` likewise, else None."""
    for col in ("power", "speed"):
        if col in df and df[col].notna().mean() >= 0.8:
            return col
    return None


def grade_pct(df: pd.DataFrame) -> np.ndarray:
    """Gradient in % at every sample: the change of the smoothed altitude
    (:func:`thresy.analysis.data.smooth_altitude`) over the distance covered between
    :data:`GRADE_HALF_SAMPLES` samples before and after. NaN without altitude or distance, at
    the edges, and where less than :data:`GRADE_MIN_DIST_M` metres were covered."""
    n = len(df)
    if "dist" not in df or n == 0:
        return np.full(n, np.nan)
    alt = pd.Series(smooth_altitude(df))
    dist = df["dist"].astype("float64").reset_index(drop=True)
    h = GRADE_HALF_SAMPLES
    rise = alt.shift(-h) - alt.shift(h)
    run = dist.shift(-h) - dist.shift(h)
    grade = rise / run.where(run >= GRADE_MIN_DIST_M) * 100
    return grade.to_numpy(dtype="float64")


def _before_after(x: pd.Series, n: int, gap: int, min_periods: int) -> tuple[np.ndarray, ...]:
    """Medians over the ``n`` samples that end ``gap`` samples before each sample, and over the
    ``n`` that start ``gap`` samples after it."""
    back = x.rolling(n, min_periods=min_periods).median().shift(gap).to_numpy()
    fwd = x[::-1].rolling(n, min_periods=min_periods).median()[::-1].shift(-gap).to_numpy()
    return back, fwd


def level_shifts(df: pd.DataFrame) -> list[dict[str, Any]]:
    if "hr" not in df or df["hr"].notna().sum() < 120:
        return []
    effort_col = _effort_column(df)
    if effort_col is None:
        return []
    keep = (df["hr"].notna() & df[effort_col].notna()).to_numpy()
    valid = df[keep].reset_index(drop=True)
    t = valid["t"].to_numpy(dtype="float64")
    hr = valid["hr"].astype("float64")
    effort = valid[effort_col].astype("float64")
    grade = pd.Series(grade_pct(df)[keep])
    roll = effort.rolling(SHIFT_STEADY_SAMPLES, center=True, min_periods=SHIFT_STEADY_SAMPLES // 2)
    mean = roll.mean().to_numpy()
    steady = roll.std(ddof=0).to_numpy() / np.where(mean > 0, mean, np.nan)
    # a watch pause or standing still lets the heart rate really drop: not a sensor fault
    all_t = df["t"].to_numpy(dtype="float64")
    stops = np.r_[0, np.cumsum((df["paused"] | df["still"]).to_numpy())]

    scans = []
    windows = ((SHIFT_SAMPLES, SHIFT_GAP_SAMPLES), (SHIFT_SLOW_SAMPLES, SHIFT_SLOW_GAP_SAMPLES))
    for n, gap in windows:
        before, after = _before_after(hr, n, gap, n)
        e_before, e_after = _before_after(effort, n, gap, n)
        g_before, g_after = _before_after(grade, n, gap, n // 2)
        shift = after - before
        effort_change = np.abs(e_after - e_before) / np.where(e_before > 0, e_before, np.nan)
        grade_change = np.abs(g_after - g_before)
        span = np.full(len(t), np.inf)
        stopped = np.ones(len(t), dtype=bool)
        reach = n + gap
        if len(t) > 2 * reach:
            span[reach:-reach] = t[2 * reach :] - t[: -2 * reach]
            lo = np.searchsorted(all_t, t[: -2 * reach], side="left")
            hi = np.searchsorted(all_t, t[2 * reach :], side="right")
            stopped[reach:-reach] = (stops[hi] - stops[lo]) > 0
        with np.errstate(invalid="ignore"):
            flagged = (
                (np.abs(shift) >= SHIFT_BPM)
                & (effort_change <= SHIFT_EFFORT_TOL)
                & (steady <= SHIFT_STEADY_CV)
                & ~(grade_change > SHIFT_GRADE_TOL_PCT)  # unknown gradient: no objection
                & (span <= 2 * reach + SHIFT_MAX_DROPOUT_S)
                & ~stopped
                & (t >= t[0] + SHIFT_SKIP_S)
            )
        scans.append(
            {
                "flagged": np.nan_to_num(flagged).astype(bool),
                "shift": shift,
                "before": before,
                "after": after,
                "effort_change": effort_change,
                "grade_change": grade_change,
            }
        )

    out = []
    flagged_any = scans[0]["flagged"] | scans[1]["flagged"]
    for i, j in _runs(flagged_any, bridge=SHIFT_MERGE_SAMPLES):
        # the moment and the comparison with the largest flagged shift
        _, k, scan = max(
            (
                (abs(float(sc["shift"][m])), m, sc)
                for sc in scans
                for m in range(i, j + 1)
                if sc["flagged"][m]
            ),
            key=lambda x: x[0],
        )
        at = float(t[k])
        g = float(scan["grade_change"][k])
        out.append(
            {
                "t": round(at),
                "at_km": round(float(valid["dist"].iloc[k]) / 1000, 2) if "dist" in valid else None,
                "hr_before": round(float(scan["before"][k])),
                "hr_after": round(float(scan["after"][k])),
                "effort": effort_col,
                "effort_change": round(float(scan["effort_change"][k]), 2),
                "grade_change_pct": None if np.isnan(g) else round(g, 1),
                "near_cadence_before": _near_cadence_share(df, at - 600, at),
                "near_cadence_after": _near_cadence_share(df, at, at + 600),
            }
        )
    return out


def surges(df: pd.DataFrame, exclude: np.ndarray | None = None) -> list[dict[str, Any]]:
    """Rises at a constant effort that fall back over minutes (see the module docstring).

    ``exclude`` marks samples already explained otherwise (a cadence lock): a surge that
    touches one is not reported. ``i`` and ``j`` are the positions of start and end in ``df``.
    """
    if "hr" not in df or df["hr"].notna().sum() < 120:
        return []
    effort_col = _effort_column(df)
    if effort_col is None:
        return []
    t = df["t"].to_numpy(dtype="float64")
    hr_s = (
        df["hr"]
        .astype("float64")
        .rolling(SURGE_SMOOTH_SAMPLES, center=True, min_periods=3)
        .median()
        .to_numpy()
    )
    base = _timed(df, df["hr"]).rolling(f"{SURGE_BASE_S:g}s", min_periods=20).median().to_numpy()
    raw_effort = df[effort_col].to_numpy(dtype="float64")
    effort = (
        _timed(df, df[effort_col])
        .rolling(f"{SURGE_EFFORT_S}s", center=True, min_periods=5)
        .median()
        .to_numpy()
    )
    grade = grade_pct(df)
    stops = np.r_[0, np.cumsum((df["paused"] | df["still"]).to_numpy())]
    dist = df["dist"].to_numpy(dtype="float64") if "dist" in df else None
    # the baseline is taken where the rise began, SURGE_ONSET_S before each sample
    onset_k = np.searchsorted(t, t - SURGE_ONSET_S, side="right") - 1
    rise_now = np.full(len(t), np.nan)
    ok = onset_k >= 0
    rise_now[ok] = hr_s[ok] - base[onset_k[ok]]
    candidates = np.flatnonzero(np.nan_to_num(rise_now, nan=-np.inf) >= SURGE_ONSET_BPM)

    out: list[dict[str, Any]] = []
    free_from = 0
    for j in candidates:
        k = int(onset_k[j])
        if k < free_from:
            continue
        baseline = float(base[k])
        peak_hi = int(np.searchsorted(t, t[j] + SURGE_PEAK_S, side="right"))
        window = hr_s[j:peak_hi]
        if np.isnan(window).all():
            continue
        p = j + int(np.nanargmax(window))
        peak = float(hr_s[p])
        rise = peak - baseline
        if rise < SURGE_RISE_BPM:
            continue
        decay_hi = int(np.searchsorted(t, t[p] + SURGE_DECAY_MAX_S, side="right"))
        back = np.flatnonzero(hr_s[p:decay_hi] <= baseline + rise * SURGE_RETURN_SHARE)
        if back.size == 0:
            continue
        e = p + int(back[0])
        if t[e] - t[k] <= SPIKE_MAX_S:
            continue  # over that quickly: a spike, reported as such
        if exclude is not None and exclude[k : e + 1].any():
            continue
        b = int(np.searchsorted(t, t[k] - SURGE_BASE_S, side="left"))
        if stops[e + 1] - stops[b] > 0:
            continue
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN slices give NaN
            effort0 = float(np.nanmedian(raw_effort[b : k + 1]))
            if not effort0 > 0:
                continue
            effort_change = float(np.nanmax(np.abs(effort[k : e + 1] - effort0))) / effort0
            grade0 = float(np.nanmedian(grade[b : k + 1]))
            grade_change = float(np.nanmax(np.abs(grade[k : e + 1] - grade0)))
        if not effort_change <= SURGE_EFFORT_TOL:
            continue
        if grade_change > SURGE_GRADE_TOL_PCT:  # NaN (no altitude) passes
            continue
        out.append(
            {
                "i": k,
                "j": e,
                "t_start": round(float(t[k])),
                "t_peak": round(float(t[p])),
                "t_end": round(float(t[e])),
                "from_km": round(float(dist[k]) / 1000, 2) if dist is not None else None,
                "to_km": round(float(dist[e]) / 1000, 2) if dist is not None else None,
                "hr_before": round(baseline),
                "hr_peak": round(peak),
                "hr_end": round(float(hr_s[e])),
                "rise_bpm": round(rise),
                "rise_s": round(float(t[p] - t[k])),
                "decay_bpm": round(peak - float(hr_s[e])),
                "decay_s": round(float(t[e] - t[p])),
                "effort": effort_col,
                "effort_change": round(effort_change, 2),
                "grade_change_pct": None if np.isnan(grade_change) else round(grade_change, 1),
            }
        )
        free_from = e + 1
    return out


def _runs(mask: np.ndarray, bridge: int = 0) -> list[tuple[int, int]]:
    """``(first, last)`` index of every run of True; runs at most ``bridge`` samples apart are
    one."""
    if mask.size == 0:
        return []
    edges = np.diff(np.r_[0, mask.astype(np.int8), 0])
    runs = list(
        zip(
            np.flatnonzero(edges == 1).tolist(),
            (np.flatnonzero(edges == -1) - 1).tolist(),
            strict=True,
        )
    )
    merged: list[tuple[int, int]] = []
    for i, j in runs:
        if merged and i - merged[-1][1] - 1 <= bridge:
            merged[-1] = (merged[-1][0], j)
        else:
            merged.append((i, j))
    return merged


def _timed(df: pd.DataFrame, values: pd.Series) -> pd.Series:
    s = pd.Series(values.to_numpy(dtype="float64"), index=pd.to_timedelta(df["t"], unit="s"))
    return s


def _edge_jump(hr: np.ndarray, t: np.ndarray, i: int) -> float:
    """Largest heart-rate change within 15 s around index ``i``."""
    sel = (t >= t[i] - 15) & (t <= t[i] + 15) & ~np.isnan(hr)
    return float(hr[sel].max() - hr[sel].min()) if sel.sum() >= 2 else 0.0


def cadence_lock(df: pd.DataFrame) -> list[dict[str, Any]]:
    if "hr" not in df or "cad" not in df or df["hr"].notna().sum() < 60:
        return []
    hr = df["hr"].to_numpy(dtype="float64")
    cad = df["cad"].to_numpy(dtype="float64")
    t = df["t"].to_numpy(dtype="float64")
    like = (cad >= LOCK_MIN_CADENCE) & (np.abs(hr - cad) <= LOCK_TOL_BPM)
    share = (
        _timed(df, pd.Series(like.astype(float)))
        .rolling(f"{LOCK_WINDOW_S}s", center=True, min_periods=1)
        .mean()
        .to_numpy()
    )
    candidate = (share >= LOCK_SHARE) & like
    # bridge the gaps between cadence-like samples inside a locked stretch
    out = []
    runs = _runs(candidate)
    merged: list[list[int]] = []
    for i, j in runs:
        if merged and t[i] - t[merged[-1][1]] <= LOCK_WINDOW_S / 2:
            merged[-1][1] = j
        else:
            merged.append([i, j])
    n = len(like)
    for i, j in merged:
        # the window share lags the true edges: extend over adjacent cadence-like samples
        # (allowing gaps of up to 5 s)
        while i > 0 and like[max(i - 5, 0) : i].any():
            i = max(k for k in range(max(i - 5, 0), i) if like[k])
        while j < n - 1 and like[j + 1 : min(j + 6, n)].any():
            j = max(k for k in range(j + 1, min(j + 6, n)) if like[k])
        secs = t[j] - t[i]
        if secs < LOCK_MIN_S:
            continue
        h, c = hr[i : j + 1], cad[i : j + 1]
        ok = ~np.isnan(h) & ~np.isnan(c)
        r = (
            float(np.corrcoef(h[ok], c[ok])[0, 1])
            if ok.sum() > 10 and h[ok].std() > 0 and c[ok].std() > 0
            else None
        )
        mad = float(np.mean(np.abs(h[ok] - c[ok]))) if ok.any() else None
        jump = max(_edge_jump(hr, t, i), _edge_jump(hr, t, j))
        high = (r is not None and r >= 0.6) or (mad is not None and mad <= 1.5) or jump >= JUMP_BPM
        out.append(
            {
                "i": i,
                "j": j,
                "t_start": round(float(t[i])),
                "t_end": round(float(t[j])),
                "duration_s": round(float(secs)),
                "from_km": round(float(df["dist"].iloc[i]) / 1000, 2) if "dist" in df else None,
                "to_km": round(float(df["dist"].iloc[j]) / 1000, 2) if "dist" in df else None,
                "avg_hr": mean_or_none(h, 0),
                "avg_cadence": mean_or_none(c, 0),
                "mean_abs_diff": round(mad, 1) if mad is not None else None,
                "corr": round(r, 2) if r is not None else None,
                "edge_jump_bpm": round(jump),
                "confidence": "high" if high else "possible",
            }
        )
    return out


def jumps(df: pd.DataFrame) -> list[dict[str, Any]]:
    if "hr" not in df:
        return []
    valid = df[df["hr"].notna()]
    if len(valid) < 2:
        return []
    hr = valid["hr"].to_numpy()
    t = valid["t"].to_numpy()
    dhr = np.diff(hr)
    dt = np.diff(t)
    idx = np.flatnonzero((np.abs(dhr) >= JUMP_BPM) & (dt <= 3))
    return [
        {
            "t": round(float(t[k + 1])),
            "from_hr": float(hr[k]),
            "to_hr": float(hr[k + 1]),
            "at_km": round(float(valid["dist"].iloc[k + 1]) / 1000, 2) if "dist" in valid else None,
        }
        for k in idx
    ]


def spikes(df: pd.DataFrame) -> list[dict[str, Any]]:
    if "hr" not in df or df["hr"].notna().sum() < 60:
        return []
    hr = _timed(df, df["hr"])
    base = hr.rolling("61s", center=True, min_periods=10).median().to_numpy()
    h = df["hr"].to_numpy(dtype="float64")
    t = df["t"].to_numpy(dtype="float64")
    above = ~np.isnan(h) & ~np.isnan(base) & (h - base >= SPIKE_BPM)
    out = []
    for i, j in _runs(above):
        secs = t[j] - t[i] + 1
        if secs > SPIKE_MAX_S:
            continue
        out.append(
            {
                "i": i,
                "j": j,
                "t": round(float(t[i])),
                "duration_s": round(float(secs)),
                "max_hr": float(np.nanmax(h[i : j + 1])),
                "baseline_hr": round(float(np.nanmedian(base[i : j + 1]))),
                "at_km": round(float(df["dist"].iloc[i]) / 1000, 2) if "dist" in df else None,
            }
        )
    return out


def dropouts(df: pd.DataFrame) -> list[dict[str, Any]]:
    if "hr" not in df:
        return []
    moving = (
        (~df["paused"]) & (df["speed"].fillna(0) >= MOVING_SPEED_MPS)
        if "speed" in df
        else ~df["paused"]
    )
    missing = (df["hr"].isna() & moving).to_numpy()
    t = df["t"].to_numpy()
    out = []
    for i, j in _runs(missing):
        secs = t[j] - t[i] + 1
        if secs >= DROPOUT_S:
            out.append({"t": round(float(t[i])), "duration_s": round(float(secs))})
    return out


def check(df: pd.DataFrame, activity: Activity | None = None) -> dict[str, Any]:
    """The full heart-rate check of one activity (see the module docstring)."""
    locks = cadence_lock(df)
    spk = spikes(df)
    jmp = jumps(df)
    drops = dropouts(df)
    shifts = level_shifts(df)
    in_lock = np.zeros(len(df), dtype=bool)
    for item in locks:
        in_lock[item["i"] : item["j"] + 1] = True
    srg = surges(df, exclude=in_lock)
    # the rise of a big surge also looks like a level shift: the surge describes it better
    shifts = [
        x
        for x in shifts
        if not any(s["t_start"] - SURGE_BASE_S <= x["t"] <= s["t_end"] for s in srg)
    ]
    flagged = np.zeros(len(df), dtype=bool)
    for item in [x for x in locks if x["confidence"] == "high"] + spk + srg:
        flagged[item["i"] : item["j"] + 1] = True
    moving = (
        ((~df["paused"]) & (df["speed"].fillna(0) >= MOVING_SPEED_MPS)).to_numpy()
        if "speed" in df
        else np.ones(len(df), dtype=bool)
    )
    dt = df["dt"].to_numpy() if "dt" in df else np.ones(len(df))
    moving_s = float(dt[moving].sum())
    flagged_s = float(dt[flagged & moving].sum())
    share = flagged_s / moving_s if moving_s > 0 else 0.0
    high_lock_s = sum(x["duration_s"] for x in locks if x["confidence"] == "high")
    if "hr" not in df or df["hr"].notna().sum() == 0:
        verdict = "none"
    elif high_lock_s >= UNRELIABLE_LOCK_S or share > UNRELIABLE_SHARE or shifts:
        verdict = "unreliable"
    elif locks or spk or jmp or drops or srg:
        verdict = "suspect"
    else:
        verdict = "ok"
    hr = df["hr"] if "hr" in df else pd.Series(dtype=float)
    clean = hr[~flagged] if len(hr) else hr
    strip = ("i", "j")
    return {
        "activity": activity.as_dict() if activity else None,
        "verdict": verdict,
        "has_hr": bool(len(hr) and hr.notna().any()),
        "flagged_s": round(flagged_s),
        "flagged_share": round(share, 3),
        "avg_hr": mean_or_none(hr, 1),
        "max_hr": max_or_none(hr),
        "avg_hr_clean": mean_or_none(clean, 1),
        "max_hr_clean": max_or_none(clean),
        "cadence_lock": [{k: v for k, v in x.items() if k not in strip} for x in locks],
        "spikes": [{k: v for k, v in x.items() if k not in strip} for x in spk],
        "jumps": jmp,
        "dropouts": drops,
        "level_shifts": shifts,
        "surges": [{k: v for k, v in x.items() if k not in strip} for x in srg],
        "_locks": locks,
        "_spikes": spk,
        "_surges": srg,
    }
