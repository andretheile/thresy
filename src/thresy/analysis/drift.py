"""Heart-rate and breathing drift within chosen blocks of steady effort.

A block is ``ID@FROM-TO`` (:func:`thresy.analysis.session_common.parse_range`), typically a
local clock range ``ID@10:05:00-10:35:00``; blocks may come from different activities, such as
the same course on two days. For each block (:func:`block_drift`):

* **Samples.** Paused gaps and standing samples (speed below 0.5 m/s) are left out of every
  number, so a stop at a crossing neither lowers the heart rate nor the pace. Without any speed
  in the activity (a trainer) every sample counts.
* **The whole block**: moving time and distance (the time and distance from each kept sample to
  the next), speed from them, means of heart rate, breathing rate and power, ascent.
* **Halves.** The first ``skip_s`` seconds of timer time (default :data:`SKIP_S`) are skipped
  (the heart rate is still rising after a change of effort), and the rest is split at its timer
  midpoint into a first and a second half, each aggregated as above.
* **Change** = second half minus first: heart rate (bpm), breathing rate (per minute), power (W)
  and pace (s per km, per 100 m or per 500 m) or speed (km/h), as the sport shows it.
* **Decoupling.** Efficiency factor EF = speed in m/min / heart rate (Pa:HR) or power / heart
  rate (Pw:HR); decoupling = (EF1 - EF2) / EF1 * 100. Pw:HR is the main figure where both halves
  have power, Pa:HR otherwise (both are given when both exist). Under about 5 % the effort was
  held without the heart rate creeping up (Friel's aerobic decoupling).
* **Sensor.** The heart-rate check of :mod:`thresy.analysis.sensor` runs on the whole activity
  and is reported for the block: the activity's verdict, the flagged seconds inside the block,
  and the events (lock, spike, surge, level shift, jump, dropout) that touch it. A sensor surge
  looks like drift.

``activity`` reports decoupling over a whole run after a 10-minute warm-up; ``drift`` is for
chosen blocks.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from thresy.analysis.data import AnalysisError, Conn, resolve_activity
from thresy.analysis.output import speed_fields
from thresy.analysis.session_common import (
    RangeSpec,
    Track,
    activity_extras,
    index_range,
    load_frame,
    point_t,
)

SKIP_S = 120.0
"""Default timer seconds skipped at the start of a block before it is halved."""
MIN_HALF_S = 60.0
"""Each half needs at least this many seconds of moving time."""
SMOOTH_S = 30
"""The plot shows heart rate and breathing as a centred rolling mean over this many samples."""
MAX_BLOCKS = 8
POWER_SHARE = 0.8
"""Power counts for a half when at least this share of its kept samples has a value."""

_CHANGE_KEYS = {
    "pace_s_per_km": "pace_change_s_per_km",
    "speed_kmh": "speed_change_kmh",
    "pace_s_per_100m": "pace_change_s_per_100m",
    "pace_s_per_500m": "pace_change_s_per_500m",
}


def _keep(track: Track) -> np.ndarray:
    if np.isnan(track.speed).all():
        return ~track.paused
    return ~track.paused & ~track.still


def part(track: Track, i: int, j: int, keep: np.ndarray) -> dict[str, Any]:
    """Aggregates over the kept samples from ``i`` to ``j``: each kept sample stands for the time
    and distance to the next sample (a paused gap after it counts nothing)."""
    idx = np.arange(i, j)  # sample k covers [k, k + 1]
    k = idx[keep[idx]] if idx.size else idx
    dt_next = np.diff(track.timer[i : j + 1])
    dd_next = np.diff(track.dist[i : j + 1])
    sel = keep[i:j]
    time_s = float(dt_next[sel].sum()) if sel.size else 0.0
    dist = float(dd_next[sel].sum()) if sel.size else 0.0
    speed = dist / time_s if time_s > 0 and dist > 0 else None

    def mean(values: np.ndarray, digits: int = 1) -> float | None:
        v = values[k]
        v = v[~np.isnan(v)]
        return round(float(v.mean()), digits) if v.size else None

    power = track.power[k] if k.size else np.zeros(0)
    has_power = bool(k.size) and float(np.mean(~np.isnan(power))) >= POWER_SHARE
    hr = mean(track.hr)
    power_w = mean(track.power) if has_power else None
    return {
        "t_start": round(float(track.t[i]), 1),
        "start_local": track.local(i),
        "timer_s": round(float(track.timer[j] - track.timer[i]), 1),
        "moving_s": round(time_s, 1),
        "dist_m": round(dist, 1),
        "speed_mps": round(speed, 3) if speed else None,
        **speed_fields(speed, track.sport),
        "avg_hr": hr,
        "resp_rate": mean(track.resp),
        "power_w": power_w,
        "ascent_m": round(float(track.up[j] - track.up[i]), 1) if track.has_alt else None,
        "ef_pace": round(speed * 60 / hr, 3) if speed and hr else None,
        "ef_power": round(power_w / hr, 3) if power_w and hr else None,
    }


def _decoupling(a: float | None, b: float | None) -> float | None:
    if not a or b is None:
        return None
    return round((a - b) / a * 100, 1)


def _diff(a: Any, b: Any, digits: int = 1) -> float | None:
    if a is None or b is None:
        return None
    return round(float(b) - float(a), digits)


def block_drift(track: Track, i: int, j: int, *, skip_s: float = SKIP_S) -> dict[str, Any]:
    """The drift of one block, samples ``i`` to ``j`` of ``track`` (see the module
    docstring)."""
    keep = _keep(track)
    out: dict[str, Any] = {"whole": part(track, i, j, keep), "skip_s": skip_s}
    s = i + int(np.searchsorted(track.timer[i : j + 1], track.timer[i] + skip_s, side="left"))
    if s >= j:
        out["note"] = f"shorter than the skipped {skip_s:.0f} s"
        return out
    mid_t = (track.timer[s] + track.timer[j]) / 2
    m = s + int(np.searchsorted(track.timer[s : j + 1], mid_t, side="left"))
    first, second = part(track, s, m, keep), part(track, m, j, keep)
    out.update(first=first, second=second)
    if min(first["moving_s"], second["moving_s"]) < MIN_HALF_S:
        out["note"] = f"halves shorter than {MIN_HALF_S:.0f} s of moving time"
        return out
    speed_key = next((k for k in _CHANGE_KEYS if k in first), None)
    change: dict[str, Any] = {
        "hr_bpm": _diff(first["avg_hr"], second["avg_hr"]),
        "resp_rate": _diff(first["resp_rate"], second["resp_rate"]),
        "power_w": _diff(first["power_w"], second["power_w"], 0),
    }
    if speed_key is not None:
        change[_CHANGE_KEYS[speed_key]] = _diff(first[speed_key], second[speed_key])
    pa = _decoupling(first["ef_pace"], second["ef_pace"])
    pw = _decoupling(first["ef_power"], second["ef_power"])
    out.update(
        change=change,
        pa_hr_pct=pa,
        pw_hr_pct=pw,
        decoupling_pct=pw if pw is not None else pa,
        decoupling_basis="Pw:HR" if pw is not None else ("Pa:HR" if pa is not None else None),
    )
    return out


# Sensor events inside a block -----------------------------------------------------------------


def sensor_in_window(check: dict[str, Any], t0: float, t1: float) -> dict[str, Any]:
    """The heart-rate check of a whole activity (:func:`thresy.analysis.sensor.check`) as it
    concerns the stretch from ``t0`` to ``t1`` (seconds since the first record)."""
    events: list[dict[str, Any]] = []
    flagged = 0.0

    def add(kind: str, a: float, b: float, *, removed: bool) -> None:
        nonlocal flagged
        if b < t0 or a > t1:
            return
        events.append({"kind": kind, "t_start": round(a), "t_end": round(b)})
        if removed:
            flagged += max(0.0, min(b, t1) - max(a, t0))

    for x in check.get("cadence_lock", []):
        add(f"cadence lock ({x['confidence']})", x["t_start"], x["t_end"],
            removed=x["confidence"] == "high")  # fmt: skip
    for x in check.get("surges", []):
        add("surge", x["t_start"], x["t_end"], removed=True)
    for x in check.get("spikes", []):
        add("spike", x["t"], x["t"] + x["duration_s"], removed=True)
    for x in check.get("level_shifts", []):
        add("level shift", x["t"], x["t"], removed=False)
    for x in check.get("jumps", []):
        add("jump", x["t"], x["t"], removed=False)
    for x in check.get("dropouts", []):
        add("dropout", x["t"], x["t"] + x["duration_s"], removed=False)
    events.sort(key=lambda e: e["t_start"])
    return {"verdict": check["verdict"], "flagged_in_block_s": round(flagged), "events": events}


# Several blocks --------------------------------------------------------------------------------


def drift_blocks(
    conn: Conn, specs: list[RangeSpec], *, skip_s: float = SKIP_S, keep_frames: bool = False
) -> list[dict[str, Any]]:
    """Every block, in the order given; records are loaded one activity at a time. With
    ``keep_frames`` each block carries its series for the plot under ``_series``."""
    from thresy.analysis import sensor

    if not specs:
        raise AnalysisError("give at least one block ID@FROM-TO")
    if len(specs) > MAX_BLOCKS:
        raise AnalysisError(f"at most {MAX_BLOCKS} blocks at once")
    resolved = [(spec, resolve_activity(conn, spec.ref).activity) for spec in specs]
    out: list[dict[str, Any] | None] = [None] * len(specs)
    for activity_id in dict.fromkeys(a.id for _, a in resolved):
        group = [(k, s, a) for k, (s, a) in enumerate(resolved) if a.id == activity_id]
        activity = group[0][2]
        sport = activity_extras(conn, activity_id)["sport"]
        df = load_frame(conn, activity_id)
        track = Track(df, activity, sport)
        check = sensor.check(df, activity)
        for k, spec, _ in group:
            t0 = point_t(df, activity, spec.start)
            t1 = point_t(df, activity, spec.end)
            if t1 <= t0:
                raise AnalysisError(f"{spec.text}: TO must come after FROM")
            i, j = index_range(df, t0, t1)
            if j <= i:
                raise AnalysisError(f"{spec.text}: fewer than two samples in the block")
            block = {
                "block": spec.text,
                "activity_id": activity.id,
                "local_date": activity.local_date,
                "name": activity.name,
                "sport": sport,
                "start_local": track.local(i),
                "end_local": track.local(j),
                **block_drift(track, i, j, skip_s=skip_s),
                "sensor": sensor_in_window(check, float(track.t[i]), float(track.t[j])),
            }
            if keep_frames:
                keep = _keep(track)
                sl = slice(i, j + 1)
                hr = np.where(keep[sl], track.hr[sl], np.nan)
                resp = np.where(keep[sl], track.resp[sl], np.nan)
                block["_series"] = {
                    "minutes": (track.timer[sl] - track.timer[i]) / 60,
                    "hr": hr,
                    "resp": resp,
                }
            out[k] = block
        del df, track
    return [x for x in out if x is not None]
