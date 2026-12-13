"""Suggested thresholds: LTHR and threshold pace from races, FTP from 20-min power, CSS from swim
lengths; nothing is stored."""

from __future__ import annotations

import json
from datetime import date

import pytest
from typer.testing import CliRunner

from tests.analysis.fitness_data import (  # noqa: F401
    RIDE,
    TODAY,
    fixed_today,
    race,
    recorded,
    summary,
)
from tests.analysis.synth import Phase
from thresy.analysis import thresholds_estimate as te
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


def ten_k(hr_end: float) -> list[Phase]:
    """A made-up 10 km race of 40 min: 20 min with the heart rate rising, 20 min at ``hr_end``."""
    return [
        Phase(1200, speed=4.1667, hr=(150.0, hr_end), cad=180.0),
        Phase(1200, speed=4.1667, hr=hr_end, cad=180.0),
    ]


@pytest.fixture
def races(conn):
    recorded(conn, 1, date(2030, 3, 1), ten_k(172.0))
    race(conn, date(2030, 3, 1), "Spring 10k", 10.0, time_s=2395.0, activity_id=1)
    # Garmin marks it as a race; no entry in races
    recorded(conn, 2, date(2030, 5, 1), ten_k(176.0), eventType={"typeKey": "race"})
    # a half marathon: too long for either estimate
    summary(conn, 3, date(2030, 4, 1), distance=21098.0, duration=5400.0, averageHR=165.0)
    race(conn, date(2030, 4, 1), "Half", 21.1, time_s=5400.0, activity_id=3)
    # an ordinary run: not an effort
    recorded(conn, 4, date(2030, 5, 10), ten_k(160.0))
    return conn


def test_pace_at_hour() -> None:
    # 10 km in 40 min carried to 60 min: d60 = 10000 * 1.5^(1/1.06)
    d60 = 10000 * 1.5 ** (1 / 1.06)
    assert te.pace_at_hour(10000, 2400) == pytest.approx(3600 / d60 * 1000)
    assert te.pace_at_hour(15000, 3600) == pytest.approx(240.0)  # an hour is itself


@pytest.mark.db
def test_run_estimates(races) -> None:
    out = te.estimate(races, today=TODAY, sport="run")
    assert out["stored"] is False
    efforts = {e["activity_id"]: e for e in out["efforts"]}
    assert set(efforts) == {1, 2, 3}
    assert efforts[1]["origin"] == "race" and efforts[2]["origin"] == "garmin race"
    assert efforts[1]["time_s"] == 2395.0 and efforts[1]["time_source"] == "official"
    assert efforts[1]["lthr_bpm"] == pytest.approx(172.0, abs=0.5)
    assert efforts[2]["lthr_bpm"] == pytest.approx(176.0, abs=0.5)
    assert efforts[3]["lthr_bpm"] is None and efforts[3]["pace60_s_per_km"] is None
    assert any("not 30 to 60 min" in n for n in efforts[3]["notes"])
    by = {s["metric"]: s for s in out["suggestions"]}
    lthr = by["lthr"]
    assert lthr["value"] == 174 and lthr["valid_from"] == date(2030, 5, 1)
    assert lthr["current"] is None and lthr["change"] is None
    assert lthr["command"].startswith(
        "coach athlete thresholds set lthr 174 --sport run --from 2030-05-01 --source estimate"
    )
    pace = by["threshold_pace_s_per_km"]
    # the official 2395 s beats the watch's 2400 s of the Garmin race
    assert pace["valid_from"] == date(2030, 3, 1)
    assert pace["value"] == round(te.pace_at_hour(10000, 2395))
    assert f"threshold_pace_s_per_km {pace['text'][:-3]} --sport run" in pace["command"]


@pytest.mark.db
def test_current_values_and_given_activity(races) -> None:
    races.execute(
        "INSERT INTO athlete_thresholds (sport, metric, value, valid_from, source)"
        " VALUES ('run', 'lthr', 170, '2029-01-01', 'manual')"
    )
    out = te.estimate(races, today=TODAY, sport="run", given=[4])
    lthr = next(s for s in out["suggestions"] if s["metric"] == "lthr")
    assert lthr["value"] == 172  # median of 172, 176 and 160
    assert lthr["current"]["value"] == 170.0 and lthr["change"] == 2.0
    assert {e["origin"] for e in out["efforts"]} == {"race", "garmin race", "given"}
    stored = races.execute("SELECT count(*) AS n FROM athlete_thresholds").fetchone()["n"]
    assert stored == 1


@pytest.mark.db
def test_unreliable_heart_rate_gives_no_lthr(conn) -> None:
    # heart rate locked to the cadence for the whole race
    phases = [Phase(2400, speed=4.1667, hr=180.0, cad=180.0)]
    recorded(conn, 1, date(2030, 3, 1), phases)
    race(conn, date(2030, 3, 1), "Locked 10k", 10.0, time_s=2400.0, activity_id=1)
    out = te.estimate(conn, today=TODAY, sport="run")
    effort = out["efforts"][0]
    assert effort["hr_check"] == "unreliable" and effort["lthr_bpm"] is None
    assert [s["metric"] for s in out["suggestions"]] == ["threshold_pace_s_per_km"]


@pytest.mark.db
def test_ftp_and_css(conn) -> None:
    summary(conn, 10, date(2030, 5, 1), type_key=RIDE, maxAvgPower_1200=280.0)
    summary(conn, 11, date(2029, 1, 1), type_key=RIDE, maxAvgPower_1200=320.0)  # too old
    summary(conn, 20, date(2030, 6, 1), type_key="lap_swimming", distance=1500.0,
            poolLength=2500.0)  # fmt: skip
    lengths = (
        [("active", "freestyle", 22.0)] * 8  # 200 m in 176 s
        + [("idle", None, 60.0)]
        + [("active", "freestyle", 23.0)] * 16  # 400 m in 368 s, 200 m in 184 s
        + [("active", "breaststroke", 30.0)] * 4
    )
    for n, (kind, stroke, seconds) in enumerate(lengths, start=1):
        conn.execute(
            "INSERT INTO activity_lengths (activity_id, length_no, length_type, stroke, duration_s)"
            " VALUES (20, %s, %s, %s, %s)",
            (n, kind, stroke, seconds),
        )
    out = te.estimate(conn, today=TODAY)
    by = {s["metric"]: s for s in out["suggestions"]}
    assert set(by) == {"ftp_w", "css_s_per_100m"}
    assert by["ftp_w"]["value"] == 266 and by["ftp_w"]["sport"] == "ride"
    css = by["css_s_per_100m"]
    assert [e["time_s"] for e in css["evidence"]] == [176.0, 368.0]
    assert css["value"] == 96 and css["same_session"] is True
    assert "css_s_per_100m 1:36 --sport swim --from 2030-06-01" in css["command"]
    assert te.estimate(conn, today=TODAY, sport="swim")["efforts"] == []


@pytest.mark.db
def test_thresholds_estimate_command(env, races) -> None:
    result = runner.invoke(app, ["thresholds-estimate", "--json"])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output)
    assert set(out) >= {"suggestions", "efforts", "stored"}
    text = runner.invoke(app, ["thresholds-estimate", "--sport", "run"]).output
    assert "nothing was stored" in text and "coach athlete thresholds set lthr 174" in text
    assert "garmin race" in text
    assert runner.invoke(app, ["thresholds-estimate", "--sport", "row"]).exit_code == 2
    empty = runner.invoke(app, ["thresholds-estimate", "--days", "1"]).output
    assert "no evidence" in empty
