"""The session commands through the CLI: text, JSON keys and exit codes."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta

import pytest
from typer.testing import CliRunner

from tests.analysis.synth import (
    T0,
    Phase,
    hill_out_and_back,
    interval_phases,
    laps_for,
    put_activity,
    records,
)
from tests.analysis.test_intervals_top import hill_reps
from tests.analysis.test_session_activity import length, put_swim
from thresy.analysis.cli import app
from thresy.config import get_settings

runner = CliRunner()
T1 = T0 + timedelta(hours=3)  # 12:00 local


@pytest.fixture
def env(monkeypatch, tmp_path, test_db):
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_LANGUAGE", "en")
    monkeypatch.setenv("COACH_TZ", "UTC")
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    get_settings.cache_clear()
    yield tmp_path / "ws"
    get_settings.cache_clear()


@pytest.fixture
def data(conn):
    phases = interval_phases()
    triggers = ["manual"] * (len(phases) - 1) + ["session_end"]
    put_activity(conn, 601, records(phases, t0=T1), laps_for(phases, triggers, t0=T1), t0=T1)
    put_activity(conn, 602, records(hill_out_and_back(laps=2)), t0=T0)
    t3 = T0 - timedelta(days=30)
    put_activity(conn, 603, records(hill_out_and_back(laps=2), t0=t3), t0=t3)
    ride = [
        replace(r, cadence_spm=None, cadence_rpm=88.0)
        for r in records([Phase(3600, speed=8.0, cad=None, power=200)], t0=T0 + timedelta(hours=6))
    ]
    put_activity(conn, 604, ride, t0=T0 + timedelta(hours=6), type_key="road_biking")
    reps = hill_reps()
    t5 = T0 - timedelta(days=2)
    triggers = ["manual"] * (len(reps) - 1) + ["session_end"]
    put_activity(conn, 605, records(reps, t0=t5), laps_for(reps, triggers, t0=t5), t0=t5)


def run_json(*args: str) -> dict:
    res = runner.invoke(app, [*args, "--json"])
    assert res.exit_code == 0, res.output
    return json.loads(res.output)


def run_text(*args: str) -> str:
    res = runner.invoke(app, list(args))
    assert res.exit_code == 0, res.output
    return res.output


@pytest.mark.db
def test_laps(env, data) -> None:
    out = run_json("laps", "601")
    assert len(out["laps"]) == len(interval_phases())
    assert {"start_local", "time_s", "dist_m", "pace_s_per_km", "hr_last60", "ascent_m"} <= set(
        out["laps"][0]
    )
    assert out["laps"][0]["start_local"].startswith("2030-03-04T12:00:00")
    assert "12:00:00" in run_text("laps", "601")
    res = runner.invoke(app, ["laps", "602"])
    assert res.exit_code == 1 and "no laps" in res.output


@pytest.mark.db
def test_timeline_and_its_errors(env, data) -> None:
    out = run_json("timeline", "601", "--from", "12:10:00", "--to", "20:00", "--bin", "2min")
    assert out["by"] == "time" and out["bin_s"] == 120 and len(out["bins"]) == 5
    out = run_json("timeline", "601", "--from", "2", "--to", "3.5km", "--bin", "500")
    assert out["by"] == "time"  # a plain number is seconds
    out = run_json("timeline", "601", "--from", "2", "--to", "3.5km", "--by", "distance",
                   "--bin", "500")  # fmt: skip
    assert out["bin_m"] == 500 and len(out["bins"]) == 3
    assert "km" in run_text("timeline", "602", "--bin", "1km")
    assert runner.invoke(app, ["timeline", "601", "--bin", "250m", "--by", "time"]).exit_code == 2
    assert runner.invoke(app, ["timeline", "601", "--from", "soon"]).exit_code == 2
    res = runner.invoke(app, ["timeline", "601", "--from", "50"])
    assert res.exit_code == 1 and "does not reach 50" in res.output


@pytest.mark.db
def test_stretch(env, data) -> None:
    out = run_json("stretch", "601@1-2", "602@10:00-20:00", "601@12:10:00-12:13:00")
    assert [s["activity_id"] for s in out["stretches"]] == [601, 602, 601]
    assert out["stretches"][2]["time_s"] == 180
    text = run_text("stretch", "601@1-2", "602@1-2")
    assert "601@1-2" in text and "602@1-2" in text
    assert runner.invoke(app, ["stretch", "601"]).exit_code == 2


@pytest.mark.db
def test_drift_with_a_plot(env, data) -> None:
    out = run_json("drift", "602@09:05:00-09:35:00", "603@5:00-35:00", "--plot")
    a, b = out["blocks"]
    assert a["activity_id"] == 602 and b["activity_id"] == 603
    assert {"whole", "first", "second", "change", "decoupling_pct", "sensor"} <= set(a)
    assert "_series" not in a
    assert out["plot"].endswith(".png") and (env / "out").exists()
    text = run_text("drift", "602@09:05:00-09:35:00")
    assert "Pw:HR" in text and "sensor: ok" in text
    assert runner.invoke(app, ["drift", "602@1-2", "--skip-s", "-5"]).exit_code == 2


@pytest.mark.db
def test_zones(env, conn, data) -> None:
    from thresy.analysis import thresholds as th

    out = run_json("zones", "602")  # five activities with heart rate: an observed maximum
    assert out["hr"]["source"] == "observed" and out["power"] is None
    assert out["missing"]["power"] == "no ftp_w stored for run"
    th.add(conn, "max_hr", 190, valid_from=T0.date() - timedelta(days=60))
    conn.commit()
    out = run_json("zones", "602")
    assert out["hr"]["source"] == "manual" and len(out["hr"]["zones"]) == 5
    assert "HR zones" in run_text("zones", "602")
    period = run_json("zones", "--days", "14")
    assert period["source"] == "garmin" and period["activities"] == 0
    assert period["sport"] == "all"  # every sport by default, like every period
    own = run_json("zones", "--days", "14", "--own", "--sport", "all")
    assert own["source"] == "own" and own["activities"] == 0
    assert runner.invoke(app, ["zones", "602", "--days", "7"]).exit_code == 2
    assert runner.invoke(app, ["zones", "--own"]).exit_code == 2
    assert runner.invoke(app, ["zones", "--days", "7", "--sport", "running"]).exit_code == 2


@pytest.mark.db
def test_effort(env, data, monkeypatch) -> None:
    out = run_json("effort", "604")
    assert out["sport"] == "ride" and out["power"]["np_w"] == 200
    assert out["trimp"]["value"] is None  # no thresholds and too few activities to observe
    assert "TRIMP" in run_text("effort", "604")
    period = run_json("effort", "--days", "7", "--sport", "all")
    assert period["totals"]["n"] == 0 and period["sessions"] == []
    assert run_json("effort", "--days", "7")["sport"] == "all"
    monkeypatch.delenv("COACH_ATHLETE_SEX", raising=False)
    get_settings.cache_clear()
    assert run_json("effort", "--days", "7")["sex"] == "m"  # no COACH_ATHLETE_SEX: m
    monkeypatch.setenv("COACH_ATHLETE_SEX", "f")
    get_settings.cache_clear()
    assert run_json("effort", "--days", "7")["sex"] == "f"
    assert run_json("effort", "--days", "7", "--sex", "m")["sex"] == "m"
    assert run_json("effort", "--days", "7", "--sport", "run")["sport"] == ["run"]
    assert runner.invoke(app, ["effort", "604", "--sex", "x"]).exit_code == 2
    assert runner.invoke(app, ["effort", "604", "--days", "7"]).exit_code == 2
    assert runner.invoke(app, ["effort", "--days", "7", "--sport", "run,swimrun"]).exit_code == 2


@pytest.mark.db
def test_compare(env, data) -> None:
    out = run_json("compare", "602", "603", "604")
    assert [s["activity_id"] for s in out["sessions"]] == [602, 603, 604]
    assert out["mixed_sports"] is True
    assert out["sessions"][2]["totals"]["speed_kmh"] == 28.8
    assert "602" in run_text("compare", "602", "603")
    assert runner.invoke(app, ["compare", "602"]).exit_code != 0


@pytest.mark.db
def test_similar(env, data) -> None:
    out = run_json("similar", "602")
    assert [c["id"] for c in out["similar"]] == [603]  # the others are of other distances
    assert {"this", "filters", "own_history", "pace_basis"} <= set(out)
    same = run_json("similar", "602", "--same-route")
    assert [c["id"] for c in same["similar"]] == [603]
    assert "similar" in run_text("similar", "602").lower()


@pytest.mark.db
def test_activity_for_a_ride(env, data) -> None:
    out = run_json("activity", "604")
    assert out["sport"] == "ride" and out["totals"]["speed_kmh"] == 28.8
    assert out["power"]["np_w"] == 200
    text = run_text("activity", "604")
    assert "km/h" in text and "NP 200" in text
    run = run_json("activity", "602")
    assert "sport" not in run and "power" not in run
    assert len(out["splits"]) == 6  # 28.8 km in 5 km splits
    assert out["splits"][0]["end_m"] == 5000 and "splits (5000 m)" in text
    assert len(run_json("activity", "604", "--split-m", "1000")["splits"]) == 29
    assert runner.invoke(app, ["activity", "604", "--split-m", "0"]).exit_code == 2


@pytest.mark.db
def test_a_run_is_byte_identical_with_the_default_split(env, data) -> None:
    for extra in ([], ["--json"]):
        default = runner.invoke(app, ["activity", "602", *extra])
        explicit = runner.invoke(app, ["activity", "602", "--split-m", "1000", *extra])
        assert default.exit_code == explicit.exit_code == 0
        assert default.output == explicit.output
    assert "splits (1000 m)" in runner.invoke(app, ["activity", "602"]).output


@pytest.mark.db
def test_intervals_top_options(env, data) -> None:
    out = run_json("intervals", "605", "--top-lap", "3")
    assert [r["cut_s"] for r in out["reps"]] == [0, 20, 0] and out["top"]["lap"] == 3
    assert all(r["top_reached"] for r in out["reps"])
    far = run_text("intervals", "605", "--top-point", "10.00629,20.0")  # 100 m past the top
    assert "rep 1, 2, 3 did not get within 30 m" in far
    assert "top m" in run_text("intervals", "605", "--top-lap", "3")
    plain = run_json("intervals", "605")
    assert "top" not in plain and "cut_s" not in plain["reps"][0]
    assert "top m" not in run_text("intervals", "605")
    both = ["intervals", "605", "--top-lap", "3", "--top-point", "1,2"]
    assert runner.invoke(app, both).exit_code == 2
    assert runner.invoke(app, ["intervals", "605", "--top-point", "north"]).exit_code == 2
    res = runner.invoke(app, ["intervals", "605", "--top-lap", "30"])
    assert res.exit_code == 1 and "no lap 30" in res.output


@pytest.mark.db
def test_activity_for_a_hike_has_no_pa_hr(env, conn) -> None:
    phases = [
        Phase(1500, speed=1.1, hr=130, grade=0.2, power=None, cad=100),
        Phase(1500, speed=2.2, hr=120, power=None, cad=110),
    ]
    put_activity(conn, 606, records(phases), type_key="hiking")
    text = run_text("activity", "606")
    assert "-7.5 bpm" in text and "Pa:HR" not in text and "terrain sets the pace" in text
    assert "splits (1000 m)" in text and "m/h" in text


@pytest.mark.db
def test_a_swim_says_why_it_has_no_plot(env, conn) -> None:
    put_swim(conn, 1801, [length(n, "active", 30.0) for n in range(1, 41)])
    out = run_json("activity", "1801", "--plot")
    assert out["plot"] is None and out["plot_note"].startswith("no plot for swims")
    assert out["swim"]["lengths"]["active"] == 40
    shown = run_text("activity", "1801", "--plot")
    assert "no plot for swims: the summary has the lengths" in shown
    assert "plot:" not in shown and not list(env.rglob("*.png"))
    plain = run_json("activity", "1801")
    assert "plot" not in plain and "plot_note" not in plain
