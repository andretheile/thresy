from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from tests import synthetic
from thresy import store
from thresy.fit import Lap, Length, Record

D = date(2030, 1, 2)


# Pure mapping ---------------------------------------------------------------------------------


def test_activity_row_maps_summary_fields() -> None:
    row = store.activity_row(synthetic.activity(1001))
    assert row["id"] == 1001
    assert row["start_utc"] == datetime(2030, 1, 2, 6, 0, tzinfo=UTC)
    assert row["start_local"] == datetime(2030, 1, 2, 7, 0)
    assert row["local_date"] == D
    assert row["type"] == "running" and row["is_run"] is True
    assert row["distance_m"] == 10000.0
    assert (row["duration_s"], row["moving_s"], row["elapsed_s"]) == (3000.0, 2950.0, 3060.0)
    assert row["avg_cadence_spm"] == 170.0
    assert row["location"] == "Sample Town"


def test_activity_row_sport_family() -> None:
    row = store.activity_row(synthetic.activity(1001))
    assert (row["sport"], row["is_run"]) == ("run", True)
    for key, parent, sport in (
        ("trail_running", 1, "run"),
        ("obstacle_run", 1, "run"),  # not a run before 0006
        ("road_biking", 2, "ride"),
        ("lap_swimming", 26, "swim"),
        ("hiking", 17, "walk"),
        ("strength_training", 29, "strength"),
        ("brand_new_type", 2, "ride"),
        ("brand_new_type", 17, "other"),
    ):
        payload = synthetic.activity(1, type_key=key)
        payload["activityType"]["parentTypeId"] = parent
        row = store.activity_row(payload)
        assert (row["sport"], row["is_run"]) == (sport, sport == "run"), key


RIDE_SUMMARY = {
    "averageSpeed": 8.25,
    "maxSpeed": 15.5,
    "averageBikingCadenceInRevPerMinute": 88.0,
    "avgPower": 210.0,
    "maxPower": 650.0,
    "normPower": 228.0,
    "max20MinPower": 241.0,
    "intensityFactor": 0.82,
    "trainingStressScore": 95.5,
    "moderateIntensityMinutes": 20,
    "vigorousIntensityMinutes": 70,
    "strokes": 4321.0,  # Garmin counts strokes on rides too
    "poolLength": 2500.0,
}
SWIM_SUMMARY = {
    "averageSpeed": 0.9,
    "maxSpeed": 1.2,
    "poolLength": 2500.0,
    "unitOfPoolLength": {"unitId": 1, "unitKey": "meter", "factor": 100.0},
    "activeLengths": 40,
    "strokes": 720.0,
    "avgStrokes": 18.0,
    "avgStrokeDistance": 1.39,
    "averageSwimCadenceInStrokesPerMinute": 30.0,
    "averageSwolf": 46.0,
    "moderateIntensityMinutes": 25,
}
STRENGTH_SUMMARY = {"totalSets": 12, "totalReps": 120.0, "activeSets": 10}


def _payload(type_key: str, parent: int, activity_id: int = 1, **extra: object) -> dict:
    payload = synthetic.activity(activity_id, type_key=type_key, distance=1000.0, **extra)
    payload["activityType"]["parentTypeId"] = parent
    for key in ("averageRunningCadenceInStepsPerMinute", "avgPower"):
        payload.pop(key, None)
    payload.update(extra)
    return payload


def test_activity_row_ride_metrics() -> None:
    row = store.activity_row(_payload("road_biking", 2, **RIDE_SUMMARY))
    assert (row["sport"], row["is_run"]) == ("ride", False)
    assert (row["avg_speed_mps"], row["max_speed_mps"]) == (8.25, 15.5)
    assert row["avg_cadence_rpm"] == 88.0 and row["avg_cadence_spm"] is None
    assert (row["avg_power_w"], row["max_power_w"]) == (210.0, 650.0)
    assert (row["norm_power_w"], row["max20_power_w"]) == (228.0, 241.0)
    assert (row["intensity_factor"], row["tss"]) == (0.82, 95.5)
    assert (row["moderate_minutes"], row["vigorous_minutes"]) == (20, 70)
    # swim columns and strokes stay empty on a ride
    for column in (
        "pool_length_m", "pool_length_unit", "active_lengths", "strokes",
        "avg_strokes_per_length", "avg_stroke_distance_m", "avg_stroke_rate", "avg_swolf",
    ):  # fmt: skip
        assert row[column] is None, column
    assert row["total_sets"] is row["total_reps"] is None


