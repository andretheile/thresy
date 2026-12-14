"""Session load (``coach analysis effort``): TRIMP, hrTSS and power on known sessions."""

from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from tests import synthetic
from tests.analysis.synth import T0, Phase, frame, put_activity, records
from thresy import store
from thresy.analysis import effort as ef
from thresy.analysis import thresholds as th
from thresy.analysis.data import get_activity, load_records
from thresy.analysis.session_common import activity_extras

D = date(2030, 3, 4)


def test_trimp_of_an_hour_at_half_the_reserve() -> None:
    hr = np.full(3600, 120.0)  # resting 50, max 190: x = 0.5
    seconds = np.ones(3600)
    men = 60 * 0.5 * 0.64 * math.exp(1.92 * 0.5)
    women = 60 * 0.5 * 0.86 * math.exp(1.67 * 0.5)
    assert ef.trimp_from_samples(hr, seconds, 50, 190) == pytest.approx(men)
    assert ef.trimp_from_samples(hr, seconds, 50, 190, "f") == pytest.approx(women)
    assert ef.trimp_from_average(120, 60, 50, 190) == pytest.approx(men)
    # above max and below rest are clipped
    assert ef.trimp_from_samples(np.array([250.0, 30.0]), np.array([60.0, 60.0]), 50, 190) == (
        pytest.approx(1 * 1.0 * 0.64 * math.exp(1.92))
    )
    assert ef.trimp_from_samples(np.array([np.nan]), np.ones(1), 50, 190) is None


def test_hr_tss_is_100_for_an_hour_at_lthr() -> None:
    trimp = ef.trimp_from_average(170, 60, 50, 190)
    assert ef.hr_tss(trimp, 170, 50, 190) == pytest.approx(100)
    half = ef.trimp_from_average(170, 30, 50, 190)
    assert ef.hr_tss(half, 170, 50, 190) == pytest.approx(50)
    easy = ef.trimp_from_average(130, 60, 50, 190)
    assert ef.hr_tss(easy, 170, 50, 190) < 50


def test_normalized_power() -> None:
    steady = frame(records([Phase(1800, power=200)]))
    assert ef.normalized_power(steady) == pytest.approx(200)
    mixed = frame(records([Phase(1800, power=300), Phase(1800, power=100)]))
    expected = ((300**4 + 100**4) / 2) ** 0.25
    assert ef.normalized_power(mixed) == pytest.approx(expected, abs=2)
    assert ef.normalized_power(frame(records([Phase(1800, power=None)]))) is None
    assert ef.normalized_power(pd.DataFrame({"timer": [0.0], "power": [100.0]})) is None


def thresholds(conn) -> None:
    since = D - timedelta(days=60)
    th.add(conn, "resting_hr", 50, valid_from=since)
    th.add(conn, "max_hr", 190, valid_from=since)
    th.add(conn, "lthr", 170, valid_from=since)
    th.add(conn, "ftp_w", 300, valid_from=since, sport="run")


@pytest.mark.db
def test_session_effort_from_records(conn) -> None:
    thresholds(conn)
    put_activity(conn, 1201, records([Phase(3601, hr=170, power=300)]), t0=T0)
    activity = get_activity(conn, 1201)
    out = ef.session_effort(conn, activity, activity_extras(conn, 1201), load_records(conn, 1201))
    assert out["trimp"]["method"] == "samples"
    assert out["trimp"]["resting_hr"]["source"] == "manual"
    assert out["hr_tss"]["value"] == pytest.approx(100, abs=0.1)
    p = out["power"]
    assert p["np_w"] == 300 and p["intensity_factor"] == 1.0 and p["tss"] == pytest.approx(100)
    assert p["ftp"]["value"] == 300
    assert out["garmin"]["training_load"] == 100
    assert out["own_history"]["training_load"]["n"] == 0


@pytest.mark.db
def test_session_effort_without_thresholds_or_records(conn) -> None:
    payload = synthetic.activity(1202, start_local=f"{D} 09:00:00", start_gmt=f"{D} 08:00:00")
    store.upsert_activity(conn, payload, source="test")
    activity = get_activity(conn, 1202)
    out = ef.session_effort(conn, activity, activity_extras(conn, 1202), None)
    assert out["trimp"]["value"] is None and "needs resting_hr" in out["trimp"]["note"]
    assert out["hr_tss"]["note"] == "no lthr stored" and out["power"] is None
    thresholds(conn)
    out = ef.session_effort(conn, activity, activity_extras(conn, 1202), None)
    # the payload: average HR 140, moving 2950 s
    expected = ef.trimp_from_average(140, 2950 / 60, 50, 190)
    assert out["trimp"]["method"] == "average_hr"
    assert out["trimp"]["value"] == pytest.approx(expected, abs=0.1)


@pytest.mark.db
def test_period_effort(conn) -> None:
    thresholds(conn)
    for k, day in enumerate((D, D - timedelta(days=2), D - timedelta(days=20))):
        payload = synthetic.activity(
            1300 + k,
            start_local=f"{day} 09:00:00",
            start_gmt=f"{day} 08:00:00",
            activityTrainingLoad=50.0 + k,
        )
        store.upsert_activity(conn, payload, source="test")
    out = ef.period_effort(conn, days=7, end=D)
    assert [s["id"] for s in out["sessions"]] == [1301, 1300]
    one = ef.trimp_from_average(140, 2950 / 60, 50, 190)
    assert out["sessions"][0]["trimp"] == pytest.approx(one, abs=0.1)
    t = out["totals"]
    assert t["n"] == 2 and t["training_load"] == 101 and t["trimp"] == pytest.approx(2 * one, 0.01)
    assert t["hr_tss"] == pytest.approx(2 * ef.hr_tss(one, 170, 50, 190), abs=0.2)
    assert out["threshold_sources"]["lthr"] == ["manual"]
    assert ef.period_effort(conn, days=7, end=D, sports=["ride"])["totals"]["n"] == 0
