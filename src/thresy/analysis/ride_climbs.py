"""The climbs of one ride: VAM, power, W/kg and heart rate per climb.

Climbs are found as ``coach analysis activity`` finds them (:func:`thresy.analysis.activity.climbs`:
the smoothed altitude cut at its turning points, at least ``min_gain_m`` of net gain at an
average grade of at least 2 %). Per climb:

* distance, gain, average grade, timer time and speed in km/h;
* **VAM** (velocità ascensionale media, the climbing rate Michele Ferrari made common among
  cyclists): gain / timer time in metres per hour;
* average power over the climb's moving samples (zeros of coasting included, missing samples
  left out; none when fewer than half of them have power), W/kg with the weight in force on the
  ride's day, and the share of the FTP in force when one is stored;
* average and maximum heart rate, and the average cadence while pedalling (rpm above 0).

Without altitude there are no climbs; without power the climbs keep VAM and heart rate.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from thresy.analysis import fmt
from thresy.analysis.activity import CLIMB_MIN_GAIN_M, Profile, climbs
from thresy.analysis.data import Activity
from thresy.analysis.output import speed_fields
from thresy.analysis.ride_common import ftp_on, weight_on, weight_text
from thresy.analysis.session_common import moving_mask
from thresy.sports import RIDE

MIN_POWER_SHARE = 0.5
"""A climb's average power needs power in at least this share of its moving samples."""


def _power_covered(rows: pd.DataFrame) -> bool:
    moving = moving_mask(rows)
    if not moving.any():
        return False
    return float(rows["power"].notna().to_numpy()[moving].mean()) >= MIN_POWER_SHARE


def _cadence(rows: pd.DataFrame) -> float | None:
    if "cad_rpm" not in rows:
        return None
    cad = rows["cad_rpm"].to_numpy(dtype="float64")[moving_mask(rows)]
    cad = cad[cad > 0]
    return round(float(cad.mean())) if cad.size else None


def ride_climbs(
    conn: Any, activity: Activity, df: pd.DataFrame, *, min_gain_m: float = CLIMB_MIN_GAIN_M
) -> dict[str, Any]:
    """``coach analysis ride-climbs``: the climbs of one ride (module docstring)."""
    weight = weight_on(conn, activity.local_date)
    ftp = ftp_on(conn, activity.local_date)
    has_power = "power" in df and bool(df["power"].notna().any())
    result: dict[str, Any] = {
        "activity": activity.as_dict(),
        "sport": activity.sport,
        "min_gain_m": min_gain_m,
        "weight": weight,
        "ftp": ftp,
        "has_power": has_power,
        "climbs": [],
    }
    notes = []
    if df.empty or "alt" not in df or df["alt"].notna().sum() < 2:
        result["note"] = "no altitude in the records: no climbs"
        return result
    if not has_power:
        notes.append("no power in the records: VAM and heart rate only")
    profile = Profile(df)
    for c in climbs(df, min_gain_m=min_gain_m, profile=profile):
        i = int(np.searchsorted(profile.t, c["t_start"], side="left"))
        j = int(np.searchsorted(profile.t, c["t_end"], side="left"))
        rows = df.iloc[i : j + 1]
        power = c["power_w"] if has_power and _power_covered(rows) else None
        speed = c["dist_m"] / c["time_s"] if c["time_s"] else None
        result["climbs"].append(
            {
                "n": c["n"],
                "start_km": c["start_km"],
                "end_km": c["end_km"],
                "dist_m": c["dist_m"],
                "gain_m": c["gain_m"],
                "grade_pct": c["grade_pct"],
                "alt_from_m": c["alt_from_m"],
                "alt_to_m": c["alt_to_m"],
                "time_s": c["time_s"],
                **speed_fields(speed, RIDE),
                "vam_m_per_h": c["vam_m_per_h"],
                "avg_power_w": power,
                "w_per_kg": round(power / weight["weight_kg"], 2) if power and weight else None,
                "ftp_pct": round(power / ftp["ftp_w"] * 100) if power and ftp else None,
                "avg_hr": c["avg_hr"],
                "max_hr": c["max_hr"],
                "cadence_rpm": _cadence(rows),
                "start_local": activity.local(df["ts"].iloc[i]) if "ts" in df else None,
            }
        )
    if not result["climbs"]:
        notes.append(f"no climb of {min_gain_m:g} m or more at 2 % or steeper")
    if notes:
        result["note"] = "; ".join(notes)
    return result


def format_text(result: dict[str, Any], header: str) -> str:
    lines = [header]
    if result["climbs"]:
        lines.append(weight_text(result["weight"]))
        ftp = result["ftp"]
        if ftp:
            lines[-1] += f"; FTP {ftp['ftp_w']:.0f} W ({ftp['source']})"
        lines.append(
            fmt.table(
                [
                    {
                        "n": c["n"],
                        "at": f"{c['start_km']:.1f}",
                        "len": fmt.km(c["dist_m"], 1),
                        "gain": fmt.num(c["gain_m"]),
                        "grade": f"{c['grade_pct']:.1f}%",
                        "time": fmt.duration(c["time_s"]),
                        "kmh": fmt.num(c.get("speed_kmh"), 1),
                        "vam": fmt.num(c["vam_m_per_h"]),
                        "power": fmt.num(c["avg_power_w"]),
                        "kg": fmt.num(c["w_per_kg"], 1),
                        "ftp": f"{c['ftp_pct']}%" if c["ftp_pct"] is not None else "-",
                        "hr": fmt.num(c["avg_hr"]),
                        "max": fmt.num(c["max_hr"]),
                        "rpm": fmt.num(c["cadence_rpm"]),
                    }
                    for c in result["climbs"]
                ],
                [
                    ("n", "#"),
                    ("at", "from km"),
                    ("len", "km"),
                    ("gain", "gain m"),
                    ("grade", "grade"),
                    ("time", "time"),
                    ("kmh", "km/h"),
                    ("vam", "VAM m/h"),
                    ("power", "W"),
                    ("kg", "W/kg"),
                    ("ftp", "FTP"),
                    ("hr", "HR"),
                    ("max", "max HR"),
                    ("rpm", "rpm"),
                ],
            )
        )
    if result.get("note"):
        lines.append(result["note"])
    return "\n".join(lines)
