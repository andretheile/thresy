"""Efficiency factor of steady aerobic sessions: the filter, monthly medians, the trend, own
history, rides, heat adjustment and ``coach analysis efficiency``."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from typer.testing import CliRunner

from tests.analysis.fitness_data import RIDE, TODAY, fixed_today, summary  # noqa: F401
from thresy.analysis import efficiency as ef
from thresy.analysis.cli import app
from thresy.config import get_settings

runner = CliRunner()
START = date(2029, 7, 1)


@pytest.fixture
def env(monkeypatch, tmp_path, test_db, fixed_today):  # noqa: F811
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_TZ", "UTC")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def lthr(conn, value: float = 170.0, sport: str | None = "run") -> None:
    conn.execute(
        "INSERT INTO athlete_thresholds (sport, metric, value, valid_from, source)"
        " VALUES (%s, 'lthr', %s, '2029-01-01', 'manual')",
        (sport, value),
    )


def zones(easy: float, hard: float) -> dict:
    return {
        "hrTimeInZone_1": 0.0,
        "hrTimeInZone_2": easy,
        "hrTimeInZone_3": 0.0,
        "hrTimeInZone_4": hard,
        "hrTimeInZone_5": 0.0,
    }


def speed_on(day: date) -> float:
    """Grade-adjusted speed growing by 1 mm/s per day: EF rises linearly with the date."""
    return 3.0 + 0.001 * (day - START).days


@pytest.fixture
def runs(conn):
    lthr(conn)
    n = 1
    day = START
    while day <= TODAY:
        summary(
            conn, n, day, duration=3600, averageHR=140.0, maxHR=150.0,
            avgGradeAdjustedSpeed=speed_on(day), averageSpeed=2.0, **zones(3500, 100),
        )  # fmt: skip
        n += 1
        day += timedelta(days=10)
    # left out, one reason each
    summary(conn, 900, date(2030, 6, 1), averageHR=160.0, avgGradeAdjustedSpeed=4.0)
    summary(conn, 901, date(2030, 6, 2), averageHR=140.0, avgGradeAdjustedSpeed=4.0,
            **zones(2000, 1500))  # fmt: skip
    summary(conn, 902, date(2030, 6, 3), type_key="treadmill_running", averageHR=140.0)
    summary(conn, 903, date(2030, 6, 4), duration=900, averageHR=140.0)
    return conn


@pytest.mark.db
def test_filter_months_and_trend(runs) -> None:
    out = ef.efficiency(runs, "run", today=TODAY, months=12)
    f = out["filter"]
    assert f["cap_bpm"] == 153.0 and f["basis"] == "lthr" and f["basis_source"] == "manual"
    assert f["left_out"] == {
        "heart rate above the cap": 1,
        "too much time in zones 4-5": 1,
        "indoors": 1,
        "shorter than 20 min": 1,
    }
    assert f["steady"] == f["sessions"] - 4
    assert [m["month"] for m in out["months"]][:2] == ["2029-07", "2029-08"]
    assert len(out["months"]) == 12
    july = out["months"][0]
    days = [START + timedelta(days=k) for k in (0, 10, 20, 30)]
    assert july["n"] == 4
    expected = sorted(speed_on(d) * 60 / 140 for d in days)
    assert july["ef_median"] == pytest.approx((expected[1] + expected[2]) / 2, abs=1e-3)
    t = out["trend"]
    per_month = 0.001 * 60 / 140 * ef.DAYS_PER_MONTH
    assert t["slope_per_month"] == pytest.approx(per_month, abs=1e-5)
    assert t["direction"] == "improving" and t["n"] == f["steady"]
    lm = out["latest_month"]
    assert lm["month"] == "2030-06" and lm["own_history"]["rank"] == 1
    assert lm["own_history"]["n"] == 11
    assert out["last_session"]["speed_source"] == "gap"
    assert out["last_session"]["own_history"]["rank"] == 1


@pytest.mark.db
def test_cap_from_max_hr_and_no_cap(conn) -> None:
    conn.execute(
        "INSERT INTO athlete_thresholds (sport, metric, value, valid_from, source)"
        " VALUES (NULL, 'max_hr', 190, '2029-01-01', 'manual')"
    )
    cap = ef.hr_cap(conn, "run", TODAY)
    assert cap["cap_bpm"] == 152.0 and cap["basis"] == "max_hr"
    conn.execute("DELETE FROM athlete_thresholds")
    assert ef.hr_cap(conn, "run", TODAY)["cap_bpm"] is None  # no activities: nothing observed


@pytest.mark.db
def test_speed_falls_back_to_the_average(conn) -> None:
    summary(conn, 1, date(2030, 6, 1), duration=3000, distance=9000, averageHR=150.0)
    found = ef.sessions(conn, "run", date(2030, 1, 1), TODAY)
    assert found[0]["speed_source"] == "avg"
    assert found[0]["ef"] == pytest.approx(3.0 * 60 / 150)


@pytest.mark.db
def test_rides_use_power(conn) -> None:
    summary(conn, 1, date(2030, 6, 1), type_key=RIDE, averageHR=125.0, normPower=200.0)
    summary(conn, 2, date(2030, 6, 2), type_key=RIDE, averageHR=125.0, avgPower=None)
    out = ef.efficiency(conn, "ride", today=TODAY, months=1)
    assert out["unit"] == "W per bpm"
    assert out["filter"]["left_out"] == {"no power": 1}
    assert (
        out["sessions"][0]["ef"] == pytest.approx(1.6)
        and out["sessions"][0]["power_source"] == "np"
    )
    assert out["trend"]["note"].startswith("needs")


@pytest.mark.db
def test_heat_adjust_removes_the_temperature(conn) -> None:
    lthr(conn)
    for k in range(3):
        summary(conn, 10 + k, date(2030, 1, 10 + k), averageHR=140.0,
                avgGradeAdjustedSpeed=3.5, minTemperature=7.5)  # fmt: skip
        summary(conn, 20 + k, date(2030, 6, 1 + k), averageHR=140.0,
                avgGradeAdjustedSpeed=3.15, minTemperature=27.5)  # fmt: skip
    plain = ef.efficiency(conn, "run", today=TODAY, months=6)
    assert plain["months"][0]["ef_median"] > plain["months"][-1]["ef_median"]
    adjusted = ef.efficiency(conn, "run", today=TODAY, months=6, heat_adjust=True)
    assert adjusted["heat"]["reference_c"] == 17.5 and adjusted["heat"]["adjusted"] == 6
    values = {s["ef_adjusted"] for s in adjusted["sessions"]}
    assert len(values) == 1
    assert values.pop() == pytest.approx((3.5 + 3.15) / 2 * 60 / 140, abs=1e-3)


@pytest.mark.db
def test_efficiency_command(env, runs) -> None:
    result = runner.invoke(app, ["efficiency", "--json"])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output)
    assert set(out) >= {"months", "trend", "latest_month", "filter", "sessions"}
    text = runner.invoke(app, ["efficiency", "--months", "6"]).output
    assert "avg HR ≤ 153 (90% of LTHR 170, manual)" in text
    assert "improving" in text and "rank 1" in text
    assert runner.invoke(app, ["efficiency", "--sport", "swim"]).exit_code == 2
    assert runner.invoke(app, ["efficiency", "--temp-source", "air"]).exit_code == 2
    empty = runner.invoke(app, ["efficiency", "--sport", "ride"]).output
    assert "no steady sessions" in empty
