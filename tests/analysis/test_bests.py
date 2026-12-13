"""Best efforts: season bests from Garmin's summary keys, an activity's place, rolling bests from
the records, and ``coach analysis bests``."""

from __future__ import annotations

import json
from datetime import date

import numpy as np
import pytest
from typer.testing import CliRunner

from tests.analysis.fitness_data import RIDE, TODAY, fixed_today, recorded, summary  # noqa: F401
from tests.analysis.synth import Phase, frame, records
from thresy.analysis import bests as bs
from thresy.analysis.cli import app
from thresy.config import get_settings

runner = CliRunner()


@pytest.fixture
def env(monkeypatch, tmp_path, test_db, fixed_today):  # noqa: F811
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_TZ", "UTC")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def as_json(*args: str) -> dict:
    result = runner.invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


@pytest.fixture
def seasons(conn):
    # last season (2029), this season (2030), and an older all-time best (2028)
    summary(conn, 1, date(2028, 5, 1), fastestSplit_5000=1150.0, fastestSplit_1000=210.0)
    summary(conn, 2, date(2029, 4, 1), fastestSplit_5000=1250.0, fastestSplit_1000=225.0)
    summary(conn, 3, date(2029, 9, 1), fastestSplit_5000=1230.0)
    summary(conn, 4, date(2030, 3, 1), fastestSplit_5000=1220.0, fastestSplit_10000=2550.0)
    summary(conn, 5, date(2030, 5, 1), fastestSplit_5000=1240.0, fastestSplit_1000=220.0)
    summary(conn, 6, date(2030, 7, 1), fastestSplit_5000=1100.0)  # after "today": ignored
    summary(conn, 7, date(2030, 4, 1), type_key=RIDE, maxAvgPower_1200=250.0, maxAvgPower_7=900)
    summary(conn, 8, date(2029, 4, 1), type_key=RIDE, maxAvgPower_1200=240.0)
    return conn


def test_parse_key_is_generic() -> None:
    assert bs.parse_key("fastestSplit_5000") == ("fastestSplit", 5000)
    assert bs.parse_key("maxAvgPower_7") == ("maxAvgPower", 7)
    assert bs.parse_key("maxAvgPower_x") is None and bs.parse_key("averageHR") is None


@pytest.mark.db
def test_season_bests_against_last_season_and_all_time(seasons) -> None:
    out = bs.season_bests(seasons, "run", since=None, until=TODAY)
    assert out["period"] == {"from": date(2030, 1, 1), "to": TODAY}
    assert out["last_season"] == {"from": date(2029, 1, 1), "to": date(2029, 12, 31)}
    by_key = {b["key"]: b for b in out["bests"]}
    assert list(by_key) == ["fastestSplit_1000", "fastestSplit_5000", "fastestSplit_10000"]
    five = by_key["fastestSplit_5000"]
    assert five["distance_m"] == 5000 and five["label"] == "5 km"
    assert five["period"]["time_s"] == 1220.0 and five["period"]["activity_id"] == 4
    assert five["period"]["pace_s_per_km"] == 244.0 and five["period"]["speed_text"] == "4:04/km"
    assert five["last_season"]["time_s"] == 1230.0 and five["last_season"]["activity_id"] == 3
    assert five["all_time"]["time_s"] == 1150.0
    assert five["all_time"]["local_date"] == date(2028, 5, 1)
    assert five["vs_last_season_s"] == -10.0  # faster
    assert five["vs_last_season_pct"] == pytest.approx(-0.8)
    assert five["vs_all_time_s"] == 70.0
    assert five["n_period"] == 2 and five["n_all_time"] == 5
    assert not five["period_is_all_time_best"]
    ten = by_key["fastestSplit_10000"]
    assert ten["last_season"] is None and ten["vs_last_season_s"] is None
    assert ten["period_is_all_time_best"]


@pytest.mark.db
def test_ride_power_is_higher_better_and_custom_period(seasons) -> None:
    out = bs.season_bests(seasons, "ride", since=date(2030, 2, 1), until=TODAY)
    by_key = {b["key"]: b for b in out["bests"]}
    assert list(by_key) == ["maxAvgPower_7", "maxAvgPower_1200"]
    twenty = by_key["maxAvgPower_1200"]
    assert twenty["duration_s"] == 1200 and twenty["label"] == "20 min"
    assert twenty["period"]["power_w"] == 250.0 and twenty["vs_last_season_w"] == 10.0
    assert out["better"] == "higher"


@pytest.mark.db
def test_empty_period(conn) -> None:
    out = bs.season_bests(conn, "run", since=None, until=TODAY)
    assert out["bests"] == []
    assert "no runs" in bs.format_text(out)


