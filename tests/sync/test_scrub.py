"""`coach sync scrub`: identity fields out of payloads stored before 0.3.0, with today's rules."""

from __future__ import annotations

import json
from datetime import date

import pytest
from typer.testing import CliRunner

from tests import garmin_synth as gs
from tests.sync.helpers import make_config
from tests.test_garmin_views import snapshot
from thresy.config import get_settings
from thresy.sync import cli as sync_cli
from thresy.sync import feeds as sync_feeds

pytestmark = pytest.mark.db

invoke = CliRunner().invoke
TODAY = date(2030, 6, 15)


@pytest.fixture
def env(conn, test_db, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # no .env
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    get_settings.cache_clear()
    config = make_config(tmp_path)
    monkeypatch.setattr(sync_cli, "make_config", lambda: config)
    yield {"config": config, "db": test_db}
    get_settings.cache_clear()


def identity_left(conn) -> int:
    """Stored payloads that still mention the made-up account or device numbers."""
    return conn.execute(
        "SELECT count(*) AS n FROM garmin_payloads WHERE raw::text ~ %s",
        (f"{gs.USER}|{gs.DEVICE}|{gs.OTHER_DEVICE}",),
    ).fetchone()["n"]


def test_scrub_rewrites_old_payloads_once_and_the_views_stay_the_same(env, conn) -> None:
    gs.scenario(conn, TODAY, layout="old")
    gs.put_raw(conn, "stress", "2030-06-15", {"avgStressLevel": 30}, day=TODAY)  # nothing to do
    gs.put_raw(conn, "devices", "current", {"deviceId": gs.DEVICE})  # nothing but an id
    total = conn.execute("SELECT count(*) AS n FROM garmin_payloads").fetchone()["n"]
    before = snapshot(conn)
    times = conn.execute(
        "SELECT feed, key, fetched_at, changed_at FROM garmin_payloads ORDER BY feed, key"
    ).fetchall()
    dirty = identity_left(conn)
    assert dirty == total - 7  # stress and the weigh-ins carry no ids

    dry = json.loads(invoke(sync_cli.app, ["scrub", "--dry-run", "--json"]).output)
    assert dry["dry_run"] is True and dry["examined"] == total
    assert dry["changed"] == dirty - 1 and dry["deleted"] == 1
    assert identity_left(conn) == dirty  # nothing written

    result = invoke(sync_cli.app, ["scrub", "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert (report["changed"], report["deleted"]) == (dirty - 1, 1)
    assert report["by_feed"]["training_status"] == 14 and report["by_feed"]["devices"] == 1
    assert identity_left(conn) == 0
    assert snapshot(conn) == before  # the views read both layouts alike
    # fetched_at and changed_at stay: Garmin's data did not change.
    after = conn.execute(
        "SELECT feed, key, fetched_at, changed_at FROM garmin_payloads ORDER BY feed, key"
    ).fetchall()
    assert after == [t for t in times if t["feed"] != "devices"]
    raw = conn.execute(
        "SELECT raw FROM garmin_payloads WHERE feed = 'training_status' ORDER BY key DESC LIMIT 1"
    ).fetchone()["raw"]
    assert list(raw["mostRecentTrainingStatus"]["latestTrainingStatusData"]) == ["device"]

    again = invoke(sync_cli.app, ["scrub"])
    assert again.exit_code == 0 and "changed 0, deleted 0" in again.output


def test_scrub_needs_the_read_write_role_except_for_a_dry_run(env, conn, monkeypatch) -> None:
    gs.put_raw(conn, "endurance_score", "2030-06-15", gs.endurance_score(TODAY, 6000), day=TODAY)
    monkeypatch.setenv("COACH_DATABASE_URL", env["db"].agent_url)
    get_settings.cache_clear()
    refused = invoke(sync_cli.app, ["scrub"])
    assert refused.exit_code == 1 and "may not change" in refused.output
    dry = invoke(sync_cli.app, ["scrub", "--dry-run"])
    assert dry.exit_code == 0 and "would change 1" in dry.output


def test_the_sync_stores_new_payloads_without_identity(conn, tmp_path) -> None:
    config = make_config(tmp_path)
    feed = sync_feeds.registry.get("training_status")
    chunk = sync_feeds.Chunk(feed, TODAY, TODAY)
    raw = gs.training_status_history(TODAY, TODAY, [gs.status_record(TODAY)])
    assert sync_feeds.store_history(conn, config, chunk, raw, gs.at(TODAY)) == "inserted"
    stored = conn.execute("SELECT raw FROM garmin_payloads").fetchone()["raw"]
    assert list(stored["reportData"]) == ["device"] and "userId" not in stored
    assert identity_left(conn) == 0
