"""``coach analysis race-review``: pacing against even pace and even effort, heart rate, the
result against the prediction from before, earlier races and recovery nights."""

from __future__ import annotations

import json
from datetime import date

import pytest
from typer.testing import CliRunner

from tests.analysis.fitness_data import (  # noqa: F401
    RIDE,
    TODAY,
    fixed_today,
    night,
    race,
    recorded,
    summary,
)
from tests.analysis.synth import Phase, frame, records
from thresy.analysis import race_review as rr
from thresy.analysis import terrain as tr
from thresy.analysis.cli import app
from thresy.analysis.errors import AnalysisError
from thresy.config import get_settings

runner = CliRunner()
V0 = 4.0  # flat race speed of the made-up athlete, m/s
RACE_DAY = date(2030, 5, 1)


@pytest.fixture
def env(monkeypatch, tmp_path, test_db, fixed_today):  # noqa: F811
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_TZ", "UTC")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def even_effort(hr: float = 170.0) -> list[Phase]:
    """10 km: 4 km flat, 2 km up 4 %, 2 km down 4 %, 2 km flat, all at the speed Minetti's model
    gives for the same effort."""

    def leg(metres: float, grade: float) -> Phase:
        speed = V0 / tr.relative_cost(grade * 100)
        return Phase(round(metres / speed), speed=speed, hr=hr, grade=grade, cad=182.0)

    return [leg(4000, 0), leg(2000, 0.04), leg(2000, -0.04), leg(2000, 0)]


def test_pacing_even_effort_on_a_hilly_course() -> None:
    df = frame(records(even_effort()))
    total = float(df["timer"].iloc[-1])
    out = rr.pacing(df, total, float(df["dist"].iloc[-1]))
    splits = out["splits"]
    assert len(splits) == 10
    up = splits[4]  # km 5: uphill
    assert up["cost_factor"] == pytest.approx(tr.relative_cost(4), abs=0.03)
    assert up["vs_even_s"] > 20  # slower than even pace ...
    assert abs(up["vs_even_effort_s"]) < 5  # ... but even effort
    assert up["flat_pace_s_per_km"] == pytest.approx(1000 / V0, abs=4)
    assert out["verdict"] == "even" and out["flat_pace_cv_pct"] < 2
    assert sum(s["time_s"] for s in splits) == pytest.approx(total, abs=0.5)


def test_pacing_positive_split_and_official_time() -> None:
    phases = [Phase(1250, speed=4.0, hr=165.0), Phase(1428, speed=3.5, hr=170.0)]
    df = frame(records(phases))
    watch = float(df["timer"].iloc[-1])
    out = rr.pacing(df, watch + 20, 10000.0)  # the official time is 20 s longer
    assert out["verdict"] == "positive split"
    assert out["halves"]["flat_change_pct"] == pytest.approx((4.0 / 3.5 - 1) * 100, abs=1)
    assert sum(s["time_s"] for s in out["splits"]) == pytest.approx(watch + 20, abs=0.5)
    assert out["even_pace_s_per_km"] == pytest.approx((watch + 20) / 10, abs=0.1)


@pytest.fixture
def season(conn):
    # an earlier flat 10 km race, the input of the prediction and the comparable race
    recorded(conn, 1, date(2030, 3, 1), [Phase(2500, speed=4.0, hr=168.0, cad=182.0)])
    race(conn, date(2030, 3, 1), "Flat 10k", 10.0, time_s=2500.0, activity_id=1)
    # the race under review: hilly, at even effort, official time 5 s over the watch
    recorded(conn, 2, RACE_DAY, even_effort(), minTemperature=8.0)
    watch = conn.execute("SELECT duration_s FROM activities WHERE id = 2").fetchone()
    race(conn, RACE_DAY, "Hilly 10k", 10.0, time_s=watch["duration_s"] + 5, activity_id=2)
    # a planned race and a half: not comparable
    race(conn, date(2030, 2, 1), "Half", 21.1, time_s=5400.0)
    race(conn, date(2030, 4, 1), "Planned 10k", 10.0, status="planned")
    for wake, hrv in ((date(2030, 5, 2), 44), (date(2030, 5, 3), 48), (date(2030, 5, 4), 55)):
        night(conn, wake, hrv, low=50.0)
    conn.execute(
        "INSERT INTO athlete_thresholds (sport, metric, value, valid_from, source)"
        " VALUES ('run', 'lthr', 175, '2029-01-01', 'manual')"
    )
    return conn


