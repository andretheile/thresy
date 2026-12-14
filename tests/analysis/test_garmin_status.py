"""coach analysis garmin-status and the readers of Garmin's views (synthetic payloads)."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from typer.testing import CliRunner

from tests import garmin_synth as gs
from thresy import catalog
from thresy.analysis import garmin_status as gst
from thresy.analysis import garmin_views as gv
from thresy.analysis.cli import app
from thresy.config import get_settings

runner = CliRunner()
TODAY = date(2030, 6, 15)


@pytest.fixture
def env(monkeypatch, tmp_path, test_db):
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


@pytest.mark.db
def test_garmin_status(env, conn) -> None:
    gs.scenario(conn, TODAY)
    r = gst.garmin_status(conn, TODAY, days=28)
    assert r["missing"] == []
    ts = r["training_status"]
    assert (ts["status"], ts["since"], ts["date"]) == (
        "PRODUCTIVE",
        TODAY - timedelta(days=13),
        TODAY,
    )
    assert ts["days_by_status"] == {"PRODUCTIVE": 28}
    load = r["load"]
    assert (load["acwr"], load["acute_load"], load["chronic_load"]) == (1.13, 515, 450)
    assert load["then"]["acwr"] == 0.9 and load["then"]["date"] == TODAY - timedelta(days=28)
    balance = {p["part"]: p for p in r["load_balance"]["parts"]}
    assert balance["aerobic_high"]["position"] == "above"
    assert r["load_balance"]["feedback"] == "HIGH_AEROBIC_OVERAGE"
    rd = r["readiness"]
    assert rd["score"] == gs.readiness_score(TODAY) and rd["window"]["n"] == 28
    assert r["vo2max"]["run"]["vo2max"] == 52.0 and r["vo2max"]["run"]["change"] == 1.0
    assert r["vo2max"]["ride"]["then"]["vo2max"] == 55.0
    assert r["scores"]["endurance_score"]["value"] == 6630
    assert r["scores"]["endurance_score"]["then"] is None  # none before the daily payloads
    half = {d["distance"]: d for d in r["race_predictions"]["distances"]}["half"]
    assert (half["time_s"], half["then_s"], half["change_s"]) == (5900, 6000, -100)
    th = r["thresholds"]
    assert th["lt_hr_bpm"] == {"date": TODAY - timedelta(days=40), "value": 171.0}
    assert th["lt_speed_mps"]["value"] == pytest.approx(3.4)
    assert th["lt_speed_mps"]["pace_s_per_km"] == 294
    assert th["ride_ftp_w"]["value"] == 250.0
    text = runner.invoke(app, ["garmin-status", "--date", TODAY.isoformat()]).output
    lines = text.strip().splitlines()
    assert lines[0].startswith(f"Garmin's own numbers on {TODAY}, window 28 days")
    assert "days in the window: productive 28" in text and "; high aerobic overage" in text
    assert all(line.endswith("· Garmin's estimate") for line in lines[1:])
    assert "load (2030-06-15): ACWR 1.13 optimal, acute 515, chronic 450" in text
    assert "lactate threshold 171 bpm at 4:54/km (2030-05-06)" in text
    assert "half 1:38:20 (was 1:40:00)" in text
    out = as_json("garmin-status", "--date", TODAY.isoformat(), "--days", "7")
    assert out["days"] == 7 and out["load"]["then"]["acwr"] == 1.06


@pytest.mark.db
def test_nothing_stored(env, conn) -> None:
    out = as_json("garmin-status")
    assert out["missing"] == list(gst.SECTIONS)
    text = runner.invoke(app, ["garmin-status"]).output
    assert "nothing stored for: training status, load, load balance" in text
    assert runner.invoke(app, ["garmin-status", "--days", "0"]).exit_code == 2


def test_catalog_entry() -> None:
    catalog.load()
    entry = {" ".join(e.path): e for e in catalog.entries()}["analysis garmin-status"]
    assert entry.group == "fitness" and "race_predictions" in entry.outputs


@pytest.mark.db
def test_body_weight(conn) -> None:
    assert gv.body_weight(conn, TODAY) is None
    gs.put(conn, "weigh_ins", "2030-06-01",
           gs.weigh_ins_day(date(2030, 6, 1), [gs.weigh_in(date(2030, 6, 1), 70.4, 7),
                                               gs.weigh_in(date(2030, 6, 1), 70.0, 20)]),
           day=date(2030, 6, 1))  # fmt: skip
    gs.put(conn, "weigh_ins", "2030-06-21",
           gs.weigh_ins_day(date(2030, 6, 21), [gs.weigh_in(date(2030, 6, 21), 69.5)]),
           day=date(2030, 6, 21))  # fmt: skip
    # The last weigh-in of a day counts; of two equally far the earlier.
    assert gv.body_weight(conn, date(2030, 6, 11)) == {
        "date": date(2030, 6, 1),
        "weight_kg": 70.0,
        "days_away": -10,
    }
    assert gv.body_weight(conn, TODAY)["date"] == date(2030, 6, 21)
    assert gv.body_weight(conn, date(2030, 8, 1)) is None  # more than 30 days away
    assert gv.body_weight(conn, date(2030, 8, 1), max_days=45)["weight_kg"] == 69.5


@pytest.mark.db
def test_prediction_distances(conn) -> None:
    assert gv.prediction_column(21097.5) == "time_half_s"
    assert gv.prediction_column(21100) == "time_half_s" and gv.prediction_column(21300) is None
    assert gv.prediction_for(conn, 5000, TODAY) is None
