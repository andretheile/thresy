"""Garmin feeds in the sync: which are due, fetching them, storing them, and reading them back.

The registry is :mod:`thresy.garmin.feeds`; payloads go to ``garmin_payloads`` through
:func:`thresy.store.upsert_garmin_payload`, identity fields removed. A pass runs
:class:`FeedStep` last, as its lowest priority: at most ``feeds_per_pass`` requests, and the
pass's stop check (``--budget-s``, SIGTERM) before each.

Due:

* **day** feeds: today's payload when it was never fetched or ``refresh_h`` has passed since;
  with ``final_after_day``, yesterday's once more when it was last fetched before
  ``steps_final_after_h`` hours after yesterday ended (and that time has come).
* **activity** feeds: once for every activity a pass stores for the first time (queued in
  ``sync_state``, so a pass that runs out of requests or time leaves them for the next one); a
  failed request is tried again on later passes, at most ``feeds_max_attempts`` times.
* **profile** feeds: when never fetched or ``refresh_h`` has passed.

Order: activity feeds first (the newest activity first), then the other due items, the longest
overdue first.

Errors: a rate limit or a rejected session ends the pass, as everywhere. A network error or a
Garmin server error ends this step for the pass (the next pass tries again). HTTP 403 (a premium
feature, or no device with the feature) makes the feed unavailable for 7 days; not found, 400
and errors of the library method (a refused argument, an answer it cannot parse) for one day,
doubling while they repeat, up to 7 days. For one activity, not found and 400 are final, like a
missing FIT file. Empty answers count as fetched but are not stored; payloads larger than
``feeds_max_bytes`` are not stored either (one warning per feed).

State (``sync_state["garmin_feeds"]``)::

    {"enabled": [names], "updated_at": iso,
     "feeds": {name: {"fetched": {key: iso}, "last_error": str, "last_error_at": iso,
                      "error_kind": str, "unavailable_until": iso, "unavailable_count": int,
                      "too_large_at": iso}},
     "activities": {activity_id: {"queued_at": iso, "pending": [names],
                                  "attempts": {name: int}, "errors": {name: str}}}}
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import psycopg

from thresy import store
from thresy.garmin import feeds as registry
from thresy.garmin.client import GarminClient, http_status
from thresy.garmin.errors import (
    GarminAuthError,
    GarminError,
    GarminNetworkError,
    GarminNotFound,
    GarminRateLimited,
)
from thresy.garmin.feeds import CURRENT, CallContext, Feed
from thresy.logs import redact
from thresy.store import Conn
from thresy.sync import state
from thresy.sync.config import SyncConfig

log = logging.getLogger(__name__)

STATE_KEY = "garmin_feeds"
UNAVAILABLE_BASE = timedelta(days=1)
UNAVAILABLE_MAX = timedelta(days=7)
FORBIDDEN_FOR = timedelta(days=7)
DAY_KEYS_KEEP = 3  # fetch times of today, yesterday and the day before
ACTIVITY_QUEUE_KEEP = timedelta(days=14)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)  # activity items: before everything else

# Error kinds -------------------------------------------------------------------------------------

TRANSIENT = "transient"  # network error or 5xx: try again next pass
FORBIDDEN = "forbidden"  # 403: premium feature or no device with the feature
NOT_FOUND = "not_found"  # 404
REJECTED = "rejected"  # another 4xx, e.g. 400
METHOD = "method"  # the library method failed: refused argument, unexpected answer, ...


def classify(exc: BaseException) -> str:
    """The kind of a failed feed request (rate limits and auth errors are not classified:
    they end the pass)."""
    if isinstance(exc, GarminNotFound):
        return NOT_FOUND
    status = http_status(exc) if isinstance(exc, GarminError) else None
    if isinstance(exc, GarminNetworkError) or (status is not None and status >= 500):
        return TRANSIENT
    if status in (403, 501):
        return FORBIDDEN
    if status == 404:
        return NOT_FOUND
    if status is not None and 400 <= status < 500:
        return REJECTED
    return METHOD


def error_text(exc: BaseException) -> str:
    text = str(exc) or type(exc).__name__
    if not isinstance(exc, GarminError):
        text = f"{type(exc).__name__}: {text}"
    return redact(text)


# Helpers ----------------------------------------------------------------------------------------


def payload_size(payload: Any) -> int:
    return len(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"))


def day_start(day: date, config: SyncConfig) -> datetime:
    return datetime.combine(day, time(0), tzinfo=config.zone)


def final_time(day: date, config: SyncConfig) -> datetime:
    """When ``day``'s payloads count as final: ``steps_final_after_h`` after it ended (at most
    23 h, so it is still yesterday's turn on the following day)."""
    hours = min(float(config.steps_final_after_h), 23.0)
    return day_start(day + timedelta(days=1), config) + timedelta(hours=hours)


