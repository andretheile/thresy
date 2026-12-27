"""Apple Health exports of the iPhone app Health Auto Export. All values are made up."""

from __future__ import annotations

import copy
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from typer.testing import CliRunner

from tests import synthetic
from thresy import sports
from thresy import store as db_store
from thresy.config import get_settings
from thresy.importer import apple_health as health
from thresy.importer.cli import app

ZONE = ZoneInfo("Europe/Berlin")
MONDAY, TUESDAY = date(2030, 1, 7), date(2030, 1, 8)
NOW = datetime(2030, 1, 8, 9, 0, tzinfo=UTC)  # Tuesday, 10:00 in Berlin


def metric(name: str, units: str, *points: tuple[str, float], **extra: Any) -> dict[str, Any]:
    """Points as (day or time, value)."""
    return {
        "name": name,
        "units": units,
        "data": [
            {
                "date": f"{at} +0100" if " " in at else f"{at} 00:00:00 +0100",
                "qty": qty,
                "source": "Somebody's Watch",
                **extra,
            }
            for at, qty in points
        ],
    }


def export(*metrics: dict[str, Any], workouts: list[dict[str, Any]] | None = None) -> dict:
    return {"data": {"metrics": list(metrics), "workouts": workouts or []}}


NIGHT = {
    "date": "2030-01-08 00:00:00 +0100",
    "totalSleep": 7.0,
    "asleep": 0,
    "core": 4.5,
    "deep": 1.0,
    "rem": 1.5,
    "awake": 0.25,
    "inBed": 0,
    "sleepStart": "2030-01-07 23:00:00 +0100",
    "sleepEnd": "2030-01-08 06:15:00 +0100",
    "source": "Somebody's Watch",
}


def sleep(*points: dict[str, Any]) -> dict[str, Any]:
    return {"name": "sleep_analysis", "units": "hr", "data": list(points)}


WALK = {
    "id": "00000000-0000-4000-8000-000000000001",
    "name": "Outdoor Walk",
    "start": "2030-01-07 17:00:00 +0100",
    "end": "2030-01-07 18:00:00 +0100",
    "duration": 3300,
    "distance": {"qty": 5.5, "units": "km"},
    "activeEnergyBurned": {"qty": 1255.2, "units": "kJ"},
    "heartRate": {
        "min": {"qty": 80, "units": "bpm"},
        "avg": {"qty": 104.5, "units": "bpm"},
        "max": {"qty": 131, "units": "bpm"},
    },
    "elevationUp": {"qty": 40, "units": "m"},
    "stepCadence": {"qty": 108, "units": "count/min"},
    "stepCount": [
        {"date": "2030-01-07 17:00:00 +0100", "qty": 3000, "units": "count"},
        {"date": "2030-01-07 17:30:00 +0100", "qty": 2900.4, "units": "count"},
    ],
    "route": [{"latitude": 1.0, "longitude": 2.0, "timestamp": "2030-01-07 17:00:00 +0100"}],
}


def run(conn: Any, *exports: dict[str, Any], now: datetime = NOW) -> health.Result:
    return health.store(conn, [health.parse(e, ZONE) for e in exports], zone=ZONE, now=now)


def one(conn: Any, query: str, *args: Any) -> dict[str, Any]:
    row = conn.execute(query, args).fetchone()
    assert row is not None
    return row


# Reading --------------------------------------------------------------------------------------


def test_points_become_one_number_per_local_day() -> None:
    parsed = health.parse(
        export(
            metric(
                "step_count", "count", ("2030-01-07 08:00:00", 1000), ("2030-01-07 23:59:00", 5)
            ),
            metric("resting_heart_rate", "count/min", ("2030-01-07", 50), ("2030-01-07", 54)),
            metric(
                "weight_body_mass", "kg", ("2030-01-07 20:00:00", 80.5), ("2030-01-07 07:00:00", 80)
            ),
        ),
        ZONE,
    )
    assert parsed.days == {MONDAY: {"steps": 1005, "resting_hr": 52, "weight_kg": 80.5}}


