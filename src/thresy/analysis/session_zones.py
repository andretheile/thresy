"""Time in zones: of one activity, or summed over a period.

**One activity** (:func:`activity_zones`). The zones in force on the activity's date for its
sport (:func:`thresy.analysis.zones.zones_in_force`, with the thresholds and sources they rest
on) and the time in each (:func:`thresy.analysis.zones.time_in_zones`). Every sample stands for
the timer time to the next sample (a paused gap after it counts nothing):

* heart-rate zones for every activity with heart rate;
* power zones where the records have power and an FTP is stored (zeros, such as coasting,
  count in Z1);
* pace zones for runs and walks with a stored threshold pace, from the per-second speed;
  standing samples (below 0.5 m/s) count as missing.

**A period** (:func:`period_zones`). By default the cheap route: Garmin's own time in zones
from the activity summaries (``hrTimeInZone_<n>`` and ``powerTimeInZone_<n>`` in
``activities.raw``), summed in SQL. Those are Garmin's zones, set on the watch or in Garmin
Connect, not the athlete's thresholds here. With ``own=True`` the own zones are computed
activity by activity (the zones in force on each activity's date), for the newest ``limit``
activities with per-second data in the period, one at a time.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd

from thresy.analysis import zones as zn
from thresy.analysis.data import Activity, Conn, find_activities, load_records
from thresy.analysis.session_common import sample_durations
from thresy.sports import SPORTS

OWN_LIMIT = 20
"""Default number of activities for the own zones over a period."""
GARMIN_KEYS = {"hr": "hrTimeInZone_", "power": "powerTimeInZone_"}


def _values(series: np.ndarray) -> list[float | None]:
    return [None if np.isnan(x) else float(x) for x in series]


def _kind(zone_set: zn.ZoneSet, values: np.ndarray, durations: np.ndarray) -> dict[str, Any]:
    result = zn.time_in_zones(zone_set, _values(values), durations.tolist())
    return {
        **result,
        "basis": [t.as_dict() for t in zone_set.basis],
        "text": zn.zones_text(zone_set),
    }


def activity_zones(
    conn: Conn,
    activity: Activity,
    sport: str,
    df: pd.DataFrame,
    *,
    hr_model: str | None = None,
) -> dict[str, Any]:
    """Time in heart-rate, power and pace zones of one activity (see the module docstring)."""
    force = zn.zones_in_force(conn, sport, activity.local_date, hr_model=hr_model)
    durations = sample_durations(df)
    missing = dict(force.missing)
    out: dict[str, Any] = {
        "activity": activity.as_dict(),
        "sport": sport,
        "day": activity.local_date,
        "timer_s": round(float(durations.sum()), 1),
        "hr": None,
        "power": None,
        "pace": None,
    }

    def column(name: str) -> np.ndarray:
        return df[name].to_numpy(dtype="float64") if name in df else np.full(len(df), np.nan)

    hr = column("hr")
    if force.hr is not None:
        if np.isnan(hr).all():
            missing["hr"] = "no heart rate in the records"
        else:
            out["hr"] = _kind(force.hr, hr, durations)
    power = column("power")
    if force.power is not None:
        if np.isnan(power).all():
            missing["power"] = "no power in the records"
        else:
            out["power"] = _kind(force.power, power, durations)
    elif "power" in missing and np.isnan(power).all():
        missing["power"] = "no power in the records"
    if force.pace is not None:
        speed = column("speed")
        still = df["still"].to_numpy(dtype=bool) if len(df) else np.zeros(0, dtype=bool)
        with np.errstate(divide="ignore", invalid="ignore"):
            pace = np.where(still | ~(speed > 0), np.nan, 1000.0 / speed)
        if np.isnan(pace).all():
            missing["pace"] = "no speed in the records"
        else:
            out["pace"] = _kind(force.pace, pace, durations)
    out["missing"] = missing
    return out


# A period ----------------------------------------------------------------------------------------


def _sports_filter(sport: str | None) -> list[str] | None:
    if sport is None or sport == "all":
        return None
    items = [s.strip().lower() for s in sport.split(",") if s.strip()]
    unknown = [s for s in items if s not in SPORTS]
    if unknown:
        raise ValueError(f"unknown sport {', '.join(unknown)}; use {', '.join(SPORTS)} or all")
    return items


def garmin_period(conn: Conn, start: date, end: date, sports: list[str] | None) -> dict[str, Any]:
    """Garmin's time in its own zones, summed over the activities of the period (SQL)."""
    params: dict[str, Any] = {"start": start, "end": end, "sports": sports}
    where = "a.local_date BETWEEN %(start)s AND %(end)s"
    if sports:
        where += " AND a.sport = ANY(%(sports)s)"
    total = conn.execute(f"SELECT count(*) AS n FROM activities a WHERE {where}", params).fetchone()
    rows = conn.execute(
        f"""SELECT k.key, sum((k.value)::text::float) AS seconds, count(DISTINCT a.id) AS n
              FROM activities a, jsonb_each(a.raw) k
             WHERE {where}
               AND jsonb_typeof(a.raw) = 'object'
               AND (k.key LIKE 'hrTimeInZone\\_%%' OR k.key LIKE 'powerTimeInZone\\_%%')
               AND jsonb_typeof(k.value) = 'number'
             GROUP BY k.key""",
        params,
    ).fetchall()
    out: dict[str, Any] = {"activities": int(total["n"]) if total else 0}
    for kind, prefix in GARMIN_KEYS.items():
        found = {}
        n = 0
        for r in rows:
            suffix = r["key"].removeprefix(prefix)
            if r["key"].startswith(prefix) and suffix.isdigit():
                found[int(suffix)] = float(r["seconds"] or 0)
                n = max(n, int(r["n"]))
        if not found:
            out[kind] = None
            continue
        total_s = sum(found.values())
        out[kind] = {
            "kind": kind,
            "source": "garmin",
            "activities": n,
            "zones": [
                {
                    "zone": z,
                    "name": f"Z{z}",
                    "time_s": round(found[z], 1),
                    "share": round(found[z] / total_s, 3) if total_s else None,
                }
                for z in sorted(found)
            ],
            "total_s": round(total_s, 1),
        }
    return out


