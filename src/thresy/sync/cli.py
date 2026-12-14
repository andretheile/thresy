"""``coach sync once|poll|backfill|login|request|status|feeds|feed|forget|scrub``.

Exit codes:
* 0: success
* 1: general failure (``feed``: no stored payload; ``forget``, ``scrub``: a role that may not
  write)
* 2: invalid CLI arguments, or a settings error (``COACH_SYNC_FEEDS`` names an opt-in feed whose
  setting is off)
* 3: not finished yet (login waiting for its verification code, including a rejected code while
  the pending login is still valid; ``request --wait`` timing out; or a backfill stopped by
  SIGTERM before it finished: run the same command to continue)
* 4: Garmin sign-in needed (missing, expired, or rejected session)
* 5: busy (another sync poller, ``sync once``, or ``backfill`` holds the lock)
* 75: Garmin rate limit (HTTP 429/427), try again later
"""

from __future__ import annotations

import contextlib
import signal
import sys
import threading
import time
from collections.abc import Iterator
from datetime import date
from typing import Annotated, Any

import typer

from thresy import catalog
from thresy.cli import JsonOption, emit, fail, to_json, to_json_line

app = typer.Typer(
    help=(
        "Garmin sync: one pass, the poller, history import, login, sync requests, and the "
        "stored Garmin feeds."
    ),
    no_args_is_help=True,
)

NOT_FINISHED = 3
AUTH_REQUIRED = 4
BUSY = 5
RATE_LIMITED = 75

BUDGET_RESERVE_S = 15.0
"""``once --budget-s``: no new item starts when less than this is left (at most half the
budget). It is garminconnect's timeout for one API request, so an item that starts in time
normally ends before the budget does."""


# Hooks (tests replace them) -------------------------------------------------------------------


def make_config() -> Any:
    from thresy.sync.config import SyncConfig

    return SyncConfig.load()


def _config(json_out: bool = False, *, one_line: bool = False) -> Any:
    """:func:`make_config`, with a settings error as a clean ``error: …`` exit (code 2)."""
    from thresy.config import ConfigError

    try:
        return make_config()
    except ConfigError as exc:
        raise fail(str(exc), as_json=json_out, code=2, one_line=one_line) from exc


def make_provider(config: Any, *, retries: bool = True) -> Any:
    from thresy.garmin.auth import GarminLogin, TokenStore
    from thresy.sync.auth import ClientProvider

    if retries:
        return ClientProvider(config)
    # garminconnect retries a failed request up to 3 times with back-off; under a budget a
    # failure ends the item instead.
    return ClientProvider(config, login=GarminLogin(TokenStore(config.token_dir), retries=0))


def make_login(config: Any) -> Any:
    from thresy.garmin.auth import GarminLogin, TokenStore

    return GarminLogin(TokenStore(config.token_dir))


@contextlib.contextmanager
def _database(json_out: bool, *, one_line: bool = False) -> Iterator[Any]:
    import psycopg

    from thresy import db
    from thresy.config import ConfigError

    try:
        conn = db.connect()
    except (ConfigError, psycopg.OperationalError) as exc:
        raise fail(f"database: {exc}", as_json=json_out, one_line=one_line) from exc
    with conn:
        try:
            yield conn
        except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn) as exc:
            # An unmigrated (or partly migrated) database: one line instead of a traceback.
            detail = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
            raise fail(
                f"database is not migrated ({detail}); run `coach db migrate`",
                as_json=json_out,
                one_line=one_line,
            ) from exc


@contextlib.contextmanager
def _stop_on_sigterm() -> Iterator[threading.Event]:
    stop = threading.Event()
    previous = None
    if threading.current_thread() is threading.main_thread():
        previous = signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        yield stop
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


def _parse_date(
    value: str | None, name: str, json_out: bool, *, one_line: bool = False
) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise fail(
            f"{name} must be a date like 2030-01-31",
            as_json=json_out,
            code=2,
            one_line=one_line,
        ) from exc


def _describe_result(result: dict[str, Any]) -> str:
    new = result.get("new_activities") or []
    if new:
        activities = (
            f"{len(new)} new activit{'y' if len(new) == 1 else 'ies'} ({', '.join(map(str, new))})"
        )
    else:
        activities = "no new activities"
    night = "synced" if result.get("sleep_synced") else "not synced yet"
    return f"{activities}; sleep of {result.get('wake_date')} {night}"


# Commands -------------------------------------------------------------------------------------


