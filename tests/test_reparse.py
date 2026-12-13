"""coach db reparse-fit: stored FIT files are read again, nothing is downloaded."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests import fitbuilder, synthetic
from thresy import cli, reparse, store
from thresy.fit import parse_fit

runner = CliRunner()

RIDE, SWIM, BROKEN, MISSING, NO_FILE, OUTSIDE = 101, 102, 103, 104, 105, 106


def test_parse_sports() -> None:
    assert reparse.parse_sports(None) is None
    assert reparse.parse_sports("") is None
    assert reparse.parse_sports("Ride, swim") == ["ride", "swim"]
    with pytest.raises(ValueError, match="unknown sport bike"):
        reparse.parse_sports("ride,bike")


def test_resolve_stays_inside_the_data_dir(tmp_path: Path) -> None:
    assert reparse.resolve(tmp_path, "fit/2030/1.fit") == tmp_path.resolve() / "fit/2030/1.fit"
    with pytest.raises(ValueError, match="outside"):
        reparse.resolve(tmp_path, "../elsewhere.fit")
    with pytest.raises(ValueError, match="outside"):
        reparse.resolve(tmp_path, "/etc/passwd")


def _activity(activity_id: int, key: str, parent: int, day: str) -> dict:
    payload = synthetic.activity(
        activity_id,
        type_key=key,
        start_local=f"{day} 07:00:00",
        start_gmt=f"{day} 06:00:00",
    )
    payload["activityType"]["parentTypeId"] = parent
    return payload


@pytest.fixture
def stored(conn, tmp_path: Path) -> Path:
    """Six activities, as an older version stored them; returns the data directory."""
    data_dir = tmp_path / "data"
    (data_dir / "fit" / "2030").mkdir(parents=True)
    ride_start = datetime(2030, 1, 2, 6, tzinfo=UTC)
    swim_start = datetime(2030, 2, 1, 6, tzinfo=UTC)
    (data_dir / "fit/2030/101.fit").write_bytes(fitbuilder.ride(ride_start))
    (data_dir / "fit/2030/102.fit").write_bytes(fitbuilder.pool_swim(swim_start))
    (data_dir / "fit/2030/103.fit").write_bytes(b"not a fit file")
    (tmp_path / "outside.fit").write_bytes(fitbuilder.ride(ride_start))
    for activity_id, key, parent, day in (
        (RIDE, "road_biking", 2, "2030-01-02"),
        (SWIM, "lap_swimming", 26, "2030-02-01"),
        (BROKEN, "cycling", 2, "2030-01-03"),
        (MISSING, "indoor_cycling", 2, "2030-01-04"),
        (NO_FILE, "running", 1, "2030-01-05"),
        (OUTSIDE, "cycling", 2, "2030-01-06"),
    ):
        store.upsert_activity(conn, _activity(activity_id, key, parent, day), source="test")
    # What an older parser left: ride records without cadence, no lengths.
    old = parse_fit(fitbuilder.ride(ride_start))
    old_records = [dataclasses.replace(r, cadence_rpm=None) for r in old.records]
    store.replace_activity_records(conn, RIDE, old_records, old.laps, fit_path="fit/2030/101.fit")
    store.replace_activity_records(conn, SWIM, [], [], fit_path="fit/2030/102.fit")
    store.replace_activity_records(conn, BROKEN, old_records, [], fit_path="fit/2030/103.fit")
    store.replace_activity_records(conn, MISSING, [], [], fit_path="fit/2030/104.fit")
    store.replace_activity_records(conn, OUTSIDE, [], [], fit_path="../outside.fit")
    return data_dir


def _count(conn, table: str, activity_id: int) -> int:
    return conn.execute(
        f"SELECT count(*) AS n FROM {table} WHERE activity_id = %s", (activity_id,)
    ).fetchone()["n"]


@pytest.mark.db
def test_reparse_rewrites_records_laps_and_lengths(conn, stored: Path) -> None:
    progress: list[tuple[int, int, int, bool]] = []
    summary = reparse.reparse_fit(
        conn, stored, progress=lambda d, t, item: progress.append((d, t, item.activity_id, item.ok))
    )
    assert (summary.matched, summary.reparsed, summary.failed) == (5, 2, 3)
    assert (summary.records, summary.laps, summary.lengths) == (6 + 4, 1 + 1, 4)
    assert progress == [
        (1, 5, RIDE, True),
        (2, 5, BROKEN, False),
        (3, 5, MISSING, False),
        (4, 5, OUTSIDE, False),
        (5, 5, SWIM, True),
    ]
    failed = {f["activity_id"]: f["error"] for f in summary.failures}
    assert set(failed) == {BROKEN, MISSING, OUTSIDE}
    assert "cannot parse" in failed[BROKEN]
    assert "not found" in failed[MISSING]
    assert "outside" in failed[OUTSIDE]

    rpm = conn.execute(
        "SELECT cadence_rpm, cadence_spm FROM activity_records WHERE activity_id = %s ORDER BY ts",
        (RIDE,),
    ).fetchall()
    assert [r["cadence_rpm"] for r in rpm] == [90.5, 90, 90.5, 90, 90.5, 90]
    assert all(r["cadence_spm"] is None for r in rpm)
    assert conn.execute(
        "SELECT avg_cadence_rpm FROM activity_laps WHERE activity_id = %s", (RIDE,)
    ).fetchone() == {"avg_cadence_rpm": 90.25}
    assert _count(conn, "activity_lengths", SWIM) == 4
    assert _count(conn, "activity_records", SWIM) == 4
    swim = conn.execute(
        "SELECT has_records, fit_path FROM activities WHERE id = %s", (SWIM,)
    ).fetchone()
    assert swim == {"has_records": True, "fit_path": "fit/2030/102.fit"}
    # a failure leaves the activity's rows as they were
    assert _count(conn, "activity_records", BROKEN) == 6

    # running it again gives the same rows
    before = conn.execute("SELECT * FROM activity_lengths ORDER BY length_no").fetchall()
    again = reparse.reparse_fit(conn, stored, sport_filter=["swim"])
    assert (again.matched, again.reparsed, again.failed) == (1, 1, 0)
    assert conn.execute("SELECT * FROM activity_lengths ORDER BY length_no").fetchall() == before


@pytest.mark.db
def test_reparse_filters(conn, stored: Path) -> None:
    def ids(**kwargs: object) -> list[int]:
        return [a for a, _, _ in reparse.select_activities(conn, **kwargs)]  # type: ignore[arg-type]

    assert ids() == [RIDE, BROKEN, MISSING, OUTSIDE, SWIM]
    assert ids(sport_filter=["swim"]) == [SWIM]
    assert ids(sport_filter=["ride", "run"]) == [RIDE, BROKEN, MISSING, OUTSIDE]
    assert ids(since=date(2030, 1, 4)) == [MISSING, OUTSIDE, SWIM]
    assert ids(limit=2) == [RIDE, BROKEN]
    assert ids(sport_filter=["ride"], since=date(2030, 1, 3), limit=1) == [BROKEN]
    assert ids(sport_filter=["strength"]) == []


@pytest.mark.db
def test_cli_reparse_fit(test_db, conn, stored: Path, monkeypatch) -> None:
    from thresy.config import get_settings

    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    monkeypatch.setenv("COACH_DATA_DIR", str(stored))
    get_settings.cache_clear()
    try:
        app = cli.get_app()
        result = runner.invoke(app, ["db", "reparse-fit", "--sport", "swim", "--json"])
        assert result.exit_code == 0, result.output
        summary = json.loads(result.stdout)
        assert (summary["matched"], summary["reparsed"], summary["failed"]) == (1, 1, 0)
        assert summary["lengths"] == 4 and summary["failures"] == []
        assert f"[1/1] {SWIM} swim: 4 records, 1 laps, 4 lengths" in result.stderr

        result = runner.invoke(app, ["db", "reparse-fit", "--sport", "ride", "--limit", "2"])
        assert result.exit_code == 1  # a file could not be parsed
        assert f"[1/2] {RIDE} ride: 6 records, 1 laps, 0 lengths" in result.stdout
        assert f"[2/2] {BROKEN} ride: failed: cannot parse FIT file" in result.stdout
        assert "reparsed 1 of 2 activities: 6 records, 1 laps, 0 lengths; 1 failed" in (
            result.stdout
        )

        result = runner.invoke(app, ["db", "reparse-fit", "--since", "2030-02-01", "--json"])
        assert result.exit_code == 0 and json.loads(result.stdout)["matched"] == 1

        result = runner.invoke(app, ["db", "reparse-fit", "--sport", "bike", "--json"])
        assert result.exit_code == 2
        assert "unknown sport bike" in json.loads(result.stdout)["error"]
        result = runner.invoke(app, ["db", "reparse-fit", "--since", "yesterday"])
        assert result.exit_code == 2
    finally:
        get_settings.cache_clear()


@pytest.mark.db
def test_cli_reparse_fit_needs_write_rights(test_db, conn, stored: Path, monkeypatch) -> None:
    from thresy.config import get_settings

    monkeypatch.setenv("COACH_DATABASE_URL", test_db.agent_url)
    monkeypatch.setenv("COACH_DATA_DIR", str(stored))
    get_settings.cache_clear()
    try:
        result = runner.invoke(cli.get_app(), ["db", "reparse-fit", "--sport", "swim", "--json"])
        assert result.exit_code == 1
        assert "permission denied" in json.loads(result.stdout)["error"]
    finally:
        get_settings.cache_clear()
    assert _count(conn, "activity_lengths", SWIM) == 0
