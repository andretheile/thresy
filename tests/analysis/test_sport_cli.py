"""The sport commands through the CLI: text, JSON, missing data (exit 0) and bad options (2)."""

from __future__ import annotations

import json
from datetime import date

import pytest
from typer.testing import CliRunner

from tests.analysis.fitness_data import TODAY, fixed_today  # noqa: F401 (a fixture)
from tests.analysis.sport_synth import cp_session, ride, summary_ride, swim, swim_lengths
from tests.analysis.synth import Phase
from tests.analysis.test_ride_sport import climb_ride
from tests.analysis.test_swim_sport import session
from thresy.analysis import thresholds as th
from thresy.analysis.cli import app
from thresy.config import get_settings

runner = CliRunner()


@pytest.fixture
def env(monkeypatch, tmp_path, test_db, fixed_today):  # noqa: F811
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_LANGUAGE", "en")
    monkeypatch.setenv("COACH_TZ", "UTC")
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    get_settings.cache_clear()
    yield tmp_path / "ws"
    get_settings.cache_clear()


@pytest.fixture
def data(conn):
    th.add(conn, "weight_kg", 70.0, valid_from=date(2029, 1, 1))
    th.add(conn, "ftp_w", 260.0, valid_from=date(2029, 1, 1), sport="ride")
    ride(conn, 1, date(2030, 5, 1), cp_session(), name="Test Day")
    ride(conn, 2, date(2030, 6, 10), climb_ride(), name="Hill Ride")
    trainer = [Phase(2400, speed=0.0, hr=135.0, cad=90.0, power=190.0)]
    steady = {"averageHR": 135, "maxHR": 195, "avgPower": 190, "normPower": 192}
    ride(conn, 3, date(2030, 6, 12), trainer, indoor=True, name="Trainer", **steady)
    for n in range(3):
        summary_ride(conn, 10 + n, date(2030, 5, 10 + n), averageHR=132, maxHR=195,
                     avgPower=200, normPower=205)  # fmt: skip
        summary_ride(conn, 20 + n, date(2030, 5, 20 + n), type_key="virtual_ride",
                     averageHR=138, maxHR=195, avgPower=195, normPower=198)  # fmt: skip
    ride(conn, 4, date(2029, 5, 1), cp_session(cp=235.0), name="Test Day Last Year")
    swim(conn, 50, date(2030, 6, 3), session(), name="Pool")
    test = swim_lengths([("freestyle", 16, 25.0, 16), ("rest", 300.0), ("freestyle", 8, 23.75, 17)])
    swim(conn, 51, date(2030, 6, 5), test, name="CSS Test")


def run_json(*args: str) -> dict:
    res = runner.invoke(app, [*args, "--json"])
    assert res.exit_code == 0, res.output
    return json.loads(res.output)


def run_text(*args: str) -> str:
    res = runner.invoke(app, list(args))
    assert res.exit_code == 0, res.output
    return res.output


@pytest.mark.db
def test_power_curve(env, data) -> None:
    out = run_json("power-curve", "--compare-last-season")
    assert out["period"] == {"from": "2030-03-18", "to": "2030-06-15", "days": 90}
    by = {r["label"]: r for r in out["curve"]}
    assert by["20 min"]["activity_id"] == 1 and by["20 min"]["w_per_kg"] == pytest.approx(
        3.81, abs=0.01
    )
    assert by["20 min"]["vs_last_season_w"] == pytest.approx(15.0, abs=0.1)
    assert out["ftp"]["value"] == 253 and out["ftp"]["current"]["value"] == 260.0
    text = run_text("power-curve", "--compare-last-season")
    assert "FTP estimate: 253 W" in text and "same dates 2029" in text
    assert run_json("power-curve", "--since", "2030-06-11", "--until", "2030-06-15")["rides"] == 1