def test_activity_row_pool_swim_metrics() -> None:
    row = store.activity_row(_payload("lap_swimming", 26, **SWIM_SUMMARY))
    assert row["sport"] == "swim"
    assert row["pool_length_m"] == 25.0  # Garmin sends centimetres
    assert row["pool_length_unit"] == "meter"
    assert (row["active_lengths"], row["strokes"]) == (40, 720)
    assert row["avg_strokes_per_length"] == 18.0
    assert row["avg_stroke_distance_m"] == 1.39
    assert (row["avg_stroke_rate"], row["avg_swolf"]) == (30.0, 46.0)
    assert row["avg_speed_mps"] == 0.9 and row["moderate_minutes"] == 25
    assert row["avg_cadence_rpm"] is None and row["vigorous_minutes"] is None


def test_activity_row_strokes_and_strength() -> None:
    row = store.activity_row(_payload("indoor_rowing", 29, strokes=850.0, poolLength=2500.0))
    assert (row["sport"], row["strokes"], row["pool_length_m"]) == ("row", 850, None)
    row = store.activity_row(_payload("strength_training", 29, **STRENGTH_SUMMARY))
    assert (row["sport"], row["total_sets"], row["total_reps"]) == ("strength", 12, 120)


def test_activity_row_takes_only_json_numbers_for_new_columns() -> None:
    row = store.activity_row(
        _payload("cycling", 2, averageSpeed="8.0", maxPower=True, normPower={"value": 1})
    )
    assert row["avg_speed_mps"] is row["max_power_w"] is row["norm_power_w"] is None
    row = store.activity_row(_payload("lap_swimming", 26, unitOfPoolLength="meter"))
    assert row["pool_length_unit"] is None and row["pool_length_m"] is None


def test_activity_row_fallbacks_and_errors() -> None:
    p = synthetic.activity(1, type_key="cycling", startTimeLocal=None, duration=None)
    row = store.activity_row(p)
    assert row["is_run"] is False
    assert row["duration_s"] == p["elapsedDuration"]
    assert row["local_date"] == D  # from startTimeGMT
    with pytest.raises(ValueError, match="activityId"):
        store.activity_row({"activityName": "x"})
    with pytest.raises(ValueError, match="start time"):
        store.activity_row({"activityId": 5, "activityType": {"typeKey": "running"}})


def test_parse_garmin_time_formats() -> None:
    assert store.parse_garmin_time("2030-01-02T21:13:55.0", utc=True) == datetime(
        2030, 1, 2, 21, 13, 55, tzinfo=UTC
    )
    assert store.parse_garmin_time("2030-01-02 07:00:00", utc=False) == datetime(2030, 1, 2, 7)
    assert store.parse_garmin_time(1893564000000, utc=True) == datetime(2030, 1, 2, 6, tzinfo=UTC)
    assert store.parse_garmin_time(None, utc=True) is None


def test_sleep_stage_mapping() -> None:
    assert store.SLEEP_STAGES == {0: "deep", 1: "light", 2: "rem", 3: "awake"}
    payload = synthetic.sleep(D, levels=[(0, 10), (1, 20), (2, 30), (3, 5), (1, 10)])
    rows = store.sleep_level_rows(payload, D)
    durations: dict[str, float] = {}
    for r in rows:
        durations[r["stage"]] = (
            durations.get(r["stage"], 0) + (r["end_utc"] - r["start_utc"]).total_seconds()
        )
    dto = payload["dailySleepDTO"]
    assert durations["deep"] == dto["deepSleepSeconds"]
    assert durations["light"] == dto["lightSleepSeconds"]
    assert durations["rem"] == dto["remSleepSeconds"]
    assert durations["awake"] == dto["awakeSleepSeconds"]


def test_unknown_sleep_level_is_skipped() -> None:
    payload = synthetic.sleep(D, levels=[(1, 10), (7, 10)])
    rows = store.sleep_level_rows(payload, D)
    assert [r["level_raw"] for r in rows] == [1]


def test_is_real_sleep() -> None:
    assert store.is_real_sleep(synthetic.sleep(D))
    assert not store.is_real_sleep(synthetic.sleep(D, synced=False))
    assert not store.is_real_sleep({"error": "HTTPError"})
    assert not store.is_real_sleep(None)


def test_wellness_row_rejects_payload_for_another_day() -> None:
    with pytest.raises(ValueError, match="wake date"):
        store.wellness_row(D, sleep=synthetic.sleep(D - timedelta(days=1)))
    with pytest.raises(ValueError, match="wake date"):
        store.wellness_row(D, hrv=synthetic.hrv(D + timedelta(days=1)))