def load_state(conn: Conn) -> dict[str, Any]:
    value = state.get(conn, STATE_KEY)
    value.setdefault("feeds", {})
    value.setdefault("activities", {})
    return value


def activity_columns(conn: Conn, ids: Iterable[int]) -> dict[int, dict[str, Any]]:
    ids = sorted({int(i) for i in ids})
    if not ids:
        return {}
    rows = conn.execute(
        "SELECT id, type, sport, avg_hr, avg_power_w, start_utc, local_date FROM activities"
        " WHERE id = ANY(%s)",
        (ids,),
    ).fetchall()
    return {int(r["id"]): dict(r) for r in rows}


def activity_feeds_for(feeds: Iterable[Feed], row: Mapping[str, Any]) -> list[Feed]:
    """The activity feeds of ``feeds`` that apply to an ``activities`` row (its stored sport
    family, Garmin type, and the columns a feed requires)."""
    return [f for f in feeds if f.applies_to(row)]


@dataclass
class Item:
    """One due feed request."""

    feed: Feed
    key: str
    rank: int
    due_at: datetime
    day: date | None = None
    activity_id: int | None = None
    final: bool = False

    def call(self, today: date) -> tuple[tuple[Any, ...], dict[str, Any]]:
        return self.feed.call(CallContext(day=self.day, today=today, activity_id=self.activity_id))

    @property
    def label(self) -> str:
        return f"{self.feed.name} {self.key}"


@dataclass
class FeedStats:
    due: int = 0  # due requests at the start of the step
    requests: int = 0
    stored: int = 0  # inserted or changed
    unchanged: int = 0
    empty: int = 0
    failed: dict[str, str] = field(default_factory=dict)


# Due items --------------------------------------------------------------------------------------


def _feed_state(st: dict[str, Any], name: str) -> dict[str, Any]:
    entry = st["feeds"].setdefault(name, {})
    entry.setdefault("fetched", {})
    return entry


def unavailable(entry: Mapping[str, Any], now: datetime) -> bool:
    until = state.parse_time(entry.get("unavailable_until"))
    return until is not None and now < until


def due_items(
    st: dict[str, Any],
    config: SyncConfig,
    now: datetime,
    today: date,
    enabled: Iterable[Feed],
) -> list[Item]:
    """Every due request, in the order they should be made."""
    enabled = list(enabled)
    index = {f.name: i for i, f in enumerate(registry.FEEDS)}
    by_name = {f.name: f for f in enabled}
    items: list[Item] = []

    # Activity feeds: newest activity first.
    queue = st["activities"]
    for aid in sorted(queue, key=lambda k: (queue[k].get("queued_at") or "", int(k)), reverse=True):
        for name in queue[aid].get("pending") or []:
            feed = by_name.get(name)
            if feed is None or unavailable(st["feeds"].get(name, {}), now):
                continue
            items.append(Item(feed, str(int(aid)), 0, EPOCH, activity_id=int(aid)))

    yesterday = today - timedelta(days=1)
    for feed in enabled:
        entry = st["feeds"].get(feed.name, {})
        if unavailable(entry, now):
            continue
        fetched = entry.get("fetched") or {}
        refresh = timedelta(hours=feed.refresh_h)
        if feed.scope == "day":
            last = state.parse_time(fetched.get(today.isoformat()))
            if last is None or now - last >= refresh:
                due_at = last + refresh if last else day_start(today, config)
                items.append(Item(feed, today.isoformat(), 1, due_at, day=today))
            if feed.final_after_day:
                final_at = final_time(yesterday, config)
                last = state.parse_time(fetched.get(yesterday.isoformat()))
                if now >= final_at and (last is None or last < final_at):
                    items.append(
                        Item(feed, yesterday.isoformat(), 1, final_at, day=yesterday, final=True)
                    )
        elif feed.scope == "profile":
            last = state.parse_time(fetched.get(CURRENT))
            if last is None or now - last >= refresh:
                due_at = last + refresh if last else day_start(today, config)
                items.append(Item(feed, CURRENT, 1, due_at))
    activity_items = [i for i in items if i.rank == 0]
    other = sorted(
        (i for i in items if i.rank != 0), key=lambda i: (i.due_at, index[i.feed.name], i.key)
    )
    return activity_items + other


