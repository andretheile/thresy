"""``coach analysis activity`` for sports other than running.

A run keeps the output of :func:`thresy.analysis.activity.summarize` exactly. Other families get
it with additions (:func:`add_sport`):

* every family with a speed (:func:`thresy.sports.display_metric`): the speed as the sport shows
  it in the totals, splits, halves and climbs (``speed_kmh`` for rides, skiing and paddling,
  ``pace_s_per_500m`` for rowing, ``speed_text`` everywhere);
* rides, rowing and paddling: cadence in revolutions or strokes per minute (``cadence_rpm``,
  from ``activity_records.cadence_rpm``) in the totals and splits;
* rides (and every family whose records have power): a ``power`` block with average power,
  normalised power (Garmin's ``norm_power_w``, else Coggan's NP from the records), intensity
  factor and TSS (Garmin's when the summary has them, else from a stored ``ftp_w``), and Pw:HR
  decoupling over the halves of the drift;
* walks and hikes: a ``vertical`` block, ascent and descent per hour of moving time, and the
  vertical speed of each split; no Pa:HR or Pw:HR decoupling, since the terrain sets the pace
  there, not the effort (the heart-rate halves stay).

The split length defaults by sport (:func:`split_length`): 1 km, 5 km for rides, 500 m for
rowing.

Swims (:func:`swim_summary`) have no splits from the records yet: the summary, the count of
lengths (active and rest) and the pace per 100 m over the active lengths.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from thresy.analysis import thresholds as th
from thresy.analysis.data import (
    Activity,
    Conn,
    Selected,
    get_activity,
    resolve_activity,
)
from thresy.analysis.output import speed_fields
from thresy.analysis.session_common import activity_extras, cadence_column, moving_mask
from thresy.sports import RUN, SWIM, WALK, display_metric

DEFAULT_SPLIT_M = 1000.0
SPLIT_M = {"ride": 5000.0, "row": 500.0}
"""Split length by family where it is not :data:`DEFAULT_SPLIT_M` (runs, walks, skiing and
paddling: 1 km)."""
WALK_DECOUPLING_NOTE = "left out for walks and hikes: the terrain sets the pace, not the effort"


def split_length(sport: str | None) -> float:
    """The default split length of ``coach analysis activity`` for a sport family, in metres."""
    return SPLIT_M.get(sport or "", DEFAULT_SPLIT_M)


def select(
    conn: Conn, ref: str | None, last: bool, on_date: str | None, *, runs_only: bool
) -> Selected:
    """Like :func:`thresy.analysis.data.resolve_activity`, but a swim given by id may lack
    per-second data (pool swims are read from the summary and the lengths)."""
    if ref is not None and ref.strip().isdigit():
        activity = get_activity(conn, int(ref))
        if (
            activity is not None
            and not activity.has_records
            and activity_extras(conn, activity.id)["sport"] == SWIM
        ):
            return Selected(activity, "id")
    return resolve_activity(conn, ref, last=last, on_date=on_date, runs_only=runs_only)


def _speed_of(item: dict[str, Any], sport: str) -> dict[str, Any]:
    dist, time_s = item.get("dist_m"), item.get("time_s")
    speed = dist / time_s if dist and time_s and time_s > 0 and dist > 0 else None
    return speed_fields(speed, sport)


def _cadence_between(df: pd.DataFrame, col: str, i: int, j: int) -> float | None:
    rows = df.iloc[i : j + 1]
    moving = moving_mask(rows)
    cad = rows[col].to_numpy(dtype="float64")[moving]
    cad = cad[cad > 0]
    return round(float(cad.mean()), 0) if cad.size else None


def _index(dist: np.ndarray, x: float) -> int:
    return min(int(np.searchsorted(dist, x, side="left")), len(dist) - 1)


def add_sport(
    conn: Conn,
    result: dict[str, Any],
    activity: Activity,
    sport: str,
    extras: dict[str, Any],
    df: pd.DataFrame,
) -> dict[str, Any]:
    """Add the sport's own values to a :func:`thresy.analysis.activity.summarize` result of a
    non-run (see the module docstring). Changes and returns ``result``."""
    from thresy.analysis.compare import pw_hr
    from thresy.analysis.effort import normalized_power

    if sport == RUN:
        return result
    result["sport"] = sport
    has_speed = display_metric(sport) != "time"
    cad_col, cad_key = cadence_column(df, sport)
    dist = df["dist"].to_numpy(dtype="float64") if len(df) else np.zeros(0)
    totals = result.get("totals")
    if totals:
        if has_speed:
            totals.update(_speed_of(totals, sport))
        if cad_key == "cadence_rpm":
            totals.pop("cadence_spm", None)
            totals["cadence_rpm"] = _cadence_between(df, cad_col, 0, len(df) - 1)
    for split in result.get("splits", []):
        if has_speed:
            split.update(_speed_of(split, sport))
        if cad_key == "cadence_rpm" and len(df):
            split.pop("cadence_spm", None)
            i, j = _index(dist, split["start_m"]), _index(dist, split["end_m"])
            split["cadence_rpm"] = _cadence_between(df, cad_col, i, j)
        if sport == WALK and split.get("time_s"):
            split["vertical_m_per_h"] = round(split["ascent_m"] / split["time_s"] * 3600)
    halves = result.get("halves")
    if halves and has_speed:
        for key in ("first", "second"):
            halves[key].update(_speed_of(halves[key], sport))
    if has_speed:
        for climb in result.get("climbs", []):
            climb.update(_speed_of(climb, sport))
    drift = result.get("drift", {})
    if sport == WALK and "drift_bpm" in drift:
        drift["decoupling_pct"] = None
        drift["decoupling_note"] = WALK_DECOUPLING_NOTE
        for key in ("first", "second"):
            drift[key].pop("ef_m_per_beat", None)
    if sport == WALK and totals:
        moving_h = (totals.get("moving_s") or 0) / 3600
        result["vertical"] = {
            "moving_s": totals.get("moving_s"),
            "ascent_m_per_h": round(totals["ascent_m"] / moving_h) if moving_h > 0 else None,
            "descent_m_per_h": round(totals["descent_m"] / moving_h) if moving_h > 0 else None,
        }
    own_np = normalized_power(df) if len(df) else None
    if own_np is not None or extras.get("norm_power_w") is not None:
        avg = activity.avg_power_w or (totals or {}).get("power_w")
        result["power"] = _power_block(conn, activity, sport, extras, df, own_np, avg)
        if "drift_bpm" in drift and sport != WALK:
            drift["pw_hr_pct"] = pw_hr(df)
    return result


def _power_block(
    conn: Conn,
    activity: Activity,
    sport: str,
    extras: dict[str, Any],
    df: pd.DataFrame,
    own_np: float | None,
    avg_power_w: float | None,
) -> dict[str, Any]:
    timer_s = float(df["timer"].iloc[-1]) if len(df) else activity.duration_s
    ftp = th.resolve(conn, "ftp_w", activity.local_date, sport)
    garmin_np, garmin_if, garmin_tss = (
        extras.get("norm_power_w"),
        extras.get("intensity_factor"),
        extras.get("tss"),
    )
    np_w = garmin_np if garmin_np is not None else own_np
    own_if = np_w / ftp.value if ftp is not None and np_w else None
    own_tss = timer_s / 3600 * own_if**2 * 100 if own_if is not None and timer_s else None
    use_garmin = garmin_if is not None or garmin_tss is not None
    return {
        "avg_power_w": avg_power_w,
        "max_power_w": extras.get("max_power_w"),
        "np_w": round(np_w) if np_w is not None else None,
        "np_source": "garmin" if garmin_np is not None else "records",
        "intensity_factor": garmin_if
        if garmin_if is not None
        else (round(own_if, 3) if own_if is not None else None),
        "tss": garmin_tss
        if garmin_tss is not None
        else (round(own_tss, 1) if own_tss is not None else None),
        "if_tss_source": "garmin" if use_garmin else ("ftp" if own_if is not None else None),
        "ftp_w": ftp.value if ftp is not None else None,
        "ftp_source": ftp.source if ftp is not None else None,
        "variability_index": round(np_w / avg_power_w, 2) if np_w and avg_power_w else None,
    }


# Swims -------------------------------------------------------------------------------------------


def swim_summary(conn: Conn, activity: Activity, extras: dict[str, Any]) -> dict[str, Any]:
    """A swim from its summary and its lengths (see the module docstring)."""
    lengths = conn.execute(
        """SELECT count(*) AS total,
                  count(*) FILTER (WHERE length_type = 'active') AS active,
                  count(*) FILTER (WHERE length_type = 'idle') AS idle,
                  sum(duration_s) FILTER (WHERE length_type = 'active') AS active_s,
                  sum(duration_s) FILTER (WHERE length_type = 'idle') AS rest_s,
                  sum(strokes) FILTER (WHERE length_type = 'active') AS strokes
             FROM activity_lengths WHERE activity_id = %s""",
        (activity.id,),
    ).fetchone()
    strokes = conn.execute(
        """SELECT coalesce(stroke, 'unknown') AS stroke, count(*) AS n
             FROM activity_lengths WHERE activity_id = %s AND length_type = 'active'
            GROUP BY 1 ORDER BY 2 DESC, 1""",
        (activity.id,),
    ).fetchall()
    pool = extras.get("pool_length_m")
    active = int(lengths["active"] or 0) if lengths else 0
    active_s = float(lengths["active_s"] or 0) if lengths else 0.0
    pace_basis = None
    speed = None
    if active and pool and active_s > 0:
        speed = active * pool / active_s
        pace_basis = "active lengths"
    else:
        time_s = activity.moving_s or activity.duration_s
        if activity.distance_m and time_s:
            speed = activity.distance_m / time_s
            pace_basis = "summary (distance / moving time)"
    return {
        "activity": activity.as_dict(),
        "sport": SWIM,
        "swim": {
            "distance_m": activity.distance_m,
            "time_s": activity.duration_s,
            "moving_s": activity.moving_s,
            **speed_fields(speed, SWIM),
            "pace_basis": pace_basis,
            "pool_length_m": pool,
            "pool_length_unit": extras.get("pool_length_unit"),
            "lengths": {
                "total": int(lengths["total"] or 0) if lengths else 0,
                "active": active,
                "rest": int(lengths["idle"] or 0) if lengths else 0,
                "active_s": round(active_s, 1),
                "rest_s": round(float(lengths["rest_s"] or 0), 1) if lengths else 0.0,
                "by_stroke": {r["stroke"]: int(r["n"]) for r in strokes},
            },
            "garmin_active_lengths": extras.get("active_lengths"),
            "avg_swolf": extras.get("avg_swolf"),
            "avg_stroke_rate": extras.get("avg_stroke_rate"),
            "avg_strokes_per_length": extras.get("avg_strokes_per_length"),
            "strokes": extras.get("strokes"),
            "avg_hr": activity.avg_hr,
            "max_hr": activity.max_hr,
        },
    }
