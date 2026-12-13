"""Re-read stored FIT files: rewrite records, laps and lengths of activities already stored.

When the parser learns something new (ride cadence, swim lengths), history gains it without a
new download: :func:`reparse_fit` reads each matching activity's original file from
``COACH_DATA_DIR`` (``activities.fit_path``) and replaces its ``activity_records``,
``activity_laps`` and ``activity_lengths`` in one transaction per activity. It never contacts
Garmin and needs only the core dependencies. Run it with the read/write role (``coach_app``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import psycopg

from thresy import sports, store
from thresy.fit import FitError, parse_fit

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Item:
    """The outcome for one activity."""

    activity_id: int
    sport: str
    fit_path: str
    ok: bool
    records: int = 0
    laps: int = 0
    lengths: int = 0
    error: str | None = None


@dataclass
class Summary:
    matched: int = 0  # activities with a fit_path that match the filters
    reparsed: int = 0
    failed: int = 0
    records: int = 0
    laps: int = 0
    lengths: int = 0
    failures: list[dict[str, Any]] = field(default_factory=list)  # {activity_id, fit_path, error}

    def add(self, item: Item) -> None:
        if item.ok:
            self.reparsed += 1
            self.records += item.records
            self.laps += item.laps
            self.lengths += item.lengths
        else:
            self.failed += 1
            self.failures.append(
                {"activity_id": item.activity_id, "fit_path": item.fit_path, "error": item.error}
            )


def parse_sports(text: str | None) -> list[str] | None:
    """``"ride,swim"`` -> ``["ride", "swim"]``; ``None`` or empty means every sport.

    Raises ``ValueError`` for a name that is not a sport family.
    """
    if not text:
        return None
    names = [part.strip().lower() for part in text.split(",") if part.strip()]
    unknown = [n for n in names if n not in sports.SPORTS]
    if unknown:
        raise ValueError(
            f"unknown sport {', '.join(unknown)}; choose from {', '.join(sports.SPORTS)}"
        )
    return names or None


def select_activities(
    conn: store.Conn,
    *,
    sport_filter: Iterable[str] | None = None,
    since: date | None = None,
    limit: int | None = None,
) -> list[tuple[int, str, str]]:
    """(id, sport, fit_path) of the activities with a stored FIT file, oldest first."""
    where = ["fit_path IS NOT NULL"]
    params: dict[str, Any] = {}
    if sport_filter is not None:
        where.append("sport = ANY(%(sports)s)")
        params["sports"] = list(sport_filter)
    if since is not None:
        where.append("local_date >= %(since)s")
        params["since"] = since
    sql = (
        f"SELECT id, sport, fit_path FROM activities WHERE {' AND '.join(where)}"
        " ORDER BY start_utc NULLS LAST, local_date, id"
    )
    if limit is not None:
        sql += " LIMIT %(limit)s"
        params["limit"] = limit
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    return [_as_tuple(row) for row in rows]


def _as_tuple(row: Any) -> tuple[int, str, str]:
    if isinstance(row, dict):
        return int(row["id"]), str(row["sport"]), str(row["fit_path"])
    return int(row[0]), str(row[1]), str(row[2])


def resolve(data_dir: Path, fit_path: str) -> Path:
    """The file of ``fit_path`` under ``data_dir``; ``ValueError`` if it points outside it."""
    base = data_dir.resolve()
    path = (base / fit_path).resolve()
    if not path.is_relative_to(base):
        raise ValueError(f"fit_path points outside the data directory: {fit_path}")
    return path


def reparse_one(
    conn: store.Conn, data_dir: Path, activity_id: int, sport: str, fit_path: str
) -> Item:
    """Parse one stored FIT file and replace the activity's records, laps and lengths."""
    try:
        path = resolve(data_dir, fit_path)
        if not path.is_file():
            raise FileNotFoundError(f"file not found: {fit_path}")
        data = parse_fit(path)
        n = store.replace_activity_records(
            conn, activity_id, data.records, data.laps, lengths=data.lengths
        )
    except (FitError, OSError, ValueError, LookupError, psycopg.DataError) as exc:
        # One activity's problem (its transaction is rolled back); other database errors
        # (no connection, no right to write) stop the whole run.
        log.info("reparse of activity %s failed: %s", activity_id, exc)
        return Item(activity_id, sport, fit_path, ok=False, error=str(exc))
    return Item(
        activity_id, sport, fit_path, ok=True, records=n, laps=len(data.laps),
        lengths=len(data.lengths),
    )  # fmt: skip


def reparse_fit(
    conn: store.Conn,
    data_dir: Path,
    *,
    sport_filter: Iterable[str] | None = None,
    since: date | None = None,
    limit: int | None = None,
    progress: Callable[[int, int, Item], None] | None = None,
) -> Summary:
    """Re-read the stored FIT files of the matching activities (see the module docstring).

    ``progress(done, total, item)`` is called after each activity. A file that is missing or
    cannot be parsed is counted as a failure and leaves that activity's rows as they were.
    """
    selected = select_activities(conn, sport_filter=sport_filter, since=since, limit=limit)
    summary = Summary(matched=len(selected))
    for done, (activity_id, sport, fit_path) in enumerate(selected, start=1):
        item = reparse_one(conn, data_dir, activity_id, sport, fit_path)
        summary.add(item)
        if progress is not None:
            progress(done, len(selected), item)
    return summary