def test_wellness_row_steps_fallback_and_negative_stress() -> None:
    st = synthetic.stats(D, steps=None)
    st["averageStressLevel"] = -1
    row = store.wellness_row(D, stats=st, steps=[{"steps": 100}, {"steps": 250}])
    assert row["steps"] == 350
    assert "stress_avg" not in row


def test_garmin_personal_records() -> None:
    prs = store.garmin_personal_records(
        [
            {
                "typeId": 3,
                "value": 1500.0,
                "activityId": 77,
                "activityName": "Race",
                "activityStartDateTimeLocalFormatted": "2030-01-02T09:00:00.0",
            },
            {"typeId": 99, "value": 1.0, "activityId": 0},
        ]
    )
    assert prs[0] == store.PersonalRecord(
        key="garmin_3",
        label="5k",
        value=1500.0,
        activity_id=77,
        activity_name="Race",
        date=D,
        source="garmin_pr",
    )
    assert prs[1].label == "type_99" and prs[1].activity_id is None and prs[1].date is None


# Database -------------------------------------------------------------------------------------

pytestmark_db = pytest.mark.db


@pytestmark_db
def test_upsert_activity_is_idempotent(conn) -> None:
    payload = synthetic.activity(1001)
    assert store.upsert_activity(conn, payload, source="test") is True
    first = conn.execute("SELECT * FROM activities WHERE id = 1001").fetchone()
    assert store.upsert_activity(conn, payload, source="test") is False
    again = conn.execute("SELECT * FROM activities WHERE id = 1001").fetchone()
    assert again == first  # unchanged, updated_at did not move
    assert first["raw"]["activityName"] == "Morning Run"
    assert first["source"] == "test"
    assert conn.execute("SELECT count(*) AS n FROM activities").fetchone()["n"] == 1


@pytestmark_db
def test_upsert_activity_updates_but_keeps_records_flags(conn) -> None:
    store.upsert_activity(conn, synthetic.activity(1001), source="test")
    conn.execute("UPDATE activities SET has_records = true, fit_path = 'x.fit' WHERE id = 1001")
    store.upsert_activity(conn, synthetic.activity(1001, name="Renamed"), source="garmin")
    row = conn.execute("SELECT * FROM activities WHERE id = 1001").fetchone()
    assert row["name"] == "Renamed" and row["source"] == "garmin"
    assert row["has_records"] is True and row["fit_path"] == "x.fit"
    assert row["updated_at"] >= row["created_at"]


@pytestmark_db
def test_runs_view_pace(conn) -> None:
    store.upsert_activity(conn, synthetic.activity(1, distance=10000, moving=3000), source="t")
    store.upsert_activity(conn, synthetic.activity(2, distance=5000, moving=0), source="t")
    store.upsert_activity(conn, synthetic.activity(3, type_key="cycling"), source="t")
    store.upsert_activity(conn, synthetic.activity(4, distance=0), source="t")
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM runs").fetchall()}
    assert set(rows) == {1, 2, 4}
    assert rows[1]["distance_km"] == 10 and rows[1]["pace_s_per_km"] == 300
    assert rows[1]["pace"] == "5:00/km"
    assert rows[2]["pace_s_per_km"] == 600  # moving 0 -> duration (3000 s / 5 km)
    assert rows[2]["pace"] == "10:00/km"
    assert rows[4]["pace_s_per_km"] is None and rows[4]["pace"] is None


def _records(n: int) -> list[Record]:
    t0 = datetime(2030, 1, 2, 6, tzinfo=UTC)
    return [
        Record(
            ts=t0 + timedelta(seconds=i),
            elapsed_s=float(i),
            lat=10.0 + i * 1e-5,
            lon=20.0,
            alt_m=100.0,
            dist_m=3.0 * i,
            speed_mps=3.0,
            hr=120,
            cadence_spm=170.0,
            power_w=None,
            resp_rate=None,
            temp_c=None,
        )
        for i in range(n)
    ]


def _laps(n: int) -> list[Lap]:
    return [
        Lap(i + 1, None, 60.0, 60.0, 180.0, 3.0, 3.5, 120.0, 130.0, 170.0, None,
            1.0, 1.0, None, "active", "distance", None)
        for i in range(n)
    ]  # fmt: skip


