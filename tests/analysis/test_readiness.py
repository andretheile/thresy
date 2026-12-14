"""coach analysis readiness: each component against the athlete's own normal (database)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.analysis.recovery_synth import D, before, put_day, readiness_history
from thresy.analysis import readiness as rd

pytestmark = pytest.mark.db

UTC_ZONE = ZoneInfo("UTC")
MORNING = datetime.combine(D, datetime.min.time(), tzinfo=UTC) + timedelta(hours=8)


def test_components_against_the_own_normal(conn) -> None:
    readiness_history(conn)
    r = rd.readiness(conn, D, zone=UTC_ZONE, now=MORNING)
    c = r["components"]
    assert c["hrv"]["hrv_ms"] == 45 and c["hrv"]["verdict"] == "low"
    assert c["hrv"]["trend_verdict"] == "low" and c["hrv"]["band"] == "below"
    assert c["hrv"]["baseline_nights"] == 60
    assert c["resting_hr"]["resting_hr"] == 56 and c["resting_hr"]["provisional"] is True
    assert c["resting_hr"]["baseline_60_bpm"] == 50.0 and c["resting_hr"]["verdict"] == "high"
    s = c["sleep"]
    assert s["sleep_s"] == 300 * 60 and s["median_60_s"] == 420 * 60
    assert s["pct_of_median"] == 71 and s["diff_s"] == -7200 and s["verdict"] == "low"
    load = c["acute_load"]
    assert (load["from"], load["to"]) == (D - timedelta(days=7), D - timedelta(days=1))
    assert load["load_7d"] == 6 * 100 + 150 and load["verdict"] == "high"
    assert load["own_history"]["median"] == 450 and load["own_history"]["rank"] == 1
    assert load["own_history"]["n"] == 358  # windows ending D-359 .. D-2
    hard = c["days_since_hard"]
    assert hard["days"] == 2 and hard["last_hard"]["date"] == D - timedelta(days=2)
    assert hard["last_hard"]["reasons"] == ["load_top_decile"] and hard["verdict"] == "normal"
    assert hard["last_hard"]["type"] == "long"  # a big session, not an intense one
    assert hard["gap_median_days"] == 7 and hard["gap_p90_days"] == 7
    assert hard["hard_load_threshold"]["training_load"] == 150
    assert r["deviations"] == ["hrv low", "resting_hr high", "sleep low", "acute_load high"]
    assert r["garmin_readiness"] is None and r["missing"] == []
    # a day after a hard day: low
    assert rd.days_since_hard(conn, D - timedelta(days=1))["verdict"] == "low"
    # a long break: high
    assert rd.days_since_hard(conn, D + timedelta(days=20))["verdict"] == "high"


def test_a_missing_night_leaves_its_components_without_verdict(conn) -> None:
    readiness_history(conn)
    r = rd.readiness(conn, D + timedelta(days=1), zone=UTC_ZONE, now=MORNING)
    assert r["synced"] is False and r["latest_synced"] == D
    assert r["components"]["hrv"]["hrv_ms"] is None
    assert r["missing"] == ["hrv", "resting_hr", "sleep"]
    assert r["components"]["days_since_hard"]["days"] == 3


def test_little_history(conn) -> None:
    for day in before(D, 5):
        put_day(conn, day, hrv=60, rhr=50, sleep_min=420)
    put_day(conn, D, hrv=60, rhr=50, sleep_min=420)
    r = rd.readiness(conn, D, zone=UTC_ZONE, now=MORNING)
    assert r["missing"] == ["hrv", "resting_hr", "sleep", "acute_load", "days_since_hard"]
    assert r["components"]["acute_load"]["load_7d"] == 0
    assert r["deviations"] == []
