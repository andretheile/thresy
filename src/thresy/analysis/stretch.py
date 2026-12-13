"""Chosen stretches of one or more activities, side by side.

A stretch is ``ID@FROM-TO`` (:func:`thresy.analysis.session_common.parse_range`): an activity
(an id, ``last`` or a date) and two positions, each a local clock time ``HH:MM:SS``, a timer
time ``m:ss`` or a distance in km. It runs from the first sample at or after FROM to the last
sample at or before TO and is aggregated like every stretch of the session evaluations
(:meth:`thresy.analysis.session_common.Track.span`).

Records are loaded one activity at a time; stretches of the same activity share one load.
"""

from __future__ import annotations

from typing import Any

from thresy.analysis.data import AnalysisError, Conn, resolve_activity
from thresy.analysis.session_common import (
    RangeSpec,
    Track,
    activity_extras,
    index_range,
    load_frame,
    point_t,
)

MAX_STRETCHES = 12
"""At most this many stretches in one call."""


def stretch_of(track: Track, spec: RangeSpec) -> dict[str, Any]:
    """One stretch of an activity whose records are in ``track``."""
    activity = track.activity
    t0 = point_t(track.df, activity, spec.start)
    t1 = point_t(track.df, activity, spec.end)
    if t1 <= t0:
        raise AnalysisError(f"{spec.text}: TO must come after FROM")
    i, j = index_range(track.df, t0, t1)
    if j <= i:
        raise AnalysisError(f"{spec.text}: fewer than two samples in the stretch")
    return {
        "range": spec.text,
        "activity_id": activity.id,
        "local_date": activity.local_date,
        "name": activity.name,
        "sport": track.sport,
        **track.span(i, j),
    }


def stretches(conn: Conn, specs: list[RangeSpec]) -> list[dict[str, Any]]:
    """Every stretch, in the order given (see the module docstring)."""
    if not specs:
        raise AnalysisError("give at least one stretch ID@FROM-TO")
    if len(specs) > MAX_STRETCHES:
        raise AnalysisError(f"at most {MAX_STRETCHES} stretches at once")
    resolved = []
    for spec in specs:
        activity = resolve_activity(conn, spec.ref).activity
        resolved.append((spec, activity))
    out: list[dict[str, Any] | None] = [None] * len(specs)
    for activity_id in dict.fromkeys(a.id for _, a in resolved):
        group = [(k, s, a) for k, (s, a) in enumerate(resolved) if a.id == activity_id]
        activity = group[0][2]
        sport = activity_extras(conn, activity_id)["sport"]
        track = Track(load_frame(conn, activity_id), activity, sport)
        for k, spec, _ in group:
            out[k] = stretch_of(track, spec)
        del track
    return [x for x in out if x is not None]