# The pass step ----------------------------------------------------------------------------------


class FeedStep:
    """Fetches due feeds within one pass (see the module docstring)."""

    def __init__(
        self,
        conn: Conn,
        client: GarminClient,
        config: SyncConfig,
        now: datetime,
        today: date,
        stop_requested: Callable[[], bool],
        warnings: list[str],
    ) -> None:
        self.conn = conn
        self.client = client
        self.config = config
        self.now = now
        self.today = today
        self.stop_requested = stop_requested
        self.warnings = warnings
        self.enabled = config.feeds
        self.stats = FeedStats()
        self.state = load_state(conn)

    def save(self) -> None:
        state.put(self.conn, STATE_KEY, self.state)

    # Queue ------------------------------------------------------------------------------

    def queue_activities(self, ids: Iterable[int]) -> int:
        """Queue the activity feeds of activities first stored by this pass."""
        rows = activity_columns(self.conn, ids)
        activity_feeds = [f for f in self.enabled if f.scope == "activity"]
        queued = 0
        for aid, row in rows.items():
            names = [f.name for f in activity_feeds_for(activity_feeds, row)]
            if not names or str(aid) in self.state["activities"]:
                continue
            self.state["activities"][str(aid)] = {
                "queued_at": state.iso(self.now),
                "pending": names,
                "attempts": {},
            }
            queued += 1
        if queued:
            self.save()
        return queued

    def _prune(self) -> None:
        oldest_day = (self.today - timedelta(days=DAY_KEYS_KEEP - 1)).isoformat()
        for entry in self.state["feeds"].values():
            fetched = entry.get("fetched") or {}
            entry["fetched"] = {k: v for k, v in fetched.items() if k == CURRENT or k >= oldest_day}
        oldest = self.now - ACTIVITY_QUEUE_KEEP
        queue = self.state["activities"]
        for aid in list(queue):
            queued = state.parse_time(queue[aid].get("queued_at"))
            if not queue[aid].get("pending") or (queued is not None and queued < oldest):
                del queue[aid]
        on = self.config.feeds_per_pass > 0
        self.state["enabled"] = [f.name for f in self.enabled] if on else []
        self.state["updated_at"] = state.iso(self.now)

    # Run --------------------------------------------------------------------------------

    def run(self) -> FeedStats:
        self._prune()
        try:
            if self.config.feeds_per_pass <= 0 or not self.enabled:
                return self.stats
            items = due_items(self.state, self.config, self.now, self.today, self.enabled)
            self.stats.due = len(items)
            for item in items[: self.config.feeds_per_pass]:
                if self.stop_requested():
                    break
                if not self.fetch(item):
                    break
        finally:
            self.save()
        return self.stats

    def fetch(self, item: Item) -> bool:
        """One request; returns False when the step should end (a transient error)."""
        self.stats.requests += 1
        try:
            args, kwargs = item.call(self.today)
            raw = self.client.fetch_feed(item.feed.name, *args, **kwargs)
        except (GarminRateLimited, GarminAuthError, psycopg.OperationalError):
            raise
        except Exception as exc:
            return self.failed(item, exc)
        self.stored(item, raw)
        return True

    def stored(self, item: Item, raw: Any) -> None:
        feed = item.feed
        entry = _feed_state(self.state, feed.name)
        payload = registry.strip_identity(raw, self.config.drop_keys(feed))
        size = 0 if store.is_empty_payload(payload) else payload_size(payload)
        if size == 0:
            self.stats.empty += 1
        elif size > self.config.feeds_max_bytes:
            if not entry.get("too_large_at"):
                message = (
                    f"Garmin feed {item.label}: payload of {size} bytes not stored "
                    f"(limit {self.config.feeds_max_bytes})"
                )
                log.warning("%s", message)
                self.warnings.append(message)
            entry["too_large_at"] = state.iso(self.now)
        else:
            outcome = store.upsert_garmin_payload(
                self.conn,
                feed.name,
                item.key,
                payload,
                day=item.day,
                activity_id=item.activity_id,
                fetched_at=self.now,
            )
            if outcome in ("inserted", "changed"):
                self.stats.stored += 1
            else:
                self.stats.unchanged += 1
            entry.pop("too_large_at", None)
        entry.pop("unavailable_until", None)
        entry["unavailable_count"] = 0
        if item.activity_id is not None:
            self._activity_done(item)
        else:
            entry["fetched"][item.key] = state.iso(self.now)
        self.save()

    def _activity_done(self, item: Item, error: str | None = None) -> None:
        queue = self.state["activities"]
        info = queue.get(str(item.activity_id))
        if info is None:
            return
        info["pending"] = [n for n in info.get("pending") or [] if n != item.feed.name]
        if error is not None:
            info.setdefault("errors", {})[item.feed.name] = error
        if not info["pending"]:
            del queue[str(item.activity_id)]

    def failed(self, item: Item, exc: BaseException) -> bool:
        feed = item.feed
        kind = classify(exc)
        text = error_text(exc)
        entry = _feed_state(self.state, feed.name)
        entry.update(last_error=text, last_error_at=state.iso(self.now), error_kind=kind)
        self.stats.failed[item.label] = text
        log.warning("Garmin feed %s failed (%s): %s", item.label, kind, text)
        keep_going = kind != TRANSIENT
        if item.activity_id is not None and kind != FORBIDDEN:
            info = self.state["activities"].get(str(item.activity_id)) or {}
            attempts = info.setdefault("attempts", {})
            attempts[feed.name] = int(attempts.get(feed.name) or 0) + 1
            if kind in (NOT_FOUND, REJECTED) or attempts[feed.name] >= (
                self.config.feeds_max_attempts
            ):
                self._activity_done(item, error=text)
        elif kind == FORBIDDEN:
            entry["unavailable_until"] = state.iso(self.now + FORBIDDEN_FOR)
            entry["unavailable_count"] = int(entry.get("unavailable_count") or 0) + 1
        elif kind != TRANSIENT:
            count = int(entry.get("unavailable_count") or 0) + 1
            entry["unavailable_count"] = count
            wait = min(UNAVAILABLE_MAX, UNAVAILABLE_BASE * 2 ** (count - 1))
            entry["unavailable_until"] = state.iso(self.now + wait)
        if not keep_going:
            self.warnings.append(f"Garmin feeds paused for this pass: {item.label}: {text}")
        self.save()
        return keep_going