@pytest.mark.parametrize(
    ("name", "unit", "sent", "column", "stored"),
    [
        ("walking_running_distance", "km", 5, "distance_m", 5000),
        ("walking_running_distance", "mi", 5, "distance_m", 8046.72),
        ("active_energy", "kJ", 4184, "active_kcal", 1000),
        ("active_energy_burned", "kcal", 500, "active_kcal", 500),
        ("weight_body_mass", "lb", 200, "weight_kg", 90.718474),
        ("apple_exercise_time", "min", 35, "exercise_min", 35),
        ("blood_oxygen_saturation", "%", 97, "spo2_pct", 97),
        ("blood_oxygen_saturation", "%", 0.97, "spo2_pct", 97),
        ("body_fat_percentage", "%", 0.22, "body_fat_pct", 22),
        ("heart_rate_variability", "ms", 41, "hrv_sdnn_ms", 41),
        ("vo2_max", "ml/(kg·min)", 38.5, "vo2max", 38.5),
        ("step_count", "count", "8123", "steps", 8123),
    ],
)
def test_units(name: str, unit: str, sent: Any, column: str, stored: float) -> None:
    parsed = health.parse(export(metric(name, unit, ("2030-01-07", sent))), ZONE)
    assert parsed.days[MONDAY][column] == pytest.approx(stored)


def test_what_cannot_be_read_is_left_out_and_counted() -> None:
    parsed = health.parse(
        export(
            metric("weight_body_mass", "stones", ("2030-01-07", 12)),
            metric("step_count", "count", ("2030-01-07", -5), ("2030-13-45", 5)),
            metric("resting_heart_rate", "count/min", ("2030-01-07", 900)),
            metric("step_count", "count", ("2030-01-08", float("nan"))),
            metric("sexual_activity", "count", ("2030-01-07", 1)),
            metric("dietary_alcohol", "count", ("2030-01-07", 1)),
            sleep({**NIGHT, "totalSleep": 0, "core": 0, "deep": 0, "rem": 0}),
            workouts=[{**WALK, "start": None}, {**WALK, "duration": None, "end": None}],
        ),
        ZONE,
    )
    assert (parsed.days, parsed.nights, parsed.workouts) == ({}, {}, [])
    assert (parsed.unusable, parsed.ignored_metrics) == (8, 2)


@pytest.mark.parametrize("payload", [None, [], "x", 5, {}, {"data": {}}, {"data": [1]}])
def test_other_json_is_refused(payload: Any) -> None:
    with pytest.raises(health.PayloadError, match="Health Auto Export"):
        health.parse(payload, ZONE)


def test_a_time_without_an_offset_is_the_athletes() -> None:
    sent = export(workouts=[{**WALK, "start": "2030-01-07 17:00:00", "end": "2030-01-07 18:00:00"}])
    (summary,) = health.parse(sent, ZONE).workouts
    assert summary["startTimeGMT"] == "2030-01-07 16:00:00"
    assert summary["startTimeLocal"] == "2030-01-07 17:00:00"


def test_nothing_personal_beyond_the_numbers_is_kept() -> None:
    parsed = health.parse(export(sleep(NIGHT), workouts=[WALK]), ZONE)
    text = json.dumps([parsed.nights[TUESDAY], parsed.workouts])
    assert "Somebody" not in text and "latitude" not in text and WALK["id"] not in text


def test_a_night_of_a_phone_without_stages() -> None:
    point = {"asleep": 6.5, "core": 0, "deep": 0, "rem": 0, "sleepEnd": NIGHT["sleepEnd"]}
    dto = health.parse(export(sleep(point)), ZONE).nights[TUESDAY]["dailySleepDTO"]
    assert dto["sleepTimeSeconds"] == 6.5 * 3600
    assert not {"deepSleepSeconds", "lightSleepSeconds", "remSleepSeconds"} & set(dto)


def segment(start: str, end: str, value: str, source: str = "Watch") -> dict[str, Any]:
    return {
        "startDate": f"{start}:00 +0100",
        "endDate": f"{end}:00 +0100",
        "qty": 1,
        "value": value,
        "source": source,
    }


def test_single_segments_become_the_night_with_its_stages() -> None:
    parsed = health.parse(
        export(
            sleep(
                segment("2030-01-07 22:50", "2030-01-07 23:00", "Awake"),
                segment("2030-01-07 23:00", "2030-01-08 01:00", "Core"),
                segment("2030-01-08 01:00", "2030-01-08 02:00", "Deep"),
                segment("2030-01-08 02:00", "2030-01-08 02:10", "Awake"),
                segment("2030-01-08 02:10", "2030-01-08 04:10", "REM"),
                segment("2030-01-07 22:00", "2030-01-08 07:00", "In Bed"),
                # the phone's own, longer guess at the same night, and a nap
                segment("2030-01-07 22:00", "2030-01-08 07:00", "Asleep", "Phone"),
                segment("2030-01-08 14:00", "2030-01-08 14:30", "Core"),
            )
        ),
        ZONE,
    )
    night = parsed.nights[TUESDAY]
    dto = night["dailySleepDTO"]
    assert list(parsed.nights) == [TUESDAY]
    assert dto["sleepTimeSeconds"] == 5 * 3600
    assert (dto["deepSleepSeconds"], dto["awakeSleepSeconds"]) == (3600, 600)
    assert [level["activityLevel"] for level in night["sleepLevels"]] == [1, 0, 3, 2]