@app.command()
def once(
    budget_s: Annotated[
        float | None,
        typer.Option(
            "--budget-s",
            metavar="SECONDS",
            help=(
                "Stop cooperatively within this many seconds: no item starts when less than "
                "15 s (at most half the budget) is left, and Garmin requests are not retried; "
                "finished items stay saved."
            ),
        ),
    ] = None,
    json_out: JsonOption = False,
) -> None:
    """Run one sync pass now (answers pending sync requests too).

    Refused while the poller or a backfill runs (exits 5): when the poller runs, use
    `coach sync request --wait 120`.
    """
    from thresy.sync import agent_requests
    from thresy.sync import backfill as bf
    from thresy.sync.poller import holding_lock
    from thresy.sync.state import utc_now

    if budget_s is not None and budget_s <= 0:
        raise fail("--budget-s must be positive", as_json=json_out, code=2)

    config = _config(json_out)
    with _database(json_out) as conn, holding_lock(conn) as locked:
        if not locked:
            raise fail(
                "the sync poller is running; ask it with `coach sync request --wait 120`",
                as_json=json_out,
                code=BUSY,
            )
        with holding_lock(conn, bf.BACKFILL_LOCK) as backfill_locked:
            if not backfill_locked:
                raise fail(
                    "a backfill is running; wait for it to finish",
                    as_json=json_out,
                    code=BUSY,
                )
            with _stop_on_sigterm() as stop:
                deadline = None
                if budget_s is not None:
                    reserve = min(BUDGET_RESERVE_S, budget_s / 2)
                    deadline = time.monotonic() + budget_s - reserve
                should_stop = (
                    (lambda: stop.is_set() or time.monotonic() >= deadline)
                    if deadline is not None
                    else stop.is_set
                )
                outcome, _ids = agent_requests.sync_and_answer(
                    conn,
                    config,
                    make_provider(config)
                    if budget_s is None
                    else make_provider(config, retries=False),
                    now=utc_now(),
                    handled_by=agent_requests.handler_name(),
                    should_stop=should_stop,
                )
    result = outcome.result
    data = {
        "ok": outcome.ok,
        "error": outcome.error,
        "error_kind": outcome.error_kind,
        "stopped_early": bool(result and result.stopped_early),
        "result": result.request_result() if result else None,
        "summary": result.summary() if result else None,
        "warnings": result.warnings if result else [],
    }
    emit(data, as_json=json_out, text=result.summary() if result else f"error: {outcome.error}")
    if not outcome.ok:
        if outcome.error_kind == "auth":
            raise typer.Exit(AUTH_REQUIRED)
        if outcome.error_kind == "rate_limit":
            raise typer.Exit(RATE_LIMITED)
        raise typer.Exit(1)


@app.command()
def poll() -> None:
    """Run the sync service until SIGTERM or SIGINT."""
    from thresy import db
    from thresy.sync.poller import Poller

    config = _config()
    poller = Poller(config, connect=db.connect, provider=make_provider(config))
    raise typer.Exit(poller.run())


