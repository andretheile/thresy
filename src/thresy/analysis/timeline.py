"""One activity as a binned series: heart rate, pace or speed, cadence, power, altitude,
temperature and breathing rate per bin of timer time or distance.

Bins (:func:`timeline`) run from the start of the chosen part of the activity (``--from``, else
the first record) in steps of ``bin_s`` seconds of timer time or ``bin_m`` metres of distance;
the last bin ends at the end of the part and may be shorter. Each bin is aggregated like any
stretch of a session evaluation (:meth:`thresy.analysis.session_common.Track.span`): timer time
and distance between its first and last sample, speed from them, means of heart rate,
breathing rate, temperature and altitude over its samples, cadence and power over the samples
at 1 m/s or faster, ascent from the smoothed altitude.
"""

from __future__ import annotations

import re
from itertools import pairwise
from typing import Any

import numpy as np
import pandas as pd

from thresy.analysis.data import Activity, AnalysisError
from thresy.analysis.session_common import Point, Track, index_range, point_t

DEFAULT_BIN_S = 60.0
DEFAULT_BIN_M = 250.0
MAX_BINS = 600
"""More bins than this is refused: choose a larger bin or a shorter part."""

_BIN = re.compile(r"^(\d+(?:\.\d+)?)\s*(s|sec|min|m|km)?$")


def parse_bin(text: str | None, by: str | None) -> tuple[str, float]:
    """``(by, size)`` from ``--bin`` and ``--by``: ``60s``, ``90`` or ``2min`` for time (size in
    seconds), ``250m`` or ``1km`` for distance (size in metres). Without ``--by`` the unit of the
    bin decides (a plain number is seconds); a unit that contradicts ``--by`` is an error."""
    if by is not None and by not in ("time", "distance"):
        raise AnalysisError(f"--by is time or distance, not {by!r}")
    if text is None:
        by = by or "time"
        return by, DEFAULT_BIN_S if by == "time" else DEFAULT_BIN_M
    m = _BIN.match(text.strip().lower())
    if not m:
        raise AnalysisError(f"not a bin: {text!r} (e.g. 60s, 2min, 250m, 1km)")
    value, unit = float(m.group(1)), m.group(2)
    if value <= 0:
        raise AnalysisError(f"a bin must be larger than 0: {text!r}")
    unit_by = {"s": "time", "sec": "time", "min": "time", "m": "distance", "km": "distance"}
    implied = unit_by.get(unit) if unit else None
    if by is not None and implied is not None and implied != by:
        raise AnalysisError(f"--bin {text} is a {implied} but --by is {by}")
    by = by or implied or "time"
    if by == "time":
        return by, value * 60 if unit == "min" else value
    return by, value * 1000 if unit == "km" else value


def _boundaries(values: np.ndarray, i0: int, j0: int, step: float) -> list[int]:
    """Sample indices where ``values`` (non-decreasing) first reach ``values[i0] + k * step``,
    from ``i0`` to ``j0``."""
    start, stop = float(values[i0]), float(values[j0])
    count = int(np.ceil((stop - start) / step - 1e-9)) if stop > start else 0
    if count > MAX_BINS:
        raise AnalysisError(f"{count} bins are too many (at most {MAX_BINS}); choose a larger bin")
    out = [i0]
    for k in range(1, count):
        target = start + k * step
        idx = i0 + int(np.searchsorted(values[i0 : j0 + 1], target - 1e-9, side="left"))
        if idx > out[-1] and idx < j0:
            out.append(idx)
    out.append(j0)
    return out


def timeline(
    activity: Activity,
    sport: str,
    df: pd.DataFrame,
    *,
    by: str = "time",
    bin_size: float = DEFAULT_BIN_S,
    start: Point | None = None,
    end: Point | None = None,
) -> dict[str, Any]:
    """The binned series of one activity (see the module docstring)."""
    if df.empty:
        raise AnalysisError(f"activity {activity.id} has no per-second data")
    track = Track(df, activity, sport)
    t0 = point_t(df, activity, start) if start else float(track.t[0])
    t1 = point_t(df, activity, end) if end else float(track.t[-1])
    if t1 <= t0:
        raise AnalysisError("--to must come after --from")
    i0, j0 = index_range(df, t0, t1)
    if j0 <= i0:
        raise AnalysisError("the chosen part holds fewer than two samples")
    values = track.timer if by == "time" else track.dist
    if by == "distance" and float(track.dist[j0] - track.dist[i0]) <= 0:
        raise AnalysisError(f"activity {activity.id} has no distance in the chosen part")
    bounds = _boundaries(values, i0, j0, bin_size)
    bins = []
    for n, (a, b) in enumerate(pairwise(bounds), start=1):
        span = track.span(a, b)
        span["n"] = n
        span["from_start_s"] = round(float(track.timer[a] - track.timer[i0]), 1)
        span["from_start_km"] = round(float(track.dist[a] - track.dist[i0]) / 1000, 3)
        bins.append(span)
    whole = track.span(i0, j0)
    return {
        "activity": activity.as_dict(),
        "sport": sport,
        "by": by,
        "bin_s" if by == "time" else "bin_m": bin_size,
        "cadence_unit": "rpm" if track.cad_key == "cadence_rpm" else "spm",
        "part": {
            "from": start.text if start else None,
            "to": end.text if end else None,
            **{k: whole[k] for k in ("start_local", "end_local", "timer_start_s", "start_km")},
            "end_km": whole["end_km"],
            "time_s": whole["time_s"],
            "dist_m": whole["dist_m"],
        },
        "bins": bins,
    }