@pytest.mark.db
def test_activity_place(seasons) -> None:
    place = bs.activity_place(seasons, "run", 5, since=date(2030, 1, 1), until=TODAY)
    by_key = {p["key"]: p for p in place}
    five = by_key["fastestSplit_5000"]
    assert five["time_s"] == 1240.0
    assert (five["rank_period"], five["n_period"]) == (2, 2)
    assert (five["rank_all_time"], five["n_all_time"]) == (4, 5)
    assert five["own_history"]["median"] == 1230.0 and five["own_history"]["better"] == "lower"
    assert by_key["fastestSplit_1000"]["rank_all_time"] == 2


def test_best_over_distance_finds_the_fast_kilometre() -> None:
    phases = [Phase(500, speed=3.0), Phase(250, speed=4.0), Phase(500, speed=3.0)]
    df = frame(records(phases))
    found = bs.best_over_distance(df["dist"].to_numpy(), df["timer"].to_numpy(), 1000)
    assert found is not None
    seconds, i, _j = found
    assert seconds == pytest.approx(250.0, abs=0.5)
    assert df["dist"].iloc[i] == pytest.approx(1500, abs=4)
    assert bs.best_over_distance(df["dist"].to_numpy(), df["timer"].to_numpy(), 10_000) is None


def test_best_over_distance_ignores_a_watch_pause() -> None:
    phases = [Phase(200, speed=4.0), Phase(600, paused=True), Phase(200, speed=4.0)]
    df = frame(records(phases))
    seconds, _, _ = bs.best_over_distance(df["dist"].to_numpy(), df["timer"].to_numpy(), 1200)
    assert seconds == pytest.approx(300.0, abs=1.5)  # timer time: the pause does not count


def test_best_power() -> None:
    timer = np.arange(0, 600, 1.0)
    power = np.full(600, 200.0)
    power[100:160] = 400.0
    power[300:310] = np.nan  # a dropout counts as 0
    watts, i, _j = bs.best_power(timer, power, 60)
    assert watts == pytest.approx(400.0) and i == 100
    assert bs.best_power(timer, power, 1200) is None
    assert bs.best_power(timer, np.full(600, np.nan), 60) is None


def test_record_bests_runs_and_rides() -> None:
    df = frame(records([Phase(500, speed=3.0), Phase(250, speed=4.0, hr=170), Phase(500)]))
    out = bs.record_bests(df, "run", distances=[1000.0, 400.0, 99_000.0])
    first, second, third = out["bests"]
    assert first["time_s"] == pytest.approx(250.0, abs=0.5)
    assert first["avg_hr"] == pytest.approx(170, abs=0.5)
    assert second["label"] == "400 m" and second["time_s"] == pytest.approx(100.0, abs=0.5)
    assert third["time_s"] is None and third["note"] == "longer than the activity"
    default = bs.record_bests(df, "run")["bests"]
    assert [b["label"] for b in default] == ["400 m", "1 km", "1 mile", "3 km"]
    ride = bs.record_bests(df, "ride", durations=[60.0])["bests"]
    assert ride[0]["power_w"] == pytest.approx(250.0)
    no_power = frame(records([Phase(300, power=None)]))
    assert bs.record_bests(no_power, "ride")["note"] == "no power in the per-second data"


@pytest.mark.db
def test_bests_command(env, seasons) -> None:
    recorded(
        seasons,
        20,
        date(2030, 6, 1),
        [Phase(300, speed=3.0), Phase(100, speed=4.0), Phase(300, speed=3.0)],
        fastestSplit_1000=300.0,
    )
    out = as_json("bests")
    assert out["sport"] == "run" and len(out["bests"]) == 3
    assert "activity" not in out
    one = as_json("bests", "--activity", "20", "--distances", "400,1k")
    act = one["activity"]
    assert act["id"] == 20 and act["summary_bests"][0]["key"] == "fastestSplit_1000"
    assert [b["label"] for b in act["record_bests"]["bests"]] == ["400 m", "1 km"]
    assert act["record_bests"]["bests"][0]["time_s"] == pytest.approx(100.0, abs=0.5)
    text = runner.invoke(app, ["bests", "--activity", "20"]).output
    assert "5 km" in text and "from the records:" in text and "rank" in text
    ride = as_json("bests", "--sport", "ride")
    assert ride["bests"][0]["key"] == "maxAvgPower_7"
    summary_only = as_json("bests", "--activity", "4")
    assert summary_only["activity"]["record_bests"]["note"] == "no per-second data"


@pytest.mark.db
def test_bests_refuses_other_sports(env, seasons) -> None:
    result = runner.invoke(app, ["bests", "--sport", "swim"])
    assert result.exit_code == 2 and "covers run, ride" in result.output
    mismatch = runner.invoke(app, ["bests", "--sport", "ride", "--activity", "4"])
    assert mismatch.exit_code == 2 and "is a run activity" in mismatch.output