@app.command()
def backfill(
    since: Annotated[str, typer.Option("--since", help="First day (YYYY-MM-DD).")],
    until: Annotated[
        str | None, typer.Option("--until", help="Last day (default and maximum: yesterday).")
    ] = None,
    wellness: Annotated[bool, typer.Option("--wellness/--no-wellness")] = True,
    fit: Annotated[bool, typer.Option("--fit/--no-fit", help="Download FIT files.")] = True,
    feeds: Annotated[
        bool,
        typer.Option(
            "--feeds/--no-feeds",
            help="Fetch the history of the Garmin feeds that have one (COACH_SYNC_FEEDS).",
        ),
    ] = True,
    activity_feeds: Annotated[
        bool,
        typer.Option(
            "--activity-feeds",
            help=(
                "Also fetch the activity feeds (splits, zones, weather, ...) of the range's "
                "activities: several requests per activity."
            ),
        ),
    ] = False,
    restart: Annotated[
        bool, typer.Option("--restart", help="Start over instead of resuming.")
    ] = False,
    json_out: JsonOption = False,
) -> None:
    """Import history slowly and resumably; raises no events.

    With ``--json``, emits one single-line JSON progress object per chunk
    (``{"progress": 0.42, "note": "wellness 2025-03"}``) followed by the final summary line.
    """
    from thresy.garmin.errors import (
        GarminAuthError,
        GarminAuthRequired,
        GarminError,
        GarminRateLimited,
    )
    from thresy.sync import backfill as bf
    from thresy.sync.poller import holding_lock
    from thresy.sync.state import utc_now

    first = _parse_date(since, "--since", json_out, one_line=json_out)
    last = _parse_date(until, "--until", json_out, one_line=json_out)
    assert first is not None
    config = _config(json_out, one_line=json_out)

    def emit_progress(progress: float, note: str) -> None:
        typer.echo(to_json_line({"progress": progress, "note": note}))
        sys.stdout.flush()

    with (
        _database(json_out, one_line=json_out) as conn,
        holding_lock(conn, bf.BACKFILL_LOCK) as locked,
    ):
        if not locked:
            raise fail(
                "another sync or backfill is running",
                as_json=json_out,
                code=BUSY,
                one_line=json_out,
            )
        now = utc_now()
        try:
            client = make_provider(config).get(conn, now)
            with _stop_on_sigterm() as stop:
                result = bf.backfill(
                    conn,
                    client,
                    config,
                    since=first,
                    until=last,
                    wellness=wellness,
                    fit=fit,
                    feeds=feeds,
                    activity_feeds=activity_feeds,
                    restart=restart,
                    now=now,
                    should_stop=stop.is_set,
                    on_progress=emit_progress if json_out else None,
                )
        except GarminAuthError as exc:
            message = exc.reason if isinstance(exc, GarminAuthRequired) else str(exc)
            raise fail(message, as_json=json_out, code=AUTH_REQUIRED, one_line=json_out) from exc
        except (GarminRateLimited, bf.BackfillStopped) as exc:
            raise fail(
                f"{exc} (progress is saved; run the same command to continue)",
                as_json=json_out,
                code=RATE_LIMITED,
                one_line=json_out,
            ) from exc
        except GarminError as exc:
            raise fail(
                f"{exc} (progress is saved; run the same command to continue)",
                as_json=json_out,
                one_line=json_out,
            ) from exc
        except KeyboardInterrupt as exc:
            raise fail(
                "interrupted; progress is saved, run the same command to continue",
                as_json=json_out,
                one_line=json_out,
            ) from exc
    if json_out:
        typer.echo(to_json_line(result))
        sys.stdout.flush()
    else:
        state = "finished" if result.finished else "stopped (run the same command to continue)"
        text = (
            f"backfill {result.since.isoformat()}..{result.until.isoformat()} {state}: "
            f"{result.activities} activities ({result.new_activities} new), "
            f"{result.fit_stored} FIT files stored, {result.fit_failed} failed, "
            f"{result.wellness_days} days of wellness fetched, {result.wellness_skipped} complete "
            f"days skipped, {result.feed_chunks} feed history requests "
            f"({result.feed_payloads} payloads new or changed, {result.feed_chunks_skipped} "
            f"complete chunks skipped), {result.requests} requests"
        )
        if result.activity_feed_requests:
            text += (
                f"; activity feeds: {result.activity_feed_requests} requests, "
                f"{result.activity_feed_payloads} payloads new or changed"
            )
        if result.activity_feed_requests_skipped:
            text += (
                f"; activity feeds not fetched ({result.activity_feed_requests_skipped} requests"
                " with --activity-feeds)"
            )
        typer.echo(text)
        for warning in result.warnings:
            typer.echo(f"warning: {warning}", err=True)
    if not result.finished:  # stopped by SIGTERM; progress is saved
        raise typer.Exit(NOT_FINISHED)