def test_the_lines_of_a_shortcut_on_a_german_iphone() -> None:
    lines = """type|start|end|value|unit|source
steps|2030-01-07T00:00:00+01:00|2030-01-08T00:00:00+01:00|8123|count|
distance|2030-01-07T00:00:00+01:00|2030-01-08T00:00:00+01:00|6,25|km|
active_energy|2030-01-07T00:00:00+01:00|2030-01-08T00:00:00+01:00|1046|kJ|
heart_rate_variability|2030-01-07T00:00:00+01:00|2030-01-08T00:00:00+01:00|41.5|ms|
sleep|2030-01-07T23:00:00+01:00|2030-01-08T01:00:00+01:00|Kern||Watch | mine
sleep|2030-01-08T01:00:00+01:00|2030-01-08T02:00:00+01:00|Tief||Watch | mine
sleep|2030-01-08T02:00:00+01:00|2030-01-08T02:10:00+01:00|Wach||Watch | mine
sleep|2030-01-08T02:10:00+01:00|2030-01-08T04:10:00+01:00|REM||Watch | mine
sleep|2030-01-07T22:00:00+01:00|2030-01-08T07:00:00+01:00|Im Bett||Phone
sleep|2030-01-07T22:00:00+01:00|2030-01-08T07:00:00+01:00|Schlafend||Phone
sleep|2030-01-07T22:00:00+01:00|2030-01-08T07:00:00+01:00|||Phone
caffeine|2030-01-07T08:00:00+01:00|2030-01-07T08:00:00+01:00|95|mg|
not a line
"""
    parsed = health.parse({"shortcut": "health", "version": "1", "samples": lines}, ZONE)
    assert parsed.days == {
        MONDAY: {
            "steps": 8123,
            "distance_m": 6250,
            "active_kcal": 250,
            "hrv_sdnn_ms": 41.5,
        }
    }
    dto = parsed.nights[TUESDAY]["dailySleepDTO"]
    assert dto["sleepTimeSeconds"] == 5 * 3600
    assert (dto["deepSleepSeconds"], dto["awakeSleepSeconds"]) == (3600, 600)
    assert (parsed.ignored_metrics, parsed.unusable) == (1, 2)


@pytest.mark.parametrize(
    ("name", "key", "sport"),
    [
        ("Outdoor Run", "running", sports.RUN),
        ("Indoor Run", "indoor_running", sports.RUN),
        ("Outdoor Walk", "walking", sports.WALK),
        ("Hiking", "hiking", sports.WALK),
        ("Outdoor Cycling", "cycling", sports.RIDE),
        ("Indoor Cycling", "indoor_cycling", sports.RIDE),
        ("Hand Cycling", "hand_cycling", sports.RIDE),
        ("Pool Swim", "lap_swimming", sports.SWIM),
        ("Open Water Swim", "open_water_swimming", sports.SWIM),
        ("Rower", "rowing", sports.ROW),
        ("Cross Country Skiing", "cross_country_skiing_ws", sports.SKI),
        ("Traditional Strength Training", "strength_training", sports.STRENGTH),
        ("High Intensity Interval Training", "hiit", sports.CARDIO),
        ("Stair Stepper", "stair_climbing", sports.CARDIO),
        ("Climbing", "rock_climbing", sports.CLIMB),
        ("Mind & Body", "stretching", sports.MOBILITY),
        ("Swim Bike Run", "multi_sport", sports.MULTISPORT),
        ("Tennis", "tennis", sports.OTHER),
        ("Skating Sports", "skating", sports.OTHER),
        ("", "other", sports.OTHER),
        ("Laufen (Indoor)", "indoor_running", sports.RUN),
        ("Skilanglauf", "resort_skiing", sports.SKI),
        ("Gehen", "walking", sports.WALK),
        ("Radfahren", "cycling", sports.RIDE),
        ("Funktionales Krafttraining", "strength_training", sports.STRENGTH),
    ],
)
def test_workout_names(name: str, key: str, sport: str) -> None:
    assert health.type_key(name) == key
    assert sports.sport_of(key) == sport