def own_period(
    conn: Conn,
    start: date,
    end: date,
    sports: list[str] | None,
    *,
    limit: int = OWN_LIMIT,
    hr_model: str | None = None,
) -> dict[str, Any]:
    """Own zones summed over the newest ``limit`` activities with per-second data, computed one
    activity at a time with the zones in force on each one's date."""
    found = find_activities(
        conn, since=start, until=end, runs_only=False, with_records=True, limit=None
    )
    ids = [a.id for a in found]
    sport_of = {
        r["id"]: r["sport"]
        for r in conn.execute("SELECT id, sport FROM activities WHERE id = ANY(%s)", (ids,))
    }
    if sports:
        found = [a for a in found if sport_of.get(a.id) in sports]
    considered = len(found)
    found = found[:limit]
    sums: dict[str, dict[int, float]] = {"hr": {}, "power": {}, "pace": {}}
    zone_sets: dict[str, dict[str, int]] = {"hr": {}, "power": {}, "pace": {}}
    per_activity = []
    for activity in found:
        df = load_records(conn, activity.id, ["dist", "speed", "hr", "power"])
        result = activity_zones(conn, activity, sport_of[activity.id], df, hr_model=hr_model)
        del df
        row: dict[str, Any] = {
            "id": activity.id,
            "local_date": activity.local_date,
            "sport": sport_of[activity.id],
        }
        for kind in sums:
            item = result.get(kind)
            if not item:
                continue
            for z in item["zones"]:
                sums[kind][z["zone"]] = sums[kind].get(z["zone"], 0.0) + z["time_s"]
            zone_sets[kind][item["text"]] = zone_sets[kind].get(item["text"], 0) + 1
            row[f"{kind}_zones_s"] = [z["time_s"] for z in item["zones"]]
        per_activity.append(row)
    out: dict[str, Any] = {
        "activities": len(found),
        "considered": considered,
        "limit": limit,
        "per_activity": per_activity,
    }
    for kind, per_zone in sums.items():
        if not per_zone:
            out[kind] = None
            continue
        total_s = sum(per_zone.values())
        out[kind] = {
            "kind": kind,
            "source": "own",
            "activities": sum(zone_sets[kind].values()),
            "zones": [
                {
                    "zone": z,
                    "name": f"Z{z}",
                    "time_s": round(per_zone[z], 1),
                    "share": round(per_zone[z] / total_s, 3) if total_s else None,
                }
                for z in sorted(per_zone)
            ],
            "total_s": round(total_s, 1),
            "zone_sets": [{"text": t, "activities": n} for t, n in zone_sets[kind].items()],
        }
    return out


def period_zones(
    conn: Conn,
    *,
    days: int,
    end: date,
    sport: str | None = "run",
    own: bool = False,
    limit: int = OWN_LIMIT,
    hr_model: str | None = None,
) -> dict[str, Any]:
    """Time in zones over the ``days`` days up to ``end`` (see the module docstring)."""
    if days < 1:
        raise ValueError("--days must be at least 1")
    start = end - timedelta(days=days - 1)
    sports = _sports_filter(sport)
    body = (
        own_period(conn, start, end, sports, limit=limit, hr_model=hr_model)
        if own
        else garmin_period(conn, start, end, sports)
    )
    return {
        "period": {"start": start, "end": end, "days": days},
        "sport": sport or "all",
        "source": "own" if own else "garmin",
        **body,
    }
