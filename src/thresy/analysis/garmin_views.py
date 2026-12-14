"""Readers of Garmin's own numbers: the typed views of migration 0012 (docs/garmin-views.md).

Every function reads one view and returns plain dicts (None or empty when nothing is stored),
so evaluations can show Garmin's estimates next to thresy's own without knowing the payloads.
Garmin's numbers are estimates by Garmin's own models; the evaluations say so wherever they
show one, and never mix them into thresy's own fits.

* :func:`readiness`, :func:`readiness_scores`: training readiness per calendar day.
* :func:`status_on`, :func:`status_series`: training status, acute and chronic load, load
  balance.
* :func:`predictions_on`, :func:`prediction_for`: race predictions (5 km, 10 km, half,
  marathon).
* :func:`vo2max_on`, :func:`by_month`: VO2max, endurance and hill score.
* :func:`thresholds`: lactate threshold and FTP with their dates.
* :func:`weather_temps`: the air temperature of activities.
* :func:`body_weight`: the nearest weigh-in to a day, for W/kg.

Standard library only.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

PREDICTION_DISTANCES_M: dict[str, float] = {
    "time_5k_s": 5000.0,
    "time_10k_s": 10000.0,
    "time_half_s": 21097.5,
    "time_marathon_s": 42195.0,
}
"""The race distances Garmin predicts (columns of ``garmin_race_predictions``)."""
PREDICTION_TOLERANCE = 0.005
"""A distance is one of Garmin's when it lies within 0.5 % of it."""
WEIGHT_MAX_DAYS = 30
""":func:`body_weight` looks this many days before and after the day."""
AIR_TEMP_RANGE_C = (-50.0, 60.0)
"""Air temperatures outside this range are taken as errors (:func:`weather_temps`)."""
VO2MAX_COLUMNS = {"run": "run_vo2max_precise", "ride": "ride_vo2max_precise"}
VO2MAX_ROUNDED = {"run": "run_vo2max", "ride": "ride_vo2max"}


def _row(conn: Any, sql: str, params: tuple) -> dict[str, Any] | None:
    found = conn.execute(sql, params).fetchone()
    return dict(found) if found else None


# Readiness -------------------------------------------------------------------------------------


def readiness(conn: Any, day: date) -> dict[str, Any] | None:
    """Garmin's training readiness of ``day`` (the wake-up calculation), or None."""
    return _row(conn, "SELECT * FROM garmin_training_readiness WHERE calendar_date = %s", (day,))


def readiness_scores(conn: Any, first: date, last: date) -> dict[date, int]:
    """Day -> Garmin's readiness score, ``first`` to ``last``."""
    rows = conn.execute(
        "SELECT calendar_date, score FROM garmin_training_readiness"
        " WHERE calendar_date BETWEEN %s AND %s AND score IS NOT NULL",
        (first, last),
    ).fetchall()
    return {r["calendar_date"]: r["score"] for r in rows}


# Training status -------------------------------------------------------------------------------


def status_on(conn: Any, day: date, column: str = "status_code") -> dict[str, Any] | None:
    """The newest ``garmin_training_status`` row on or before ``day`` with ``column`` set."""
    if column not in STATUS_COLUMNS:
        raise ValueError(f"unknown column {column!r}")
    return _row(
        conn,
        f"SELECT * FROM garmin_training_status WHERE calendar_date <= %s AND {column} IS NOT NULL"
        " ORDER BY calendar_date DESC LIMIT 1",
        (day,),
    )


STATUS_COLUMNS = frozenset({"status_code", "acwr", "load_aerobic_low", "fitness_trend"})


def status_series(conn: Any, first: date, last: date) -> list[dict[str, Any]]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM garmin_training_status WHERE calendar_date BETWEEN %s AND %s"
            " ORDER BY calendar_date",
            (first, last),
        ).fetchall()
    ]


# Race predictions ------------------------------------------------------------------------------


def predictions_on(conn: Any, day: date) -> dict[str, Any] | None:
    """The newest race predictions on or before ``day``."""
    return _row(
        conn,
        "SELECT * FROM garmin_race_predictions WHERE calendar_date <= %s"
        " ORDER BY calendar_date DESC LIMIT 1",
        (day,),
    )


def prediction_column(distance_m: float) -> str | None:
    """The view column for ``distance_m`` when it is one of Garmin's distances, else None."""
    for column, metres in PREDICTION_DISTANCES_M.items():
        if abs(distance_m / metres - 1) <= PREDICTION_TOLERANCE:
            return column
    return None


def prediction_for(conn: Any, distance_m: float, before: date) -> dict[str, Any] | None:
    """Garmin's newest prediction for ``distance_m`` dated before ``before``:
    ``{"date", "time_s", "distance_m"}``, or None (not one of Garmin's distances, or none
    stored)."""
    column = prediction_column(distance_m)
    if column is None:
        return None
    found = _row(
        conn,
        f"SELECT calendar_date, {column} AS t FROM garmin_race_predictions"
        f" WHERE calendar_date < %s AND {column} > 0 ORDER BY calendar_date DESC LIMIT 1",
        (before,),
    )
    if found is None:
        return None
    return {
        "date": found["calendar_date"],
        "time_s": round(float(found["t"]), 1),
        "distance_m": PREDICTION_DISTANCES_M[column],
    }


# VO2max and scores -----------------------------------------------------------------------------


