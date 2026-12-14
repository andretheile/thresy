"""The own heat curve: bins, best bin, warm slope, temperature sources and the command."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from typer.testing import CliRunner

from tests.analysis.fitness_data import TODAY, fixed_today, recorded, summary  # noqa: F401
from tests.analysis.synth import Phase
from thresy.analysis import heat as ht
from thresy.analysis.cli import app
from thresy.config import get_settings

runner = CliRunner()
BASE = 1.4  # EF in m per beat at the best temperature, 12 °C


@pytest.fixture
def env(monkeypatch, tmp_path, test_db, fixed_today):  # noqa: F811
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_TZ", "UTC")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def ef_at(temp: float) -> float:
    """A made-up athlete: EF peaks at 12 °C and falls by 1 % of it per °C either way."""
    return BASE * (1 - 0.01 * abs(temp - 12))


@pytest.fixture
def sessions(conn):
    conn.execute(
        "INSERT INTO athlete_thresholds (sport, metric, value, valid_from, source)"
        " VALUES ('run', 'lthr', 170, '2029-01-01', 'manual')"
    )
    temps = [7, 8, 9, 11, 12, 13, 16, 17, 18, 21, 22, 23, 27]
    for k, t in enumerate(temps):
        speed = ef_at(t) * 140 / 60
        day = TODAY - timedelta(days=5 * k)
        temps = {"minTemperature": float(t), "maxTemperature": t + 8.0}
        summary(conn, k + 1, day, averageHR=140.0, avgGradeAdjustedSpeed=speed, **temps)
    summary(conn, 99, TODAY - timedelta(days=3), averageHR=140.0, avgGradeAdjustedSpeed=3.0)
    return conn


@pytest.mark.db
def test_bins_best_bin_and_slope(sessions) -> None:
    out = ht.heat(sessions, "run", today=TODAY, months=12)
    bins = {b["from_c"]: b for b in out["bins"]}
    assert list(bins) == [5.0, 10.0, 15.0, 20.0, 25.0]
    assert [b["n"] for b in out["bins"]] == [3, 3, 3, 3, 1]
    assert bins[10.0]["ef_median"] == pytest.approx(ef_at(11), abs=1e-3)
    assert bins[5.0]["ef_median"] == pytest.approx(ef_at(8), abs=1e-3)
    assert out["best_bin"] == {"from_c": 10.0, "to_c": 15.0, "n": 3}
    assert bins[10.0]["ef_vs_best_pct"] == 0.0
    assert bins[20.0]["ef_vs_best_pct"] == pytest.approx((ef_at(22) / ef_at(11) - 1) * 100, abs=0.1)
    # the pace at the common heart rate (140) is the speed of the median session of the bin
    assert bins[20.0]["pace_at_hr_s_per_km"] == pytest.approx(
        1000 / (ef_at(22) * 140 / 60), abs=0.2
    )
    slope = out["warm_slope"]
    assert slope["from_c"] == 10.0 and slope["n"] == 10
    assert slope["ef_pct_per_c"] == pytest.approx(-1.0, abs=0.15)
    assert out["sessions_without_temp"] == 1 and out["common_hr"] == 140.0


def test_curve_without_enough_sessions() -> None:
    few = [
        {"ef": 1.4, "temp_c": 10.0, "avg_hr": 140.0},
        {"ef": 1.3, "temp_c": 20.0, "avg_hr": 140.0},
    ]
    out = ht.curve(few, "run")
    assert out["best_bin"] is None and out["warm_slope"] is None
    assert all(b["ef_vs_best_pct"] is None for b in out["bins"])
    assert ht.ef_at(out, 15.0) is None
    assert ht.bin_of(-0.5) == -5.0 and ht.bin_of(4.99) == 0.0


@pytest.mark.db
def test_records_as_the_temperature_source(conn) -> None:
    # synthetic records read 10 °C throughout; the summary has no temperature
    recorded(conn, 1, date(2030, 6, 1), [Phase(1500, speed=3.0)])
    found = [{"id": 1, "temp_min_c": None}]
    ht.set_temperatures(conn, found, "records")
    assert found[0]["temp_c"] == 10.0
    ht.set_temperatures(conn, found, "summary")
    assert found[0]["temp_c"] is None
    with pytest.raises(ValueError):
        ht.set_temperatures(conn, found, "air")


@pytest.mark.db
def test_heat_command(env, sessions) -> None:
    result = runner.invoke(app, ["heat", "--json"])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output)
    assert set(out) >= {"bins", "best_bin", "warm_slope", "temp_source", "filter"}
    text = runner.invoke(app, ["heat"]).output
    assert "reads above the air" in text and "pace at 140" in text and "EF per °C" in text
    assert runner.invoke(app, ["heat", "--sport", "swim"]).exit_code == 2
    rec = json.loads(runner.invoke(app, ["heat", "--temp-source", "records", "--json"]).output)
    assert rec["bins"] == [] and rec["sessions_without_temp"] == 14
    assert rec["no_temperature"]["in_summary"] == 13
    assert rec["no_temperature"]["reason"].endswith("try --temp-source summary")
    assert out["no_temperature"] is None


@pytest.mark.db
def test_a_watch_without_temperature(env, conn) -> None:
    conn.execute(
        "INSERT INTO athlete_thresholds (sport, metric, value, valid_from, source)"
        " VALUES ('run', 'lthr', 170, '2029-01-01', 'manual')"
    )
    for k in range(4):
        summary(conn, k + 1, TODAY - timedelta(days=k + 1), averageHR=140.0)
    out = ht.heat(conn, "run", today=TODAY, months=3)
    missing = out["no_temperature"]
    assert missing["sessions"] == 4 and missing["in_records"] == 0
    assert missing["reason"].startswith("the watch recorded no temperature")
    assert "feed 'weather'" in missing["way_forward"]
    text = runner.invoke(app, ["heat"]).output
    assert "no heat curve: the watch recorded no temperature" in text and "'weather'" in text
    adjusted = runner.invoke(app, ["efficiency", "--heat-adjust", "--json"]).output
    assert "the watch recorded no temperature" in json.loads(adjusted)["heat"]["text"]


@pytest.mark.db
def test_the_air_temperature_of_garmins_weather_when_the_watch_has_none(env, conn) -> None:
    from tests import garmin_synth as gs

    conn.execute(
        "INSERT INTO athlete_thresholds (sport, metric, value, valid_from, source)"
        " VALUES ('run', 'lthr', 170, '2029-01-01', 'manual')"
    )
    temps = [7, 8, 9, 11, 12, 13, 16, 17, 18, 21, 22, 23, 27]
    for k, t in enumerate(temps):
        day = TODAY - timedelta(days=5 * k)
        summary(conn, k + 1, day, averageHR=140.0, avgGradeAdjustedSpeed=ef_at(t) * 140 / 60)
        # Garmin sends °F: the dew point 6 °C below and its humidity make that clear.
        weather = gs.weather(day, gs.fahrenheit(t), gs.fahrenheit(t - 6), 67)
        gs.put(conn, "weather", str(k + 1), weather, activity_id=k + 1)
    out = ht.heat(conn, "run", today=TODAY, months=12)
    assert (out["temp_source"], out["temp_used"], out["no_temperature"]) == (
        "summary",
        "weather",
        None,
    )
    assert [b["n"] for b in out["bins"]] == [3, 3, 3, 3, 1]
    assert out["best_bin"] == {"from_c": 10.0, "to_c": 15.0, "n": 3}
    text = runner.invoke(app, ["heat"]).output
    assert "against temperature (air, Garmin's activity weather: the watch recorded none)" in text
    explicit = json.loads(runner.invoke(app, ["heat", "--temp-source", "weather", "--json"]).output)
    assert explicit["temp_used"] == "weather" and len(explicit["bins"]) == 5
    adjusted = json.loads(runner.invoke(app, ["efficiency", "--heat-adjust", "--json"]).output)
    heat = adjusted["heat"]
    assert heat["temp_used"] == "weather" and heat["adjusted"] == 13
    assert "(air, Garmin's activity weather: the watch recorded none)" in heat["text"]
    # A watch with temperatures keeps them: watch and air degrees are never mixed.
    summary(conn, 1, TODAY, averageHR=140.0, avgGradeAdjustedSpeed=ef_at(7) * 140 / 60,
            minTemperature=9.0)  # fmt: skip
    mixed = ht.heat(conn, "run", today=TODAY, months=12)
    assert mixed["temp_used"] == "summary" and mixed["sessions_with_temp"] == 1
    assert runner.invoke(app, ["heat", "--temp-source", "air"]).exit_code == 2


@pytest.mark.db
def test_weather_asked_for_but_not_stored(env, sessions) -> None:
    out = ht.heat(sessions, "run", today=TODAY, months=12, temp_source="weather")
    missing = out["no_temperature"]
    assert out["temp_used"] is None and missing["in_weather"] == 0
    assert missing["reason"].endswith("has Garmin's activity weather stored: try --temp-source"
                                      " summary")  # fmt: skip
