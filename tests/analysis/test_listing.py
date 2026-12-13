"""coach analysis list: sports, distance and hilliness filters, sort and limit (one SQL query)."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from tests import synthetic
from thresy import store
from thresy.analysis import listing
from thresy.analysis.cli import app
from thresy.config import get_settings

pytestmark = pytest.mark.db
runner = CliRunner()


@pytest.fixture
def env(monkeypatch, tmp_path, test_db):
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_TZ", "UTC")
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def put(conn, activity_id: int, day: str, type_key: str, km: float, gain: float, load: float,
        minutes: float) -> None:  # fmt: skip
    store.upsert_activity(
        conn,
        synthetic.activity(
            activity_id,
            type_key=type_key,
            start_local=f"{day} 07:00:00",
            start_gmt=f"{day} 06:00:00",
            distance=km * 1000,
            duration=minutes * 60 + 30,
            moving=minutes * 60,
            elevationGain=gain,
            activityTrainingLoad=load,
            averageSpeed=km * 1000 / (minutes * 60),
        ),
        source="test",
    )


@pytest.fixture
def history(conn):
    put(conn, 1, "2030-03-01", "running", 10.0, 50, 80, 50)  # flat 10 km
    put(conn, 2, "2030-03-03", "trail_running", 12.0, 480, 190, 80)  # hilly 12 km
    put(conn, 3, "2030-03-05", "cycling", 60.0, 600, 150, 120)
    put(conn, 4, "2030-03-06", "lap_swimming", 2.0, 0, 40, 40)
    put(conn, 5, "2030-03-07", "running", 21.1, 120, 210, 100)
    return conn


def listed(*args: str) -> list[dict]:
    result = runner.invoke(app, ["list", *args, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["activities"]


def ids(*args: str) -> list[int]:
    return [a["id"] for a in listed(*args)]


def test_default_is_runs_newest_first_with_the_new_columns(env, history) -> None:
    rows = listed()
    assert [a["id"] for a in rows] == [5, 2, 1]
    hilly = rows[1]
    assert hilly["sport"] == "run" and hilly["training_load"] == 190
    assert hilly["distance_km"] == 12.0 and hilly["moving_min"] == 80.0
    assert hilly["ascent_m_per_km"] == 40.0
    for key in ("id", "start_utc", "local_date", "type", "name", "distance_m", "avg_hr",
                "elev_gain_m", "has_records"):  # fmt: skip
        assert key in hilly


def test_sport_filter(env, history) -> None:
    assert ids("--sport", "ride") == [3]
    assert ids("--sport", "ride,swim") == [4, 3]
    assert ids("--sport", "all") == [5, 4, 3, 2, 1]
    assert ids("--all-types") == [5, 4, 3, 2, 1]
    result = runner.invoke(app, ["list", "--sport", "running", "--json"])
    assert result.exit_code == 2
    assert "unknown sport running" in json.loads(result.output)["error"]


def test_distance_and_hilliness_filters(env, history) -> None:
    assert ids("--min-km", "11", "--max-km", "22") == [5, 2]
    assert ids("--min-gain-per-km", "20") == [2]
    assert ids("--max-gain-per-km", "6", "--sport", "all") == [5, 4, 1]
    assert ids("--sport", "all", "--min-gain-per-km", "9", "--max-gain-per-km", "11") == [3]


def test_sort_and_limit(env, history) -> None:
    assert ids("--sport", "all", "--sort", "load") == [5, 2, 3, 1, 4]
    assert ids("--sport", "all", "--sort", "distance", "--limit", "2") == [3, 5]
    assert ids("--sort", "duration") == [5, 2, 1]
    assert ids("--since", "2030-03-02", "--until", "2030-03-06", "--sport", "all") == [4, 3, 2]
    result = runner.invoke(app, ["list", "--sort", "pace"])
    assert result.exit_code == 2


def test_text_shows_sport_speed_ascent_per_km_and_load(env, history) -> None:
    result = runner.invoke(app, ["list", "--sport", "all"])
    assert result.exit_code == 0, result.output
    header, *lines = result.output.strip().splitlines()
    for column in ("sport", "pace/speed", "up m", "m/km", "load", "records"):
        assert column in header
    row = {line.split()[0]: line for line in lines}
    assert "30.0 km/h" in row["3"] and " ride " in row["3"]
    assert "2:00/100m" in row["4"]
    assert row["2"].split()[-4:] == ["480", "40", "190", "-"]  # up m, m/km, load, records
    header, *lines = runner.invoke(app, ["list"]).output.strip().splitlines()
    assert " pace " in header and "pace/speed" not in header
    assert "6:40" in {line.split()[0]: line for line in lines}["2"]  # 80 min for 12 km


def test_parse_sports() -> None:
    assert listing.parse_sports(None) is None
    assert listing.parse_sports("all") is None
    assert listing.parse_sports(" Run, ride,run ") == ["run", "ride"]
    with pytest.raises(ValueError, match="empty"):
        listing.parse_sports(",")
    with pytest.raises(ValueError, match="unknown sport"):
        listing.parse_sports("run,cycling")


def test_the_catalog_outputs_of_list_are_real_keys(env, history) -> None:
    from thresy import catalog

    catalog.load()
    row = listed()[0]
    for entry in catalog.entries(search="coach analysis list"):
        if entry.path == ("analysis", "list"):
            assert set(entry.outputs) - {"activities"} <= set(row), entry.name