def test_a_workout_of_export_version_1() -> None:
    old = {
        "name": "Running",
        "start": "2030-01-07 17:00:00 +0100",
        "end": "2030-01-07 17:30:00 +0100",
        "distance": {"qty": 3, "units": "mi"},
        "activeEnergy": {"qty": 300, "units": "kcal"},
        "elevation": {"ascent": 100, "descent": 90, "units": "ft"},
        "heartRateData": [
            {"date": "2030-01-07 17:00:00 +0100", "qty": 120},
            {"date": "2030-01-07 17:01:00 +0100", "qty": 140},
        ],
    }
    row = db_store.activity_row(health.parse(export(workouts=[old]), ZONE).workouts[0])
    assert row["is_run"] and row["duration_s"] == 1800 and row["calories"] == 300
    assert (row["avg_hr"], row["max_hr"]) == (130, 140)
    assert row["distance_m"] == pytest.approx(4828.032)
    assert row["elev_gain_m"] == pytest.approx(30.48)


# Storing --------------------------------------------------------------------------------------


@pytest.mark.db
def test_an_export_reaches_the_views_of_garmins_data(conn: Any) -> None:
    result = run(
        conn,
        export(
            metric("step_count", "count", ("2030-01-07", 9000), ("2030-01-08", 400.6)),
            metric("active_energy", "kcal", ("2030-01-07", 510)),
            metric("flights_climbed", "count", ("2030-01-07", 6)),
            metric("resting_heart_rate", "count/min", ("2030-01-08", 51)),
            metric("heart_rate_variability", "ms", ("2030-01-08", 44)),
            sleep(NIGHT),
            workouts=[WALK],
        ),
    )
    walk_id = health.ID_BASE + int(datetime(2030, 1, 7, 16, tzinfo=UTC).timestamp())
    assert (result.days, result.nights) == ([MONDAY, TUESDAY], [TUESDAY])
    assert (result.new_activities, result.unusable) == ([walk_id], 0)
    assert result.events == ["sleep:2030-01-08", f"activity:{walk_id}"]

    night = one(conn, "SELECT * FROM wellness WHERE wake_date = %s", TUESDAY)
    assert (night["sleep_s"], night["light_s"], night["awake_s"]) == (25200, 16200, 900)
    assert night["sleep_start_utc"] == datetime(2030, 1, 7, 22, tzinfo=UTC)
    assert (night["steps"], night["resting_hr"]) == (401, 51)
    assert night["hrv_night_avg"] is None  # SDNN is not rMSSD
    day = one(conn, "SELECT * FROM daily_activity WHERE day = %s", MONDAY)
    assert (day["steps"], day["active_kcal"], day["floors_up"]) == (9000, 510, 6)
    daily = one(conn, "SELECT * FROM apple_health_daily WHERE day = %s", TUESDAY)
    assert (daily["hrv_sdnn_ms"], daily["steps"]) == (44, 401)

    walk = one(conn, "SELECT * FROM training_log")
    assert (walk["id"], walk["sport"], walk["source"]) == (walk_id, "walk", "apple_health")
    assert (walk["distance_km"], walk["duration_s"], walk["calories"]) == (5.5, 3300, 300)
    assert walk["start_local"] == datetime(2030, 1, 7, 17)
    raw = one(conn, "SELECT raw FROM activities")["raw"]
    assert raw["steps"] == pytest.approx(5900.4)


@pytest.mark.db
def test_the_same_export_again_changes_nothing(conn: Any) -> None:
    sent = export(
        metric("step_count", "count", ("2030-01-07", 9000)), sleep(NIGHT), workouts=[WALK]
    )
    first = run(conn, sent)

    def stored() -> list[Any]:
        return [
            conn.execute(f"SELECT to_jsonb(t) - 'updated_at' AS r FROM {t} t").fetchall()
            for t in ("activities", "wellness_daily", "apple_health_daily", "events")
        ]

    before = stored()
    again = run(conn, sent)
    assert stored() == before
    assert (again.new_activities, again.events) == ([], [])
    assert again.updated_activities == first.new_activities


@pytest.mark.db
def test_a_later_export_completes_the_day(conn: Any) -> None:
    run(
        conn,
        export(
            metric("step_count", "count", ("2030-01-08", 3000)),
            metric("resting_heart_rate", "count/min", ("2030-01-08", 55)),
        ),
    )
    run(
        conn,
        export(
            metric("step_count", "count", ("2030-01-08", 200)),  # only what is new since then
            metric("resting_heart_rate", "count/min", ("2030-01-08", 52)),
            metric("active_energy", "kcal", ("2030-01-08", 90)),
        ),
    )
    daily = one(conn, "SELECT * FROM apple_health_daily")
    assert (daily["steps"], daily["resting_hr"], daily["active_kcal"]) == (3000, 52, 90)
    day = one(conn, "SELECT * FROM daily_activity")
    assert (day["steps"], day["active_kcal"]) == (3000, 90)