def vo2max_on(conn: Any, day: date, sport: str) -> dict[str, Any] | None:
    """Garmin's newest VO2max of ``sport`` (run or ride) on or before ``day``:
    ``{"date", "vo2max"}`` (the precise value, else the rounded one)."""
    if sport not in VO2MAX_COLUMNS:
        return None
    value = f"coalesce({VO2MAX_COLUMNS[sport]}, {VO2MAX_ROUNDED[sport]})"
    found = _row(
        conn,
        f"SELECT calendar_date, {value} AS v FROM garmin_vo2max"
        f" WHERE calendar_date <= %s AND {value} IS NOT NULL"
        " ORDER BY calendar_date DESC LIMIT 1",
        (day,),
    )
    if found is None:
        return None
    return {"date": found["calendar_date"], "vo2max": round(float(found["v"]), 1)}


def by_month(conn: Any, sport: str, since: date, until: date) -> dict[str, dict[str, Any]]:
    """Month (``YYYY-MM``) -> the newest of the month of Garmin's VO2max of ``sport``
    (``vo2max_precise``), endurance score and hill score (runs only), each with its date."""
    out: dict[str, dict[str, Any]] = {}
    if sport in VO2MAX_COLUMNS:
        value = f"coalesce({VO2MAX_COLUMNS[sport]}, {VO2MAX_ROUNDED[sport]})"
        rows = conn.execute(
            f"""SELECT DISTINCT ON (to_char(calendar_date, 'YYYY-MM'))
                       to_char(calendar_date, 'YYYY-MM') AS month, calendar_date, {value} AS v
                  FROM garmin_vo2max
                 WHERE calendar_date BETWEEN %s AND %s AND {value} IS NOT NULL
                 ORDER BY to_char(calendar_date, 'YYYY-MM'), calendar_date DESC""",
            (since, until),
        ).fetchall()
        for r in rows:
            out.setdefault(r["month"], {})["vo2max_precise"] = round(float(r["v"]), 1)
    columns = ["endurance_score"] + (["hill_score"] if sport == "run" else [])
    for column in columns:
        rows = conn.execute(
            f"""SELECT DISTINCT ON (to_char(calendar_date, 'YYYY-MM'))
                       to_char(calendar_date, 'YYYY-MM') AS month, {column} AS v
                  FROM garmin_scores
                 WHERE calendar_date BETWEEN %s AND %s AND {column} IS NOT NULL
                 ORDER BY to_char(calendar_date, 'YYYY-MM'), calendar_date DESC""",
            (since, until),
        ).fetchall()
        for r in rows:
            out.setdefault(r["month"], {})[column] = r["v"]
    return out


def scores_on(conn: Any, day: date) -> dict[str, Any]:
    """The newest endurance score and hill score on or before ``day``, each with its date."""
    out: dict[str, Any] = {}
    for column in ("endurance_score", "hill_score"):
        found = _row(
            conn,
            f"SELECT calendar_date, {column} AS v FROM garmin_scores"
            f" WHERE calendar_date <= %s AND {column} IS NOT NULL"
            " ORDER BY calendar_date DESC LIMIT 1",
            (day,),
        )
        out[column] = {"date": found["calendar_date"], "value": found["v"]} if found else None
    return out


# Thresholds ------------------------------------------------------------------------------------


def thresholds(conn: Any, day: date) -> dict[str, Any]:
    """Garmin's lactate threshold heart rate and speed, running and cycling FTP: the newest of
    each dated on or before ``day``, ``{"date", "value"}`` or None."""
    out: dict[str, Any] = {}
    for key, column in (
        ("lt_hr_bpm", "lt_hr_bpm"),
        ("lt_speed_mps", "lt_speed_mps"),
        ("run_ftp_w", "run_ftp_w"),
        ("ride_ftp_w", "ride_ftp_w"),
    ):
        found = _row(
            conn,
            f"SELECT calendar_date, {column} AS v FROM garmin_thresholds"
            f" WHERE calendar_date <= %s AND {column} > 0 ORDER BY calendar_date DESC LIMIT 1",
            (day,),
        )
        out[key] = {"date": found["calendar_date"], "value": float(found["v"])} if found else None
    return out


# Weather ---------------------------------------------------------------------------------------


def weather_temps(conn: Any, activity_ids: list[int]) -> dict[int, float]:
    """Activity id -> the air temperature of Garmin's activity weather in °C (activities
    without one, or with an implausible one, are left out)."""
    if not activity_ids:
        return {}
    lo, hi = AIR_TEMP_RANGE_C
    rows = conn.execute(
        "SELECT activity_id, temp_c FROM garmin_weather"
        " WHERE activity_id = ANY(%s) AND temp_c BETWEEN %s AND %s",
        (list(activity_ids), lo, hi),
    ).fetchall()
    return {int(r["activity_id"]): float(r["temp_c"]) for r in rows}


# Body weight -----------------------------------------------------------------------------------


def body_weight(conn: Any, day: date, *, max_days: int = WEIGHT_MAX_DAYS) -> dict[str, Any] | None:
    """The weigh-in nearest to ``day`` within ``max_days`` days before or after it, for W/kg:
    ``{"date", "weight_kg", "days_away"}`` (``days_away`` negative before the day), or None.

    Of two weigh-ins equally far away the earlier counts (it was known on the day). From the
    ``body_weight`` view (Garmin's weigh-ins, the last of each day)."""
    found = _row(
        conn,
        "SELECT calendar_date, weight_kg FROM body_weight"
        " WHERE calendar_date BETWEEN %s AND %s AND weight_kg > 0"
        " ORDER BY abs(calendar_date - %s::date), calendar_date LIMIT 1",
        (day - timedelta(days=max_days), day + timedelta(days=max_days), day),
    )
    if found is None:
        return None
    return {
        "date": found["calendar_date"],
        "weight_kg": round(float(found["weight_kg"]), 2),
        "days_away": (found["calendar_date"] - day).days,
    }