# Backfill ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Chunk:
    feed: Feed
    start: date
    end: date

    @property
    def key(self) -> str:
        return f"{self.start.isoformat()}/{self.end.isoformat()}"


def history_chunks(feeds: Iterable[Feed], since: date, until: date) -> list[Chunk]:
    """The history requests for ``since``..``until``, feed by feed in registry order."""
    out = []
    for feed in feeds:
        if feed.history is None:
            continue
        start = since
        while start <= until:
            end = min(until, start + timedelta(days=feed.history.chunk_days - 1))
            out.append(Chunk(feed, start, end))
            start = end + timedelta(days=1)
    return out


def complete_history_keys(conn: Conn, config: SyncConfig, chunks: list[Chunk]) -> set[tuple]:
    """Chunks already stored by a fetch made after their last day was final."""
    names = sorted({c.feed.history_name for c in chunks if c.feed.history_name})
    if not names:
        return set()
    rows = conn.execute(
        "SELECT feed, key, fetched_at FROM garmin_payloads WHERE feed = ANY(%s)", (names,)
    ).fetchall()
    fetched = {(r["feed"], r["key"]): r["fetched_at"] for r in rows}
    done = set()
    for c in chunks:
        at = fetched.get((c.feed.history_name, c.key))
        if at is not None and at >= final_time(c.end, config):
            done.add((c.feed.history_name, c.key))
    return done