@pytest.mark.db
def test_half_a_night_does_not_replace_the_whole_one(conn: Any) -> None:
    half = {**NIGHT, "totalSleep": 5, "core": 3, "sleepStart": "2030-01-08 00:00:00 +0100"}
    run(conn, export(sleep(half)))
    run(conn, export(sleep(NIGHT)))
    assert run(conn, export(sleep(half))).nights == []
    row = one(conn, "SELECT sleep_s, sleep_start_utc FROM wellness_daily")
    assert row == {"sleep_s": 25200, "sleep_start_utc": datetime(2030, 1, 7, 22, tzinfo=UTC)}


@pytest.mark.db
def test_garmins_day_and_night_stay(conn: Any) -> None:
    db_store.upsert_wellness(
        conn,
        TUESDAY,
        sleep=synthetic.sleep(TUESDAY, score=70),
        stats=synthetic.stats(TUESDAY, steps=1200),
    )
    before = one(conn, "SELECT * FROM wellness_daily")
    result = run(conn, export(metric("step_count", "count", ("2030-01-08", 5000)), sleep(NIGHT)))
    assert one(conn, "SELECT * FROM wellness_daily") == before
    assert (result.nights, result.events) == ([], [])
    assert one(conn, "SELECT steps FROM apple_health_daily") == {"steps": 5000}


@pytest.mark.db
def test_a_workout_the_garmin_watch_recorded_too_is_left_out(conn: Any) -> None:
    db_store.upsert_activity(
        conn,
        synthetic.activity(
            9001,
            type_key="walking",
            start_local="2030-01-07 17:02:00",
            start_gmt="2030-01-07 16:02:00",
            duration=3400.0,
        ),
        source="garmin",
    )
    after = copy.deepcopy(WALK) | {
        "start": "2030-01-07 18:10:00 +0100",
        "end": "2030-01-07 18:40:00 +0100",
        "duration": 1800,
    }
    result = run(conn, export(workouts=[WALK, after]))
    assert (result.overlapping_workouts, len(result.new_activities)) == (1, 1)


@pytest.mark.db
def test_history_raises_no_events(conn: Any) -> None:
    result = run(conn, export(sleep(NIGHT), workouts=[WALK]), now=datetime(2030, 2, 1, tzinfo=UTC))
    assert (len(result.nights), len(result.new_activities), result.events) == (1, 1, [])
    assert one(conn, "SELECT count(*) AS n FROM events") == {"n": 0}


# The command ----------------------------------------------------------------------------------


@pytest.fixture
def cli(test_db: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("COACH_NO_DOTENV", "1")
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    monkeypatch.setenv("COACH_TZ", "Europe/Berlin")
    get_settings.cache_clear()
    yield CliRunner()
    get_settings.cache_clear()


@pytest.mark.db
def test_command_reads_stdin_and_files(conn: Any, cli: Any, tmp_path: Path) -> None:
    several = json.dumps([export(sleep(NIGHT)), export(workouts=[WALK])])
    done = cli.invoke(app, ["apple-health", "-", "--json"], input=several)
    assert done.exit_code == 0, done.output
    data = json.loads(done.stdout)
    assert data["nights"] == ["2030-01-08"] and len(data["new_activities"]) == 1

    file = tmp_path / "export.json"
    file.write_text(json.dumps(export(metric("step_count", "count", ("2030-01-07", 7000)))))
    done = cli.invoke(app, ["apple-health", str(file)])
    assert done.exit_code == 0
    assert "1 days, 0 nights, 0 new and 0 known workouts" in done.stdout


@pytest.mark.db
def test_command_stores_nothing_when_a_file_is_not_an_export(
    conn: Any, cli: Any, tmp_path: Path
) -> None:
    good, bad = tmp_path / "good.json", tmp_path / "bad.json"
    good.write_text(json.dumps(export(sleep(NIGHT))))
    bad.write_text('{"secret": 1')
    done = cli.invoke(app, ["apple-health", str(good), str(bad), "--json"])
    assert done.exit_code == 1
    assert json.loads(done.stdout) == {"error": f"{bad}: not JSON"}
    assert cli.invoke(app, ["apple-health", str(tmp_path / "none.json")]).exit_code == 1
    assert one(conn, "SELECT count(*) AS n FROM wellness_daily") == {"n": 0}
