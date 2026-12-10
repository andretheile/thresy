"""`coach sync ...` end to end against the test database and a fake Garmin."""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from typer.testing import CliRunner

from tests import synthetic
from tests.garmin.offline import GOOD_CODE, OfflineGarmin
from tests.sync.helpers import StaticProvider, activity_at, fit_file, make_config, zipped
from thresy import cli as coach_cli
from thresy import db, migrate
from thresy.config import get_settings
from thresy.garmin.fake import FakeGarminClient
from thresy.sync import agent_requests, state
from thresy.sync import cli as sync_cli
from thresy.sync.poller import POLLER_LOCK

invoke = CliRunner().invoke


def test_help_lists_the_commands() -> None:
    result = invoke(coach_cli.get_app(), ["sync", "--help"])
    assert result.exit_code == 0, result.output
    for command in ("once", "poll", "backfill", "login", "request", "status"):
        assert command in result.output


@pytest.fixture
def env(conn, test_db, tmp_path, monkeypatch):
    """CLI settings: the test database, a fake Garmin, today's runs and wellness."""
    monkeypatch.chdir(tmp_path)  # no .env
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    get_settings.cache_clear()
    config = make_config(tmp_path)
    fake = FakeGarminClient()
    today = datetime.now(UTC).date()
    start = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=2)
    fake.add_activity(activity_at(9001, start), original=zipped(fit_file(start)))
    fake.set_wellness(today, sleep=synthetic.sleep(today))
    monkeypatch.setattr(sync_cli, "make_config", lambda: config)
    monkeypatch.setattr(sync_cli, "make_provider", lambda _config: StaticProvider(fake))
    yield {"config": config, "fake": fake, "today": today, "db": test_db}
    get_settings.cache_clear()


def as_agent(monkeypatch, test_db) -> None:
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.agent_url)
    get_settings.cache_clear()


pytestmark = pytest.mark.db


def test_once_runs_a_pass(env, conn) -> None:
    result = invoke(sync_cli.app, ["once", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["ok"] and data["result"]["new_activities"] == [9001]
    assert data["result"]["sleep_synced"] is True
    kinds = sorted(r["kind"] for r in conn.execute("SELECT kind FROM events").fetchall())
    assert kinds == ["new_activity", "sleep_arrived"]
    text = invoke(sync_cli.app, ["once"])
    assert text.exit_code == 0 and "activities checked" in text.output


def test_once_is_refused_while_the_poller_or_backfill_runs(env) -> None:
    from thresy.sync.backfill import BACKFILL_LOCK

    with db.connect(env["db"].app_url) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (POLLER_LOCK,))
        result = invoke(sync_cli.app, ["once"])
    assert result.exit_code == sync_cli.BUSY and "coach sync request" in result.output

    with db.connect(env["db"].app_url) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (BACKFILL_LOCK,))
        result = invoke(sync_cli.app, ["once", "--json"])
    assert result.exit_code == sync_cli.BUSY and "backfill" in json.loads(result.output)["error"]


def test_once_failure_exit_codes(env) -> None:
    from thresy.garmin.errors import GarminAuthRequired, GarminRateLimited

    env["fake"].fail("get_activities_by_date", RuntimeError("boom"))
    result = invoke(sync_cli.app, ["once", "--json"])
    assert result.exit_code == 1 and json.loads(result.output)["error_kind"] == "error"

    env["fake"].fail("get_activities_by_date", GarminAuthRequired("login_failed", "sign in again"))
    auth = invoke(sync_cli.app, ["once", "--json"])
    assert auth.exit_code == sync_cli.AUTH_REQUIRED
    assert json.loads(auth.output)["error_kind"] == "auth"

    env["fake"].fail("get_activities_by_date", GarminRateLimited("429"))
    limited = invoke(sync_cli.app, ["once", "--json"])
    assert limited.exit_code == sync_cli.RATE_LIMITED
    assert json.loads(limited.output)["error_kind"] == "rate_limit"