def store_history(conn: Conn, config: SyncConfig, chunk: Chunk, raw: Any, now: datetime) -> str:
    """Store one history chunk; returns the store outcome or ``too_large``."""
    name = chunk.feed.history_name
    assert name is not None
    payload = registry.strip_identity(raw, config.drop_keys(chunk.feed))
    if store.is_empty_payload(payload):
        return "empty"
    size = payload_size(payload)
    if size > config.feeds_max_bytes:
        log.warning("Garmin feed %s %s: payload of %d bytes not stored", name, chunk.key, size)
        return "too_large"
    return store.upsert_garmin_payload(
        conn, name, chunk.key, payload, day=chunk.start, fetched_at=now
    )


def store_activity_payload(
    conn: Conn, config: SyncConfig, feed: Feed, activity_id: int, raw: Any, now: datetime
) -> str:
    payload = registry.strip_identity(raw, config.drop_keys(feed))
    if store.is_empty_payload(payload):
        return "empty"
    if payload_size(payload) > config.feeds_max_bytes:
        log.warning("Garmin feed %s %s: payload too large, not stored", feed.name, activity_id)
        return "too_large"
    return store.upsert_garmin_payload(
        conn, feed.name, str(activity_id), payload, activity_id=activity_id, fetched_at=now
    )


def activity_feed_work(
    conn: Conn, config: SyncConfig, since: date, until: date
) -> list[tuple[dict[str, Any], list[Feed]]]:
    """Activities of ``since``..``until`` (oldest first) with the enabled activity feeds that
    apply to them and have no stored payload yet."""
    feeds = [f for f in config.feeds if f.scope == "activity"]
    if not feeds:
        return []
    rows = conn.execute(
        "SELECT id, type, sport, avg_hr, avg_power_w, start_utc, local_date FROM activities"
        " WHERE local_date BETWEEN %s AND %s ORDER BY local_date, start_utc NULLS FIRST, id",
        (since, until),
    ).fetchall()
    stored = {
        (r["feed"], int(r["activity_id"]))
        for r in conn.execute(
            "SELECT feed, activity_id FROM garmin_payloads"
            " WHERE activity_id IS NOT NULL AND feed = ANY(%s)",
            ([f.name for f in feeds],),
        ).fetchall()
    }
    out = []
    for row in rows:
        todo = [f for f in activity_feeds_for(feeds, row) if (f.name, int(row["id"])) not in stored]
        if todo:
            out.append((dict(row), todo))
    return out


# Reading ----------------------------------------------------------------------------------------


def _max_time(*values: Any) -> datetime | None:
    times = [t for t in (state.parse_time(v) if isinstance(v, str) else v for v in values) if t]
    return max(times) if times else None


def feeds_report(conn: Conn, config: SyncConfig, *, now: datetime | None = None) -> dict:
    """Every feed: scope, enabled, stored rows, last fetch, last error, unavailable until.

    Reads the database only (works with the agent's role). ``enabled`` is what the sync
    service used in its last pass, or this process's settings before the first pass.
    """
    now = now or state.utc_now()
    st = load_state(conn)
    rows = {
        r["feed"]: r
        for r in conn.execute(
            "SELECT feed, count(*) AS rows, max(fetched_at) AS fetched_at,"
            " max(changed_at) AS changed_at FROM garmin_payloads GROUP BY feed"
        ).fetchall()
    }
    enabled = st.get("enabled")
    source = "sync service" if isinstance(enabled, list) else "settings"
    if not isinstance(enabled, list):
        enabled = [f.name for f in config.feeds]
    out = []
    for feed in registry.FEEDS:
        entry = st["feeds"].get(feed.name) or {}
        row = rows.get(feed.name) or {}
        fetched = entry.get("fetched") or {}
        until = state.parse_time(entry.get("unavailable_until"))
        item: dict[str, Any] = {
            "name": feed.name,
            "method": feed.method,
            "scope": feed.scope,
            "enabled": feed.name in enabled,
            "opt_in": feed.opt_in,
            "refresh_h": feed.refresh_h if feed.scope != "activity" else None,
            "rows": int(row.get("rows") or 0),
            "last_fetch_at": state.iso(_max_time(row.get("fetched_at"), *fetched.values())),
            "last_changed_at": state.iso(row.get("changed_at")),
            "last_error": entry.get("last_error"),
            "last_error_at": entry.get("last_error_at"),
            "unavailable_until": state.iso(until) if until and until > now else None,
            "history": None,
        }
        if feed.history_name:
            hist = rows.get(feed.history_name) or {}
            item["history"] = {
                "name": feed.history_name,
                "method": feed.history.method if feed.history else None,
                "rows": int(hist.get("rows") or 0),
                "last_fetch_at": state.iso(hist.get("fetched_at")),
            }
        out.append(item)
    return {
        "feeds": out,
        "enabled_from": source,
        "pending_activities": len(st["activities"]),
        "updated_at": st.get("updated_at"),
    }