def _pool_swim() -> tuple[list[Record], list[Lap], list[Length]]:
    """A 25 m pool swim as the FIT parser returns it: two freestyle lengths, a rest and one
    breaststroke length, a record at the end of each (stroke rate in ``cadence_rpm``) and one
    lap over everything. Built directly, so the store tests need no FIT parsing (fitdecode);
    tests/test_fit.py parses the same swim from a file."""
    t0 = datetime(2030, 1, 2, 6, tzinfo=UTC)
    pieces = (  # length_type, stroke, seconds, strokes, stroke rate
        ("active", "freestyle", 25, 18, 30.0),
        ("active", "freestyle", 24, 17, 31.0),
        ("idle", None, 30, None, None),
        ("active", "breaststroke", 32, 14, 22.0),
    )
    records, lengths = [], []
    start, dist = t0, 0.0
    for n, (kind, stroke, seconds, strokes, rate) in enumerate(pieces, start=1):
        speed = round(25.0 / seconds, 3) if kind == "active" else 0.0  # FIT has mm/s
        lengths.append(
            Length(n, start, float(seconds), float(seconds), kind, stroke, strokes, speed, rate)
        )
        start += timedelta(seconds=seconds)
        dist += 25.0 if kind == "active" else 0.0
        records.append(
            Record(
                ts=start,
                elapsed_s=(start - records[0].ts).total_seconds() if records else 0.0,
                lat=None,
                lon=None,
                alt_m=None,
                dist_m=dist,
                speed_mps=None,
                hr=120,
                cadence_spm=None,
                power_w=None,
                resp_rate=None,
                temp_c=None,
                cadence_rpm=rate,
            )
        )
    total = (start - t0).total_seconds()
    lap = Lap(1, t0, total, total, dist, None, None, None, None, None, None, None, None, None,
              None, None, None, avg_cadence_rpm=28.0)  # fmt: skip
    return records, [lap], lengths


@pytestmark_db
def test_replace_activity_records(conn) -> None:
    store.upsert_activity(conn, synthetic.activity(1001), source="test")
    assert (
        store.replace_activity_records(conn, 1001, _records(10), _laps(2), fit_path="a.fit") == 10
    )
    row = conn.execute("SELECT has_records, fit_path FROM activities WHERE id = 1001").fetchone()
    assert row == {"has_records": True, "fit_path": "a.fit"}
    # replacing again (fewer rows, no fit_path) is idempotent and keeps fit_path
    store.replace_activity_records(conn, 1001, _records(5), _laps(1))
    count = conn.execute("SELECT count(*) AS n FROM activity_records").fetchone()["n"]
    laps = conn.execute("SELECT count(*) AS n FROM activity_laps").fetchone()["n"]
    assert (count, laps) == (5, 1)
    rec = conn.execute("SELECT * FROM activity_records ORDER BY ts LIMIT 1").fetchone()
    assert rec["hr"] == 120 and rec["lat"] == pytest.approx(10.0)
    assert conn.execute("SELECT fit_path FROM activities").fetchone()["fit_path"] == "a.fit"
    store.replace_activity_records(conn, 1001, [], [])
    assert conn.execute("SELECT has_records FROM activities").fetchone()["has_records"] is False


@pytestmark_db
def test_upsert_activity_stores_sport_columns(conn) -> None:
    assert store.upsert_activity(conn, _payload("lap_swimming", 26, **SWIM_SUMMARY), source="t")
    row = conn.execute("SELECT * FROM activities WHERE id = 1").fetchone()
    expected = store.activity_row(_payload("lap_swimming", 26, **SWIM_SUMMARY))
    for column in store.ACTIVITY_COLUMNS:
        if isinstance(expected[column], float):
            assert row[column] == pytest.approx(expected[column], rel=1e-6), column
        else:
            assert row[column] == expected[column], column
    # the same payload again changes nothing
    assert not store.upsert_activity(conn, _payload("lap_swimming", 26, **SWIM_SUMMARY), source="t")
    assert conn.execute("SELECT updated_at FROM activities").fetchone() == {
        "updated_at": row["updated_at"]
    }


@pytestmark_db
def test_insert_without_sport_gets_it_from_type_and_raw(conn) -> None:
    """A writer that does not know the sport column yet still produces a valid row."""
    conn.execute(
        "INSERT INTO activities (id, local_date, type, is_run, raw, source) VALUES"
        " (1, '2030-01-02', 'running', true, NULL, 't'),"
        " (2, '2030-01-02', 'something_new', false, '{\"activityType\": {\"parentTypeId\": 2}}',"
        " 't'),"
        " (3, '2030-01-02', 'yoga', false, NULL, 't')"
    )
    sports = {r["id"]: r["sport"] for r in conn.execute("SELECT id, sport FROM activities")}
    assert sports == {1: "run", 2: "ride", 3: "mobility"}