@pytest.mark.db
def test_review(season, tmp_path) -> None:
    out = rr.review(season, "2030-05-01", today=TODAY, workspace=tmp_path)
    assert out["race"]["name"] == "Hilly 10k" and out["activity"]["id"] == 2
    assert out["time_source"] == "official" and out["distance_m"] == 10000.0
    assert out["course_cost_factor"] > 1.005  # up and down do not cancel
    hr = out["heart_rate"]
    assert hr["check"] == "ok" and hr["avg_hr"] == pytest.approx(170, abs=1)
    assert hr["avg_pct_of_lthr"] == pytest.approx(97.1, abs=0.6)
    assert hr["last_20min_hr"] == pytest.approx(170, abs=1)
    p = out["prediction"]
    assert p["inputs_to"] == date(2030, 4, 30) and p["n_inputs"] == 2  # both earlier races
    assert p["heat"]["temp_c"] == 8.0 and p["heat"]["slowing_pct"] == 0.0  # below 10 °C
    # flat 10 km in 2500 s, this course's cost factor on top, same effort: about as predicted
    assert p["time_s"] == pytest.approx(2500 * out["course_cost_factor"], rel=0.01)
    assert abs(p["result_vs_prediction_pct"]) < 1.5 and p["within_range"]
    comp = out["comparable"]
    assert [c["name"] for c in comp] == ["Flat 10k"]
    assert comp[0]["cost_factor"] == pytest.approx(1.0, abs=0.005)
    assert out["own_history"]["rank"] == 2  # slower on the clock ...
    assert out["own_history_flat"]["n"] == 1  # ... about the same on the flat
    rec = out["recovery"]
    assert rec["nights_below"] == 2 and rec["back_on"] == date(2030, 5, 4)
    # the activity id gives the same race
    assert (
        rr.review(season, "2", today=TODAY, workspace=tmp_path)["race"]["id"] == out["race"]["id"]
    )


@pytest.mark.db
def test_without_race_entry_or_records(conn, tmp_path) -> None:
    summary(conn, 5, date(2030, 6, 1), distance=5000.0, duration=1200.0)
    summary(
        conn, 6, date(2030, 6, 1), distance=8000.0, duration=2400.0, eventType={"typeKey": "race"}
    )
    out = rr.review(conn, "2030-06-01", today=TODAY, workspace=tmp_path)
    assert out["activity"]["id"] == 6  # Garmin's race before the longer run
    assert out["race"] is None and out["pacing"] is None and out["time_source"] == "watch"
    assert out["recovery"]["note"].startswith("no overnight HRV")
    assert out["prediction"]["time_s"] is None
    text = rr.format_text(out)
    assert "no race entry" in text and "no per-second data" in text
    with pytest.raises(AnalysisError, match="no run on"):
        rr.review(conn, "2030-06-02", today=TODAY, workspace=tmp_path)
    summary(conn, 7, date(2030, 6, 3), type_key=RIDE)
    with pytest.raises(AnalysisError, match="covers runs"):
        rr.review(conn, "7", today=TODAY, workspace=tmp_path)


@pytest.mark.db
def test_race_review_command(env, season) -> None:
    result = runner.invoke(app, ["race-review", "2030-05-01", "--json"])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output)
    assert set(out) >= {"pacing", "heart_rate", "prediction", "comparable", "recovery"}
    text = runner.invoke(app, ["race-review", "2030-05-01"]).output
    assert "Hilly 10k" in text and "vs even effort" in text and "inside the range" in text
    assert "back in range on 2030-05-04 after 2 night(s) below" in text
    assert runner.invoke(app, ["race-review", "May"]).exit_code == 1
