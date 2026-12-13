"""Helpers shared by the session evaluations (laps, timeline, stretch, drift, zones, effort,
compare, similar): sport-aware record frames, positions in an activity, and stretch statistics.

* :func:`load_frame` loads the records like :func:`thresy.analysis.data.load_records` plus the
  revolutions-per-minute cadence (``cad_rpm``, ``activity_records.cadence_rpm``), which rides,
  swims, rowing and paddling record instead of steps.
* :func:`activity_extras` reads what :class:`thresy.analysis.data.Activity` leaves out: the
  sport family and the sport columns of ``activities`` (migration 0006).
* :func:`parse_point` and :func:`parse_range` read positions in an activity: a local clock time
  ``HH:MM:SS`` (two colons), a timer time ``m:ss`` (one colon; minutes may exceed 59) or a
  distance in km (a number, ``km`` optional). :func:`point_t` turns one into seconds since the
  first record.
* :class:`Track` aggregates stretches of one frame the way every session evaluation does
  (:meth:`Track.span`).

Conventions (docs/analysis.md): times are timer times; standing still is speed below 0.5 m/s;
cadence and power are averaged over samples at 1 m/s or faster (over every sample not paused
when the activity has no speed at all, as on a trainer).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

import numpy as np
import pandas as pd
from psycopg.rows import tuple_row

from thresy.analysis.data import (
    MOVING_SPEED_MPS,
    RECORD_COLUMNS,
    Activity,
    AnalysisError,
    Conn,
    ascent_profile,
    first_reach,
    prepare,
    smooth_altitude,
)
from thresy.analysis.output import speed_fields
from thresy.sports import PADDLE, RIDE, ROW, RUN, SWIM, display_metric

RPM_SPORTS = frozenset({RIDE, SWIM, ROW, PADDLE})
"""Families whose cadence is revolutions or strokes per minute (``cadence_rpm``)."""

FRAME_COLUMNS = {**RECORD_COLUMNS, "cadence_rpm": "cad_rpm"}
"""Database column -> short name of the frames of :func:`load_frame`."""


# Loading ----------------------------------------------------------------------------------------


def load_frame(conn: Conn, activity_id: int) -> pd.DataFrame:
    """Per-second records of one activity with every column of
    :func:`thresy.analysis.data.load_records`, plus ``cad_rpm`` (revolutions or strokes per
    minute). Empty frame without records."""
    db_cols = list(FRAME_COLUMNS)
    sql = f"SELECT {', '.join(db_cols)} FROM activity_records WHERE activity_id = %s ORDER BY ts"
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute(sql, (activity_id,))
        rows = cur.fetchall()
    df = pd.DataFrame(rows, columns=[FRAME_COLUMNS[c] for c in db_cols])
    df["cad_rpm"] = pd.to_numeric(df["cad_rpm"], errors="coerce").astype("float64")
    return prepare(df)


EXTRA_COLUMNS = (
    "sport",
    "elapsed_s",
    "avg_speed_mps",
    "max_speed_mps",
    "avg_gap_speed_mps",
    "avg_cadence_rpm",
    "max_power_w",
    "norm_power_w",
    "intensity_factor",
    "tss",
    "training_load",
    "aerobic_te",
    "anaerobic_te",
    "pool_length_m",
    "pool_length_unit",
    "active_lengths",
    "strokes",
    "avg_strokes_per_length",
    "avg_stroke_rate",
    "avg_swolf",
)


def activity_extras(conn: Conn, activity_id: int) -> dict[str, Any]:
    """The sport family and sport columns of one activity, plus Garmin's ``minTemperature`` and
    ``maxTemperature`` (``min_temp_c``, ``max_temp_c``) from the summary."""
    row = conn.execute(
        f"""SELECT {", ".join(EXTRA_COLUMNS)},
                   (raw->>'minTemperature')::float AS min_temp_c,
                   (raw->>'maxTemperature')::float AS max_temp_c
              FROM activities WHERE id = %s""",
        (activity_id,),
    ).fetchone()
    if row is None:
        raise AnalysisError(f"no activity with id {activity_id}")
    return dict(row)


def cadence_column(df: pd.DataFrame, sport: str) -> tuple[str, str]:
    """``(frame column, JSON key)`` of the cadence for ``sport``: ``("cad", "cadence_spm")`` for
    foot sports, ``("cad_rpm", "cadence_rpm")`` for rides, swims, rowing and paddling (and for
    any activity whose records carry only the rpm cadence)."""
    has_spm = "cad" in df and bool(df["cad"].gt(0).any())
    has_rpm = "cad_rpm" in df and bool(df["cad_rpm"].gt(0).any())
    if sport in RPM_SPORTS or (has_rpm and not has_spm):
        return "cad_rpm", "cadence_rpm"
    return "cad", "cadence_spm"


def speed_unit_text(sport: str) -> str:
    """Column header for the sport's speed: ``pace``, ``km/h``, ``/100m``, ``/500m``."""
    metric = display_metric(sport)
    return {
        "pace_per_km": "pace",
        "speed_kmh": "km/h",
        "pace_per_100m": "/100m",
        "pace_per_500m": "/500m",
    }.get(metric, "speed")