@pytestmark_db
def test_training_log_view(conn) -> None:
    store.upsert_activity(conn, _payload("road_biking", 2, **RIDE_SUMMARY), source="t")
    store.upsert_activity(conn, synthetic.activity(2, distance=10000, moving=3000), source="t")
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM training_log ORDER BY id")}
    assert rows[1]["sport"] == "ride" and rows[1]["type"] == "road_biking"
    assert rows[1]["distance_km"] == 1 and rows[1]["norm_power_w"] == 228
    assert rows[1]["tss"] == pytest.approx(95.5) and rows[1]["avg_speed_mps"] == 8.25
    assert rows[2]["sport"] == "run" and rows[2]["distance_km"] == 10
    personal = {"name", "location", "fit_path", "raw", "lat", "lon"}
    assert not personal & set(rows[1])
    runs = [r["id"] for r in conn.execute("SELECT id FROM runs")]
    assert runs == [2]


@pytestmark_db
def test_bikes_view(conn) -> None:
    bike_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    items = [
        {"uuid": "11111111-2222-3333-4444-555555555555", "name": "Trainer", "gearType": "SHOES"},
        {"uuid": bike_uuid, "name": "Commuter", "gearType": "BIKE", "gearStatus": "active",
         "maxUsageDistanceMeters": 12_000_000},
        {"uuid": "bbbbbbbb-cccc-dddd-eeee-ffffffffffff", "name": "Old", "gearType": "bicycle"},
        {"uuid": "cccccccc-dddd-eeee-ffff-000000000000", "name": "Racket", "gearType": "OTHER"},
    ]  # fmt: skip
    store.upsert_gear(conn, items)
    store.upsert_gear_stats(conn, bike_uuid, {"totalDistance": 1_234_500.0, "totalActivities": 9})
    bikes = {r["name"]: r for r in conn.execute("SELECT * FROM bikes")}
    assert set(bikes) == {"Commuter", "Old"}
    assert bikes["Commuter"]["total_distance_km"] == pytest.approx(1234.5)
    assert bikes["Commuter"]["max_distance_km"] == pytest.approx(12000)
    assert bikes["Commuter"]["status"] == "ACTIVE"
    shoes = conn.execute("SELECT * FROM shoes").fetchall()
    assert set(bikes["Old"]) == set(shoes[0])  # same columns as shoes


@pytestmark_db
def test_replace_activity_records_with_rpm_cadence_and_lengths(conn) -> None:
    store.upsert_activity(conn, _payload("lap_swimming", 26, **SWIM_SUMMARY), source="t")
    records, laps, swim_lengths = _pool_swim()
    n = store.replace_activity_records(conn, 1, records, laps, lengths=swim_lengths)
    assert n == 4
    cadence = conn.execute(
        "SELECT cadence_spm, cadence_rpm FROM activity_records ORDER BY ts"
    ).fetchall()
    assert [(r["cadence_spm"], r["cadence_rpm"]) for r in cadence] == [
        (None, 30), (None, 31), (None, None), (None, 22),
    ]  # fmt: skip
    assert conn.execute("SELECT avg_cadence_rpm FROM activity_laps").fetchone() == {
        "avg_cadence_rpm": 28
    }
    lengths = conn.execute("SELECT * FROM activity_lengths ORDER BY length_no").fetchall()
    assert [r["length_no"] for r in lengths] == [1, 2, 3, 4]
    assert lengths[0] == {
        "activity_id": 1,
        "length_no": 1,
        "start_utc": datetime(2030, 1, 2, 6, tzinfo=UTC),
        "duration_s": 25.0,
        "elapsed_s": 25.0,
        "length_type": "active",
        "stroke": "freestyle",
        "strokes": 18,
        "avg_speed_mps": 1.0,
        "avg_stroke_rate": 30.0,
    }
    assert [r["length_type"] for r in lengths] == ["active", "active", "idle", "active"]

    # lengths=None (a caller that does not parse them) keeps the stored lengths
    store.replace_activity_records(conn, 1, records, laps)
    assert conn.execute("SELECT count(*) AS n FROM activity_lengths").fetchone()["n"] == 4
    one = [Length(1, None, 20.0, 20.0, "active", "butterfly", 12, 1.25, 36.0)]
    store.replace_activity_records(conn, 1, records, laps, lengths=one)
    assert conn.execute("SELECT stroke FROM activity_lengths").fetchall() == [
        {"stroke": "butterfly"}
    ]
    store.replace_activity_records(conn, 1, [], [], lengths=[])
    assert conn.execute("SELECT count(*) AS n FROM activity_lengths").fetchone()["n"] == 0
    # lengths go with their activity
    store.replace_activity_records(conn, 1, records, laps, lengths=swim_lengths)
    conn.execute("DELETE FROM activities WHERE id = 1")
    assert conn.execute("SELECT count(*) AS n FROM activity_lengths").fetchone()["n"] == 0


