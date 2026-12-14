"""The typed views over the stored Garmin feeds (migration 0012, docs/garmin-views.md)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests import garmin_synth as gs

pytestmark = pytest.mark.db

TODAY = date(2030, 6, 15)
VIEWS = (
    "garmin_training_readiness",
    "garmin_training_status",
    "garmin_race_predictions",
    "garmin_vo2max",
    "garmin_scores",
    "garmin_thresholds",
    "garmin_weather",
    "body_weight",
)
DAY_VIEWS = [v for v in VIEWS if v != "garmin_weather"]


def rows(conn, view: str) -> list[dict]:
    key = "activity_id" if view == "garmin_weather" else "calendar_date"
    return conn.execute(f"SELECT * FROM {view} ORDER BY {key}").fetchall()


def snapshot(conn) -> dict[str, list[dict]]:
    out = {}
    for view in VIEWS:
        found = rows(conn, view)
        out[view] = [{k: v for k, v in r.items() if k != "fetched_at"} for r in found]
    return out


def test_each_day_appears_once_from_the_newest_payload(conn) -> None:
    gs.scenario(conn, TODAY)
    first_daily = TODAY - timedelta(days=13)
    start = first_daily - timedelta(days=90)
    ready = rows(conn, "garmin_training_readiness")
    days = [r["calendar_date"] for r in ready]
    assert days == [start + timedelta(days=k) for k in range(104)]  # history + daily, once each
    today = ready[-1]
    # The wake-up calculation, not the later one after a run.
    assert today["score"] == gs.readiness_score(TODAY) and today["input_context"] == (
        "AFTER_WAKEUP_RESET"
    )
    assert today["level"] == "MODERATE" and today["sleep_factor_pct"] == 80
    assert today["hrv_factor"] == "GOOD" and today["recovery_time_min"] == 600
    assert today["acute_load"] == 420 and today["valid_sleep"] is True
    assert str(today["timestamp_local"]) == f"{TODAY.isoformat()} 06:10:00"

    status = {r["calendar_date"]: r for r in rows(conn, "garmin_training_status")}
    assert len(status) == 104
    now = status[TODAY]
    assert (now["status_code"], now["status"], now["status_feedback"]) == (
        7,
        "PRODUCTIVE",
        "PRODUCTIVE_2",
    )
    assert now["acwr"] == pytest.approx(1.13) and now["acute_load"] == 515
    assert (now["chronic_load"], now["chronic_load_min"], now["chronic_load_max"]) == (
        450,
        380,
        640,
    )
    assert now["since_date"] == first_daily and now["acwr_status"] == "OPTIMAL"
    assert now["load_aerobic_low"] == 600 and now["load_anaerobic_max"] == 300
    assert now["load_balance_feedback"] == "HIGH_AEROBIC_OVERAGE"
    old = status[start]
    assert old["acwr"] == pytest.approx(0.9) and old["load_aerobic_low"] is None  # history only

    pred = {r["calendar_date"]: r for r in rows(conn, "garmin_race_predictions")}
    assert pred[TODAY]["time_5k_s"] == 1280 and pred[start]["time_marathon_s"] == 12600
    vo2 = {r["calendar_date"]: r for r in rows(conn, "garmin_vo2max")}
    assert (vo2[TODAY]["run_vo2max_precise"], vo2[TODAY]["ride_vo2max_precise"]) == (52.0, 56.0)
    assert vo2[start]["run_vo2max"] == 51 and vo2[start]["ride_vo2max"] == 55
    scores = {r["calendar_date"]: r for r in rows(conn, "garmin_scores")}
    assert scores[TODAY]["endurance_score"] == 6630 and scores[TODAY]["hill_score"] == 73
    assert scores[TODAY]["hill_strength"] == 55 and scores[TODAY]["hill_endurance"] == 65
    thr = rows(conn, "garmin_thresholds")
    assert [r["calendar_date"] for r in thr] == [TODAY - timedelta(days=60),
                                                  TODAY - timedelta(days=40)]  # fmt: skip
    assert thr[0]["ride_ftp_w"] == 250 and thr[0]["lt_hr_bpm"] is None
    assert thr[1]["lt_hr_bpm"] == 171 and thr[1]["lt_speed_mps"] == pytest.approx(3.4)
    assert thr[1]["lt_speed_raw"] == pytest.approx(0.34) and thr[1]["run_ftp_w"] == 310
    weight = {r["calendar_date"]: r for r in rows(conn, "body_weight")}
    assert weight[first_daily]["weight_kg"] == 70.0  # the last weigh-in of the day
    assert weight[date(2030, 4, 1)]["weight_kg"] == 71.0  # from a history chunk


def test_old_and_scrubbed_payloads_give_the_same_rows(conn) -> None:
    gs.scenario(conn, TODAY, layout="old")
    old = snapshot(conn)
    conn.execute("TRUNCATE garmin_payloads")
    gs.scenario(conn, TODAY, layout="scrubbed")
    assert snapshot(conn) == old
    assert all(old[v] for v in DAY_VIEWS)


def test_the_primary_device_wins_and_a_newer_payload_replaces_an_older_one(conn) -> None:
    d = TODAY
    other = gs.status_record(d, code=4, phrase="MAINTAINING_4", device=gs.OTHER_DEVICE)
    gs.put_raw(conn, "training_status", d.isoformat(),
               gs.training_status(d, gs.status_record(d), other_status=other), day=d,
               fetched_at=gs.at(d, 8))  # fmt: skip
    assert rows(conn, "garmin_training_status")[0]["status"] == "PRODUCTIVE"
    # A history chunk fetched later holds the same day with another status: it is newer.
    later = gs.status_record(d, code=2, phrase="RECOVERY_2")
    gs.put_raw(conn, "training_status_history", f"{d}/{d}",
               gs.training_status_history(d, d, [later]), day=d,
               fetched_at=gs.at(d, 20))  # fmt: skip
    assert rows(conn, "garmin_training_status")[0]["status"] == "RECOVERY"
    # Readiness of a second tracker loses against the primary one.
    gs.put(conn, "training_readiness", d.isoformat(),
           [gs.readiness_record(d, 30, primary=False), gs.readiness_record(d, 70)], day=d,
           fetched_at=gs.at(d))  # fmt: skip
    assert rows(conn, "garmin_training_readiness")[0]["score"] == 70


def test_weather_in_fahrenheit_or_celsius(conn) -> None:
    from tests import synthetic
    from thresy import store

    for n in range(1, 6):
        store.upsert_activity(conn, synthetic.activity(n), source="test")
    # Garmin's activity weather: 20 °C (68 °F) with a dew point of 10 °C (50 °F), 52 %.
    gs.put(conn, "weather", "1", gs.weather(TODAY, 68, 50, 52), activity_id=1)
    gs.put(conn, "weather", "2", gs.weather(TODAY, 41, 41, 100), activity_id=2)  # ambiguous
    gs.put(conn, "weather", "3", gs.weather(TODAY, 90, 60, 37, apparent=93), activity_id=3)
    by_id = {r["activity_id"]: r for r in rows(conn, "garmin_weather")}
    one = by_id[1]
    assert (one["temp_unit"], one["temp_c"], one["dew_point_c"]) == ("F", 20.0, 10.0)
    assert one["humidity_pct"] == 52 and one["wind_speed"] == 6 and one["wind_compass"] == "sw"
    assert one["weather"] == "Partly Cloudy" and one["issued_at"].hour == 7
    assert by_id[2]["temp_unit"] == "F" and by_id[2]["temp_c"] == 5.0  # the others decide
    assert by_id[3]["apparent_temp_c"] == pytest.approx(33.9)
    assert not {"latitude", "longitude", "station", "lat", "lon"} & set(one)
    # A deployment whose weather comes in °C: the humidity says so.
    conn.execute("TRUNCATE garmin_payloads")
    gs.put(conn, "weather", "4", gs.weather(TODAY, 15, 10, 72), activity_id=4)
    gs.put(conn, "weather", "5", gs.weather(TODAY, 5, 5, 100), activity_id=5)
    by_id = {r["activity_id"]: r for r in rows(conn, "garmin_weather")}
    assert (by_id[4]["temp_unit"], by_id[4]["temp_c"]) == ("C", 15.0)
    assert (by_id[5]["temp_unit"], by_id[5]["temp_c"]) == ("C", 5.0)


def test_unexpected_shapes_empty_a_column_instead_of_breaking_the_view(conn) -> None:
    d = TODAY
    odd = gs.readiness_record(d, 50)
    odd.update(score="high", level=3, timestampLocal="yesterday", calendarDate="2030-02-30")
    fine = gs.readiness_record(d - timedelta(days=1), 55)
    fine.update(sleepScoreFactorPercent="80", validSleep="yes")
    gs.put(conn, "training_readiness", d.isoformat(), [odd, fine, 7, None, "x"], day=d)
    gs.put(conn, "training_readiness", "2030-06-13", {"unexpected": [1, 2]}, day=d)
    gs.put(conn, "race_predictions", d.isoformat(), {"calendarDate": d.isoformat(),
                                                     "time5K": "21:00"}, day=d)  # fmt: skip
    ready = rows(conn, "garmin_training_readiness")
    assert [r["calendar_date"] for r in ready] == [d - timedelta(days=1)]
    assert ready[0]["sleep_factor_pct"] is None and ready[0]["valid_sleep"] is None
    assert rows(conn, "garmin_race_predictions")[0]["time_5k_s"] is None
    for view in VIEWS:
        rows(conn, view)


def test_no_identity_columns_and_every_role_reads_them(conn, agent_conn, ro_conn) -> None:
    gs.scenario(conn, TODAY)
    for view in VIEWS:
        columns = {
            r["column_name"]
            for r in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
                (view,),
            ).fetchall()
        }
        assert columns, view
        assert not {c for c in columns if "user" in c or "device" in c or "profile" in c}
        assert not {"latitude", "longitude", "name", "raw"} & columns
        for role in (agent_conn, ro_conn):
            role.execute(f"SELECT * FROM {view} LIMIT 1").fetchall()
    found = ro_conn.execute(
        "SELECT score FROM garmin_training_readiness WHERE calendar_date = %s", (TODAY,)
    ).fetchone()
    assert found["score"] == gs.readiness_score(TODAY)