@app.command()
def login(
    code: Annotated[
        str | None,
        typer.Option(
            "--code",
            help="Verification code Garmin sent you (pass '-' to read one line from stdin).",
        ),
    ] = None,
    restart: Annotated[
        bool, typer.Option("--restart", help="Ignore the saved session and a waiting login.")
    ] = False,
    json_out: JsonOption = False,
) -> None:
    """Log in to Garmin and save the session (first set-up, or when the sync asks for it).

    On a terminal you are asked for missing credentials and the verification code. Without
    a terminal (e.g. `docker compose exec -T sync coach sync login`) the login waits for
    `coach sync login --code <code>` (or `--code -` with the code on stdin).
    """
    import psycopg

    from thresy import db
    from thresy.config import ConfigError
    from thresy.garmin.errors import (
        GarminError,
        GarminMfaCodeRejected,
        GarminMfaRequired,
        GarminRateLimited,
    )
    from thresy.sync.auth import human_login
    from thresy.sync.state import utc_now

    if code == "-":
        code = sys.stdin.readline().rstrip("\r\n")

    config = _config(json_out)
    interactive = sys.stdin.isatty() and not json_out
    email = password = None
    if interactive and code is None and not config.has_credentials:
        email = config.garmin_email or typer.prompt("Garmin email")
        password = config.garmin_password or typer.prompt("Garmin password", hide_input=True)

    def prompt_code(method: str | None) -> str:
        via = f" (sent by {method})" if method else ""
        return typer.prompt(f"Garmin verification code{via}")

    conn = None
    try:
        conn = db.connect()
    except (ConfigError, psycopg.OperationalError) as exc:
        typer.echo(f"note: login state is not recorded in the database ({exc})", err=True)
    try:
        outcome = human_login(
            config,
            conn=conn,
            now=utc_now(),
            code=code,
            restart=restart,
            email=email,
            password=password,
            prompt_code=prompt_code if interactive else None,
            login=make_login(config),
        )
    except GarminMfaRequired as exc:
        emit({"status": "mfa_required", "message": exc.reason}, as_json=json_out, text=exc.reason)
        raise typer.Exit(NOT_FINISHED) from exc
    except GarminMfaCodeRejected as exc:
        message = f"Verification code rejected: {exc}"
        emit(
            {"status": "mfa_required", "message": message, "error": message},
            as_json=json_out,
            text=message,
        )
        raise typer.Exit(NOT_FINISHED) from exc
    except GarminRateLimited as exc:
        raise fail(
            f"Garmin login rate-limited: {exc}", as_json=json_out, code=RATE_LIMITED
        ) from exc
    except GarminError as exc:
        raise fail(f"Garmin login failed: {exc}", as_json=json_out) from exc
    finally:
        if conn is not None:
            conn.close()
    emit({"status": outcome.status, "message": outcome.message}, as_json=json_out,
         text=outcome.message)  # fmt: skip
    if outcome.status == "mfa_required":
        raise typer.Exit(NOT_FINISHED)


@app.command()
def request(
    wait: Annotated[
        float, typer.Option("--wait", metavar="SECONDS", help="Wait this long for the result.")
    ] = 0,
    json_out: JsonOption = False,
) -> None:
    """Ask the sync service for a pass now (works with the agent's database role).

    Prints the result: new activity ids, and whether last night's sleep has arrived.
    """
    from thresy.sync import agent_requests

    with _database(json_out) as conn:
        request_id = agent_requests.create_request(conn)
        row = (
            agent_requests.wait_for_request(conn, request_id, wait)
            if wait > 0
            else agent_requests.get_request(conn, request_id)
        )
    assert row is not None
    data = {
        "id": request_id,
        "status": row["status"],
        "result": row["result"],
        "error": row["error"],
    }
    if row["status"] == "done":
        emit(data, as_json=json_out, text=f"sync done: {_describe_result(row['result'] or {})}")
        return
    if row["status"] == "failed":
        emit(data, as_json=json_out, text=f"sync failed: {row['error']}")
        raise typer.Exit(1)
    if wait > 0:
        text = (
            f"sync request {request_id} is still {row['status']} after {wait:g} s "
            "(is the sync service running? see `coach sync status`)"
        )
        emit(data, as_json=json_out, text=text)
        raise typer.Exit(NOT_FINISHED)
    emit(data, as_json=json_out, text=f"sync request {request_id} queued")


@app.command()
def status(json_out: JsonOption = False) -> None:
    """Last successful sync, last error, Garmin login and token state, pending requests."""
    from thresy.sync.status import status_report, status_text

    config = _config(json_out)
    with _database(json_out) as conn:
        report = status_report(conn, config)
    emit(report, as_json=json_out, text=status_text(report))


@catalog.evaluation(
    "coach sync feeds [--json]",
    question=(
        "Which further Garmin feeds (readiness, training status, stress, zones, ...) are stored,"
        " and how fresh are they?"
    ),
    group="helpers",
    sports="all",
    outputs=("feeds", "name", "scope", "enabled", "rows", "last_fetch_at", "last_error"),
    doc="docs/sync.md#garmin-feeds",
)
@app.command("feeds")
def feeds_command(json_out: JsonOption = False) -> None:
    """Every Garmin feed: scope, enabled, stored rows, last fetch, last error, unavailable until.

    Reads the database only (works with the agent's read-only role)."""
    from thresy.sync.feeds import feeds_report, feeds_text

    config = _config(json_out)
    with _database(json_out) as conn:
        report = feeds_report(conn, config)
    emit(report, as_json=json_out, text=feeds_text(report))