def speed_cell(speed_mps: float | None, sport: str) -> str:
    """A speed for a text table: ``4:35`` (per km), ``28.4`` (km/h), ``1:45`` (per 100 m)."""
    if speed_mps is None or not math.isfinite(speed_mps) or speed_mps <= 0:
        return "-"
    metric = display_metric(sport)
    if metric == "speed_kmh":
        return f"{speed_mps * 3.6:.1f}"
    per = {"pace_per_km": 1000.0, "pace_per_100m": 100.0, "pace_per_500m": 500.0}.get(metric)
    if per is None:
        return "-"
    seconds = round(per / speed_mps)
    if seconds > 3600:
        return "-"
    return f"{seconds // 60}:{seconds % 60:02d}"


# Positions in an activity -------------------------------------------------------------------------

_CLOCK = re.compile(r"^(\d{1,2}):([0-5]\d):([0-5]\d)$")
_TIMER = re.compile(r"^(\d+):([0-5]\d(?:\.\d+)?)$")
_KM = re.compile(r"^(\d+(?:\.\d+)?)\s*(?:km)?$")


@dataclass(frozen=True)
class Point:
    """A position in an activity as the user wrote it."""

    kind: str
    """``clock`` (local clock time), ``timer`` (timer time) or ``km`` (distance)."""
    value: float
    """Seconds after local midnight (clock), timer seconds (timer) or metres (km)."""
    text: str


def parse_point(text: str) -> Point:
    """``10:05:00`` (local clock, two colons), ``12:30`` (timer time m:ss, one colon; ``75:00``
    for 1 h 15 min) or ``3.2`` / ``3.2km`` (distance in km)."""
    raw = text.strip().lower()
    if m := _CLOCK.match(raw):
        h, mi, s = (int(x) for x in m.groups())
        if h > 23:
            raise AnalysisError(f"not a clock time (HH:MM:SS): {text!r}")
        return Point("clock", h * 3600 + mi * 60 + s, text.strip())
    if m := _TIMER.match(raw):
        return Point("timer", int(m.group(1)) * 60 + float(m.group(2)), text.strip())
    if m := _KM.match(raw):
        return Point("km", float(m.group(1)) * 1000, text.strip())
    raise AnalysisError(
        f"not a position: {text!r} (a local clock time HH:MM:SS, a timer time m:ss, or a"
        " distance in km such as 3.2)"
    )


@dataclass(frozen=True)
class RangeSpec:
    """``ID@FROM-TO``: an activity reference and two positions."""

    ref: str
    start: Point
    end: Point
    text: str


def parse_range(text: str) -> RangeSpec:
    """``ID@FROM-TO`` with FROM and TO in a form :func:`parse_point` reads, e.g.
    ``123456@3.2-5.0``, ``123456@10:05:00-10:25:00`` or ``last@5:00-25:00``."""
    ref, sep, span = text.strip().partition("@")
    if not sep or not ref.strip() or span.count("-") != 1:
        raise AnalysisError(
            f"not a range: {text!r} (write ID@FROM-TO, e.g. 123456@3.2-5.0 or"
            " 123456@10:05:00-10:25:00)"
        )
    a, b = span.split("-")
    return RangeSpec(ref.strip(), parse_point(a), parse_point(b), text.strip())


END_SLACK_M = 20.0
END_SLACK_S = 5.0
"""A distance or timer position at most this far past the end of an activity means its end (the
last record lies a little short of the rounded total)."""


