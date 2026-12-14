"""Suggested thresholds: LTHR and threshold pace from races, FTP from 20-min power, CSS from swim
lengths; nothing is stored."""

from __future__ import annotations

import json
from datetime import date

import pytest
from typer.testing import CliRunner

from tests.analysis.fitness_data import (  # noqa: F401
    RIDE,
    ROAD_10K_S,
    TODAY,
    days_before,
    fixed_today,
    polluted,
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
    race(conn, date(2030, 3, 1), "Fast 10k", 10.0, time_s=2395.0, activity_id=1)
    # Garmin marks it as a race; no entry in races
    recorded(conn, 2, date(2030, 5, 1), ten_k(176.0), eventType={"typeKey": "race"})
    # a half marathon without records: a threshold pace, no LTHR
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
    assert efforts[3]["lthr_bpm"] is None
    assert efforts[3]["pace60_s_per_km"] == pytest.approx(te.pace_at_hour(21100, 5400), abs=0.1)
    assert any("no per-second data" in n for n in efforts[3]["notes"])
    assert efforts[1]["lthr_method"] == te.FRIEL
    by = {s["metric"]: s for s in out["suggestions"]}
    lthr = by["lthr"]
    assert lthr["value"] == 174 and lthr["valid_from"] == date(2030, 5, 1)
    assert lthr["method"] == te.FRIEL and lthr["confidence"] == "normal"
    assert lthr["current"] is None and lthr["change"] is None
    assert lthr["command"].startswith(
        "coach athlete thresholds set lthr 174 --sport run --from 2030-05-01 --source estimate"
    )
    pace = by["threshold_pace_s_per_km"]
    # the newest maximal effort (the Garmin race), the fastest (official 2395 s) as context
    assert pace["valid_from"] == date(2030, 5, 1) and pace["recent"] is True
    assert pace["value"] == round(efforts[2]["pace60_s_per_km"])
    assert pace["fastest"]["local_date"] == date(2030, 3, 1)
    assert pace["fastest"]["value"] == round(te.pace_at_hour(10000, 2395))
    assert (
        f"threshold_pace_s_per_km {pace['text'][:-3]} --sport run --from 2030-05-01"
        in (pace["command"])
    )
    later = te.estimate(races, today=date(2030, 9, 15), sport="run")
    text = te.format_text(later)
    assert "no maximal effort in the last 90 days" in text
    assert "fastest in the window: " in text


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


def half(hr_end: float, seconds: int = 5100) -> list[Phase]:
    """A made-up half marathon of 85 min: the heart rate rises for 10 min, then holds."""
    speed = 21097.5 / seconds
    return [
        Phase(600, speed=speed, hr=(140.0, hr_end), cad=180.0),
        Phase(seconds - 600, speed=speed, hr=hr_end, cad=180.0),
    ]


@pytest.mark.db
def test_lthr_from_long_races_is_a_lower_estimate(conn) -> None:
    for n, (day, hr) in enumerate(((date(2030, 3, 1), 166.0), (date(2030, 5, 1), 170.0)), 1):
        recorded(conn, n, day, half(hr))
        race(conn, day, f"Half {n}", 21.0975, time_s=5100.0, activity_id=n)
    out = te.estimate(conn, today=TODAY, sport="run")
    lthr = next(s for s in out["suggestions"] if s["metric"] == "lthr")
    assert lthr["method"] == te.LONG_RACE and lthr["confidence"] == "lower"
    assert lthr["value"] == 168 and lthr["valid_from"] == date(2030, 5, 1)
    assert "a lower estimate" in lthr["command"]
    # a 10 km race with a Friel value takes over; the long races stay as evidence
    recorded(conn, 3, date(2030, 4, 1), ten_k(175.0))
    race(conn, date(2030, 4, 1), "10k", 10.0, time_s=2400.0, activity_id=3)
    out = te.estimate(conn, today=TODAY, sport="run")
    lthr = next(s for s in out["suggestions"] if s["metric"] == "lthr")
    assert lthr["method"] == te.FRIEL and lthr["value"] == 175
    assert [e["used"] for e in lthr["evidence"]].count(False) == 2


@pytest.mark.db
def test_a_polluted_season(conn) -> None:
    polluted(conn)
    out = te.estimate(conn, today=TODAY, sport="run")
    efforts = {e["name"]: e for e in out["efforts"]}
    assert efforts["Road 10k"]["lthr_method"] == te.FRIEL
    assert efforts["Road half"]["lthr_method"] == te.LONG_RACE
    trail = efforts["Mountain trail 30k"]
    assert trail["pace60_s_per_km"] is None and trail["lthr_bpm"] is None
    assert any("not 20 to 100 min" in n for n in trail["notes"])
    assert out["bests"] == []  # the slow bests of the training run are not maximal
    by = {s["metric"]: s for s in out["suggestions"]}
    assert by["lthr"]["value"] == round(efforts["Road 10k"]["lthr_bpm"])
    pace = by["threshold_pace_s_per_km"]
    expected = te.pace_at_hour(10000, ROAD_10K_S)
    assert pace["value"] == pytest.approx(expected, abs=1.5)


@pytest.mark.db
def test_a_maximal_best_gives_a_threshold_pace(conn) -> None:
    race(conn, days_before(30), "10k", 10.0, time_s=2500.0)
    summary(conn, 5, days_before(10), distance=16000.0, duration=3900.0, fastestSplit_10000=2440.0)
    out = te.estimate(conn, today=TODAY, sport="run")
    assert [b["activity_id"] for b in out["bests"]] == [5]
    pace = next(s for s in out["suggestions"] if s["metric"] == "threshold_pace_s_per_km")
    assert pace["value"] == round(te.pace_at_hour(10000, 2440))
    assert pace["evidence"][-1]["origin"] == "best"


@pytest.mark.db
def test_threshold_pace_follows_current_form(conn) -> None:
    # a fast 10 km seven months ago, a slower one last week: the suggestion is last week's
    recorded(conn, 1, days_before(200), ten_k(172.0))
    race(conn, days_before(200), "Fast 10k", 10.0, time_s=2300.0, activity_id=1)
    recorded(conn, 2, days_before(7), ten_k(170.0))
    race(conn, days_before(7), "Recent 10k", 10.0, time_s=2450.0, activity_id=2)
    out = te.estimate(conn, today=TODAY, sport="run")
    pace = next(s for s in out["suggestions"] if s["metric"] == "threshold_pace_s_per_km")
    assert pace["value"] == round(te.pace_at_hour(10000, 2450))
    assert pace["valid_from"] == days_before(7)
    assert pace["fastest"]["value"] == round(te.pace_at_hour(10000, 2300))
    lthr = next(s for s in out["suggestions"] if s["metric"] == "lthr")
    assert lthr["value"] == 171  # still the median
