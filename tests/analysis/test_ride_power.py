"""The power curve, critical power and the FTP estimate (one function for power-curve and
thresholds-estimate)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from tests import garmin_synth as gs
from tests.analysis.sport_synth import (
    cp_session,
    critical_power_effort,
    ride,
    steady_rider,
    summary_ride,
)
from tests.analysis.synth import Phase, records
from thresy import store
from thresy.analysis import bests, ride_common, ride_power
from thresy.analysis import thresholds as th
from thresy.analysis import thresholds_estimate as te
from thresy.analysis.data import PAUSE_GAP_S, load_records

TODAY = date(2030, 6, 15)
SINCE = date(2030, 3, 18)  # 90 days up to TODAY


def test_constants_follow_the_record_frames() -> None:
    from thresy.analysis import data

    assert ride_common.PAUSE_GAP_S == PAUSE_GAP_S
    assert ride_common.MOVING_SPEED_MPS == data.MOVING_SPEED_MPS
    assert ride_power.MIN_POWER_SHARE == bests.MIN_POWER_SHARE


def test_critical_power_recovers_the_line() -> None:
    points = [(t, critical_power_effort(t)) for t in (180, 300, 420, 600, 900, 1200)]
    cp = ride_power.critical_power(points)
    assert cp["cp_w"] == pytest.approx(250.0, abs=0.1)
    assert cp["w_prime_kj"] == pytest.approx(20.0, abs=0.01)
    assert cp["r2"] == pytest.approx(1.0)
    assert ride_power.predicted(cp, 1200) == pytest.approx(266.67, abs=0.1)
    # too few points; bests that do not fall with duration
    assert "needs" in ride_power.critical_power(points[:2])["note"]
    flat = ride_power.critical_power([(t, 200.0) for t in (180, 300, 600)])
    assert flat["cp_w"] is None and "W'" in flat["note"]


@pytest.mark.db
def test_the_curve_of_a_ride_is_best_power_on_its_record_frame(conn) -> None:
    """The streamed arrays give what bests.best_power gives on the frame of load_records, with a
    watch pause, missing power and varying power."""
    phases = [
        Phase(300, speed=8.0, power=180.0),
        Phase(37, speed=9.0, power=420.0),
        Phase(120, speed=7.0, power=None),  # power dropped out: counts as 0
        Phase(600, speed=8.0, power=260.0),
        Phase(400, paused=True),
        Phase(250, speed=9.0, power=310.0),
        Phase(1500, speed=8.0, power=230.0),
    ]
    ride(conn, 1, date(2030, 5, 1), phases)
    rows = ride_power.ride_curves(conn, date(2030, 5, 1), date(2030, 5, 1))
    assert len(rows) == 1 and rows[0]["source"] == "records" and rows[0]["indoor"] is False
    df = load_records(conn, 1, ["power"])
    timer = df["timer"].to_numpy()
    power = df["power"].to_numpy()
    for d in ride_power.CURVE_DURATIONS_S:
        expected = bests.best_power(timer, power, d)
        got = rows[0]["mmp"][d]
        if expected is None:
            assert got is None, d
        else:
            assert got == pytest.approx(expected[0], abs=1e-6), d


@pytest.mark.db
def test_power_curve_with_indoor_outdoor_weight_and_last_season(conn) -> None:
    th.add(conn, "weight_kg", 70.0, valid_from=date(2029, 1, 1))
    ride(conn, 1, date(2030, 5, 1), cp_session(), name="Test day")
    # indoors: a short sprint and 2 min hard, nothing longer than the outdoor bests
    indoor = [
        Phase(600, speed=0.0, cad=90.0, power=150.0),
        Phase(5, speed=0.0, cad=120.0, power=1000.0),
        Phase(300, speed=0.0, cad=90.0, power=150.0),
        Phase(120, speed=0.0, cad=100.0, power=420.0),
        Phase(600, speed=0.0, cad=90.0, power=150.0),
    ]
    ride(conn, 2, date(2030, 6, 1), indoor, indoor=True, name="Trainer")
    # a ride without records: Garmin's bests count
    summary_ride(conn, 3, date(2030, 4, 10), maxAvgPower_30=600.0, maxAvgPower_3600=180.0)
    # a ride without power: not part of the curve
    ride(conn, 4, date(2030, 5, 20), [Phase(1800, speed=8.0, power=None)])
    # last season, the same dates a year earlier
    ride(conn, 5, date(2029, 5, 1), cp_session(cp=230.0), name="Last year")

    out = ride_power.power_curve(
        conn, since=SINCE, until=TODAY, today=TODAY, compare_last_season=True
    )
    assert out["rides"] == 3 and out["rides_by_source"] == {"records": 2, "garmin": 1}
    assert out["rides_indoor"] == 1
    assert out["weight"]["weight_kg"] == 70.0
    by = {r["duration_s"]: r for r in out["curve"]}
    assert [r["duration_s"] for r in out["curve"]] == list(ride_power.DURATIONS_S)
    assert by[5]["power_w"] == 1000.0 and by[5]["setting"] == "indoor"
    assert by[5]["activity_id"] == 2 and by[5]["w_per_kg"] == pytest.approx(1000 / 70, abs=0.01)
    assert by[30]["power_w"] == 600.0 and by[30]["source"] == "garmin"
    assert by[300]["power_w"] == pytest.approx(critical_power_effort(300), abs=0.1)
    assert by[300]["setting"] == "outdoor" and by[300]["local_date"] == date(2030, 5, 1)
    assert by[120]["indoor_best"]["power_w"] == 420.0
    assert by[120]["outdoor_best"]["activity_id"] == 1
    assert by[3600]["activity_id"] == 1  # the long ride holds more than Garmin's 180 W
    # last season: 20 W lower CP, so every best of 3 min or more is 20 W lower
    assert by[1200]["last_season"]["power_w"] == pytest.approx(
        critical_power_effort(1200, cp=230.0), abs=0.1
    )
    assert by[1200]["vs_last_season_w"] == pytest.approx(20.0, abs=0.1)
    ftp = out["ftp"]
    assert ftp["metric"] == "ftp_w" and ftp["method"] == "coggan_95pct_20min"
    assert ftp["value"] == round(critical_power_effort(1200) * 0.95)
    assert ftp["confidence"] == "normal"
    assert ftp["critical_power"]["cp_w"] == pytest.approx(250.0, abs=0.5)
    assert ftp["max_effort_check"]["share"] == pytest.approx(1.0, abs=0.01)
    assert out["last_season"]["ftp"]["value_w"] == round(critical_power_effort(1200, 230.0) * 0.95)
    text = ride_power.format_text(out)
    assert "W/kg" in text and "indoor" in text and "FTP estimate: 253 W" in text
    assert "critical power 250 W" in text and "2029" in text


@pytest.mark.db
def test_thresholds_estimate_gives_the_same_ftp(conn) -> None:
    ride(conn, 1, date(2030, 5, 1), cp_session())
    curve = ride_power.power_curve(conn, since=SINCE, until=TODAY, today=TODAY)["ftp"]
    estimate = te.estimate(conn, today=TODAY, sport="ride", days=89)
    (ftp,) = estimate["suggestions"]
    assert {k: v for k, v in ftp.items() if k not in ("change", "garmin_ftp")} == curve
    assert "coach athlete thresholds set ftp_w 253 --sport ride --from 2030-05-01" in ftp["command"]
    assert "alternative: critical power 250 W" in te.format_text(estimate)


@pytest.mark.db
def test_a_20_min_best_that_was_not_all_out_has_low_confidence(conn) -> None:
    # hard efforts of 3 to 15 min, and only a long steady ride for 20 min
    efforts = [Phase(600, speed=8.0, power=150.0)]
    for minutes in (3, 5, 7, 10, 15):
        efforts.append(Phase(minutes * 60, speed=10.0, power=critical_power_effort(minutes * 60)))
        efforts.append(Phase(1200, speed=7.0, power=100.0))
    ride(conn, 1, date(2030, 5, 1), efforts)
    ride(conn, 2, date(2030, 5, 8), [Phase(3600, speed=8.0, power=200.0)])
    ftp = ride_power.ftp_estimate(ride_power.period_curve(conn, SINCE, TODAY))
    assert ftp["method"] == "coggan_95pct_20min" and ftp["confidence"] == "low"
    assert ftp["power_20min_w"] < 0.9 * 266.67
    assert "not all-out" in ftp["confidence_note"]
    assert ftp["max_effort_check"]["predicted_20min_w"] == pytest.approx(266.67, abs=0.5)


@pytest.mark.db
def test_without_a_20_min_effort_the_ftp_comes_from_critical_power(conn) -> None:
    for n, minutes in enumerate((3, 5, 7, 10, 15), start=1):
        seconds = minutes * 60
        phases = [
            Phase(120, speed=8.0, power=120.0),
            Phase(seconds, speed=10.0, power=critical_power_effort(seconds)),
            Phase(60, speed=6.0, power=80.0),
        ]
        ride(conn, n, date(2030, 5, n), phases)
    ftp = ride_power.ftp_estimate(ride_power.period_curve(conn, SINCE, TODAY))
    assert ftp["method"] == "critical_power" and ftp["confidence"] == "low"
    assert ftp["value_w"] == 250 and ftp["valid_from"] == date(2030, 5, 5)
    assert "no effort of 20 min" in ftp["confidence_note"]
    assert ftp["best_20min"] is None


@pytest.mark.db
def test_no_power_says_so(conn) -> None:
    ride(conn, 1, date(2030, 5, 1), [Phase(1800, speed=8.0, power=None)])
    out = ride_power.power_curve(conn, since=SINCE, until=TODAY, today=TODAY)
    assert out["rides"] == 0 and out["ftp"] is None
    assert "no rides with power" in out["note"]
    assert "no rides with power" in ride_power.format_text(out)


@pytest.mark.db
def test_a_ride_without_gps_counts_as_indoor(conn) -> None:
    phases = [Phase(600, speed=8.0, power=200.0)]
    ride(conn, 1, date(2030, 5, 1), phases)
    recs = [replace(r, lat=None, lon=None) for r in records(phases)]
    store.replace_activity_records(conn, 1, recs, [])
    assert ride_common.is_indoor(conn, 1) is True
    summary_ride(conn, 2, date(2030, 5, 2), type_key="virtual_ride")
    summary_ride(conn, 3, date(2030, 5, 3))
    assert ride_common.is_indoor(conn, 2) is True and ride_common.is_indoor(conn, 3) is False


@pytest.mark.db
def test_a_steady_rider_gets_at_least_the_best_hour(conn) -> None:
    """Only steady rides: the best hour is close to the best 20 minutes, so 95 % of the 20
    minutes would fall below a power ridden for an hour."""
    steady_rider(conn)
    out = ride_power.power_curve(conn, since=SINCE, until=TODAY, today=TODAY)
    by = {r["duration_s"]: r["power_w"] for r in out["curve"]}
    assert (by[1200], by[1800], by[3600]) == (248.0, 246.0, 239.0)
    ftp = out["ftp"]
    assert ftp["method"] == "best_60min" and ftp["value"] == 239 and ftp["confidence"] == "low"
    assert ftp["valid_from"] == date(2030, 5, 20)
    check = ftp["curve_check"]
    assert check["hour_above_coggan"] and check["flat_20_30"] and check["share_60min"] == 0.964
    assert "true FTP is probably higher" in ftp["confidence_note"]
    assert "the best hour (239 W)" in ftp["confidence_note"]
    assert [e.get("power_60min_w") for e in ftp["evidence"]] == [239.0, None]
    assert ftp["evidence"][1]["power_20min_w"] == 248.0
    assert '--note "the best hour, 239 W on 2030-05-20: at least the FTP"' in ftp["command"]
    (same,) = te.estimate(conn, today=TODAY, sport="ride", days=89)["suggestions"]
    assert same["value"] == 239 and same["method"] == "best_60min"
    text = ride_power.format_text(out)
    assert "FTP estimate: 239 W (the best hour, at least" in text and "confidence low" in text


@pytest.mark.db
def test_a_flat_curve_from_20_to_30_min_lowers_the_confidence(conn) -> None:
    phases = [
        Phase(300, speed=8.0, power=150.0),
        Phase(1200, speed=9.0, power=250.0),
        Phase(600, speed=9.0, power=246.0),  # 30 min: 248.7 W, 99.5 % of the 20 min
        Phase(1800, speed=7.0, power=150.0),
    ]
    ride(conn, 1, date(2030, 5, 1), phases)
    ftp = ride_power.ftp_estimate(ride_power.period_curve(conn, SINCE, TODAY))
    assert ftp["method"] == "coggan_95pct_20min" and ftp["value_w"] == 238
    assert ftp["confidence"] == "low" and "flat from 20 to 30 min" in ftp["confidence_note"]
    assert ftp["curve_check"]["flat_20_30"] and not ftp["curve_check"]["hour_above_coggan"]


@pytest.mark.db
def test_an_all_out_profile_keeps_confidence_normal(conn) -> None:
    """All-out efforts on the critical-power line and an easier hour: 95 % of the 20 min."""
    ride(conn, 1, date(2030, 5, 1), cp_session())
    ride(conn, 2, date(2030, 5, 8), [Phase(3900, speed=8.0, power=215.0)])  # 81 % of the 20 min
    ftp = ride_power.ftp_estimate(ride_power.period_curve(conn, SINCE, TODAY))
    assert ftp["method"] == "coggan_95pct_20min" and ftp["confidence"] == "normal"
    assert ftp["value_w"] == 253 and ftp["value_w"] > ftp["best_60min"]["power_w"]
    check = ftp["curve_check"]
    assert not check["flat_20_30"] and not check["hour_above_coggan"]
    assert check["power_60min_w"] == 215.0 and check["share_30min"] < 0.98


@pytest.mark.db
def test_garmins_ftp_beside_the_estimate(conn) -> None:
    ride(conn, 1, date(2030, 5, 1), cp_session())
    out = ride_power.power_curve(conn, since=SINCE, until=TODAY, today=TODAY)
    assert out["garmin_ftp"] is None and "garmin_ftp" not in out["ftp"]
    gs.put(conn, "cycling_ftp", "current", gs.cycling_ftp(date(2030, 4, 20), 300))
    out = ride_power.power_curve(conn, since=SINCE, until=TODAY, today=TODAY)
    g = out["garmin_ftp"]
    assert g["value_w"] == 300 and g["date"] == date(2030, 4, 20) and g["stale"] is False
    assert g["vs_estimate_pct"] == round((300 - 253) / 253 * 100, 1)
    assert out["ftp"]["value"] == 253  # never mixed in
    text = ride_power.format_text(out)
    assert "Garmin's estimate: 300 W (2030-04-20), 19 % above this estimate; not part of it" in text
    (ftp,) = te.estimate(conn, today=TODAY, sport="ride", days=89)["suggestions"]
    assert ftp["garmin_ftp"] == g
    assert "Garmin's estimate: 300 W" in te.format_text(
        te.estimate(conn, today=TODAY, sport="ride", days=89)
    )
    stale = {**gs.cycling_ftp(date(2030, 6, 1), 240), "isStale": True}
    gs.put(conn, "cycling_ftp", "current", stale)
    g = ride_power.power_curve(conn, since=SINCE, until=TODAY, today=TODAY)["garmin_ftp"]
    assert g["stale"] is True and g["value_w"] == 240
    # Garmin's value from after the period's end is not shown for it
    early = ride_power.power_curve(
        conn, since=date(2030, 3, 1), until=date(2030, 5, 31), today=TODAY
    )
    assert early["garmin_ftp"] is None


@pytest.mark.db
def test_weight_from_a_garmin_weigh_in_unless_one_is_stored(conn) -> None:
    ride(conn, 1, date(2030, 5, 1), cp_session())
    day = date(2030, 4, 28)
    gs.put(conn, "weigh_ins", day.isoformat(), gs.weigh_ins_day(day, [gs.weigh_in(day, 72.5)]),
           day=day)  # fmt: skip
    out = ride_power.power_curve(conn, since=SINCE, until=TODAY, today=TODAY)
    by = {r["duration_s"]: r for r in out["curve"]}
    assert by[1200]["w_per_kg"] == round(by[1200]["power_w"] / 72.5, 2)
    # no weigh-in within 30 days of the period's end: the one of the newest best's day
    assert out["weight"]["date"] == day and "Garmin weigh-in 2030-04-28" in ride_power.format_text(
        out
    )
    assert ride_common.weight_on(conn, date(2030, 5, 1)) == {
        "weight_kg": 72.5,
        "source": "garmin_weigh_in",
        "date": day,
        "days_away": -3,
    }
    assert ride_common.weight_text(ride_common.weight_on(conn, date(2030, 5, 1))) == (
        "weight 72.5 kg (Garmin weigh-in 2030-04-28)"
    )
    th.add(conn, "weight_kg", 70.0, valid_from=date(2029, 1, 1))
    assert ride_common.weight_on(conn, date(2030, 5, 1))["source"] == "manual"
