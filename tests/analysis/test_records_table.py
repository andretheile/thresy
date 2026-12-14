"""``coach analysis records``: Garmin's records next to the bests in the summaries."""

from __future__ import annotations

import json
from datetime import date

import pytest
from typer.testing import CliRunner

from tests.analysis.fitness_data import RIDE, TODAY, fixed_today, summary  # noqa: F401
from thresy import store
from thresy.analysis import records_table as rt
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


def pr(key: str, label: str, value: float, day: date, source: str = "garmin_pr"):
    return store.PersonalRecord(key, label, value, 90, "Synthetic", day, source)


@pytest.fixture
def data(conn):
    summary(conn, 1, date(2029, 4, 1), fastestSplit_5000=1250.0, fastestSplit_10000=2600.0)
    summary(conn, 2, date(2030, 3, 1), fastestSplit_5000=1220.0)
    summary(conn, 3, date(2030, 4, 1), type_key=RIDE, maxAvgPower_1200=250.0)
    store.upsert_personal_records(
        conn,
        [
            pr("garmin_3", "5k", 1180.0, date(2027, 5, 1)),
            pr("garmin_6", "marathon", 12000.0, date(2026, 10, 1)),
            pr("garmin_7", "longest_run_m", 42500.0, date(2026, 10, 1)),
            pr("garmin_8", "longest_ride", 120000.0, date(2028, 7, 1)),
            pr("garmin_12", "most_steps_day", 40000.0, date(2028, 7, 2)),
            pr("computed_hm", "hm", 5700.0, date(2028, 4, 1), "computed"),
        ],
    )
    return conn


@pytest.mark.db
def test_records_merge_garmin_and_the_data(data) -> None:
    out = rt.records(data, "run", TODAY)
    by_label = {r["label"]: r for r in out["rows"]}
    assert list(by_label) == ["5 km", "10 km", "half marathon", "marathon"]
    five = by_label["5 km"]
    assert five["garmin_pr"]["time_s"] == 1180.0 and five["garmin_pr"]["pace_s_per_km"] == 236.0
    assert five["all_time"]["time_s"] == 1220.0 and five["season"]["time_s"] == 1220.0
    assert five["last_season"]["time_s"] == 1250.0
    assert five["pr_vs_all_time_s"] == -40.0  # Garmin's record is older and faster
    half = by_label["half marathon"]
    assert half["garmin_pr"] is None and half["other_prs"][0]["source"] == "computed"
    assert by_label["marathon"]["all_time"] is None
    others = {o["label"]: o for o in out["other_records"]}
    assert set(others) == {"longest_run_m", "most_steps_day"}
    assert (
        others["longest_run_m"]["distance_km"] == 42.5
        and others["most_steps_day"]["unit"] == "steps"
    )


@pytest.mark.db
def test_records_for_rides(data) -> None:
    out = rt.records(data, "ride", TODAY)
    assert [r["label"] for r in out["rows"]] == ["20 min"]
    assert out["rows"][0]["garmin_pr"] is None and out["rows"][0]["season"]["power_w"] == 250.0
    assert {o["label"] for o in out["other_records"]} == {"longest_ride", "most_steps_day"}


@pytest.mark.db
def test_records_command(env, data) -> None:
    result = runner.invoke(app, ["records", "--json"])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output)
    assert set(out) >= {"rows", "other_records", "season", "last_season", "sport"}
    text = runner.invoke(app, ["records"]).output
    assert (
        "Garmin record" in text and "19:40 2027-05-01" in text and "longest_run_m 42.5 km" in text
    )
    swim = runner.invoke(app, ["records", "--sport", "swim"])
    assert swim.exit_code == 2


@pytest.mark.db
def test_records_without_data(env, conn) -> None:
    text = runner.invoke(app, ["records"]).output
    assert "no records and no bests" in text
