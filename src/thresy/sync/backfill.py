"""``coach sync backfill``: import history from Garmin, slowly and resumably, without events.

* Activities are listed in chunks of ``backfill_chunk_days``; every activity is upserted and,
  with ``fit``, its original file is downloaded unless the activity already has records or a
  file (or the download failed for good earlier).
* Wellness (with ``wellness``) is fetched day by day; days that are already complete (sleep
  synced, HRV present, final step count) are skipped without a request.
* Garmin feeds with a history method (with ``feeds``; :mod:`thresy.garmin.feeds`) are fetched
  feed by feed in chunks of the feed's ``chunk_days`` and stored as ``<feed>_history`` payloads.
  A chunk stored by a fetch made after its last day was final is skipped without a request.
  Feeds the sync service found unavailable are skipped; a feed Garmin refuses (403) or whose
  method fails is skipped for the rest of the run; a chunk that is not found or fails on the
  network is skipped with a warning (three network failures in a row stop the run).
* Activity feeds (with ``activity_feeds``, off by default: several requests per activity) are
  fetched for the activities of the range that have no stored payload yet. Without it the
  result counts the requests it would take.
* Before every Garmin request the backfill pauses ``backfill_pause_s``. On HTTP 429 it waits
  with exponential back-off and retries the request; after ``backfill_max_rate_limits``
  rate limits in a row it stops, to be resumed later.
* Progress is stored in ``sync_state["backfill"]`` after every chunk and day. Running the same
  command again continues where it stopped; ``restart`` starts over. Everything is idempotent.
* No events are raised: neither ``new_activity`` nor ``sleep_arrived``.
* Progress is reported per chunk; the phases share 0..1 by weight (activities 0.2, wellness
  0.6, feed history 0.2, activity feeds 0.2, normalized over the phases that run).
* A finished backfill makes the next sync pass refresh gear and link it to all activities.
* ``until`` is at most yesterday (local date): today belongs to the poller, which raises the
  events for it.
"""

from __future__ import annotations

import logging
import time as time_mod
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import psycopg

from thresy import store
from thresy.garmin.client import GarminClient
from thresy.garmin.errors import GarminAuthError, GarminError, GarminRateLimited
from thresy.garmin.feeds import CallContext, Feed
from thresy.store import Conn
from thresy.sync import feeds as sync_feeds
from thresy.sync import state
from thresy.sync.config import SyncConfig
from thresy.sync.passes import (
    SOURCE,
    WELLNESS_KEEP_DAYS,
    activities_missing_fit,
    download_fit,
    fetch_wellness,
    fit_given_up,
    incomplete_parts,
    local_today,
    never,
    prune_fit_failures,
    wellness_rows,
)

log = logging.getLogger(__name__)

BACKFILL_LOCK = 0x5448_4246  # "THBF": one backfill at a time
PHASE_WEIGHTS = {"activities": 0.2, "wellness": 0.6, "feeds": 0.2, "activity_feeds": 0.2}
MAX_NETWORK_FAILURES = 3  # feed requests failing on the network in a row stop the run


class BackfillStopped(RuntimeError):
    """Garmin kept rate-limiting; progress is saved, run the same command later."""


@dataclass
class BackfillResult:
    since: date
    until: date
    resumed: bool = False
    activities: int = 0
    new_activities: int = 0
    fit_stored: int = 0
    fit_failed: int = 0
    wellness_days: int = 0
    wellness_skipped: int = 0
    feed_chunks: int = 0  # history requests made
    feed_chunks_skipped: int = 0  # already complete, no request
    feed_payloads: int = 0  # history payloads new or changed
    activity_feed_requests: int = 0
    activity_feed_payloads: int = 0
    activity_feed_requests_skipped: int = 0  # without activity_feeds: what they would cost
    requests: int = 0
    finished: bool = False
    stopped_early: bool = False
    warnings: list[str] = field(default_factory=list)


