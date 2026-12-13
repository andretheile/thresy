"""Segment efforts of activities a sync pass has just stored, so the cache is never empty.

When a pass stores an activity's records, the activity is matched against every stored segment
(:func:`thresy.analysis.segments.match_segment`) and its efforts are written to
``segment_efforts`` the way :func:`thresy.analysis.segments.segment_efforts` caches them. Without
this, efforts were cached only when someone ran ``coach analysis segments history``.

The matcher needs the optional ``analysis`` extra (pandas, numpy). A core install (as used by
hosts that run only ``coach db`` and ``coach sync``) does not have it: the step is skipped
quietly. A failure here never fails the pass.
"""

from __future__ import annotations

import importlib
import logging

import psycopg

from thresy.logs import redact
from thresy.store import Conn

log = logging.getLogger(__name__)


def has_segments(conn: Conn) -> bool:
    return conn.execute("SELECT 1 FROM segments LIMIT 1").fetchone() is not None


def cache_efforts(conn: Conn, activity_id: int) -> int | None:
    """Match one activity against all stored segments and cache its efforts.

    Returns the number of efforts written, or ``None`` when matching is not possible (no
    segments, or the analysis extra is not installed). Raises only for a lost database
    connection; other errors are logged and reported as ``None``.
    """
    try:
        if not has_segments(conn):
            return None
        try:
            seg = importlib.import_module("thresy.analysis.segments")
            load_records = importlib.import_module("thresy.analysis.data").load_records
        except ImportError:
            log.debug("segment efforts not cached: the analysis extra is not installed")
            return None
        definitions = seg.list_segments(conn)
        frame = load_records(conn, int(activity_id), ["lat", "lon", "alt", "dist", "hr"])
        written = 0
        for definition in definitions:
            efforts = seg.match_segment(frame, definition)
            if efforts:
                seg._write_cache(conn, definition.key, {int(activity_id): efforts}, replace=False)
                written += len(efforts)
        return written
    except psycopg.OperationalError:
        raise
    except Exception as exc:
        log.warning(
            "segment efforts of activity %s not cached: %s",
            activity_id,
            redact(f"{type(exc).__name__}: {exc}"),
        )
        return None
