"""Comparable sessions of one activity, and its rank among them.

**Candidates** (one SQL query on ``activities``, no records): the same sport family, a distance
within ``dist_tol`` (default :data:`DIST_TOL`, ±15 %) of the activity's, and an ascent per km
(Garmin's elevation gain / distance) within ``gain_tol`` (default :data:`GAIN_TOL`, ±30 %) of
the activity's, but never narrower than ±:data:`GAIN_TOL_MIN_M_PER_KM` m/km (on flat courses
30 % of a few metres per km is less than a barometer's noise). An activity without an elevation
gain is matched on distance alone. ``since`` limits the dates.

**Same route** (``same_route``): of the candidates with per-second data only those on the same
course, as ``coach analysis route find`` decides it (at least :data:`ROUTE_MIN_COVERAGE` of the
activity's track, sampled every 5 s, within about 40 m of the candidate's). This reads the
positions of the candidates only, one at a time.

**Rank** (:func:`thresy.analysis.own_history.own_history` over all candidates):

* by pace (speed for rides): grade-adjusted (``avg_gap_speed_mps``, Garmin's summary) when the
  activity has it, then among the candidates that have it too; otherwise the average speed
  (``avg_speed_mps``, else distance / moving time);
* by average heart rate (rank 1 = the lowest);
* by efficiency, metres per heartbeat (speed in m/min / average heart rate; rank 1 = the
  highest).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from thresy.analysis.data import Activity, Conn
from thresy.analysis.output import speed_fields
from thresy.analysis.own_history import own_history
from thresy.sports import display_metric

DIST_TOL = 0.15
GAIN_TOL = 0.30
GAIN_TOL_MIN_M_PER_KM = 2.0
ROUTE_MIN_COVERAGE = 0.8
LIMIT = 10

_SQL = """
SELECT a.id, a.local_date, a.start_local, a.name, a.type, a.distance_m, a.elev_gain_m,
       a.elev_gain_m / nullif(a.distance_m / 1000, 0) AS ascent_m_per_km,
       coalesce(a.moving_s, a.duration_s) AS time_s, a.avg_hr, a.avg_power_w,
       coalesce(a.avg_speed_mps,
                a.distance_m / nullif(coalesce(a.moving_s, a.duration_s), 0)) AS speed_mps,
       a.avg_gap_speed_mps AS gap_speed_mps, a.training_load, a.has_records
  FROM activities a
 WHERE a.sport = %(sport)s AND a.id <> %(id)s
   AND a.distance_m BETWEEN %(dist_lo)s AND %(dist_hi)s
   AND (%(gain)s::float IS NULL
        OR (a.elev_gain_m IS NOT NULL AND a.distance_m > 0
            AND abs(a.elev_gain_m / (a.distance_m / 1000) - %(gain)s::float) <= %(gain_tol)s))
   AND (%(since)s::date IS NULL OR a.local_date >= %(since)s::date)
 ORDER BY a.start_utc DESC NULLS LAST, a.id
