"""`coach sync feeds`, `coach sync feed` and the backfill's feed options."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from typer.testing import CliRunner

from tests.sync.helpers import StaticProvider, make_config
from thresy import cli as coach_cli
from thresy import store
from thresy.config import get_settings
from thresy.garmin import feeds as registry
from thresy.garmin.fake import FakeGarminClient
from thresy.sync import cli as sync_cli
from thresy.sync import feeds as sync_feeds
from thresy.sync import state

pytestmark = pytest.mark.db

invoke = CliRunner().invoke
AT = datetime(2030, 1, 2, 6, tzinfo=UTC)


@pytest.fixture
def env(conn, test_db, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # no .env
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    get_settings.cache_clear()
    config = make_config(tmp_path, feeds_include=("training_status", "stress", "typed_splits"))
    fake = FakeGarminClient()
    monkeypatch.setattr(sync_cli, "make_config", lambda: config)
    monkeypatch.setattr(sync_cli, "make_provider", lambda _config: StaticProvider(fake))
    yield {"config": config, "fake": fake, "db": test_db}
    get_settings.cache_clear()


def as_agent(monkeypatch, test_db) -> None:
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.agent_url)
    get_settings.cache_clear()


def seed(conn) -> None:
    put = store.upsert_garmin_payload
    put(conn, "training_status", "2030-01-01", {"v": 1}, day=AT.date() - timedelta(days=1))
    put(conn, "training_status", "2030-01-02", {"v": 2}, day=AT.date(), fetched_at=AT)
    put(conn, "training_status_history", "2029-12-01/2029-12-28", {"weeks": [7]},
        day=datetime(2029, 12, 1).date())  # fmt: skip
    state.put(
        conn,
        sync_feeds.STATE_KEY,
        {
            "enabled": ["training_status", "stress"],
            "feeds": {
                "stress": {
                    "fetched": {},
                    "last_error": "API call client error (403): API Error 403",
                    "last_error_at": state.iso(AT),
                    "unavailable_until": "2999-01-01T00:00:00+00:00",
                }
            },
            "activities": {"77": {"pending": ["typed_splits"], "queued_at": state.iso(AT)}},
        },
    )


def test_help_lists_the_feed_commands() -> None:
    result = invoke(coach_cli.get_app(), ["sync", "--help"])
    assert "feeds" in result.output and "feed " in result.output
    backfill = invoke(coach_cli.get_app(), ["sync", "backfill", "--help"])
    assert "--no-feeds" in backfill.output and "--activity-feeds" in backfill.output


def test_feeds_lists_every_feed_as_the_agent(env, conn, monkeypatch) -> None:
    seed(conn)
    as_agent(monkeypatch, env["db"])
    result = invoke(sync_cli.app, ["feeds", "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert [f["name"] for f in report["feeds"]] == [f.name for f in registry.FEEDS]
    by_name = {f["name"]: f for f in report["feeds"]}
    status = by_name["training_status"]
    assert status["enabled"] and status["rows"] == 2 and status["scope"] == "day"
    assert status["history"]["rows"] == 1 and status["method"] == "get_training_status"
    assert by_name["stress"]["unavailable_until"].startswith("2999")
    assert "403" in by_name["stress"]["last_error"]
    assert not by_name["typed_splits"]["enabled"]  # what the sync service used
    assert report["enabled_from"] == "sync service" and report["pending_activities"] == 1
    text = invoke(sync_cli.app, ["feeds"])
    assert text.exit_code == 0 and "unavailable until 2999" in text.output


def test_feeds_before_the_first_pass_shows_the_settings(env, conn) -> None:
    report = json.loads(invoke(sync_cli.app, ["feeds", "--json"]).output)
    enabled = {f["name"] for f in report["feeds"] if f["enabled"]}
    assert enabled == {"training_status", "stress", "typed_splits"}
    assert report["enabled_from"] == "settings"


def test_feed_prints_stored_payloads_as_the_agent(env, conn, monkeypatch) -> None:
    seed(conn)
    as_agent(monkeypatch, env["db"])
    latest = invoke(sync_cli.app, ["feed", "training_status", "--json"])
    assert latest.exit_code == 0, latest.output
    data = json.loads(latest.output)
    assert data["key"] == "2030-01-02" and data["raw"] == {"v": 2}
    day = json.loads(invoke(sync_cli.app, ["feed", "training_status", "--day", "2030-01-01",
                                           "--json"]).output)  # fmt: skip
    assert day["raw"] == {"v": 1}
    # A day only in an imported history chunk: the chunk.
    old = json.loads(invoke(sync_cli.app, ["feed", "training_status", "--day", "2029-12-10",
                                           "--json"]).output)  # fmt: skip
    assert old["feed"] == "training_status_history" and old["raw"] == {"weeks": [7]}
    text = invoke(sync_cli.app, ["feed", "training_status"])
    assert text.exit_code == 0 and text.output.startswith("training_status 2030-01-02")
    assert '"v": 2' in text.output


def test_feed_errors(env, conn) -> None:
    seed(conn)
    assert invoke(sync_cli.app, ["feed", "nope"]).exit_code == 2
    both = invoke(sync_cli.app, ["feed", "stress", "--day", "2030-01-01", "--activity", "1"])
    assert both.exit_code == 2
    assert invoke(sync_cli.app, ["feed", "stress", "--day", "yesterday"]).exit_code == 2
    missing = invoke(sync_cli.app, ["feed", "stress", "--json"])
    assert missing.exit_code == 1 and "no stored payload" in json.loads(missing.output)["error"]
    assert invoke(sync_cli.app, ["feed", "typed_splits", "--activity", "5"]).exit_code == 1


def test_feed_by_activity(env, conn) -> None:
    from tests import synthetic

    store.upsert_activity(conn, synthetic.activity(4242), source="test")
    store.upsert_garmin_payload(conn, "typed_splits", "4242", {"splits": [1]}, activity_id=4242)
    data = json.loads(
        invoke(sync_cli.app, ["feed", "typed_splits", "--activity", "4242", "--json"]).output
    )
    assert data["activity_id"] == 4242 and data["raw"] == {"splits": [1]}
    latest = json.loads(invoke(sync_cli.app, ["feed", "typed_splits", "--json"]).output)
    assert latest["key"] == "4242"


def test_backfill_feed_options(env, conn) -> None:
    fake = env["fake"]
    fake.set_feed("training_status_history", {"weeks": [1]})
    since = (datetime.now(UTC).date() - timedelta(days=3)).isoformat()
    result = invoke(sync_cli.app, ["backfill", "--since", since, "--json"])
    assert result.exit_code == 0, result.output
    lines = [json.loads(line) for line in result.output.strip().splitlines()]
    assert any(item.get("note", "").startswith("feeds training_status_history") for item in lines)
    summary = lines[-1]
    assert summary["feed_chunks"] == 1 and summary["feed_payloads"] == 1
    assert lines[-2]["progress"] == 1.0

    fake.calls.clear()
    text = invoke(sync_cli.app, ["backfill", "--since", since, "--no-feeds", "--restart"])
    assert text.exit_code == 0 and fake.feed_calls() == []
    assert "0 feed history requests" in text.output


def test_feeds_marks_opt_in_feeds_that_are_off(env, conn) -> None:
    report = json.loads(invoke(sync_cli.app, ["feeds", "--json"]).output)
    by_name = {f["name"]: f for f in report["feeds"]}
    assert by_name["menstrual"]["opt_in"] == "COACH_CYCLE_TRACKING"
    assert not by_name["menstrual"]["enabled"] and by_name["stress"]["opt_in"] is None
    text = invoke(sync_cli.app, ["feeds"]).output
    assert "opt-in: COACH_CYCLE_TRACKING" in text


def test_a_settings_error_is_one_clean_line(env, monkeypatch) -> None:
    from thresy.config import ConfigError

    def refuse():
        raise ConfigError("COACH_SYNC_FEEDS names opt-in feeds: menstrual is fetched only with")

    monkeypatch.setattr(sync_cli, "make_config", refuse)
    result = invoke(sync_cli.app, ["feeds", "--json"])
    assert result.exit_code == 2 and "opt-in feeds" in json.loads(result.output)["error"]


def test_forget_deletes_a_feeds_payloads_and_its_history(env, conn, monkeypatch) -> None:
    put = store.upsert_garmin_payload
    put(conn, "menstrual", "2030-01-01", {"daySummary": {"dayInCycle": 3}}, day=AT.date())
    put(conn, "menstrual", "2030-01-02", {"daySummary": {"dayInCycle": 4}}, day=AT.date())
    put(conn, "menstrual_history", "2029-12-01/2029-12-28", {"cycleSummaries": []},
        day=datetime(2029, 12, 1).date())  # fmt: skip
    put(conn, "pregnancy_summary", "current", {"x": 1})
    put(conn, "stress", "2030-01-02", {"v": 1}, day=AT.date())
    # The agent may not delete: only the read/write role.
    as_agent(monkeypatch, env["db"])
    refused = invoke(sync_cli.app, ["forget", "menstrual"])
    assert refused.exit_code == 1 and "may not delete" in refused.output
    monkeypatch.setenv("COACH_DATABASE_URL", env["db"].app_url)
    get_settings.cache_clear()
    result = invoke(sync_cli.app, ["forget", "menstrual", "pregnancy_summary", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        "deleted": {"menstrual": 2, "menstrual_history": 1, "pregnancy_summary": 1},
        "total": 4,
    }
    left = conn.execute("SELECT feed FROM garmin_payloads").fetchall()
    assert [r["feed"] for r in left] == ["stress"]
    again = invoke(sync_cli.app, ["forget", "menstrual"])
    assert again.exit_code == 0 and "0 stored payloads deleted" in again.output
    assert invoke(sync_cli.app, ["forget", "nope"]).exit_code == 2
    # The lifestyle feeds the same way.
    put(conn, "glucose", "2030-01-02", {"v": 1}, day=AT.date())
    put(conn, "glucose_history", "2029-12-01/2029-12-28", {"v": [1]},
        day=datetime(2029, 12, 1).date())  # fmt: skip
    put(conn, "lifestyle_logging", "2030-01-02", {"v": 1}, day=AT.date())
    result = invoke(sync_cli.app, ["forget", "glucose", "lifestyle_logging", "--json"])
    assert json.loads(result.output)["deleted"] == {"glucose": 1, "glucose_history": 1,
                                                    "lifestyle_logging": 1}  # fmt: skip
