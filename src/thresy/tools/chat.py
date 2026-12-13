"""``coach chat search``: find what was said in the chat log (the ``messages`` table).

Read-only: the search runs on the read-only connection (``COACH_DATABASE_URL_RO``, role
``coach_ro``) like ``coach sql``. Every search term must occur somewhere in a message's text,
case-insensitively; a term with spaces (a quoted phrase) must occur as written. Both directions
are searched unless one is chosen (``in`` = from the athlete, ``out`` = from the coach or the
bridge). Hits are newest first, each with its local time (``COACH_TZ``), direction, kind and a
short snippet around the first match; the JSON output also carries the whole text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import psycopg

SNIPPET_CONTEXT = 70
"""Characters of context kept on either side of the match in a snippet."""
MAX_TERMS = 10
DIRECTIONS = ("in", "out")


@dataclass
class Hit:
    id: int
    ts: datetime
    local: datetime
    """``ts`` in the athlete's time zone, without the offset."""
    direction: str
    kind: str
    snippet: str
    text: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "ts": self.ts.isoformat(),
            "local": self.local.isoformat(timespec="seconds"),
            "direction": self.direction,
            "kind": self.kind,
            "snippet": self.snippet,
            "text": self.text,
        }


@dataclass
class SearchResult:
    terms: list[str]
    days: int | None
    since: date | None
    direction: str | None
    limit: int
    zone: str
    hits: list[Hit] = field(default_factory=list)
    truncated: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "terms": self.terms,
            "days": self.days,
            "since": self.since.isoformat() if self.since else None,
            "direction": self.direction,
            "time_zone": self.zone,
            "count": len(self.hits),
            "truncated": self.truncated,
            "hits": [h.as_dict() for h in self.hits],
        }

    def text(self) -> str:
        quoted = " and ".join(f'"{t}"' for t in self.terms)
        where = f"since {self.since.isoformat()}" if self.since else "in the whole chat log"
        who = {"in": " from the athlete", "out": " from the coach"}.get(self.direction or "", "")
        if not self.hits:
            return f"no messages{who} containing {quoted} {where}"
        n = len(self.hits)
        lines = [
            f"{n} message{'' if n == 1 else 's'}{who} containing {quoted} {where}, newest first"
            f" (times {self.zone}):"
        ]
        for h in self.hits:
            sender = "athlete" if h.direction == "in" else "coach"
            kind = "" if h.kind == "text" else f" [{h.kind}]"
            lines.append(f"{h.local:%Y-%m-%d %H:%M} {sender}{kind}: {h.snippet}")
        if self.truncated:
            lines.append(
                f"(only the newest {n} shown; there are more: add a word, --days or --direction,"
                " or raise --limit)"
            )
        return "\n".join(lines)


def clean_terms(terms: list[str]) -> list[str]:
    """The search terms with surrounding and repeated whitespace removed; empty ones dropped."""
    out = [" ".join(t.split()) for t in terms]
    out = [t for t in out if t]
    if not out:
        raise ValueError("give at least one word to search for")
    if len(out) > MAX_TERMS:
        raise ValueError(f"at most {MAX_TERMS} search terms")
    return out


def like_pattern(term: str) -> str:
    """An ILIKE pattern that matches ``term`` anywhere, with ``%``, ``_`` and ``\\`` literal."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def snippet(text: str, term: str, context: int = SNIPPET_CONTEXT) -> str:
    """One line from ``text`` around the first occurrence of ``term``: about ``context``
    characters on either side, cut at word boundaries, ``…`` where something was left out."""
    flat = " ".join(text.split())
    match = re.search(re.escape(term), flat, flags=re.IGNORECASE)
    lo, hi = (match.start(), match.end()) if match else (0, 0)
    start, end = max(0, lo - context), min(len(flat), hi + context)
    if start > 0:
        space = flat.find(" ", start, lo)
        start = space + 1 if space != -1 else start
    if end < len(flat):
        space = flat.rfind(" ", hi, end)
        end = space if space != -1 else end
    return ("…" if start > 0 else "") + flat[start:end] + ("…" if end < len(flat) else "")


def search(
    conn: psycopg.Connection[Any],
    terms: list[str],
    *,
    zone: ZoneInfo,
    days: int | None = None,
    direction: str | None = None,
    limit: int = 20,
    now: datetime | None = None,
) -> SearchResult:
    """Messages whose text contains every term, newest first (at most ``limit``).

    ``days`` keeps the last N local days, today included."""
    terms = clean_terms(terms)
    if direction is not None and direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {', '.join(DIRECTIONS)}")
    if days is not None and days < 1:
        raise ValueError("--days must be at least 1")
    now = now or datetime.now(UTC)
    since = now.astimezone(zone).date() - timedelta(days=days - 1) if days else None
    where = ["text ILIKE %s"] * len(terms)
    params: list[Any] = [like_pattern(t) for t in terms]
    if since is not None:
        where.append("ts >= %s")
        params.append(datetime.combine(since, time(0), tzinfo=zone))
    if direction is not None:
        where.append("direction = %s")
        params.append(direction)
    params.append(limit + 1)
    rows = conn.execute(
        "SELECT id, ts, direction, kind, text FROM messages WHERE "
        + " AND ".join(where)
        + " ORDER BY ts DESC, id DESC LIMIT %s",
        params,
    ).fetchall()
    result = SearchResult(
        terms=terms,
        days=days,
        since=since,
        direction=direction,
        limit=limit,
        zone=zone.key,
        truncated=len(rows) > limit,
    )
    for row in rows[:limit]:
        ts = row["ts"]
        result.hits.append(
            Hit(
                id=row["id"],
                ts=ts,
                local=ts.astimezone(zone).replace(tzinfo=None),
                direction=row["direction"],
                kind=row["kind"],
                snippet=snippet(row["text"], terms[0]),
                text=row["text"],
            )
        )
    return result
