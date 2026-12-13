"""Segment efforts cached right after a pass stores an activity's records."""

from __future__ import annotations

import logging
import sys

import pytest

from thresy.sync import segments

pytestmark = pytest.mark.db

pytest.importorskip("pandas")  # the analysis extra

from tests.analysis.synth import hill_out_and_back, put_activity, records  # noqa: E402
from tests.analysis.test_segments import HILL  # noqa: E402
from thresy.analysis import segments as sg  # noqa: E402


def efforts(conn) -> int:
    return conn.execute("SELECT count(*) AS n FROM segment_efforts").fetchone()["n"]


def test_without_segments_nothing_is_loaded(conn) -> None:
    put_activity(conn, 301, records(hill_out_and_back()))
    assert segments.cache_efforts(conn, 301) is None


def test_efforts_of_a_new_activity_are_cached_as_segment_efforts_would(conn) -> None:
    sg.upsert_segments(conn, [HILL])
    put_activity(conn, 301, records(hill_out_and_back(laps=2)))
    assert segments.cache_efforts(conn, 301) == 2 and efforts(conn) == 2
    assert segments.cache_efforts(conn, 301) == 2 and efforts(conn) == 2  # idempotent
    result = sg.segment_efforts(conn, HILL)
    assert result["scanned"] == 0 and result["cached"] == 1 and len(result["efforts"]) == 2


def test_missing_analysis_extra_is_skipped_quietly(conn, monkeypatch, caplog) -> None:
    sg.upsert_segments(conn, [HILL])
    put_activity(conn, 301, records(hill_out_and_back()))
    monkeypatch.setitem(sys.modules, "thresy.analysis.segments", None)  # import fails
    with caplog.at_level(logging.WARNING):
        assert segments.cache_efforts(conn, 301) is None
    assert not caplog.records and efforts(conn) == 0


def test_errors_are_warnings_not_failures(conn, monkeypatch, caplog) -> None:
    sg.upsert_segments(conn, [HILL])
    put_activity(conn, 301, records(hill_out_and_back()))

    def broken(*_args):
        raise ValueError("bad records")

    monkeypatch.setattr(sg, "match_segment", broken)
    with caplog.at_level(logging.WARNING):
        assert segments.cache_efforts(conn, 301) is None
    assert "not cached" in caplog.text and "bad records" in caplog.text