@catalog.evaluation(
    "coach sync feed NAME [--day D | --activity ID] [--json]",
    question="What does one stored Garmin payload say, for a day or an activity?",
    group="helpers",
    sports="all",
    outputs=("feed", "key", "day", "activity_id", "raw", "fetched_at"),
    doc="docs/sync.md#garmin-feeds",
)
@app.command("feed")
def feed_command(
    name: Annotated[
        str, typer.Argument(help="Feed name (see `coach sync feeds`), or <feed>_history.")
    ],
    day: Annotated[
        str | None,
        typer.Option("--day", help="The payload of this day (YYYY-MM-DD; day feeds)."),
    ] = None,
    activity: Annotated[
        int | None,
        typer.Option("--activity", help="The payload of this activity id (activity feeds)."),
    ] = None,
    json_out: JsonOption = False,
) -> None:
    """Print a stored Garmin feed payload (the latest by default).

    Reads the database only, never Garmin (works with the agent's read-only role). Exit code 1
    when nothing is stored."""
    from thresy.garmin import feeds as registry
    from thresy.sync.feeds import get_payload

    if not registry.is_known(name):
        raise fail(
            f"unknown feed {name!r}; `coach sync feeds` lists them", as_json=json_out, code=2
        )
    if day is not None and activity is not None:
        raise fail("use either --day or --activity", as_json=json_out, code=2)
    wanted = _parse_date(day, "--day", json_out)
    with _database(json_out) as conn:
        row = get_payload(conn, name, day=wanted, activity_id=activity)
    if row is None:
        what = f" for {day}" if day else f" for activity {activity}" if activity else ""
        raise fail(f"no stored payload of {name}{what}", as_json=json_out)
    data = dict(row)
    if json_out:
        emit(data, as_json=True)
        return
    header = (
        f"{data['feed']} {data['key']} (fetched {data['fetched_at']:%Y-%m-%d %H:%M} UTC, "
        f"changed {data['changed_at']:%Y-%m-%d %H:%M} UTC)"
    )
    typer.echo(header)
    typer.echo(to_json(data["raw"]))


@app.command("forget")
def forget_command(
    names: Annotated[
        list[str],
        typer.Argument(
            metavar="FEED...", help="Feed names (see `coach sync feeds`), or <feed>_history."
        ),
    ],
    json_out: JsonOption = False,
) -> None:
    """Delete every stored payload of the named Garmin feeds, their history included.

    For data the athlete no longer wants kept, e.g. after switching COACH_CYCLE_TRACKING off:
    `coach sync forget menstrual pregnancy_summary`. Asks no questions and prints the rows
    deleted. Needs the read/write role (the sync service's), not the agent's. Whether a feed is
    fetched again is decided by the settings (COACH_SYNC_FEEDS, the opt-in settings)."""
    import psycopg

    from thresy.garmin import feeds as registry
    from thresy.sync.feeds import forget

    unknown = [n for n in names if not registry.is_known(n)]
    if unknown:
        raise fail(
            f"unknown feed(s) {', '.join(unknown)}; `coach sync feeds` lists them",
            as_json=json_out,
            code=2,
        )
    try:
        with _database(json_out) as conn:
            deleted = forget(conn, names)
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction) as exc:
        raise fail(
            "this database role may not delete Garmin payloads: run it with the read/write role,"
            " e.g. `docker compose run --rm sync coach sync forget ...`",
            as_json=json_out,
        ) from exc
    total = sum(deleted.values())
    text = "\n".join(f"{name}: {n} deleted" for name, n in deleted.items())
    emit(
        {"deleted": deleted, "total": total},
        as_json=json_out,
        text=f"{text}\n{total} stored payload{'' if total == 1 else 's'} deleted",
    )


@app.command("scrub")
def scrub_command(
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Only count what would change; write nothing.")
    ] = False,
    json_out: JsonOption = False,
) -> None:
    """Remove identity fields from the Garmin payloads already stored, with today's rules.

    Payloads stored before 0.3.0 still hold the account number (userProfilePK, userId) and
    device ids, also as map keys. This applies what the sync now does before storing: those
    fields go, device ids used as map keys become `device`, `device_2`. Run it once after the
    upgrade; it is idempotent and prints how many payloads changed. fetched_at and changed_at
    stay. Needs the read/write role (the sync service's), except with --dry-run."""
    import psycopg

    from thresy.sync.feeds import scrub, scrub_text

    config = _config(json_out)
    try:
        with _database(json_out) as conn:
            report = scrub(conn, config, dry_run=dry_run)
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.ReadOnlySqlTransaction) as exc:
        raise fail(
            "this database role may not change Garmin payloads: run it with the read/write"
            " role, e.g. `docker compose run --rm sync coach sync scrub`",
            as_json=json_out,
        ) from exc
    emit(report, as_json=json_out, text=scrub_text(report))
