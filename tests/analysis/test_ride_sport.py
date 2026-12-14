"""Ride climbs, cadence and indoor against outdoor on synthetic rides."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from tests.analysis.sport_synth import ride, summary_ride
from tests.analysis.synth import Phase
from thresy.analysis import ride_cadence, ride_climbs, ride_indoor
from thresy.analysis import thresholds as th
from thresy.analysis.data import get_activity, load_records

DAY = date(2030, 5, 1)
COLUMNS = ["dist", "speed", "hr", "power", "alt", "cad_rpm"]


def climb_ride(power: float | None = 300.0) -> list[Phase]:
    """10 min flat, 2 km at 6 % (+120 m) at 5 m/s in 400 s, 10 min down and flat."""
    return [
        Phase(600, speed=9.0, hr=125.0, cad=88.0, power=180.0),
        Phase(400, speed=5.0, hr=(150.0, 170.0), cad=75.0, power=power, grade=0.06),
        Phase(300, speed=12.0, hr=120.0, cad=None, power=0.0, grade=-0.06, direction=-1),
        Phase(300, speed=9.0, hr=120.0, cad=88.0, power=160.0, direction=-1),
    ]


@pytest.mark.db
def test_climbs_with_vam_power_and_weight(conn) -> None:
    th.add(conn, "weight_kg", 75.0, valid_from=date(2030, 1, 1))
    th.add(conn, "ftp_w", 280.0, valid_from=date(2030, 1, 1), sport="ride")
    ride(conn, 1, DAY, climb_ride())
    activity = get_activity(conn, 1)
    out = ride_climbs.ride_climbs(conn, activity, load_records(conn, 1, COLUMNS))
    (climb,) = out["climbs"]
    assert climb["gain_m"] == pytest.approx(120.0, abs=3.0)
    assert climb["vam_m_per_h"] == pytest.approx(120.0 / 400 * 3600, rel=0.05)  # ~1080 m/h
    assert climb["avg_power_w"] == pytest.approx(300.0, abs=1.0)
    assert climb["w_per_kg"] == pytest.approx(4.0, abs=0.02)
    assert climb["ftp_pct"] == pytest.approx(107.0, abs=1.0)
    assert 150 <= climb["avg_hr"] <= 170 and climb["cadence_rpm"] == pytest.approx(75.0, abs=0.5)
    assert out["weight"]["weight_kg"] == 75.0
    text = ride_climbs.format_text(out, "ride 1")
    assert "VAM" in text and "W/kg" in text and "4.0" in text


@pytest.mark.db
def test_climbs_without_power_or_weight(conn) -> None:
    ride(conn, 1, DAY, climb_ride(power=None))  # power on the flat, none on the climb
    out = ride_climbs.ride_climbs(conn, get_activity(conn, 1), load_records(conn, 1, COLUMNS))
    (climb,) = out["climbs"]
    assert climb["vam_m_per_h"] > 1000 and climb["avg_power_w"] is None
    assert climb["w_per_kg"] is None and out["weight"] is None
    no_power = [replace(p, power=None) for p in climb_ride()]
    ride(conn, 3, DAY, no_power, hour=14)
    out = ride_climbs.ride_climbs(conn, get_activity(conn, 3), load_records(conn, 3, COLUMNS))
    assert out["climbs"][0]["avg_power_w"] is None and "no power" in out["note"]
    flat = [Phase(1200, speed=9.0, power=200.0)]
    ride(conn, 2, DAY, flat)
    out = ride_climbs.ride_climbs(conn, get_activity(conn, 2), load_records(conn, 2, COLUMNS))
    assert out["climbs"] == [] and "no climb" in out["note"]


@pytest.mark.db
def test_cadence_bands_coasting_and_power(conn) -> None:
    th.add(conn, "ftp_w", 250.0, valid_from=date(2030, 1, 1), sport="ride")
    phases = [
        Phase(1200, speed=8.0, cad=85.0, power=150.0),  # 20 min at 80-89 rpm, Z2 (60 %)
        Phase(600, speed=9.0, cad=95.0, power=240.0),  # 10 min at 90-99 rpm, Z4 (96 %)
        Phase(300, speed=11.0, cad=None, power=0.0),  # 5 min coasting
        Phase(300, speed=6.0, cad=65.0, power=280.0),  # 5 min at 60-69 rpm, Z5 (112 %)
    ]
    ride(conn, 1, DAY, phases)
    rides = [{"id": 1, "local_date": DAY, "name": "x", "type": "road_biking"}]
    out = ride_cadence.cadence(conn, rides, ftp_day=DAY, since=DAY, until=DAY)
    bands = {b["band"]: b for b in out["bands"]}
    assert bands["80-89"]["time_s"] == pytest.approx(1200, abs=2)
    assert bands["90-99"]["time_s"] == pytest.approx(600, abs=2)
    assert bands["60-69"]["time_s"] == pytest.approx(300, abs=2)
    assert out["coasting_s"] == pytest.approx(300, abs=2)
    assert out["avg_cadence_rpm"] == pytest.approx(
        (85 * 1200 + 95 * 600 + 65 * 300) / 2100, abs=0.5
    )
    assert out["power_model"] == "pct_ftp" and out["ftp"]["ftp_w"] == 250.0
    by = {p["band"]: p for p in out["by_power"] if p["time_s"]}
    assert set(by) == {"Z2", "Z4", "Z5"}
    assert by["Z2"]["avg_cadence_rpm"] == 85 and by["Z5"]["avg_cadence_rpm"] == 65
    text = ride_cadence.format_text(out, "ride 1")
    assert "80-89" in text and "coasting" in text


@pytest.mark.db
def test_cadence_without_ftp_uses_power_bands_and_says_when_there_is_none(conn) -> None:
    ride(conn, 1, DAY, [Phase(600, speed=8.0, cad=90.0, power=175.0)])
    ride(conn, 2, DAY, [Phase(600, speed=8.0, cad=None, power=175.0)], hour=12)
    rides = [{"id": i, "local_date": DAY, "name": "x", "type": "road_biking"} for i in (1, 2)]
    out = ride_cadence.cadence(conn, rides, ftp_day=DAY, since=DAY, until=DAY)
    assert out["power_model"] == "watts" and out["rides_without_cadence"] == 1
    (band,) = [p for p in out["by_power"] if p["time_s"]]
    assert band["low_w"] == 150 and band["avg_cadence_rpm"] == 90
    none = ride_cadence.cadence(conn, rides[1:], ftp_day=DAY, since=DAY, until=DAY)
    assert none["rides"] == 0 and none["avg_cadence_rpm"] is None
    assert "no cadence" in none["note"]


def steady(hr: int) -> dict:
    """Summary keys of a steady 200 W ride at ``hr`` (max HR 195: cap 156 bpm)."""
    return {"averageHR": hr, "maxHR": 195, "avgPower": 200, "normPower": 200}


@pytest.mark.db
def test_indoor_outdoor_power_per_heartbeat(conn) -> None:
    # outdoors 200 W at 140 bpm, indoors 200 W at 150 bpm: less power per beat on the trainer
    for n in range(4):
        summary_ride(conn, 10 + n, date(2030, 4, 1 + n), **steady(140))
        summary_ride(conn, 20 + n, date(2030, 4, 10 + n), type_key="indoor_cycling", **steady(150))
    # a road bike on the trainer: no positions in its records
    trainer = [Phase(1800, speed=0.0, hr=150.0, power=200.0)]
    ride(conn, 30, date(2030, 4, 20), trainer, indoor=True, type_key="road_biking", **steady(150))
    out = ride_indoor.indoor_outdoor(conn, date(2030, 1, 1), date(2030, 6, 1))
    assert out["indoor"]["n"] == 5 and out["outdoor"]["n"] == 4
    assert out["outdoor"]["ef_median"] == pytest.approx(200 / 140, abs=0.005)
    assert out["indoor"]["ef_median"] == pytest.approx(200 / 150, abs=0.005)
    assert out["indoor_vs_outdoor_pct"] == pytest.approx((140 / 150 - 1) * 100, abs=0.2)
    assert out["few"] is False
    text = ride_indoor.format_text(out)
    assert "indoor" in text and "W per bpm" in text


@pytest.mark.db
def test_indoor_outdoor_with_one_side_missing(conn) -> None:
    summary_ride(conn, 1, date(2030, 4, 1), **steady(140))
    out = ride_indoor.indoor_outdoor(conn, date(2030, 1, 1), date(2030, 6, 1))
    assert out["indoor"]["n"] == 0 and out["indoor_vs_outdoor_pct"] is None
    assert out["few"] is True and out["note"]
    empty = ride_indoor.indoor_outdoor(conn, date(2029, 1, 1), date(2029, 6, 1))
    assert "no rides with heart rate" in empty["note"]