def feeds_text(report: Mapping[str, Any]) -> str:
    lines = [f"{'feed':<27} {'scope':<8} {'on':<3} {'rows':>5}  last fetch            note"]
    for f in report["feeds"]:
        note = ""
        if f.get("opt_in") and not f["enabled"]:
            note = f"opt-in: {f['opt_in']}"
        elif f["unavailable_until"]:
            note = f"unavailable until {f['unavailable_until'][:16]}"
        elif f["last_error"] and (f["last_error_at"] or "") >= (f["last_fetch_at"] or ""):
            note = f"error: {f['last_error'][:60]}"
        if f["history"] and f["history"]["rows"]:
            note = (note + "; " if note else "") + f"{f['history']['rows']} history chunks"
        fetched = (f["last_fetch_at"] or "never")[:19]
        lines.append(
            f"{f['name']:<27} {f['scope']:<8} {'yes' if f['enabled'] else 'no':<3} "
            f"{f['rows']:>5}  {fetched:<21} {note}".rstrip()
        )
    lines.append(
        f"enabled feeds as used by the {report['enabled_from']}; "
        f"{report['pending_activities']} activities waiting for their feeds"
    )
    return "\n".join(lines)


PAYLOAD_COLUMNS = "feed, key, day, activity_id, fetched_at, changed_at, raw"


def get_payload(
    conn: Conn, name: str, *, day: date | None = None, activity_id: int | None = None
) -> dict[str, Any] | None:
    """A stored payload of feed (or history) ``name``: of ``day``, of ``activity_id``, or the
    latest. For ``day`` on a feed with history, the history chunk holding the day is the
    fallback when the day itself is not stored."""
    if activity_id is not None:
        return conn.execute(
            f"SELECT {PAYLOAD_COLUMNS} FROM garmin_payloads WHERE feed = %s AND key = %s",
            (name, str(int(activity_id))),
        ).fetchone()
    if day is not None:
        row = conn.execute(
            f"SELECT {PAYLOAD_COLUMNS} FROM garmin_payloads WHERE feed = %s AND day = %s"
            " ORDER BY fetched_at DESC LIMIT 1",
            (name, day),
        ).fetchone()
        feed = registry.BY_NAME.get(name)
        history = feed.history_name if feed else name if name in registry.HISTORY_FEEDS else None
        if row is None and history:
            row = conn.execute(
                f"SELECT {PAYLOAD_COLUMNS} FROM garmin_payloads"
                " WHERE feed = %s AND day <= %s AND split_part(key, '/', 2) >= %s"
                " ORDER BY day DESC LIMIT 1",
                (history, day, day.isoformat()),
            ).fetchone()
        return row
    return conn.execute(
        "SELECT p.feed, p.key, p.day, p.activity_id, p.fetched_at, p.changed_at, p.raw"
        " FROM garmin_payloads p LEFT JOIN activities a ON a.id = p.activity_id WHERE p.feed = %s"
        " ORDER BY p.day DESC NULLS LAST, a.start_utc DESC NULLS LAST, p.fetched_at DESC"
        " LIMIT 1",
        (name,),
    ).fetchone()