@pytest.mark.db
def test_ride_climbs_cadence_and_indoor_outdoor(env, data) -> None:
    climbs = run_json("ride-climbs", "2")
    assert climbs["climbs"][0]["w_per_kg"] == pytest.approx(300 / 70, abs=0.01)
    assert "VAM" in run_text("ride-climbs", "2030-06-10")
    assert run_json("ride-climbs")["activity"]["id"] == 3  # the last ride: flat, on a trainer
    cad = run_json("cadence", "3")
    assert cad["avg_cadence_rpm"] == 90 and cad["selected"] == "id"
    period = run_json("cadence", "--days", "90")
    assert period["rides"] == 3 and len(period["ride_list"]) == 3
    assert "rpm" in run_text("cadence", "--days", "90")
    io = run_json("indoor-outdoor")
    assert io["indoor"]["n"] == 4 and io["outdoor"]["n"] == 5
    assert "W per bpm" in run_text("indoor-outdoor")


@pytest.mark.db
def test_swim_swim_trend_and_css(env, data) -> None:
    out = run_json("swim", "50")
    assert [s["lengths"] for s in out["sets"]] == [8, 4, 16, 4]
    assert "SWOLF" in run_text("swim")
    trend = run_json("swim-trend")
    assert trend["pool_length_m"] == 25.0 and trend["sets"]
    assert run_json("swim-trend", "--stroke", "backstroke")["sets"][0]["swolf"] == 55.0
    css = run_json("css", "--test400", "51", "--test200", "51")
    assert css["css"]["value"] == 105.0 and css["css"]["confidence"] == "normal"
    assert "--source manual" in css["css"]["command"]
    assert run_json("css", "--t400", "6:40", "--t200", "3:10")["css"]["text"] == "1:45/100m"
    bests = run_json("css")
    # the main set of the pool swim: 400 m in 6:22, its first 200 m in 3:02
    assert bests["source"] == "bests" and bests["css"]["value"] == 100.0
    assert "critical swim speed" in run_text("css", "--t400", "400", "--t200", "190")


@pytest.mark.db
def test_missing_data_exits_0_with_a_note(env, conn) -> None:
    for args in (["ride-climbs"], ["cadence"], ["swim"]):
        out = run_json(*args)
        assert out["activity"] is None and out["note"].startswith("no ")
        assert run_text(*args).startswith("no ")
    assert "no rides with power" in run_json("power-curve")["note"]
    assert run_json("indoor-outdoor")["note"]
    assert run_json("swim-trend")["note"]
    assert run_json("css")["note"].startswith("no continuous")
    ride(conn, 1, date(2030, 6, 1), [Phase(1800, speed=8.0, cad=None, power=None)])
    assert "no cadence" in run_json("cadence", "1")["note"]
    assert "no climb" in run_json("ride-climbs", "1")["note"]
    summary_ride(conn, 3, date(2030, 6, 3))
    assert "no per-second data" in run_json("cadence", "3")["note"]
    assert "no per-second data" in run_json("ride-climbs", "3")["note"]
    swim(conn, 2, date(2030, 6, 2), swim_lengths([("breaststroke", 16, 40.0, 10)]))
    note = run_json("css", "--test400", "2", "--test200", "2")["note"]
    assert "no continuous 400 m of freestyle" in note


@pytest.mark.db
def test_bad_options_and_wrong_sport_exit_2(env, data) -> None:
    for args in (
        ["swim", "1"],
        ["ride-climbs", "50"],
        ["cadence", "50"],
        ["css", "--test400", "1", "--test200", "51"],
        ["css", "--t400", "6:40"],
        ["css", "--t400", "6:40", "--test400", "51", "--t200", "3:10"],
        ["css", "--t400", "six", "--t200", "3:10"],
        ["cadence", "3", "--days", "7"],
        ["power-curve", "--days", "7", "--since", "2030-06-01"],
        ["swim-trend", "--stroke", "crawl"],
        ["ride-climbs", "2", "--min-gain", "0"],
    ):
        res = runner.invoke(app, [*args, "--json"])
        assert res.exit_code == 2, (args, res.output)
        assert "error" in json.loads(res.output)
    res = runner.invoke(app, ["swim", "999", "--json"])
    assert res.exit_code == 1 and "no activity with id 999" in res.output
