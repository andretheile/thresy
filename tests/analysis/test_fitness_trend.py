"""``coach analysis fitness``: VO2max, EF and bests by month."""

from __future__ import annotations

import json
from datetime import date

import pytest
from typer.testing import CliRunner

from tests.analysis.fitness_data import RIDE, TODAY, fixed_today, summary  # noqa: F401
from thresy.analysis import fitness_trend as ft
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


@pytest.fixture
def data(conn):
    conn.execute(
        "INSERT INTO athlete_thresholds (sport, metric, value, valid_from, source)"
        " VALUES ('run', 'lthr', 170, '2029-01-01', 'manual')"
    )
    rows = [
        # id, day, VO2max, 5 km split, GAP speed
        (1, date(2030, 4, 3), 50.0, 1250.0, 3.0),
        (2, date(2030, 4, 20), 51.0, 1240.0, 3.0),
        (3, date(2030, 5, 5), 51.0, None, 3.1),
        (4, date(2030, 6, 2), 52.0, 1225.0, 3.2),
        (5, date(2030, 6, 10), 53.0, 1230.0, 3.2),
        (6, date(2029, 1, 10), 45.0, 1300.0, 2.8),  # before the window: in own history only
    ]
    for n, day, vo2, split, gap in rows:
        extra = {"fastestSplit_5000": split} if split else {}
        summary(conn, n, day, averageHR=140.0, vO2MaxValue=vo2, avgGradeAdjustedSpeed=gap, **extra)
    summary(conn, 7, date(2030, 6, 3), type_key=RIDE, averageHR=120.0, vO2MaxValue=58.0,
            maxAvgPower_1200=260.0)  # fmt: skip
    return conn


@pytest.mark.db
def test_markers_by_month(data) -> None:
    out = ft.fitness(data, "run", today=TODAY, months=3)
    months = {m["month"]: m for m in out["months"]}
    assert list(months) == ["2030-04", "2030-05", "2030-06"]
    april = months["2030-04"]
    assert (
        april["vo2max_median"] == 50.5 and april["vo2max_last"] == 51.0 and april["vo2max_n"] == 2
    )
    assert april["bests"]["fastestSplit_5000"]["time_s"] == 1240.0
    assert april["ef_median"] == pytest.approx(3.0 * 60 / 140, abs=1e-3)
    assert months["2030-05"]["bests"] == {}
    assert months["2030-06"]["vo2max_last"] == 53.0
    v = out["vo2max"]
    assert (v["first"], v["last"], v["change"]) == (50.5, 53.0, 2.5)
    assert v["own_history"]["rank"] == 1 and v["own_history"]["n"] == 6  # the ride is apart
    t = out["bests_trend"]["fastestSplit_5000"]
    assert (t["first"], t["last"], t["months"]) == (1240.0, 1225.0, 2)
    assert t["change_pct"] == pytest.approx((1225 - 1240) / 1240 * 100, abs=0.05)


@pytest.mark.db
def test_rides_and_empty(data) -> None:
    out = ft.fitness(data, "ride", today=TODAY, months=3)
    june = out["months"][-1]
    assert june["vo2max_last"] == 58.0
    assert june["bests"]["maxAvgPower_1200"]["power_w"] == 260.0
    assert june["ef_median"] == pytest.approx(250 / 120, abs=1e-3)  # average power / HR
    empty = ft.fitness(data, "run", today=date(2028, 1, 31), months=1)
    assert "no VO2max" in ft.format_text(empty)


@pytest.mark.db
def test_fitness_command(env, data) -> None:
    result = runner.invoke(app, ["fitness", "--months", "3", "--json"])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output)
    assert set(out) >= {"months", "vo2max", "ef_trend", "bests_trend"}
    text = runner.invoke(app, ["fitness", "--months", "3"]).output
    assert "2030-06" in text and "VO2max 50.5 (2030-04) to 53 (2030-06)" in text
    assert "best 5 km: 20:40 (2030-04) to 20:25 (2030-06)" in text
    assert runner.invoke(app, ["fitness", "--sport", "swim"]).exit_code == 2
