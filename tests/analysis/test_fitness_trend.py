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
    assert "bests_trend" not in out and out["bests_note"].startswith("a month's best depends")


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
    assert set(out) >= {"months", "vo2max", "ef_trend", "bests_note"}
    text = runner.invoke(app, ["fitness", "--months", "3"]).output
    assert "2030-06" in text and "VO2max 50.5 (2030-04) to 53 (2030-06)" in text
    assert "20:40" in text and "20:25" in text and "compare the best months" in text
    assert "best 5 km:" not in text
    assert runner.invoke(app, ["fitness", "--sport", "swim"]).exit_code == 2


@pytest.mark.db
def test_garmins_daily_scores_by_month(env, data) -> None:
    from tests import garmin_synth as gs

    conn = data
    before = runner.invoke(app, ["fitness", "--months", "3"]).output
    assert "precise" not in before and "endurance" not in before  # nothing stored: as before
    for day, run, ride, endurance, hill in (
        (date(2030, 4, 2), 50.4, 54.0, 6100, 60),
        (date(2030, 4, 28), 50.9, None, 6150, 62),
        (date(2030, 6, 12), 52.6, 55.5, 6400, 66),
    ):
        gs.put(conn, "max_metrics", day.isoformat(),
               [gs.vo2max_entry(day, run=run, ride=ride)], day=day)  # fmt: skip
        gs.put(conn, "endurance_score", day.isoformat(), gs.endurance_score(day, endurance),
               day=day)  # fmt: skip
        gs.put(conn, "hill_score", day.isoformat(), gs.hill_score(day, hill, 50, 70), day=day)
    out = ft.fitness(conn, "run", today=TODAY, months=3)
    months = {m["month"]: m for m in out["months"]}
    april = months["2030-04"]
    assert (april["vo2max_precise"], april["endurance_score"], april["hill_score"]) == (
        50.9,
        6150,
        62,
    )
    assert months["2030-05"]["vo2max_precise"] is None and months["2030-06"]["hill_score"] == 66
    ride = ft.fitness(conn, "ride", today=TODAY, months=3)
    ride_april = {m["month"]: m for m in ride["months"]}["2030-04"]
    assert ride_april["vo2max_precise"] == 54.0 and ride_april["hill_score"] is None
    text = runner.invoke(app, ["fitness", "--months", "3"]).output
    header = next(line for line in text.splitlines() if line.startswith("month"))
    assert header.split()[-3:] == ["precise", "endurance", "hill"]
    assert "Garmin's own estimates" in text and "52.6" in text and "6400" in text