@pytestmark_db
def test_replace_activity_records_needs_activity(conn) -> None:
    with pytest.raises(LookupError):
        store.replace_activity_records(conn, 424242, _records(1), [])


@pytestmark_db
def test_upsert_wellness_full_night(conn) -> None:
    result = store.upsert_wellness(
        conn, D, sleep=synthetic.sleep(D), hrv=synthetic.hrv(D), stats=synthetic.stats(D)
    )
    assert result.sleep_arrived is True and result.sleep_synced_at is not None
    row = conn.execute("SELECT * FROM wellness_daily WHERE wake_date = %s", (D,)).fetchone()
    assert row["sleep_score"] == 80 and row["sleep_s"] > 0
    assert row["deep_s"] + row["light_s"] + row["rem_s"] == row["sleep_s"]
    assert row["sleep_end_utc"] > row["sleep_start_utc"]
    assert (row["hrv_night_avg"], row["hrv_status"]) == (60, "BALANCED")
    assert (row["hrv_balanced_low"], row["hrv_balanced_high"]) == (50, 70)
    assert (row["steps"], row["resting_hr"], row["stress_avg"]) == (8000, 50, 30)
    assert row["body_battery_charged"] == 60
    assert row["raw_sleep"]["dailySleepDTO"]["calendarDate"] == D.isoformat()
    levels = conn.execute("SELECT count(*) AS n FROM sleep_levels WHERE wake_date = %s", (D,))
    readings = conn.execute("SELECT count(*) AS n FROM hrv_readings WHERE wake_date = %s", (D,))
    assert levels.fetchone()["n"] == 7 and readings.fetchone()["n"] == 4


@pytestmark_db
def test_upsert_wellness_is_idempotent(conn) -> None:
    args = {"sleep": synthetic.sleep(D), "hrv": synthetic.hrv(D), "stats": synthetic.stats(D)}
    first = store.upsert_wellness(conn, D, **args)
    snapshot = conn.execute("SELECT * FROM wellness_daily").fetchall()
    levels = conn.execute("SELECT * FROM sleep_levels ORDER BY start_utc").fetchall()
    second = store.upsert_wellness(conn, D, **args)
    assert second.sleep_arrived is False
    assert second.sleep_synced_at == first.sleep_synced_at
    after = conn.execute("SELECT * FROM wellness_daily").fetchall()
    strip = lambda rows: [{k: v for k, v in r.items() if k != "updated_at"} for r in rows]  # noqa: E731
    assert strip(after) == strip(snapshot)
    assert conn.execute("SELECT * FROM sleep_levels ORDER BY start_utc").fetchall() == levels


@pytestmark_db
def test_sleep_synced_at_is_set_only_when_real_sleep_first_arrives(conn) -> None:
    pending = store.upsert_wellness(conn, D, sleep=synthetic.sleep(D, synced=False))
    assert pending.sleep_arrived is False and pending.sleep_synced_at is None
    row = conn.execute("SELECT sleep_s, sleep_synced_at FROM wellness_daily").fetchone()
    assert row == {"sleep_s": None, "sleep_synced_at": None}

    when = datetime(2030, 1, 2, 7, 30, tzinfo=UTC)
    arrived = store.upsert_wellness(conn, D, sleep=synthetic.sleep(D), synced_at=when)
    assert arrived.sleep_arrived is True and arrived.sleep_synced_at == when

    later = store.upsert_wellness(conn, D, sleep=synthetic.sleep(D, score=90))
    assert later.sleep_arrived is False and later.sleep_synced_at == when
    assert conn.execute("SELECT sleep_score FROM wellness_daily").fetchone()["sleep_score"] == 90

    # a placeholder after real data neither erases the night nor its raw payload
    store.upsert_wellness(conn, D, sleep=synthetic.sleep(D, synced=False))
    row = conn.execute("SELECT sleep_s, raw_sleep FROM wellness_daily").fetchone()
    assert row["sleep_s"] > 0 and "sleepLevels" in row["raw_sleep"]
    assert conn.execute("SELECT count(*) AS n FROM sleep_levels").fetchone()["n"] == 7