def point_t(df: pd.DataFrame, activity: Activity, point: Point) -> float:
    """Seconds since the first record (``t``) at which ``point`` is reached; an error when the
    activity does not get there (positions just past the end, :data:`END_SLACK_M` and
    :data:`END_SLACK_S`, mean the end)."""
    if df.empty:
        raise AnalysisError(f"activity {activity.id} has no per-second data")
    t = df["t"].to_numpy(dtype="float64")
    if point.kind in ("timer", "km"):
        values = df["timer" if point.kind == "timer" else "dist"].to_numpy(dtype="float64")
        slack = END_SLACK_S if point.kind == "timer" else END_SLACK_M
        target = point.value
        if values[-1] < target <= values[-1] + slack:
            target = float(values[-1])  # just past the end: the end
        found = first_reach(values, t, target)
        if point.kind == "timer":
            last = f"timer {_mmss(float(values[-1]))}"
        else:
            last = f"{float(values[-1]) / 1000:.3f} km"
    else:
        first = activity.local(df["ts"].iloc[0])
        target = datetime.combine(first.date(), time()) + timedelta(seconds=point.value)
        if target < first - timedelta(minutes=1):
            target += timedelta(days=1)  # the activity crossed midnight
        found = (target - first).total_seconds()
        end = activity.local(df["ts"].iloc[-1])
        last = f"{first:%H:%M:%S} to {end:%H:%M:%S}"
        if found < -1 or found > t[-1] + 1:
            found = float("nan")
        else:
            found = min(max(found, 0.0), float(t[-1]))
    if not math.isfinite(found):
        raise AnalysisError(f"activity {activity.id} does not reach {point.text} ({last})")
    return float(found)


def _mmss(seconds: float) -> str:
    total = round(seconds)
    return f"{total // 60}:{total % 60:02d}"


def index_range(df: pd.DataFrame, t0: float, t1: float) -> tuple[int, int]:
    """First and last sample index with ``t0 <= t <= t1``."""
    t = df["t"].to_numpy(dtype="float64")
    i = int(np.searchsorted(t, t0 - 1e-6, side="left"))
    j = int(np.searchsorted(t, t1 + 1e-6, side="right")) - 1
    return i, j


def sample_durations(df: pd.DataFrame) -> np.ndarray:
    """Seconds each sample stands for: the time to the next sample, 0 before a paused gap and
    for the last sample. They add up to the timer time."""
    if df.empty:
        return np.zeros(0)
    dt_next = df["dt"].shift(-1, fill_value=0.0).to_numpy(dtype="float64")
    paused_next = df["paused"].shift(-1, fill_value=False).to_numpy(dtype=bool)
    return np.where(paused_next, 0.0, dt_next)


# Stretch statistics -------------------------------------------------------------------------------


def moving_mask(df: pd.DataFrame) -> np.ndarray:
    """Samples counted for cadence and power: not paused and at 1 m/s or faster; every sample
    not paused when the activity has no speed at all (a trainer, a treadmill without a pod)."""
    paused = df["paused"].to_numpy(dtype=bool)
    if "speed" not in df or df["speed"].isna().all():
        return ~paused
    return ~paused & (df["speed"].fillna(0.0).to_numpy() >= MOVING_SPEED_MPS)


def _mean(values: np.ndarray, digits: int = 1) -> float | None:
    v = values[~np.isnan(values)]
    return round(float(v.mean()), digits) if v.size else None


def _max(values: np.ndarray) -> float | None:
    v = values[~np.isnan(values)]
    return float(v.max()) if v.size else None


def _column(df: pd.DataFrame, name: str) -> np.ndarray:
    if name in df:
        return df[name].to_numpy(dtype="float64")
    return np.full(len(df), np.nan)