def test_once_budget_s_stops_cooperatively(env, monkeypatch) -> None:
    bad = invoke(sync_cli.app, ["once", "--budget-s", "0"])
    assert bad.exit_code == 2

    # The first call sets the deadline: 100.0 + 40.0 - the 15 s reserve = 125.0.
    retries: list[bool] = []

    def provider(_config, **kw):
        retries.append(kw.get("retries", True))
        return StaticProvider(env["fake"])

    monkeypatch.setattr(sync_cli, "make_provider", provider)
    for later, stopped in ((124.0, False), (126.0, True)):  # 126 is inside 140 but in the reserve
        ticks = iter([100.0])
        monkeypatch.setattr(sync_cli.time, "monotonic", lambda i=ticks, t=later: next(i, t))
        result = invoke(sync_cli.app, ["once", "--budget-s", "40", "--json"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)
        assert data["ok"] is True and data["stopped_early"] is stopped
    assert retries == [False, False]  # garminconnect's retries are off under a budget


def _answer_requests_in_background(env, *, delay: float = 0.3) -> threading.Thread:
    """Play the poller: wait for a pending request, then answer it with one pass."""

    def serve() -> None:
        with db.connect(env["db"].app_url) as conn:
            deadline = time.monotonic() + 10
            while not agent_requests.has_pending(conn) and time.monotonic() < deadline:
                time.sleep(0.05)
            time.sleep(delay)
            agent_requests.sync_and_answer(
                conn,
                env["config"],
                StaticProvider(env["fake"]),
                now=datetime.now(UTC),
                handled_by="test",
            )

    thread = threading.Thread(target=serve)
    thread.start()
    return thread


def test_request_with_the_agent_role_waits_for_the_answer(env, monkeypatch) -> None:
    as_agent(monkeypatch, env["db"])
    thread = _answer_requests_in_background(env)
    result = invoke(sync_cli.app, ["request", "--wait", "10", "--json"])
    thread.join()
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["status"] == "done" and data["error"] is None
    assert data["result"] == {
        "new_activities": [9001],
        "sleep_synced": True,
        "wake_date": env["today"].isoformat(),
    }

    thread = _answer_requests_in_background(env, delay=0)
    text = invoke(sync_cli.app, ["request", "--wait", "10"])
    thread.join()
    assert text.exit_code == 0, text.output
    assert "sync done: no new activities; sleep of" in text.output and "synced" in text.output


def test_request_without_wait_and_timeout(env, conn, monkeypatch) -> None:
    as_agent(monkeypatch, env["db"])
    queued = invoke(sync_cli.app, ["request"])
    assert queued.exit_code == 0 and "queued" in queued.output
    timed_out = invoke(sync_cli.app, ["request", "--wait", "0.3", "--json"])
    assert timed_out.exit_code == 3
    assert json.loads(timed_out.output)["status"] == "pending"
    assert agent_requests.counts(conn) == {"pending": 2, "running": 0}


def test_request_failure(env, monkeypatch) -> None:
    as_agent(monkeypatch, env["db"])
    env["fake"].fail("get_activities_by_date", RuntimeError("boom"))
    thread = _answer_requests_in_background(env, delay=0)
    result = invoke(sync_cli.app, ["request", "--wait", "10"])
    thread.join()
    assert result.exit_code == 1 and "sync failed: RuntimeError: boom" in result.output


def test_status_as_the_agent(env, conn, monkeypatch) -> None:
    import importlib.resources
    import tomllib

    invoke(sync_cli.app, ["once"])
    agent_requests.create_request(conn)
    as_agent(monkeypatch, env["db"])
    result = invoke(sync_cli.app, ["status", "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    contract = tomllib.loads(
        importlib.resources.files("thresy").joinpath("contract.toml").read_text("utf-8")
    )
    assert set(report) == set(contract["commands"]["status_schema"])
    assert report["last_success_at"] and report["consecutive_failures"] == 0
    assert report["requests"] == {"pending": 1, "running": 0}
    assert report["poller_running"] is False
    assert report["backfill_running"] is False
    assert report["token"]["present"] is None  # no token directory here
    assert report["today"]["sleep_synced_at"] is not None
    text = invoke(sync_cli.app, ["status"])
    assert "last success:" in text.output and "1 pending" in text.output


def test_status_shows_errors_and_login_state(env, conn) -> None:
    state.record_failure(conn, datetime.now(UTC), "auth", "log in please")
    state.merge(conn, state.AUTH, status="mfa_required", reason="code needed")
    env["config"].token_dir.mkdir(parents=True)
    result = invoke(sync_cli.app, ["status"])
    assert "log in please" in result.output and "mfa_required" in result.output
    assert "token:              missing" in result.output


@pytest.fixture
def unmigrated(fresh_db, tmp_path, monkeypatch):
    """An empty database that `coach db migrate` has not been run on."""
    monkeypatch.chdir(tmp_path)  # no .env
    monkeypatch.setenv("COACH_DATABASE_URL", fresh_db.app_url)
    get_settings.cache_clear()
    monkeypatch.setattr(sync_cli, "make_config", lambda: make_config(tmp_path))
    yield fresh_db
    get_settings.cache_clear()


def test_request_and_status_without_the_agent_requests_table(unmigrated, monkeypatch) -> None:
    with db.connect(unmigrated.app_url) as conn:
        migrate.migrate(conn)
        conn.execute("DROP TABLE agent_requests")  # as when its migration was not applied
    expected = (
        'error: database is not migrated (relation "agent_requests" does not exist);'
        " run `coach db migrate`"
    )
    for args in (["status"], ["request"], ["request", "--wait", "5"]):
        result = invoke(sync_cli.app, args)
        assert result.exit_code == 1, result.output
        assert result.output.strip() == expected  # one line, no traceback
        assert isinstance(result.exception, SystemExit)
    as_agent(monkeypatch, unmigrated)  # how the agent runs it
    result = invoke(sync_cli.app, ["request", "--wait", "5", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.output)["error"] == expected.removeprefix("error: ")


def test_status_on_an_empty_database(unmigrated) -> None:
    result = invoke(sync_cli.app, ["status"])
    assert result.exit_code == 1
    assert result.output.strip() == (
        'error: database is not migrated (relation "sync_state" does not exist);'
        " run `coach db migrate`"
    )


def test_backfill_command(env, conn) -> None:
    since = (env["today"] - timedelta(days=3)).isoformat()
    result = invoke(sync_cli.app, ["backfill", "--since", since, "--json"])
    assert result.exit_code == 0, result.output
    lines = [json.loads(line) for line in result.output.strip().splitlines()]
    assert len(lines) >= 2
    progress_lines, summary = lines[:-1], lines[-1]
    assert all("progress" in item and "note" in item for item in progress_lines)
    assert progress_lines[-1]["progress"] == 1.0
    assert summary["finished"] and summary["wellness_days"] == 3
    assert conn.execute("SELECT count(*) AS n FROM events").fetchone()["n"] == 0
    bad = invoke(sync_cli.app, ["backfill", "--since", "yesterday"])
    assert bad.exit_code == 2


def test_backfill_stopped_by_sigterm_exits_not_finished(env) -> None:
    since = (env["today"] - timedelta(days=3)).isoformat()

    def term_while_listing(*_args):
        os.kill(os.getpid(), signal.SIGTERM)
        return []

    env["fake"].fail("get_activities_by_date", term_while_listing)
    result = invoke(sync_cli.app, ["backfill", "--since", since, "--json"])
    assert result.exit_code == sync_cli.NOT_FINISHED, result.output
    summary = json.loads(result.output.strip().splitlines()[-1])
    assert summary["finished"] is False and summary["stopped_early"] is True


def test_backfill_exit_codes_for_busy_auth_and_rate_limit(env, monkeypatch) -> None:
    from thresy.garmin.errors import GarminAuthRequired, GarminRateLimited
    from thresy.sync.backfill import BACKFILL_LOCK

    since = (env["today"] - timedelta(days=2)).isoformat()

    with db.connect(env["db"].app_url) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (BACKFILL_LOCK,))
        busy = invoke(sync_cli.app, ["backfill", "--since", since, "--json"])
    assert busy.exit_code == sync_cli.BUSY

    class FailingProvider:
        def __init__(self, exc: Exception) -> None:
            self.exc = exc

        def get(self, _conn, _now):
            raise self.exc

    monkeypatch.setattr(
        sync_cli,
        "make_provider",
        lambda _c: FailingProvider(GarminAuthRequired("no_credentials", "sign in")),
    )
    auth = invoke(sync_cli.app, ["backfill", "--since", since, "--json"])
    assert auth.exit_code == sync_cli.AUTH_REQUIRED

    monkeypatch.setattr(
        sync_cli,
        "make_provider",
        lambda _c: FailingProvider(GarminRateLimited("429")),
    )
    limited = invoke(sync_cli.app, ["backfill", "--since", since, "--json"])
    assert limited.exit_code == sync_cli.RATE_LIMITED


def test_login_code_flow(env, conn, monkeypatch) -> None:
    offline = OfflineGarmin(monkeypatch)
    offline.password_result = "mfa"
    config = make_config(env["config"].data_dir.parent, garmin_email="a@example.invalid",
                         garmin_password="secret")  # fmt: skip
    monkeypatch.setattr(sync_cli, "make_config", lambda: config)

    # No waiting login -> exit 1 (not 3).
    no_wait = invoke(sync_cli.app, ["login", "--code", GOOD_CODE, "--json"])
    assert no_wait.exit_code == 1

    waiting = invoke(sync_cli.app, ["login"])
    assert waiting.exit_code == 3 and "--code" in waiting.output
    again = invoke(sync_cli.app, ["login", "--json"])
    assert again.exit_code == 3 and json.loads(again.output)["status"] == "mfa_required"

    # Wrong code (arg or stdin) exits 3 so the tile asks for the code again.
    wrong = invoke(sync_cli.app, ["login", "--code", "000000", "--json"])
    assert wrong.exit_code == 3 and json.loads(wrong.output)["status"] == "mfa_required"
    wrong_stdin = invoke(sync_cli.app, ["login", "--code", "-", "--json"], input="000000\n")
    assert wrong_stdin.exit_code == 3

    # Correct code via stdin completes the login.
    done = invoke(sync_cli.app, ["login", "--code", "-"], input=f"{GOOD_CODE}\n")
    assert done.exit_code == 0 and "Logged in" in done.output
    assert state.get(conn, state.AUTH)["status"] == "ok"
    token = invoke(sync_cli.app, ["login"])
    assert token.exit_code == 0 and "works" in token.output
    assert offline.count("password_login") == 1