def stored_names(name: str) -> tuple[str, ...]:
    """The ``garmin_payloads.feed`` values of a feed (itself and its history) or of a history
    name alone; ``ValueError`` for an unknown name."""
    if name in registry.HISTORY_FEEDS:
        return (name,)
    feed = registry.get(name)
    return (feed.name, feed.history_name) if feed.history_name else (feed.name,)


def forget(conn: Conn, names: Iterable[str]) -> dict[str, int]:
    """Delete every stored payload of the feeds ``names`` (a feed's history included); returns
    the rows deleted per stored name. Fetching is decided by the settings, not here: a feed
    that is still enabled is fetched again."""
    wanted = [n for name in names for n in stored_names(name)]
    deleted = dict.fromkeys(wanted, 0)
    with conn.transaction():
        rows = conn.execute(
            "DELETE FROM garmin_payloads WHERE feed = ANY(%s) RETURNING feed", (wanted,)
        ).fetchall()
    for row in rows:
        deleted[row["feed"]] += 1
    return deleted


SCRUB_BATCH = 200


def scrub(conn: Conn, config: SyncConfig, *, dry_run: bool = False) -> dict[str, Any]:
    """Apply the current identity rules (:func:`thresy.garmin.feeds.strip_identity` with the
    feed's drop keys, as the sync applies them before storing) to every stored payload.

    Payloads stored by an older version can still hold what newer rules remove (account and
    device ids since 0.3.0). A payload that changes is rewritten in place; ``fetched_at`` and
    ``changed_at`` stay as they are, because Garmin's data did not change. A payload that
    would be empty afterwards is deleted, as the sync would not have stored it. Idempotent:
    a second run changes nothing. ``dry_run`` only counts. Reads in batches by primary key, so
    a large table never sits in memory at once.

    Returns ``{"examined", "changed", "deleted", "by_feed": {feed: changed or deleted}}``.
    """
    examined = changed = deleted = 0
    by_feed: dict[str, int] = {}
    last: tuple[str, str] = ("", "")
    while True:
        rows = conn.execute(
            "SELECT feed, key, raw FROM garmin_payloads WHERE (feed, key) > (%s, %s)"
            " ORDER BY feed, key LIMIT %s",
            (*last, SCRUB_BATCH),
        ).fetchall()
        if not rows:
            break
        with conn.transaction():
            for row in rows:
                examined += 1
                feed = registry.BY_NAME.get(row["feed"]) or registry.HISTORY_FEEDS.get(row["feed"])
                drop = config.drop_keys(feed) if feed else registry.IDENTITY_KEYS
                clean = registry.strip_identity(row["raw"], drop)
                if clean == row["raw"]:
                    continue
                by_feed[row["feed"]] = by_feed.get(row["feed"], 0) + 1
                if store.is_empty_payload(clean):
                    deleted += 1
                    if not dry_run:
                        conn.execute(
                            "DELETE FROM garmin_payloads WHERE feed = %s AND key = %s",
                            (row["feed"], row["key"]),
                        )
                    continue
                changed += 1
                if not dry_run:
                    conn.execute(
                        "UPDATE garmin_payloads SET raw = %s WHERE feed = %s AND key = %s",
                        (store.to_jsonb(clean), row["feed"], row["key"]),
                    )
        last = (rows[-1]["feed"], rows[-1]["key"])
    return {
        "examined": examined,
        "changed": changed,
        "deleted": deleted,
        "by_feed": dict(sorted(by_feed.items())),
        "dry_run": dry_run,
    }


def scrub_text(report: Mapping[str, Any]) -> str:
    verb = "would change" if report["dry_run"] else "changed"
    gone = "would delete" if report["dry_run"] else "deleted"
    lines = [f"{name}: {n}" for name, n in report["by_feed"].items()]
    lines.append(
        f"{report['examined']} stored payloads examined: {verb} {report['changed']},"
        f" {gone} {report['deleted']} (empty without their identity fields)"
    )
    return "\n".join(lines)


def history_cost(feeds: Iterable[Feed], since: date, until: date) -> int:
    """Requests a backfill of ``since``..``until`` makes for the feeds' history."""
    days = (until - since).days + 1
    if days <= 0:
        return 0
    return sum(
        math.ceil(days / f.history.chunk_days) * f.requests for f in feeds if f.history is not None
    )
