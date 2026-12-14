"""Sessions side by side: the same workout or course on different days.

Per session (records loaded one activity at a time):

* **Totals** over the whole activity as every session evaluation aggregates a stretch
  (:meth:`thresy.analysis.session_common.Track.span`): timer time, distance, speed as the sport
  shows it, heart rate, cadence, power, ascent and descent, breathing rate; moving time
  (timer time minus standing), elapsed time and the time stopped.
* **Grade-adjusted pace** from Garmin's summary (``avg_gap_speed_mps``) where it has one.
* **Decoupling** exactly as ``coach analysis activity`` reports it
  (:func:`thresy.analysis.activity.hr_drift`: the first 10 minutes skipped, two halves of equal
  timer time, Pa:HR), plus Pw:HR over the same halves where the records have power.
* **Temperature**: the mean of the records, and Garmin's minimum and maximum.
* **Sensor**: the verdict of :func:`thresy.analysis.sensor.check`, with the average and maximum
  heart rate without the flagged samples.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from thresy.analysis import activity as act
from thresy.analysis import sensor
from thresy.analysis.data import (
    MOVING_SPEED_MPS,
    AnalysisError,
    Conn,
    load_records,
    resolve_activity,
)
from thresy.analysis.output import speed_fields
from thresy.analysis.session_common import Track, activity_extras

MAX_SESSIONS = 8


def pw_hr(df: pd.DataFrame, skip_s: float = act.DRIFT_SKIP_S) -> float | None:
    """Pw:HR decoupling over the halves :func:`thresy.analysis.activity.hr_drift` uses: moving
    samples with heart rate after ``skip_s`` of timer time, split at the timer midpoint; EF =
    mean power / mean heart rate; (EF1 - EF2) / EF1 * 100."""
    if df.empty or "hr" not in df or "power" not in df or df["power"].notna().sum() < 60:
        return None
    moving = (~df["paused"]) & (df["speed"].fillna(0.0) >= MOVING_SPEED_MPS)
    rows = df[(df["timer"] >= skip_s) & moving & df["hr"].notna()]
    if rows.empty or rows["timer"].iloc[-1] - rows["timer"].iloc[0] < act.DRIFT_MIN_S:
        return None
    t0, t1 = float(rows["timer"].iloc[0]), float(rows["timer"].iloc[-1])
    mid = (t0 + t1) / 2
    efs = []
    for part in (rows[rows["timer"] <= mid], rows[rows["timer"] >= mid]):
        power = part["power"].mean()
        hr = part["hr"].mean()
        if not np.isfinite(power) or not hr or power <= 0:
            return None
        efs.append(float(power) / float(hr))
    return round((efs[0] - efs[1]) / efs[0] * 100, 1)


def session_row(conn: Conn, ref: str) -> dict[str, Any]:
    """Everything compared about one session."""
    activity = resolve_activity(conn, ref).activity
    extras = activity_extras(conn, activity.id)
    sport = extras["sport"]
    df = load_records(conn, activity.id)
    if df.empty:
        raise AnalysisError(f"activity {activity.id} has no per-second data")
    track = Track(df, activity, sport)
    totals = track.span(0, track.n - 1)
    standing = float(df["still_s"].sum())
    drift = act.hr_drift(df)
    check = sensor.check(df, activity)
    gap = extras.get("avg_gap_speed_mps")
    gap_fields = speed_fields(gap, sport) if gap else {}
    return {
        "activity_id": activity.id,
        "local_date": activity.local_date,
        "start_local": activity.start_local,
        "name": activity.name,
        "type": activity.type,
        "sport": sport,
        "cadence_unit": "rpm" if track.cad_key == "cadence_rpm" else "spm",
        "totals": {
            **{k: v for k, v in totals.items() if k not in ("t_start", "t_end", "end_local")},
            "moving_s": round(totals["time_s"] - standing, 1),
            "garmin_elev_gain_m": activity.elev_gain_m,
        },
        "gap": {"speed_mps": gap, **gap_fields} if gap else None,
        "decoupling": {
            "drift_bpm": drift.get("drift_bpm"),
            "pa_hr_pct": drift.get("decoupling_pct"),
            "pw_hr_pct": pw_hr(df),
            "note": drift.get("note"),
        },
        "temperature": {
            "avg_c": totals["temp_c"],
            "min_c": extras.get("min_temp_c"),
            "max_c": extras.get("max_temp_c"),
        },
        "sensor": {
            "verdict": check["verdict"],
            "flagged_s": check["flagged_s"],
            "avg_hr_clean": check["avg_hr_clean"],
            "max_hr_clean": check["max_hr_clean"],
        },
    }


def compare(conn: Conn, refs: list[str]) -> dict[str, Any]:
    """The sessions in the order given (at least two, at most :data:`MAX_SESSIONS`)."""
    if len(refs) < 2:
        raise AnalysisError("give at least two activities to compare")
    if len(refs) > MAX_SESSIONS:
        raise AnalysisError(f"at most {MAX_SESSIONS} activities at once")
    sessions = [session_row(conn, ref) for ref in refs]
    sports = sorted({s["sport"] for s in sessions})
    return {"sessions": sessions, "sports": sports, "mixed_sports": len(sports) > 1}
