"""The context of a night (thresy.analysis.night_context) in night and readiness (synthetic)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from typer.testing import CliRunner

from tests import synthetic
from tests.analysis import lifestyle_synth as ls_synth
from tests.analysis.recovery_synth import (
    D,
    alternating,
    before,
    put_day,
    put_history,
    readiness_history,
    stats_final,
)
from thresy import store
from thresy.analysis import night_context as nc
from thresy.analysis.cli import app
from thresy.config import get_settings

runner = CliRunner()
EVENING = D - timedelta(days=1)


@pytest.fixture
def env(monkeypatch, tmp_path, test_db):
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_LANGUAGE", "en")
    monkeypatch.setenv("COACH_TZ", "UTC")
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    monkeypatch.delenv("COACH_LIFESTYLE_TRACKING", raising=False)
    monkeypatch.delenv("COACH_CYCLE_TRACKING", raising=False)
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def tracking(env, *, lifestyle: bool = False, cycle: bool = False) -> None:
    env.setenv("COACH_LIFESTYLE_TRACKING", str(lifestyle).lower())
    env.setenv("COACH_CYCLE_TRACKING", str(cycle).lower())
    get_settings.cache_clear()


@pytest.fixture
def poor(conn):
    """readiness_history: a poor night to D after an easy morning run on D - 1."""
    readiness_history(conn)
    stats_final(conn, *before(D, 60))
    return conn


def run(*args: str) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def as_json(*args: str) -> dict:
    return json.loads(run(*args, "--json"))


def put_session(
    conn: Any, activity_id: int, day: date, at: time, minutes: int, load: float, **raw: Any
) -> None:
    """An activity starting at ``at`` (UTC) on ``day``; it ends a minute after ``minutes``."""
    start = datetime.combine(day, at, tzinfo=UTC)
    payload = synthetic.activity(
        activity_id,
        start_local=start.strftime("%Y-%m-%d %H:%M:%S"),
        start_gmt=start.strftime("%Y-%m-%d %H:%M:%S"),
        duration=minutes * 60.0,
        activityTrainingLoad=load,
        name="Evening Run",
        **raw,
    )
    store.upsert_activity(conn, payload, source="test")


@pytest.mark.db
def test_a_poor_night_after_a_hard_late_session_is_consistent_with_training(env, poor) -> None:
    # sleep starts 22:00 UTC on the evening; the session ends 21:31, 0.5 h before
    put_session(poor, 20_001, EVENING, time(21, 0), 30, 60.0, anaerobicTrainingEffect=3.1)
    ctx = as_json("readiness", "--date", D.isoformat())["context"]
    assert ctx["below_normal"] and ctx["below"] == ["hrv low", "resting_hr high", "sleep low"]
    assert ctx["training_explains"] is True
    assert ctx["explained_by"] == ["strain_day", "load_p90", "late_vigorous"]
    assert ctx["wording"] == "consistent with training"
    late = next(s for s in ctx["training"]["sessions"] if s["activity_id"] == 20_001)
    assert late["vigorous"] and late["late"] and late["hours_before_sleep"] == 0.5
    assert late["strain"] == ["anaerobic_te"] and late["end_local"] == "2030-03-03T21:31:00"
    assert ctx["training"]["day_load"]["load"] == 160.0
    assert ctx["training"]["day_load"]["at_or_above_p90"] is True  # 160 >= 150
    assert "lifestyle" not in ctx and "cycle" not in ctx

    text = run("readiness", "--date", D.isoformat())
    assert (
        "night context (HRV low, resting HR high, sleep low): consistent with training: a strain"
        " day (anaerobic TE); the day's load at or above your 90th percentile; a vigorous session"
        " ended 0.5 h before sleep"
    ) in text
    assert "Evening Run (hard: anaerobic TE; load 60; ended 21:31, 0.5 h before sleep)" in text
    night = run("night", "--date", D.isoformat())
    assert "night context (HRV low, resting HR high, sleep low): consistent with training" in night


@pytest.mark.db
def test_a_vigorous_session_two_hours_before_sleep_is_not_late(env, poor) -> None:
    put_session(poor, 20_002, EVENING, time(19, 0), 60, 20.0, anaerobicTrainingEffect=3.0)
    ctx = as_json("night", "--date", D.isoformat())["context"]
    assert ctx["explained_by"] == ["strain_day"]
    session = next(s for s in ctx["training"]["sessions"] if s["activity_id"] == 20_002)
    assert session["vigorous"] and not session["late"] and session["hours_before_sleep"] == 2.0


@pytest.mark.db
def test_a_poor_night_after_an_easy_day_with_alcohol_is_not_explained_by_training(
    env, poor
) -> None:
    tracking(env, lifestyle=True)
    ls_synth.log(poor, EVENING, "alcohol", amount=3, at=time(21, 30))
    ls_synth.put_garmin(poor, EVENING, ls_synth.behaviour(ls_synth.LATE_MEALS))
    r = as_json("readiness", "--date", D.isoformat())
    ctx = r["context"]
    assert ctx["training_explains"] is False and ctx["explained_by"] == []
    assert ctx["wording"] == "not explained by training"
    assert ctx["factors"] == ["short_sleep", "alcohol", "late_meal"]
    assert [e["kind"] for e in ctx["lifestyle"]["entries"]] == ["alcohol", "late_meal"]
    assert ctx["stress"]["source"] == "day" and ctx["stress"]["high"] is False  # flat history

    text = run("readiness", "--date", D.isoformat())
    assert "night context (HRV low, resting HR high, sleep low): not explained by training" in text
    assert "Morning Run (easy; load 100; ended 07:51, 14.2 h before sleep)" in text
    assert (
        "logged for the evening of 2030-03-03: alcohol (3 standard drinks, 21:30),"
        " late_meal (in Garmin)"
    ) in text
    assert "other factors present: a short night, alcohol (logged), a late meal (logged)" in text
    for word in ("caused", "because", "due to"):
        assert word not in text.split("night context")[1]


@pytest.mark.db
def test_a_normal_night_has_no_text(env, conn) -> None:
    days = [*before(D, 60), D]
    put_history(
        conn,
        days,
        hrv=alternating(58, 62, 61),
        rhr=alternating(49, 51, 61),
        sleep_min=[420] * 61,
    )
    stats_final(conn, *days)
    put_session(conn, 20_003, EVENING, time(21, 0), 30, 60.0, anaerobicTrainingEffect=3.1)
    for command in ("readiness", "night"):
        ctx = as_json(command, "--date", D.isoformat())["context"]
        assert ctx["below_normal"] is False and ctx["below"] == []
        assert ctx["training_explains"] is True  # present in JSON, silent in text
        assert "night context" not in run(command, "--date", D.isoformat())


@pytest.mark.db
def test_no_training_data_and_a_night_not_synced(env, conn) -> None:
    put_history(conn, [*before(D, 60)], hrv=alternating(58, 62, 60), sleep_min=[420] * 60)
    put_day(conn, D, hrv=40, sleep_min=300)
    ctx = as_json("readiness", "--date", D.isoformat())["context"]
    assert ctx["training_explains"] is None and ctx["wording"] == "no training data"
    assert ctx["training"]["sessions"] == [] and ctx["training"]["day_load"]["p90"] is None
    assert "night context (HRV low, sleep low): no training data" in run(
        "readiness", "--date", D.isoformat()
    )
    later = (D + timedelta(days=1)).isoformat()
    assert as_json("readiness", "--date", later)["context"] is None
    assert as_json("night", "--date", later)["context"] is None


@pytest.mark.db
def test_tracking_switches_the_lifestyle_and_cycle_parts(env, poor) -> None:
    ls_synth.log(poor, EVENING, "alcohol", amount=2)
    for start in (D - timedelta(days=80), D - timedelta(days=52), D - timedelta(days=24)):
        poor.execute("INSERT INTO cycle_log (date, kind) VALUES (%s, 'period_start')", (start,))
    off = as_json("night", "--date", D.isoformat())["context"]
    assert "lifestyle" not in off and "cycle" not in off and off["factors"] == ["short_sleep"]
    text = run("night", "--date", D.isoformat())
    assert "logged for the evening" not in text and "cycle day" not in text

    tracking(env, lifestyle=True, cycle=True)
    on = as_json("night", "--date", D.isoformat())["context"]
    assert on["cycle"] == {"day": 25, "phase": "luteal", "adjusted": False}
    assert on["factors"] == ["short_sleep", "cycle_luteal", "alcohol"]
    text = run("night", "--date", D.isoformat())
    assert "  cycle day 25, luteal (estimated)" in text
    assert "logged for the evening of 2030-03-03: alcohol (2 standard drinks)" in text

    tracking(env, lifestyle=True)
    plain = as_json("night", "--date", D.isoformat())["context"]
    assert "cycle" not in plain and plain["factors"] == ["short_sleep", "alcohol"]


@pytest.mark.db
def test_evening_stress_from_the_time_series(env, poor) -> None:
    # 60 evenings at level 20 before sleep (22:00 UTC); the evening before D at 60 from 19:00
    for k in range(1, 62):
        ls_synth.put_stress(poor, D - timedelta(days=k), {}, default=20)
    ls_synth.put_stress(poor, EVENING, {time(19, 0): 60, time(22, 0): 15}, default=20)
    ctx = as_json("readiness", "--date", D.isoformat())["context"]
    st = ctx["stress"]
    assert st["source"] == "evening" and st["samples"] == 60 and st["value"] == 60
    assert st["median"] == 20 and st["n"] == 60 and st["high"] is True
    assert "stress_high" in ctx["factors"]
    text = run("readiness", "--date", D.isoformat())
    assert "stress in the 3 h before sleep: 60 (yours: median 20, 90th percentile 20): high" in text


def test_stress_samples_are_read_tolerantly() -> None:
    raw = ls_synth.stress_day(EVENING, {time(1, 0): -1, time(2, 0): -2, time(3, 0): 40})
    samples = nc.stress_samples(raw)
    assert len(samples) == 480 - 40  # the hour of -1 and the hour of -2 are no readings
    assert samples[0] == (int(datetime.combine(EVENING, time(0), UTC).timestamp() * 1000), 25)
    swapped = {
        "stressValueDescriptorsDTOList": [
            {"key": "stressLevel", "index": 0},
            {"key": "timestamp", "index": 1},
        ],
        "stressValuesArray": [[30, 1000], [None, 2000], [True, 3000], [101, 4000], [5]],
    }
    assert nc.stress_samples(swapped) == [(1000, 30)]
    for odd in (None, {}, [], {"stressValuesArray": None}, {"stressValuesArray": "x"}):
        assert nc.stress_samples(odd) == []


def _night(start: datetime, offset_min: int) -> dict[str, Any]:
    return {"sleep_start_utc": start, "offset_ms": offset_min * 60_000, "sleep_s": 25_000}


@pytest.mark.db
def test_travel_tells_a_time_zone_change_from_a_clock_change(conn) -> None:
    berlin = ZoneInfo("Europe/Berlin")
    # the clocks in Berlin go forward on 2030-03-31
    dst = date(2030, 4, 1)
    rows = {
        dst - timedelta(days=k): _night(
            datetime.combine(dst - timedelta(days=k + 1), time(21, 0), UTC), 60 if k else 120
        )
        for k in range(4)
    }
    moved = nc.travel(conn, rows, dst, berlin)
    assert moved["change"] == {
        "wake_date": dst,
        "from_utc_offset": "+01:00",
        "to_utc_offset": "+02:00",
        "hours": 1.0,
        "kind": "clock_change",
    }
    assert moved["utc_offset"] == "+02:00"
    rows[D] = _night(datetime.combine(EVENING, time(15, 0), UTC), 420)
    for k in range(1, 4):
        rows[D - timedelta(days=k)] = _night(
            datetime.combine(D - timedelta(days=k + 1), time(21, 0), UTC), 60
        )
    trip = nc.travel(conn, rows, D, berlin)
    assert trip["change"]["kind"] == "time_zone" and trip["change"]["hours"] == 6.0
    assert trip["jet_lag_adviser_days"] == []
    store.upsert_garmin_payload(
        conn, "jetlag_status", EVENING.isoformat(), {"trip": {"timeDifference": 6}}, day=EVENING
    )
    store.upsert_garmin_payload(
        conn, "jetlag_status", D.isoformat(), {"trip": None, "status": ""}, day=D
    )
    assert nc.travel(conn, rows, D, berlin)["jet_lag_adviser_days"] == [EVENING]


def daily_summaries(conn: Any, *, bb_low: int = 40) -> None:
    """Garmin's daily summary on the 60 days before the evening (training days, as every day of
    readiness_history, each activity with 3,000 steps): steps 8,000-8,400, so 5,000-5,400
    outside the sessions (median 5,200), high stress 15-19 min (median 17), Body Battery lowest
    ``bb_low``. The resting heart rate of readiness_history stays."""
    conn.execute("""UPDATE activities SET raw = raw || '{"steps": 3000}'::jsonb""")
    for k in range(1, 61):
        d = EVENING - timedelta(days=k)
        store.upsert_wellness(
            conn,
            d,
            stats=synthetic.daily_stats(
                d, steps=8000 + 100 * (k % 5), high_min=15 + k % 5, bb_low=bb_low,
                restingHeartRate=None,
            ),
        )  # fmt: skip


@pytest.mark.db
def test_the_evening_s_day_is_one_of_the_other_facts(env, poor) -> None:
    daily_summaries(poor)
    store.upsert_wellness(
        poor,
        EVENING,
        stats=synthetic.daily_stats(
            EVENING, steps=30_000, active_min=200, highly_active_min=60, high_min=150, bb_low=6,
            restingHeartRate=None,
        ),
    )  # fmt: skip
    ctx = as_json("readiness", "--date", D.isoformat())["context"]
    day = ctx["day"]
    assert day["date"] == EVENING.isoformat() and day["kind"] == "training"
    assert day["partial"] is False
    assert day["steps"] == {"value": 30_000, "median": 8200, "n": 59}
    assert day["steps_outside_sessions"] == {"value": 27_000, "median": 5200, "n": 59}
    assert day["unusually_active"] is True and day["high_stress"] is True
    assert day["bb_lower_than_usual"] is True and day["bb_in_low_band"] is True
    assert day["findings"][0] == (
        "an unusually active day besides the session: 27,000 steps outside it (usual 5,200)"
    )
    # training is judged as before; the day is one of the other facts
    assert ctx["training_explains"] is False and ctx["explained_by"] == []
    assert ctx["factors"] == ["high_stress_day", "active_day", "body_battery_low", "short_sleep"]

    text = run("readiness", "--date", D.isoformat())
    assert (
        "  the day 2030-03-03 (training day): steps 30000, outside the sessions 27000 (usual"
        " 5200), active 4 h 20 min, high stress 150 min (usual 17 min), Body Battery lowest 6"
        " (usual 40), in Garmin's low band (25 or less): unusually active besides the sessions,"
        " much high stress, Body Battery lower than usual"
    ) in text
    assert (
        "other factors present: much high stress during the day, an unusually active day, Body"
        " Battery lower than usual, a short night"
    ) in text
    assert "the day 2030-03-03" in run("night", "--date", D.isoformat())


@pytest.mark.db
def test_an_ordinary_evening_day_adds_no_factor(env, poor) -> None:
    # Body Battery in Garmin's low band, as on every day before: information, not a factor
    daily_summaries(poor, bb_low=20)
    store.upsert_wellness(
        poor,
        EVENING,
        stats=synthetic.daily_stats(
            EVENING, steps=28_200, high_min=17, bb_low=20, restingHeartRate=None
        ),
    )
    # a long session: 23,000 of the day's steps, as many as usual outside it
    poor.execute(
        """UPDATE activities SET raw = raw || '{"steps": 23000}'::jsonb WHERE local_date = %s""",
        (EVENING,),
    )
    ctx = as_json("night", "--date", D.isoformat())["context"]
    assert ctx["day"]["unusually_active"] is False and ctx["day"]["high_stress"] is False
    assert ctx["day"]["bb_lower_than_usual"] is False and ctx["day"]["bb_in_low_band"] is True
    assert ctx["factors"] == ["short_sleep"]
    assert (
        "Body Battery lowest 20 (usual 20), in Garmin's low band (25 or less): nothing unusual"
    ) in run("night", "--date", D.isoformat())
    # a session without a step count: the evening's activity is not judged
    poor.execute("UPDATE activities SET raw = raw - 'steps' WHERE local_date = %s", (EVENING,))
    day = as_json("night", "--date", D.isoformat())["context"]["day"]
    assert day["unusually_active"] is None and day["steps_outside_sessions"]["value"] is None
    # without Garmin's daily summary the day is null and the text has no line for it
    poor.execute("UPDATE wellness_daily SET raw_stats = NULL, steps = NULL, stress_avg = NULL,"
                 " body_battery_charged = NULL WHERE wake_date = %s", (EVENING,))  # fmt: skip
    ctx = as_json("night", "--date", D.isoformat())["context"]
    assert ctx["day"] is None and ctx["factors"] == ["short_sleep"]
    assert "the day 2030-03-03" not in run("night", "--date", D.isoformat())
