"""Baselines, rolling means, streaks and local times shared by the recovery evaluations."""

from __future__ import annotations

import math
import statistics
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from thresy.analysis import recovery_common as rc

D = date(2030, 3, 4)


def days_before(n: int) -> list[date]:
    return [D - timedelta(days=n - k) for k in range(n)]


def test_baseline_takes_the_days_before_and_leaves_the_day_out() -> None:
    values = {d: float(k % 3) for k, d in enumerate(days_before(70))}
    values[D] = 100.0  # the day itself never counts
    base = rc.baseline(values, D)
    assert base is not None
    expected = [values[D - timedelta(days=k)] for k in range(1, 61)]
    assert base.n == 60
    assert base.mean == pytest.approx(statistics.fmean(expected))
    assert base.sd == pytest.approx(statistics.stdev(expected))
    assert base.z(base.mean + 2 * base.sd) == pytest.approx(2.0)


def test_baseline_needs_enough_values_and_a_spread() -> None:
    few = dict.fromkeys(days_before(13), 50.0)
    assert rc.baseline(few, D) is None
    flat = dict.fromkeys(days_before(20), 50.0)
    base = rc.baseline(flat, D)
    assert base is not None and base.sd == 0 and base.z(51.0) is None


def test_rolling_window_includes_the_day() -> None:
    values = {D - timedelta(days=k): float(k) for k in range(10)}
    assert rc.rolling(values, D) == [6.0, 5.0, 4.0, 3.0, 2.0, 1.0, 0.0]
    sparse = {D: 1.0, D - timedelta(days=6): 2.0}
    assert rc.rolling(sparse, D) is None  # two values, three needed
    sparse[D - timedelta(days=3)] = 3.0
    assert rc.rolling(sparse, D) == [2.0, 3.0, 1.0]


def test_verdict() -> None:
    assert rc.verdict(None, 1.0) is None
    assert rc.verdict(-1.01, 1.0) == "low"
    assert rc.verdict(-1.0, 1.0) == "normal"
    assert rc.verdict(0.6, 0.5) == "high"


def test_rounded_never_returns_a_negative_zero() -> None:
    for value, digits in ((-0.0, 1), (-0.004, 2), (-0.4, 0)):
        zero = rc.rounded(value, digits)
        assert zero == 0 and math.copysign(1, zero) == 1  # type: ignore[arg-type]
    assert rc.rounded(-0.06, 1) == -0.1 and rc.rounded(float("nan")) is None
    assert rc.rounded(None) is None


def test_streaks_end_at_a_false_or_missing_day() -> None:
    days = [D - timedelta(days=k) for k in range(8, -1, -1)]
    flags = {
        days[0]: True,
        days[1]: True,
        days[2]: True,
        days[3]: False,
        days[4]: True,
        days[5]: None,  # no value: ends the run
        days[6]: True,
        days[7]: True,
        # days[8] (the last day) has no value: the current run ends on the day before
    }
    s = rc.streaks(days, flags)
    assert [(r["from"], r["days"]) for r in s["runs"]] == [
        (days[0], 3),
        (days[4], 1),
        (days[6], 2),
    ]
    assert s["longest"] == 3 and s["current"] == 2 and s["current_from"] == days[6]
    flags[days[8]] = False
    assert rc.streaks(days, flags)["current"] == 0
    assert rc.streaks([], {}) == {"current": 0, "current_from": None, "longest": 0, "runs": []}


def test_local_time_prefers_the_nights_own_offset() -> None:
    ts = datetime(2030, 3, 3, 22, 0, tzinfo=UTC)
    berlin = ZoneInfo("Europe/Berlin")
    assert rc.local_time(ts, 2 * 3600 * 1000, berlin) == datetime(2030, 3, 4, 0, 0)
    assert rc.local_time(ts, None, berlin) == datetime(2030, 3, 3, 23, 0)  # CET
    assert rc.local_time(None, None, berlin) is None
