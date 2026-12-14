"""Minetti's cost model, the cost of a course, and the athlete's own pace-gradient curve."""

from __future__ import annotations

import json
from datetime import date

import numpy as np
import pytest
from typer.testing import CliRunner

from tests.analysis.fitness_data import TODAY, fixed_today, recorded  # noqa: F401
from tests.analysis.synth import Phase, frame, records
from thresy.analysis import terrain as tr
from thresy.analysis.cli import app
from thresy.config import get_settings

runner = CliRunner()
V0 = 3.0  # flat speed of the made-up athlete, m/s


@pytest.fixture
def env(monkeypatch, tmp_path, test_db, fixed_today):  # noqa: F811
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_TZ", "UTC")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_minetti_cost() -> None:
    assert tr.minetti_cost(0.0) == pytest.approx(3.6)
    assert tr.minetti_cost(0.1) == pytest.approx(
        155.4e-5 - 30.4e-4 - 43.3e-3 + 46.3e-2 + 19.5e-1 + 3.6
    )
    assert tr.relative_cost(-20.0) == pytest.approx(0.5, abs=0.01)  # the cheapest slope
    assert tr.minetti_cost(0.9) == tr.minetti_cost(0.45)  # clipped to the measured range
    assert list(tr.class_of(np.array([0.99, 1.0, -1.0, 3.0]))) == [0.0, 2.0, -2.0, 4.0]


def test_course_cost_flat_rolling_and_downhill() -> None:
    dist = np.arange(0, 10_001, 10.0)
    flat = tr.course_cost(dist, np.zeros_like(dist))
    assert flat["cost_factor"] == 1.0 and flat["length_km"] == 10.0
    up = tr.course_cost(dist, dist * 0.03)
    assert up["cost_factor"] == pytest.approx(tr.relative_cost(3.0), abs=1e-3)
    assert up["ascent_m"] == 300 and up["descent_m"] == 0
    # up 3 % then down 3 %: ups and downs do not cancel
    rolling = tr.course_cost(dist, np.minimum(dist, 10_000 - dist) * 0.03)
    expected = (tr.relative_cost(3.0) + tr.relative_cost(-3.0)) / 2
    assert rolling["cost_factor"] == pytest.approx(expected, abs=1e-3) and expected > 1.0
    half = tr.course_cost(dist, dist * 0.03, from_m=0, to_m=5000)
    assert half["length_km"] == 5.0


def hilly_phases(hr: float = 140.0) -> list[Phase]:
    """A 10-minute flat warm-up, then 1500 m each: flat, up 4 %, flat, down 4 %, flat, all at the
    same heart rate and the speed Minetti's model gives for the same effort."""

    def leg(grade: float) -> Phase:
        speed = V0 / tr.relative_cost(grade * 100)
        return Phase(round(1500 / speed), speed=speed, hr=hr, grade=grade)

    return [Phase(600, speed=V0, hr=hr - 20), *(leg(g) for g in (0, 0.04, 0, -0.04, 0))]


def test_pieces_and_keep() -> None:
    df = frame(records(hilly_phases()))
    piece = tr.pieces(df)
    n = len(piece["grade_pct"])
    total = df["dist"].iloc[-1]
    assert n == int(total // 100) + (total % 100 >= 50)  # a last piece of half a piece counts
    kept = tr.keep(piece, (130, 150))
    assert not kept[piece["start_s"] < tr.WARMUP_S].any()  # the warm-up is left out
    up = kept & (np.abs(piece["grade_pct"] - 4) < 0.1)
    assert up.sum() >= 10
    assert np.median(1000 / piece["speed"][up]) == pytest.approx(
        1000 / V0 * tr.relative_cost(4), rel=0.01
    )
    assert tr.pieces(frame(records([Phase(20, speed=3.0)])))["grade_pct"].size == 0


@pytest.mark.db
def test_own_curve_matches_minetti_for_a_minetti_runner(conn) -> None:
    recorded(conn, 1, date(2030, 6, 1), hilly_phases())
    recorded(conn, 2, date(2030, 6, 5), hilly_phases())
    recorded(conn, 3, date(2030, 6, 6), [Phase(1500, speed=3.0)], type_key="treadmill_running")
    out = tr.own_curve(conn, today=TODAY, months=3, limit=10, hr_band=(130, 150))
    assert out["activities_read"] == 2 and out["activities_used"] == 2
    classes = {c["grade_pct"]: c for c in out["classes"]}
    assert classes[0.0]["pace_s_per_km"] == pytest.approx(1000 / V0, abs=1)
    for grade in (4.0, -4.0):
        c = classes[grade]
        assert c["pieces"] >= 20 and c["activities"] == 2
        assert c["own_relative"] == pytest.approx(c["minetti_relative"], abs=0.02)
        assert abs(c["own_vs_minetti_pct"]) < 2
    assert classes[10.0]["pieces"] == 0 and classes[10.0]["own_relative"] is None
    limited = tr.own_curve(conn, today=TODAY, months=3, limit=1, hr_band=(130, 150))
    assert limited["activities_read"] == 1 and limited["last_date"] == date(2030, 6, 5)
    outside = tr.own_curve(conn, today=TODAY, months=3, limit=10, hr_band=(160, 170))
    assert outside["pieces"] == 0 and outside["flat_pace_s_per_km"] is None
    assert "too few flat pieces" in tr.format_text(outside)


@pytest.mark.db
def test_terrain_command(env, conn) -> None:
    recorded(conn, 1, date(2030, 6, 1), hilly_phases())
    result = runner.invoke(app, ["terrain", "--hr", "130-150", "--json"])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output)
    assert set(out) >= {"classes", "hr_band", "pieces", "flat_pace_s_per_km", "model"}
    assert out["hr_band"]["basis"] is None
    text = runner.invoke(app, ["terrain", "--hr", "130-150"]).output
    assert "Minetti x" in text and "+4%" in text
    assert runner.invoke(app, ["terrain", "--hr", "150"]).exit_code == 2
    # without --hr: 70-80 % of the maximum heart rate in force
    conn.execute(
        "INSERT INTO athlete_thresholds (sport, metric, value, valid_from, source)"
        " VALUES (NULL, 'max_hr', 185, '2029-01-01', 'manual')"
    )
    band = json.loads(runner.invoke(app, ["terrain", "--json"]).output)["hr_band"]
    assert (band["low_bpm"], band["high_bpm"]) == (130, 148)
    assert band["basis"] == {"max_hr": 185.0, "source": "manual"}