@pytestmark_db
def test_wake_date_keys_last_night_to_today(conn) -> None:
    yesterday, today = D - timedelta(days=1), D
    store.upsert_wellness(conn, yesterday, sleep=synthetic.sleep(yesterday, score=60))
    store.upsert_wellness(conn, today, sleep=synthetic.sleep(today, score=85))
    row = conn.execute(
        "SELECT sleep_score, sleep_end_utc FROM wellness_daily WHERE wake_date = %s", (today,)
    ).fetchone()
    assert row["sleep_score"] == 85
    assert row["sleep_end_utc"].date() == today  # the night that ended on the wake date
    stages = conn.execute(
        "SELECT DISTINCT wake_date FROM sleep_levels WHERE start_utc >= %s",
        (datetime.combine(today, datetime.min.time(), tzinfo=UTC) - timedelta(hours=3),),
    ).fetchall()
    assert [r["wake_date"] for r in stages] == [today]


@pytestmark_db
def test_steps_never_decrease(conn) -> None:
    store.upsert_wellness(conn, D, stats=synthetic.stats(D, steps=5000))
    store.upsert_wellness(conn, D, stats=synthetic.stats(D, steps=3000))
    assert conn.execute("SELECT steps FROM wellness_daily").fetchone()["steps"] == 5000
    store.upsert_wellness(conn, D, stats=synthetic.stats(D, steps=None))
    assert conn.execute("SELECT steps FROM wellness_daily").fetchone()["steps"] == 5000
    store.upsert_wellness(conn, D, stats=synthetic.stats(D, steps=9000))
    assert conn.execute("SELECT steps FROM wellness_daily").fetchone()["steps"] == 9000


@pytestmark_db
def test_missing_values_do_not_overwrite(conn) -> None:
    store.upsert_wellness(conn, D, hrv=synthetic.hrv(D), stats=synthetic.stats(D))
    store.upsert_wellness(conn, D, hrv={"error": "HTTPError"}, stats=None)
    row = conn.execute("SELECT hrv_night_avg, resting_hr, raw_hrv FROM wellness_daily").fetchone()
    assert row["hrv_night_avg"] == 60 and row["resting_hr"] == 50
    assert row["raw_hrv"]["hrvSummary"]["status"] == "BALANCED"


def test_is_ok_payload() -> None:
    assert store.is_ok_payload({"calendarDate": D.isoformat()})
    assert not store.is_ok_payload({})
    assert not store.is_ok_payload({"error": "HTTPError"})
    assert not store.is_ok_payload(None)
    assert not store.is_ok_payload([{"steps": 1}])


@pytestmark_db
def test_empty_payloads_do_not_overwrite_raw_payloads(conn) -> None:
    sleep, hrv, stats = synthetic.sleep(D), synthetic.hrv(D), synthetic.stats(D)
    store.upsert_wellness(conn, D, sleep=sleep, hrv=hrv, stats=stats)
    store.upsert_wellness(conn, D, sleep={}, hrv={}, stats={})
    row = conn.execute("SELECT raw_sleep, raw_hrv, raw_stats FROM wellness_daily").fetchone()
    assert row["raw_sleep"] == sleep
    assert row["raw_hrv"] == hrv
    assert row["raw_stats"] == stats


@pytestmark_db
def test_hrv_readings_replaced_per_night(conn) -> None:
    store.upsert_wellness(conn, D, hrv=synthetic.hrv(D, values=[50, 51, 52, 53, 54]))
    store.upsert_wellness(conn, D, hrv=synthetic.hrv(D, values=[60, 61]))
    values = [r["value_ms"] for r in conn.execute("SELECT value_ms FROM hrv_readings ORDER BY ts")]
    assert values == [60, 61]


@pytestmark_db
def test_upsert_personal_records_is_idempotent(conn) -> None:
    pr = store.PersonalRecord("garmin_3", "5k", 1500.0, 77, "Race", D, "garmin_pr")
    assert store.upsert_personal_records(conn, [pr]) == 1
    store.upsert_personal_records(conn, [pr])
    better = store.PersonalRecord("garmin_3", "5k", 1450.0, 78, "Race 2", D, "garmin_pr")
    store.upsert_personal_records(conn, [better])
    rows = conn.execute("SELECT * FROM personal_records").fetchall()
    assert len(rows) == 1 and rows[0]["value"] == 1450.0 and rows[0]["activity_id"] == 78
    assert store.upsert_personal_records(conn, []) == 0