"""


def _speed(row: dict[str, Any], use_gap: bool) -> float | None:
    value = row["gap_speed_mps"] if use_gap else row["speed_mps"]
    return float(value) if value and value > 0 else None


def _display(speed: float | None, sport: str) -> tuple[str, float | None]:
    fields = speed_fields(speed, sport)
    key = next((k for k in fields if k != "speed_text"), "speed_kmh")
    return key, fields.get(key)


def _row(r: dict[str, Any], sport: str) -> dict[str, Any]:
    speed = _speed(r, False)
    gap = _speed(r, True)
    hr = float(r["avg_hr"]) if r["avg_hr"] else None
    return {
        "id": r["id"],
        "local_date": r["local_date"],
        "name": r["name"],
        "type": r["type"],
        "distance_km": round(r["distance_m"] / 1000, 2) if r["distance_m"] else None,
        "elev_gain_m": r["elev_gain_m"],
        "ascent_m_per_km": round(r["ascent_m_per_km"], 1) if r["ascent_m_per_km"] else None,
        "time_s": r["time_s"],
        **speed_fields(speed, sport),
        "gap": speed_fields(gap, sport) if gap else None,
        "avg_hr": hr,
        "ef_m_per_beat": round(speed * 60 / hr, 3) if speed and hr else None,
        "avg_power_w": r["avg_power_w"],
        "training_load": r["training_load"],
        "has_records": r["has_records"],
    }


def _same_route(conn: Conn, ref: Activity, ids: list[int]) -> dict[int, float]:
    """Coverage of the reference track by each candidate, for those on the same course."""
    from thresy.analysis import route

    box = conn.execute(
        "SELECT min(lat) AS lat0, min(lon) AS lon0 FROM activity_records WHERE activity_id = %s",
        (ref.id,),
    ).fetchone()
    if box is None or box["lat0"] is None:
        raise ValueError("the activity has no GPS positions; --same-route needs them")
    origin = (float(box["lat0"]), float(box["lon0"]))
    ref_xy = route._sample_xy(conn, ref.id, origin)
    found = {}
    for activity_id in ids:
        xy = route._sample_xy(conn, activity_id, origin)
        if len(xy) == 0:
            continue
        coverage = route._covered(ref_xy, route._cells(xy, route.COVER_CELL_M), route.COVER_CELL_M)
        if coverage >= ROUTE_MIN_COVERAGE:
            found[activity_id] = round(coverage, 2)
    return found


def similar(
    conn: Conn,
    activity: Activity,
    *,
    limit: int = LIMIT,
    dist_tol: float = DIST_TOL,
    gain_tol: float = GAIN_TOL,
    same_route: bool = False,
    since: date | None = None,
) -> dict[str, Any]:
    """Comparable sessions and the activity's rank among them (see the module docstring)."""
    ref = conn.execute(
        """SELECT id, sport, distance_m, elev_gain_m, start_local, local_date, name, type,
                  elev_gain_m / nullif(distance_m / 1000, 0) AS ascent_m_per_km,
                  coalesce(moving_s, duration_s) AS time_s, avg_hr, avg_power_w,
                  coalesce(avg_speed_mps,
                           distance_m / nullif(coalesce(moving_s, duration_s), 0)) AS speed_mps,
                  avg_gap_speed_mps AS gap_speed_mps, training_load, has_records
             FROM activities WHERE id = %s""",
        (activity.id,),
    ).fetchone()
    assert ref is not None
    sport = ref["sport"]
    if not ref["distance_m"] or ref["distance_m"] <= 0:
        raise ValueError(f"activity {activity.id} has no distance to compare by")
    gain = ref["ascent_m_per_km"]
    gain_window = max(abs(gain) * gain_tol, GAIN_TOL_MIN_M_PER_KM) if gain is not None else None
    rows = conn.execute(
        _SQL,
        {
            "sport": sport,
            "id": activity.id,
            "dist_lo": ref["distance_m"] * (1 - dist_tol),
            "dist_hi": ref["distance_m"] * (1 + dist_tol),
            "gain": gain,
            "gain_tol": gain_window,
            "since": since,
        },
    ).fetchall()
    coverage: dict[int, float] = {}
    if same_route:
        coverage = _same_route(conn, activity, [r["id"] for r in rows if r["has_records"]])
        rows = [r for r in rows if r["id"] in coverage]
    this = _row(ref, sport)
    use_gap = _speed(ref, True) is not None and display_metric(sport) == "pace_per_km"
    speed_key, value = _display(_speed(ref, use_gap), sport)
    series = [_display(_speed(r, use_gap), sport)[1] for r in rows]
    better = "higher" if speed_key == "speed_kmh" else "lower"
    candidates = [_row(r, sport) for r in rows]
    for c in candidates:
        if c["id"] in coverage:
            c["coverage"] = coverage[c["id"]]
    return {
        "activity": activity.as_dict(),
        "sport": sport,
        "this": this,
        "filters": {
            "distance_km": [
                round(ref["distance_m"] * (1 - dist_tol) / 1000, 2),
                round(ref["distance_m"] * (1 + dist_tol) / 1000, 2),
            ],
            "dist_tol": dist_tol,
            "ascent_m_per_km": [round(gain - gain_window, 1), round(gain + gain_window, 1)]
            if gain is not None and gain_window is not None
            else None,
            "gain_tol": gain_tol,
            "same_route": same_route,
            "since": since,
        },
        "count": len(candidates),
        "pace_basis": "grade_adjusted" if use_gap else "average",
        "own_history": {
            speed_key: own_history(value, series, better=better, digits=1),
            "avg_hr": own_history(
                this["avg_hr"], [c["avg_hr"] for c in candidates], better="lower", digits=1
            ),
            "ef_m_per_beat": own_history(
                this["ef_m_per_beat"],
                [c["ef_m_per_beat"] for c in candidates],
                better="higher",
                digits=3,
            ),
        },
        "similar": candidates[:limit],
    }
