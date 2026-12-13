"""The lap table of one activity: one row per lap as the watch recorded it.

Each lap's own values come from ``activity_laps`` (timer time, distance, average and maximum
heart rate, power, temperature, cadence, intensity, workout step, what ended the lap). Two
values come from the records inside the lap's time window, because the lap row has none or a
different definition:

* ``hr_last60``: mean heart rate over the last :data:`LAST_S` seconds of timer time of the lap
  (the whole lap when it is shorter);
* ``ascent_m`` / ``descent_m``: the smoothed altitude with a 1 m dead band, as everywhere in the
  session evaluations (Garmin's own lap figures are kept as ``garmin_ascent_m`` /
  ``garmin_descent_m``).

A lap value the watch did not store is taken from the records where they have it (the mean over
the lap's samples; cadence and power over samples at 1 m/s or faster).

Speed per sport (:func:`thresy.analysis.output.speed_fields`) from distance / timer time;
cadence in steps per minute for foot sports, revolutions or strokes per minute for rides,
swims, rowing and paddling.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from thresy.analysis.data import Activity
from thresy.analysis.fmt import rounded
from thresy.analysis.output import speed_fields
from thresy.analysis.session_common import Track, cadence_column

LAST_S = 60.0
"""``hr_last60`` covers the last this many seconds of timer time of a lap."""


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _text(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return str(value)


def lap_rows(activity: Activity, sport: str, df: pd.DataFrame, laps: pd.DataFrame) -> dict:
    """The lap table (see the module docstring). ``laps`` comes from
    :func:`thresy.analysis.data.load_laps` with the first record's time, so that it has
    ``t_start`` and ``t_end``; ``df`` may be empty (then only the lap rows' own values)."""
    track = Track(df, activity, sport) if len(df) else None
    cad_key = cadence_column(df, sport)[1]
    lap_cad = "avg_cadence_rpm" if cad_key == "cadence_rpm" else "avg_cadence_spm"
    rows = []
    for lap in laps.to_dict("records"):
        time_s = _num(lap.get("duration_s"))
        dist = _num(lap.get("dist_m"))
        speed = dist / time_s if time_s and dist and time_s > 0 and dist > 0 else None
        speed = speed or _num(lap.get("avg_speed_mps"))
        start_utc = lap.get("start_utc")
        rec: dict[str, Any] = {}
        hr_last60 = None
        if track is not None and "t_start" in lap and _num(lap.get("t_start")) is not None:
            t0 = float(lap["t_start"])
            t1 = _num(lap.get("t_end")) or t0 + (time_s or 0)
            i = int(np.searchsorted(track.t, t0 - 1e-6, side="left"))
            j = min(int(np.searchsorted(track.t, t1 - 1e-6, side="left")), track.n - 1)
            if i < track.n and j > i:
                rec = track.span(i, j)
                inside = slice(i, j)  # samples within the lap, the boundary sample excluded
                timer = track.timer[inside]
                hr = track.hr[inside]
                last = timer >= track.timer[j] - LAST_S
                values = hr[last & ~np.isnan(hr)]
                hr_last60 = round(float(values.mean()), 1) if values.size else None
        lap_cadence = _num(lap.get(lap_cad)) if lap_cad in lap else None
        row = {
            "n": int(lap["lap_no"]),
            "start_local": activity.local(start_utc) if start_utc is not None else None,
            "time_s": rounded(time_s),
            "elapsed_s": rounded(_num(lap.get("elapsed_s"))),
            "dist_m": rounded(dist),
            "speed_mps": rounded(speed, 3),
            **speed_fields(speed, sport),
            "avg_hr": _num(lap.get("avg_hr")) or rec.get("avg_hr"),
            "max_hr": _num(lap.get("max_hr")) or rec.get("max_hr"),
            "hr_last60": hr_last60,
            "power_w": _num(lap.get("avg_power_w")) or rec.get("power_w"),
            "ascent_m": rec.get("ascent_m"),
            "descent_m": rec.get("descent_m"),
            "garmin_ascent_m": _num(lap.get("ascent_m")),
            "garmin_descent_m": _num(lap.get("descent_m")),
            "temp_c": _num(lap.get("avg_temp_c")) or rec.get("temp_c"),
            cad_key: lap_cadence or rec.get(cad_key),
            "resp_rate": rec.get("resp_rate"),
            "intensity": _text(lap.get("intensity")),
            "wkt_step": int(lap["wkt_step"]) if _num(lap.get("wkt_step")) is not None else None,
            "trigger": _text(lap.get("trigger")),
        }
        rows.append(row)
    total_time = sum(r["time_s"] or 0 for r in rows)
    total_dist = sum(r["dist_m"] or 0 for r in rows)
    total_speed = total_dist / total_time if total_time > 0 and total_dist > 0 else None
    return {
        "activity": activity.as_dict(),
        "sport": sport,
        "cadence_unit": "rpm" if cad_key == "cadence_rpm" else "spm",
        "laps": rows,
        "summary": {
            "n": len(rows),
            "time_s": round(total_time, 1),
            "dist_m": round(total_dist, 1),
            **speed_fields(total_speed, sport),
            "with_workout_steps": sum(1 for r in rows if r["wkt_step"] is not None),
            "manual": sum(1 for r in rows if r["trigger"] == "manual"),
        },
    }