@pytestmark_db
def test_insert_event_dedupes(conn) -> None:
    first = store.insert_sleep_arrived(conn, D)
    assert isinstance(first, int)
    assert store.insert_sleep_arrived(conn, D) is None
    ev = conn.execute("SELECT * FROM events").fetchone()
    assert ev["kind"] == "sleep_arrived" and ev["dedupe_key"] == f"sleep:{D.isoformat()}"
    assert ev["payload"] == {"wake_date": D.isoformat()} and ev["processed_at"] is None

    assert store.insert_new_activity(conn, 1001, "running", True) is not None
    assert store.insert_new_activity(conn, 1001, "running", True) is None
    # without a dedupe key every insert is new
    assert store.insert_event(conn, "note") != store.insert_event(conn, "note")
    assert conn.execute("SELECT count(*) AS n FROM events").fetchone()["n"] == 4


@pytestmark_db
def test_sync_state_roundtrip(conn) -> None:
    assert store.get_sync_state(conn, "garmin.cursor") is None
    assert store.get_sync_state(conn, "garmin.cursor", {"x": 1}) == {"x": 1}
    store.set_sync_state(conn, "garmin.cursor", {"last": D, "n": 3})
    assert store.get_sync_state(conn, "garmin.cursor") == {"last": D.isoformat(), "n": 3}
    store.set_sync_state(conn, "garmin.cursor", [1, 2])
    assert store.get_sync_state(conn, "garmin.cursor") == [1, 2]
    assert conn.execute("SELECT count(*) AS n FROM sync_state").fetchone()["n"] == 1


@pytestmark_db
def test_store_calls_join_an_outer_transaction(conn) -> None:
    class Boom(Exception):
        pass

    with pytest.raises(Boom), conn.transaction():
        store.upsert_activity(conn, synthetic.activity(1001), source="test")
        store.insert_event(conn, "x", dedupe_key="k")
        raise Boom
    assert conn.execute("SELECT count(*) AS n FROM activities").fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM events").fetchone()["n"] == 0


@pytestmark_db
def test_gear_without_a_uuid_is_skipped(conn) -> None:
    # gearPk is Garmin's numeric key, not a UUID the gear calls accept.
    assert store.upsert_gear(conn, [{"gearPk": 12345, "gearType": "SHOES"}]) == 0
    assert conn.execute("SELECT count(*) AS n FROM gear").fetchone()["n"] == 0


@pytestmark_db
def test_gear_upsert_shoes_view_and_activity_links(conn) -> None:
    shoe_uuid = "11111111-2222-3333-4444-555555555555"
    bike_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    items = [
        {
            "uuid": shoe_uuid,
            "name": "Daily Trainer",
            "brand": "Acme",
            "model": "Stride 4",
            "gearType": "SHOES",
            "gearStatus": "ACTIVE",
            "firstUseDate": "2029-06-01",
            "maxUsageDistanceMeters": 800_000,
            "notes": "Easy and long runs",
        },
        {
            "uuid": bike_uuid,
            "name": "Commuter",
            "brand": "Acme",
            "model": "Gravel 1",
            "gearType": "BIKE",
            "gearStatus": "ACTIVE",
            "maxUsageDistanceMeters": 0,
        },
    ]
    assert store.upsert_gear(conn, items) == 2
    assert store.upsert_gear_stats(
        conn, shoe_uuid, {"uuid": shoe_uuid, "totalDistance": 412_500.0, "totalActivities": 38}
    )
    # Re-upserting gear without stats keeps the stored distance and count.
    assert store.upsert_gear(conn, [items[0]]) == 1

    shoes = conn.execute("SELECT * FROM shoes").fetchall()
    assert len(shoes) == 1
    assert shoes[0]["uuid"] == shoe_uuid
    assert shoes[0]["name"] == "Daily Trainer"
    assert shoes[0]["max_distance_km"] == pytest.approx(800.0)
    assert shoes[0]["total_distance_km"] == pytest.approx(412.5)
    assert shoes[0]["total_activities"] == 38

    store.upsert_activity(conn, synthetic.activity(1001), source="test")
    assert store.replace_activity_gear(conn, 1001, [shoe_uuid, "missing-uuid"]) == 1
    # link_gear_activities ignores activity IDs not stored in activities (no FK error).
    assert store.link_gear_activities(conn, shoe_uuid, [1001, 999_999]) == 0
    rows = conn.execute("SELECT activity_id, gear_uuid FROM activity_gear").fetchall()
    assert rows == [{"activity_id": 1001, "gear_uuid": shoe_uuid}]