class _Polite:
    """Runs Garmin requests with a pause before each and back-off on rate limits."""

    def __init__(
        self, config: SyncConfig, sleep: Callable[[float], None], result: BackfillResult
    ) -> None:
        self.config = config
        self.sleep = sleep
        self.result = result

    def __call__(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        limited = 0
        while True:
            if self.config.backfill_pause_s:
                self.sleep(self.config.backfill_pause_s)
            self.result.requests += 1
            try:
                return func(*args, **kwargs)
            except GarminRateLimited as exc:
                limited += 1
                if limited >= self.config.backfill_max_rate_limits:
                    raise BackfillStopped(
                        f"Garmin rate-limited {limited} requests in a row ({exc}); progress is "
                        "saved, run the same command later to continue"
                    ) from exc
                wait = min(
                    self.config.rate_limit_backoff_max_s,
                    self.config.rate_limit_backoff_s * 2 ** (limited - 1),
                )
                log.warning("rate limited; waiting %.0f s before retrying", wait)
                self.sleep(wait)


def _params(
    since: date, until: date, wellness: bool, fit: bool, feeds: bool, activity_feeds: bool
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "since": since.isoformat(),
        "until": until.isoformat(),
        "wellness": wellness,
        "fit": fit,
    }
    # Only when not the default, so a job started before feeds existed still resumes.
    if not feeds:
        params["feeds"] = False
    if activity_feeds:
        params["activity_feeds"] = True
    return params


def _phases(
    wellness: bool, feeds: bool, activity_feeds: bool, config: SyncConfig
) -> dict[str, tuple[float, float]]:
    """``{phase: (offset, weight)}`` of the phases that run; together they span 0..1."""
    names = ["activities"]
    if wellness:
        names.append("wellness")
    if feeds and any(f.history is not None for f in config.feeds):
        names.append("feeds")
    if activity_feeds and any(f.scope == "activity" for f in config.feeds):
        names.append("activity_feeds")
    total = sum(PHASE_WEIGHTS[n] for n in names)
    out, offset = {}, 0.0
    for name in names:
        out[name] = (offset, PHASE_WEIGHTS[name] / total)
        offset += PHASE_WEIGHTS[name] / total
    return out


def _missing_parts(
    day: date, row: dict[str, Any] | None, info: dict[str, Any], config: SyncConfig
) -> set[str]:
    """Like :func:`~thresy.sync.passes.incomplete_parts`, but a stored step count counts as
    final for days the poller has no fetch record of (older history)."""
    parts = incomplete_parts(day, row, info, config)
    if "stats" in parts and not info and row is not None and row["steps"] is not None:
        parts.discard("stats")
    return parts


def clamp_until(until: date | None, today: date) -> date:
    """The last day a backfill may touch: ``until``, but at most yesterday."""
    yesterday = today - timedelta(days=1)
    return yesterday if until is None or until > yesterday else until


def backfill(
    conn: Conn,
    client: GarminClient,
    config: SyncConfig,
    *,
    since: date,
    until: date | None = None,
    wellness: bool = True,
    fit: bool = True,
    feeds: bool = True,
    activity_feeds: bool = False,
    restart: bool = False,
    now: datetime | None = None,
    sleep: Callable[[float], None] = time_mod.sleep,
    should_stop: Callable[[], bool] = never,
    on_progress: Callable[[float, str], None] | None = None,
) -> BackfillResult:
    """Import ``since``..``until`` (inclusive; see the module docstring)."""
    now = now or state.utc_now()
    until = clamp_until(until, local_today(now, config))
    result = BackfillResult(since=since, until=until)
    if since > until:
        result.finished = True
        return result
    params = _params(since, until, wellness, fit, feeds, activity_feeds)
    job = state.get(conn, state.BACKFILL)
    if job.get("params") == params and not job.get("finished_at") and not restart:
        result.resumed = True
    else:
        job = {"params": params, "started_at": state.iso(now)}
    job["updated_at"] = state.iso(now)
    state.put(conn, state.BACKFILL, job)
    call = _Polite(config, sleep, result)

    def save(**changes: Any) -> None:
        job.update(changes, updated_at=state.iso(state.utc_now()))
        state.put(conn, state.BACKFILL, job)

    phases = _phases(wellness, feeds, activity_feeds, config)

    def reporter(phase: str) -> Callable[[float, str], None]:
        offset, weight = phases[phase]

        def report(fraction: float, note: str) -> None:
            if on_progress is not None:
                value = offset + weight * fraction  # rounding makes the end exactly 1.0
                on_progress(round(max(0.0, min(1.0, value)), 4), note)

        return report

    _activities(
        conn, client, config, job, result, call, fit, now, save, should_stop,
        reporter("activities"),
    )  # fmt: skip
    if "wellness" in phases and not result.stopped_early:
        _wellness(
            conn, client, config, job, result, call, now, save, should_stop, reporter("wellness")
        )
    if "feeds" in phases and not result.stopped_early:
        _feed_history(
            conn, client, config, job, result, call, now, save, should_stop, reporter("feeds")
        )
    if "activity_feeds" in phases and not result.stopped_early:
        _activity_feeds(
            conn, client, config, job, result, call, now, save, should_stop,
            reporter("activity_feeds"),
        )  # fmt: skip
    elif not activity_feeds and not result.stopped_early:
        work = sync_feeds.activity_feed_work(conn, config, result.since, result.until)
        result.activity_feed_requests_skipped = sum(f.requests for _row, todo in work for f in todo)
    if not result.stopped_early:
        result.finished = True
        save(finished_at=state.iso(state.utc_now()))
        # The next pass refreshes gear and links it to every activity, the imported ones too.
        state.merge(conn, state.GEAR, at=None, linked_at=None)
    return result


def _activities(
    conn: Conn,
    client: GarminClient,
    config: SyncConfig,
    job: dict[str, Any],
    result: BackfillResult,
    call: _Polite,
    fit: bool,
    now: datetime,
    save: Callable[..., None],
    should_stop: Callable[[], bool],
    report: Callable[[float, str], None],
) -> None:
    done = job.get("activities_done_through")
    start = date.fromisoformat(done) + timedelta(days=1) if done else result.since
    total_days = (result.until - result.since).days + 1
    failures = state.get(conn, state.FIT_FAILURES)
    while start <= result.until:
        if should_stop():
            result.stopped_early = True
            return
        end = min(result.until, start + timedelta(days=config.backfill_chunk_days - 1))
        summaries = call(client.get_activities_by_date, start, end)
        ids = []
        for summary in summaries:
            try:
                activity_id = store.activity_row(summary)["id"]
            except (ValueError, TypeError) as exc:
                result.warnings.append(f"skipped an activity: {exc}")
                continue
            ids.append(activity_id)
            result.activities += 1
            if store.upsert_activity(conn, summary, source=SOURCE):
                result.new_activities += 1
        if fit:
            for row in activities_missing_fit(conn, ids):
                if fit_given_up(failures.get(str(row["id"])), config):
                    continue
                if should_stop():
                    result.stopped_early = True
                    return
                try:
                    error = download_fit(conn, client, config, row, failures, now, call)
                finally:
                    state.put(conn, state.FIT_FAILURES, prune_fit_failures(failures, now))
                if error is None:
                    result.fit_stored += 1
                else:
                    result.fit_failed += 1
        save(activities_done_through=end.isoformat())
        done_days = (end - result.since).days + 1
        report(done_days / total_days, f"activities {end:%Y-%m}")
        start = end + timedelta(days=1)


def _wellness(
    conn: Conn,
    client: GarminClient,
    config: SyncConfig,
    job: dict[str, Any],
    result: BackfillResult,
    call: _Polite,
    now: datetime,
    save: Callable[..., None],
    should_stop: Callable[[], bool],
    report: Callable[[float, str], None],
) -> None:
    done = job.get("wellness_done_through")
    day = date.fromisoformat(done) + timedelta(days=1) if done else result.since
    total_days = (result.until - result.since).days + 1
    while day <= result.until:
        if should_stop():
            result.stopped_early = True
            return
        fetched = state.get(conn, state.WELLNESS)
        info = dict(fetched.get(day.isoformat()) or {})
        parts = _missing_parts(day, wellness_rows(conn, [day]).get(day), info, config)
        if parts:
            try:
                payloads = fetch_wellness(client, day, parts, call)
            except (GarminRateLimited, GarminAuthError):
                raise
            except GarminError as exc:  # e.g. a day before the account existed
                result.warnings.append(f"{day.isoformat()}: {exc}")
                payloads = None
            if payloads is not None:
                try:
                    store.upsert_wellness(conn, day, synced_at=now, **payloads)
                    result.wellness_days += 1
                except ValueError as exc:
                    result.warnings.append(f"{day.isoformat()}: {exc}")
                info["checked_at"] = state.iso(now)
                if store.is_ok_payload(payloads.get("stats")):
                    info["stats_at"] = state.iso(now)
                # Recent days stay in wellness_fetched for the poller; older ones need no entry.
                if day >= local_today(now, config) - timedelta(days=WELLNESS_KEEP_DAYS):
                    fetched[day.isoformat()] = info
                    state.put(conn, state.WELLNESS, fetched)
        else:
            result.wellness_skipped += 1
        save(wellness_done_through=day.isoformat())
        done_days = (day - result.since).days + 1
        if done_days % config.backfill_chunk_days == 0 or day == result.until:
            report(done_days / total_days, f"wellness {day:%Y-%m}")
        day += timedelta(days=1)


class _FeedErrors:
    """How the backfill reacts to failed feed requests (see the module docstring)."""

    def __init__(self, conn: Conn, now: datetime, result: BackfillResult) -> None:
        self.result = result
        self.network_failures = 0
        self.skipped: set[str] = set()  # feeds skipped for the rest of the run
        poller = sync_feeds.load_state(conn)["feeds"]
        for name, entry in poller.items():
            if sync_feeds.unavailable(entry, now):
                self.skip(name, f"unavailable until {entry.get('unavailable_until')}")

    def skip(self, name: str, why: str) -> None:
        if name not in self.skipped:
            self.skipped.add(name)
            self.result.warnings.append(f"Garmin feed {name} skipped: {why}")

    def ok(self) -> None:
        self.network_failures = 0

    def failed(self, feed: Feed, label: str, exc: Exception) -> None:
        """Record a failed request, or raise when the run should stop."""
        if isinstance(exc, GarminRateLimited | GarminAuthError | psycopg.OperationalError):
            raise exc
        kind = sync_feeds.classify(exc)
        text = sync_feeds.error_text(exc)
        if kind == sync_feeds.TRANSIENT:
            self.network_failures += 1
            if self.network_failures >= MAX_NETWORK_FAILURES:
                raise exc
        else:
            self.network_failures = 0
        if kind in (sync_feeds.FORBIDDEN, sync_feeds.METHOD):
            self.skip(feed.name, f"{label}: {text}")
        else:
            self.result.warnings.append(f"Garmin feed {label}: {text}")


def _feed_history(
    conn: Conn,
    client: GarminClient,
    config: SyncConfig,
    job: dict[str, Any],
    result: BackfillResult,
    call: _Polite,
    now: datetime,
    save: Callable[..., None],
    should_stop: Callable[[], bool],
    report: Callable[[float, str], None],
) -> None:
    chunks = sync_feeds.history_chunks(config.feeds, result.since, result.until)
    complete = sync_feeds.complete_history_keys(conn, config, chunks)
    done: dict[str, str] = dict(job.get("feeds_done") or {})
    errors = _FeedErrors(conn, now, result)
    for n, chunk in enumerate(chunks, start=1):
        feed, name = chunk.feed, chunk.feed.history_name
        assert name is not None
        last = done.get(feed.name)
        if last is not None and chunk.end <= date.fromisoformat(last):
            continue
        if feed.name in errors.skipped:
            pass
        elif (name, chunk.key) in complete:
            result.feed_chunks_skipped += 1
        else:
            if should_stop():
                result.stopped_early = True
                return
            args, kwargs = feed.history_call(chunk.start, chunk.end)
            result.feed_chunks += 1
            try:
                raw = call(client.fetch_feed, name, *args, **kwargs)
            except BackfillStopped:
                raise
            except Exception as exc:
                errors.failed(feed, f"{name} {chunk.key}", exc)
            else:
                errors.ok()
                outcome = sync_feeds.store_history(conn, config, chunk, raw, now)
                if outcome in ("inserted", "changed"):
                    result.feed_payloads += 1
                elif outcome == "too_large":
                    result.warnings.append(f"Garmin feed {name} {chunk.key}: payload too large")
        done[feed.name] = chunk.end.isoformat()
        save(feeds_done=done)
        report(n / len(chunks), f"feeds {name} {chunk.end:%Y-%m}")


def _activity_feeds(
    conn: Conn,
    client: GarminClient,
    config: SyncConfig,
    job: dict[str, Any],
    result: BackfillResult,
    call: _Polite,
    now: datetime,
    save: Callable[..., None],
    should_stop: Callable[[], bool],
    report: Callable[[float, str], None],
) -> None:
    done = {int(i) for i in job.get("activity_feeds_done") or []}
    work = [
        (row, todo)
        for row, todo in sync_feeds.activity_feed_work(conn, config, result.since, result.until)
        if int(row["id"]) not in done
    ]
    errors = _FeedErrors(conn, now, result)
    for n, (row, todo) in enumerate(work, start=1):
        aid = int(row["id"])
        for feed in todo:
            if feed.name in errors.skipped:
                continue
            if should_stop():
                result.stopped_early = True
                return
            args, kwargs = feed.call(CallContext(activity_id=aid))
            result.activity_feed_requests += 1
            try:
                raw = call(client.fetch_feed, feed.name, *args, **kwargs)
            except BackfillStopped:
                raise
            except Exception as exc:
                errors.failed(feed, f"{feed.name} {aid}", exc)
                continue
            errors.ok()
            outcome = sync_feeds.store_activity_payload(conn, config, feed, aid, raw, now)
            if outcome in ("inserted", "changed"):
                result.activity_feed_payloads += 1
        done.add(aid)
        save(activity_feeds_done=sorted(done))
        day = row.get("local_date")
        report(n / len(work), f"activity feeds {day:%Y-%m}" if day else "activity feeds")