class Track:
    """Arrays of one record frame for quick stretch statistics, aware of the sport (which speed
    and which cadence it shows)."""

    def __init__(self, df: pd.DataFrame, activity: Activity, sport: str) -> None:
        self.df = df
        self.activity = activity
        self.sport = sport
        self.n = len(df)
        self.t = _column(df, "t")
        self.timer = _column(df, "timer")
        self.dist = _column(df, "dist")
        self.hr = _column(df, "hr")
        self.power = _column(df, "power")
        self.resp = _column(df, "resp")
        self.temp = _column(df, "temp")
        self.alt_raw = _column(df, "alt")
        self.speed = _column(df, "speed")
        self.cad_col, self.cad_key = cadence_column(df, sport)
        cad = _column(df, self.cad_col)
        self.cad = np.where(cad > 0, cad, np.nan)
        self.moving = moving_mask(df) if self.n else np.zeros(0, dtype=bool)
        self.still = df["still"].to_numpy(dtype=bool) if self.n else np.zeros(0, dtype=bool)
        self.paused = df["paused"].to_numpy(dtype=bool) if self.n else np.zeros(0, dtype=bool)
        self.alt = smooth_altitude(df) if self.n else np.zeros(0)
        self.up, self.down = ascent_profile(self.alt) if self.n else (np.zeros(0), np.zeros(0))
        self.has_alt = bool(self.n and not np.isnan(self.alt).all())
        self.ts = df.get("ts")

    def local(self, i: int) -> datetime | None:
        if self.ts is None or not self.n:
            return None
        return self.activity.local(self.ts.iloc[i])

    def span(self, i: int, j: int) -> dict[str, Any]:
        """Statistics from sample ``i`` to sample ``j`` (inclusive): timer time and distance
        between the two samples, speed from them, heart rate (mean, max), cadence and power
        (moving samples), ascent and descent (smoothed altitude with a 1 m dead band),
        breathing rate, temperature and altitude (means)."""
        i = max(0, min(i, self.n - 1))
        j = max(i, min(j, self.n - 1))
        sl = slice(i, j + 1)
        time_s = float(self.timer[j] - self.timer[i])
        dist = float(self.dist[j] - self.dist[i])
        speed = dist / time_s if time_s > 0 and dist > 0 else None
        mv = self.moving[sl]
        out: dict[str, Any] = {
            "t_start": round(float(self.t[i]), 1),
            "t_end": round(float(self.t[j]), 1),
            "start_local": self.local(i),
            "end_local": self.local(j),
            "timer_start_s": round(float(self.timer[i]), 1),
            "start_km": round(float(self.dist[i]) / 1000, 3),
            "end_km": round(float(self.dist[j]) / 1000, 3),
            "time_s": round(time_s, 1),
            "elapsed_s": round(float(self.t[j] - self.t[i]), 1),
            "dist_m": round(dist, 1),
            "speed_mps": round(speed, 3) if speed else None,
            **speed_fields(speed, self.sport),
            "avg_hr": _mean(self.hr[sl]),
            "max_hr": _max(self.hr[sl]),
            self.cad_key: _mean(self.cad[sl][mv]),
            "power_w": _mean(self.power[sl][mv], 0),
            "ascent_m": round(float(self.up[j] - self.up[i]), 1) if self.has_alt else None,
            "descent_m": round(float(self.down[j] - self.down[i]), 1) if self.has_alt else None,
            "resp_rate": _mean(self.resp[sl]),
            "temp_c": _mean(self.temp[sl]),
            "alt_m": _mean(self.alt_raw[sl]),
            "stopped_s": round(float(self._stopped(i, j)), 1),
        }
        return out

    def _stopped(self, i: int, j: int) -> float:
        if "stop_s" not in self.df or j <= i:
            return 0.0
        return float(self.df["stop_s"].to_numpy()[i:j].sum())


def sport_note(sport: str) -> str | None:
    """A word on how speed is shown, for sports that are not runs."""
    if sport == RUN:
        return None
    metric = display_metric(sport)
    return {
        "speed_kmh": "speed in km/h",
        "pace_per_100m": "pace per 100 m",
        "pace_per_500m": "pace per 500 m",
        "pace_per_km": "pace per km",
    }.get(metric, "time only")


def side_by_side(
    items: list[dict[str, Any]], rows: list[tuple[str, Any]], headers: list[str]
) -> str:
    """A text table with one column per item and one row per measure. ``rows`` are
    ``(label, formatter)`` pairs; the formatter takes an item and returns a string."""
    from thresy.analysis import fmt

    table = []
    for label, show in rows:
        cells = {"label": label}
        for k, item in enumerate(items):
            value = show(item)
            cells[f"c{k}"] = value if value not in (None, "") else "-"
        table.append(cells)
    columns = [("label", ""), *((f"c{k}", h) for k, h in enumerate(headers))]
    return fmt.table(table, columns)
