"""Time in zones of one activity and over a period (``coach analysis zones``)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests import synthetic
from tests.analysis.synth import T0, Phase, frame, put_activity, records
from tests.analysis.test_session_common import activity
from thresy import store
from thresy.analysis import session_zones as sz
from thresy.analysis import thresholds as th

D = date(2030, 3, 4)
# 10 min at 5:30/km, HR 150, 250 W; 1 min standing; 10 min at 4:30/km, HR 185, 320 W
PHASES = [
    Phase(600, speed=1000 / 330, hr=150, power=250),
    Phase(60, speed=0.0, hr=120, power=0),
    Phase(600, speed=1000 / 270, hr=185, power=320),
]


def thresholds(conn) -> None:
    th.add(conn, "max_hr", 200, valid_from=D - timedelta(days=30))
    th.add(conn, "ftp_w", 300, valid_from=D - timedelta(days=30), sport="run")
    th.add(conn, "threshold_pace_s_per_km", 300, valid_from=D - timedelta(days=30), sport="run")


def seconds(item: dict) -> dict[int, float]:
    return {z["zone"]: z["time_s"] for z in item["zones"] if z["time_s"]}


@pytest.mark.db
def test_activity_zones_with_stored_thresholds(conn) -> None:
    thresholds(conn)
    out = sz.activity_zones(conn, activity(), "run", frame(records(PHASES)))
    hr, power, pace = out["hr"], out["power"], out["pace"]
    # HR 150 of 200 = 75 % (Z3, 70-80 %), 185 = 92.5 % (Z5), standing at 120 = 60 % (Z2)
    assert seconds(hr) == {3: 600, 2: 60, 5: 599}
    assert hr["model"] == "pct_max_hr" and hr["source"] == "manual"
    assert hr["basis"][0]["metric"] == "max_hr" and hr["basis"][0]["value"] == 200
    assert hr["text"].startswith("HR zones (pct_max_hr; max_hr 200 bpm manual)")
    # 250 W of 300 = 83 % (Z3), 320 W = 107 % (Z5), 0 W standing (Z1)
    assert seconds(power) == {3: 600, 1: 60, 5: 599}
    # 5:30/km is 110 % of a 5:00 threshold (Z3), 4:30/km 90 % (Z5); standing is missing
    assert seconds(pace) == {3: 600, 5: 599} and pace["missing_s"] == 60
    assert out["timer_s"] == 1259 and out["missing"] == {}


@pytest.mark.db
def test_activity_zones_say_what_is_missing(conn) -> None:
    df = frame(records([Phase(600, hr=150, power=None)]))
    out = sz.activity_zones(conn, activity(), "run", df)
    assert out["hr"] is None and out["missing"]["hr"] == "no max_hr stored or observed"
    assert out["power"] is None and out["missing"]["power"] == "no power in the records"
    assert out["missing"]["pace"] == "no threshold_pace_s_per_km stored for run"
    thresholds(conn)
    out = sz.activity_zones(conn, activity(), "run", df)
    assert out["missing"] == {"power": "no power in the records"}
    ride = sz.activity_zones(conn, activity(), "ride", df)
    assert ride["missing"]["pace"] == "pace zones are for run and walk"


@pytest.mark.db
def test_period_from_garmin_summaries(conn) -> None:
    for k, day in enumerate((D, D - timedelta(days=3), D - timedelta(days=40))):
        zones = {f"hrTimeInZone_{z}": 100.0 * z for z in range(1, 6)}
        if k == 0:
            zones |= {f"powerTimeInZone_{z}": 60.0 for z in range(1, 6)}
        payload = synthetic.activity(
            1000 + k,
            start_local=f"{day} 09:00:00",
            start_gmt=f"{day} 08:00:00",
            **zones,
        )
        store.upsert_activity(conn, payload, source="test")
    ride = synthetic.activity(
        1010, type_key="road_biking", start_local=f"{D} 10:00:00", start_gmt=f"{D} 09:00:00"
    )
    store.upsert_activity(conn, ride | {"hrTimeInZone_1": 999.0}, source="test")
    out = sz.period_zones(conn, days=7, end=D)
    assert out["source"] == "garmin" and out["activities"] == 2
    assert [z["time_s"] for z in out["hr"]["zones"]] == [200, 400, 600, 800, 1000]
    assert out["hr"]["activities"] == 2 and out["hr"]["total_s"] == 3000
    assert out["hr"]["zones"][4]["share"] == pytest.approx(1000 / 3000, abs=0.001)
    assert out["power"]["activities"] == 1 and out["power"]["total_s"] == 300
    every = sz.period_zones(conn, days=7, end=D, sport="all")
    assert every["activities"] == 3 and every["hr"]["zones"][0]["time_s"] == 200 + 999
    with pytest.raises(ValueError, match="unknown sport"):
        sz.period_zones(conn, days=7, end=D, sport="running")


@pytest.mark.db
def test_period_with_own_zones(conn) -> None:
    thresholds(conn)
    for k in range(3):
        t0 = T0 - timedelta(days=k)
        put_activity(conn, 1100 + k, records(PHASES, t0=t0), t0=t0)
    out = sz.period_zones(conn, days=7, end=D, own=True, limit=2)
    assert out["source"] == "own" and out["activities"] == 2 and out["considered"] == 3
    assert [a["id"] for a in out["per_activity"]] == [1100, 1101]
    assert {z["zone"]: z["time_s"] for z in out["hr"]["zones"] if z["time_s"]} == {
        2: 120,
        3: 1200,
        5: 1198,
    }
    assert out["hr"]["zone_sets"][0]["activities"] == 2
    assert out["pace"]["activities"] == 2
