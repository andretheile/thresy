"""What the athlete logs about an evening: the coach's own log (``lifestyle_log``) merged with
Garmin's lifestyle logging.

Read only when the athlete has opted in (``COACH_LIFESTYLE_TRACKING``); the commands check that.
Definitions: docs/analysis/recovery.md (``lifestyle``).

* **The date of an entry** is the local date of the evening it describes: an entry dated
  2030-03-03 belongs to the night with wake date 2030-03-04 (:func:`wake_date_of`). A Garmin
  entry of a calendar date is taken as the evening of that date.
* **Kinds** (:data:`KINDS`): ``alcohol`` (``amount`` = standard drinks), ``late_meal``,
  ``heavy_meal``, ``caffeine_late`` (``amount`` = servings), ``stress``, ``travel``,
  ``short_night_planned`` (a short night by choice, e.g. an early flight) and ``other`` (a note
  says what). Only ``alcohol`` and ``caffeine_late`` take an amount.
* **Merging** (:func:`evenings`): Garmin's behaviours that match a kind
  (:data:`GARMIN_KINDS`) and were logged ``YES`` become entries with ``source: garmin``; a
  manual entry of the same kind on the same date replaces the Garmin one (the athlete said it
  to the coach, often with an amount or a time). Garmin's other behaviours logged ``YES`` are
  kept apart (``garmin_other``): they are listed, not counted as a kind.

Standard library only.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

# Constants --------------------------------------------------------------------------------------

KINDS: tuple[str, ...] = (
    "alcohol",
    "late_meal",
    "heavy_meal",
    "caffeine_late",
    "stress",
    "travel",
    "short_night_planned",
    "other",
)
"""``lifestyle_log.kind``, in the order they are listed."""
KIND_TEXT: dict[str, str] = {
    "alcohol": "alcohol",
    "late_meal": "a late meal",
    "heavy_meal": "a heavy meal",
    "caffeine_late": "late caffeine",
    "stress": "stress",
    "travel": "travel",
    "short_night_planned": "a short night by choice",
    "other": "other",
}
"""How the text names a kind."""
AMOUNT_UNITS: dict[str, str] = {"alcohol": "standard drinks", "caffeine_late": "servings"}
"""The kinds that take an amount, and its unit. A standard drink is about 10 g of alcohol in
most of Europe and Australia, 14 g in the USA: the athlete's own count is stored as told."""
AMOUNT_MAX: dict[str, float] = {"alcohol": 30, "caffeine_late": 20}
"""Amounts above these are refused as typing mistakes."""
OFF_NOTE = "lifestyle tracking is off (COACH_LIFESTYLE_TRACKING): nothing is read or stored"

GARMIN_KINDS: dict[int, str] = {
    1: "alcohol",
    42: "caffeine_late",
    6: "late_meal",
    5: "heavy_meal",
    41: "travel",
}
"""Garmin's built-in behaviours (``behaviourId``) that match a kind: Alcohol, Late Caffeine,
Late Meals, Heavy Meals, Traveling/Vacation. The ids are those of a real payload (python-
garminconnect and garmin-grafana issue #165); names can be localised, so the id decides."""
GARMIN_NAMES: dict[str, str] = {
    "alcohol": "alcohol",
    "late caffeine": "caffeine_late",
    "late meals": "late_meal",
    "heavy meals": "heavy_meal",
    "traveling/vacation": "travel",
}
"""The English names of :data:`GARMIN_KINDS`, used when a payload carries no id."""
GARMIN_SHOWN_CATEGORIES: tuple[str, ...] = ("LIFE_STATUS", "SLEEP_RELATED", "CUSTOM_SLEEP_RELATED")
"""Garmin's other behaviours logged ``YES`` are named in the text of a night's context only from
these categories (illness, an infant at home, screens before bed, ...); healthy meals,
stretching or sunlight are not what anyone looks for after a poor night. JSON has them all."""


class LifestyleError(ValueError):
    """A request that cannot be carried out; the message says what to do instead."""


def wake_date_of(evening: date) -> date:
    """The wake date of the night after ``evening``."""
    return evening + timedelta(days=1)


def evening_of(wake_date: date) -> date:
    """The evening before the night with wake date ``wake_date``."""
    return wake_date - timedelta(days=1)


# Garmin payloads --------------------------------------------------------------------------------


@dataclass(frozen=True)
class GarminBehaviour:
    """One behaviour of a Garmin daily log (:func:`parse_garmin`)."""

    behaviour_id: int | None
    name: str | None
    category: str | None
    logged: bool | None
    """True for ``logStatus`` YES, False for NO, None when the day was not logged."""
    amount: float | None = None
    """The sum of the ``details`` amounts (drinks, servings), when logged YES with amounts."""
    sub_types: tuple[str, ...] = ()
    sleep_related: bool | None = None

    @property
    def kind(self) -> str | None:
        """The matching kind of :data:`KINDS`, or None."""
        if self.behaviour_id is not None and self.behaviour_id in GARMIN_KINDS:
            return GARMIN_KINDS[self.behaviour_id]
        if self.behaviour_id is None and self.name:
            return GARMIN_NAMES.get(self.name.strip().lower())
        return None

    def as_dict(self) -> dict[str, Any]:
        return {
            "behaviour_id": self.behaviour_id,
            "name": self.name,
            "category": self.category,
            "amount": self.amount,
            "sub_types": list(self.sub_types),
        }


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def parse_garmin(raw: Any) -> list[GarminBehaviour]:
    """Every behaviour of a stored ``lifestyle_logging`` payload (``get_lifestyle_logging_data``,
    ``/lifestylelogging-service/dailyLog/{date}``); the only place that knows its shape. Missing
    keys, nulls and unexpected types give empty fields, never an error::

        {"calendarDate": "YYYY-MM-DD",
         "dailyLogsReport": [{"behaviourId": 1, "name": "Alcohol", "category": "LIFESTYLE",
                              "measurementType": "QUANTITY" | "NONE",
                              "calendarDate": "YYYY-MM-DD", "logStatus": "YES" | "NO",
                              "details": [{"subTypeId": 1, "subTypeName": "COFFEE",
                                           "amount": 2}],
                              "sleepRelated": false}, ...] | null,
         "completionStats": [{"calendarDate": ..., "totalTracking": int,
                              "completedTracking": int}, ...]}

    Only the behaviours the athlete tracks are listed; ``logStatus`` is missing for one not
    logged that day. Counted behaviours (alcohol, caffeine) carry ``details`` with an amount
    per sub-type (sub-type names seen: ``COFFEE``); the amounts are added up. Only amounts of a
    behaviour logged ``YES`` count: an untouched one may list its sub-types without amounts.
    No entry has a time of day. A day with nothing logged has ``dailyLogsReport`` null or
    empty. A bare list of entries is read too.
    """
    items = raw.get("dailyLogsReport") if isinstance(raw, Mapping) else raw
    out: list[GarminBehaviour] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, Mapping):
            continue
        status = item.get("logStatus")
        logged = True if status == "YES" else False if status == "NO" else None
        amounts: list[float] = []
        subs: list[str] = []
        details = item.get("details")
        for d in details if isinstance(details, list) else []:
            if not isinstance(d, Mapping):
                continue
            amount = _number(d.get("amount"))
            if amount is not None and amount > 0:
                amounts.append(amount)
                if (name := _text(d.get("subTypeName"))) is not None:
                    subs.append(name)
        ident = item.get("behaviourId")
        sleep = item.get("sleepRelated")
        out.append(
            GarminBehaviour(
                behaviour_id=ident if isinstance(ident, int) and not isinstance(ident, bool)
                else None,
                name=_text(item.get("name")),
                category=_text(item.get("category")),
                logged=logged,
                amount=sum(amounts) if logged and amounts else None,
                sub_types=tuple(dict.fromkeys(subs)) if logged else (),
                sleep_related=sleep if isinstance(sleep, bool) else None,
            )
        )  # fmt: skip
    return out


# Entries ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """One entry of an evening: a row of ``lifestyle_log`` or a Garmin behaviour of a kind."""

    day: date
    kind: str
    source: str
    """``manual`` (``lifestyle_log``) or ``garmin``."""
    id: int | None = None
    amount: float | None = None
    at: time | None = None
    note: str | None = None
    created_at: datetime | None = None

    @property
    def unit(self) -> str | None:
        return AMOUNT_UNITS.get(self.kind) if self.amount is not None else None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "date": self.day,
            "wake_date": wake_date_of(self.day),
            "kind": self.kind,
            "amount": self.amount,
            "unit": self.unit,
            "time_local": self.at.strftime("%H:%M") if self.at else None,
            "note": self.note,
            "source": self.source,
            "created_at": self.created_at,
        }

    def text(self) -> str:
        """``alcohol (3 standard drinks, 22:00)``, ``other: a noisy party``."""
        parts = []
        if self.amount is not None:
            amount = f"{self.amount:g}"
            unit = self.unit or ""
            if amount == "1" and unit.endswith("s"):
                unit = unit[:-1]
            parts.append(f"{amount} {unit}".strip())
        if self.at is not None:
            parts.append(self.at.strftime("%H:%M"))
        if self.source == "garmin":
            parts.append("in Garmin")
        head = self.kind if self.kind != "other" else f"other: {self.note or '-'}"
        if self.note and self.kind != "other":
            parts.append(self.note)
        return head + (f" ({', '.join(parts)})" if parts else "")


@dataclass
class Evening:
    """What is logged for one evening: the merged entries and Garmin's other behaviours."""

    day: date
    entries: list[Entry] = field(default_factory=list)
    garmin_other: list[GarminBehaviour] = field(default_factory=list)

    @property
    def kinds(self) -> list[str]:
        return list(dict.fromkeys(e.kind for e in self.entries))

    def as_dict(self) -> dict[str, Any]:
        return {
            "date": self.day,
            "wake_date": wake_date_of(self.day),
            "entries": [e.as_dict() for e in self.entries],
            "garmin_other": [b.as_dict() for b in self.garmin_other],
        }


LOG_COLUMNS = "id, date, kind, amount, time, note, created_at"
LOG_SQL = f"""
SELECT {LOG_COLUMNS} FROM lifestyle_log
WHERE date BETWEEN %(start)s AND %(end)s ORDER BY date, time NULLS LAST, id
"""
GARMIN_SQL = """
SELECT day, raw FROM garmin_payloads
WHERE feed = 'lifestyle_logging' AND day BETWEEN %(start)s AND %(end)s
ORDER BY day
"""


def _entry(row: Mapping[str, Any]) -> Entry:
    amount = row["amount"]
    return Entry(
        day=row["date"],
        kind=row["kind"],
        source="manual",
        id=row["id"],
        amount=float(amount) if amount is not None else None,
        at=row["time"],
        note=row["note"],
        created_at=row["created_at"],
    )


def read_log(conn: Any, start: date, end: date) -> list[Entry]:
    """The rows of ``lifestyle_log`` dated ``start`` to ``end``."""
    return [_entry(r) for r in conn.execute(LOG_SQL, {"start": start, "end": end}).fetchall()]


def merge(
    log: Iterable[Entry], garmin: Mapping[date, list[GarminBehaviour]]
) -> dict[date, Evening]:
    """The evenings with something logged, by date (see the module docstring)."""
    out: dict[date, Evening] = {}
    for entry in log:
        out.setdefault(entry.day, Evening(entry.day)).entries.append(entry)
    for day, behaviours in sorted(garmin.items()):
        evening = out.setdefault(day, Evening(day))
        manual = {e.kind for e in evening.entries if e.source == "manual"}
        for b in behaviours:
            if not b.logged:
                continue
            kind = b.kind
            if kind is None:
                evening.garmin_other.append(b)
            elif kind not in manual:
                evening.entries.append(
                    Entry(day=day, kind=kind, source="garmin", amount=b.amount, note=None)
                )
    for evening in out.values():
        evening.entries.sort(key=lambda e: (KINDS.index(e.kind), e.source != "manual"))
    return {d: e for d, e in sorted(out.items()) if e.entries or e.garmin_other}


def evenings(conn: Any, start: date, end: date) -> dict[date, Evening]:
    """The evenings ``start`` to ``end`` (local dates) with something logged, from both
    sources."""
    garmin = {
        r["day"]: parse_garmin(r["raw"])
        for r in conn.execute(GARMIN_SQL, {"start": start, "end": end}).fetchall()
    }
    return merge(read_log(conn, start, end), garmin)


# The log ----------------------------------------------------------------------------------------


def check_kind(kind: str) -> str:
    value = kind.strip().lower().replace("-", "_")
    if value not in KINDS:
        raise LifestyleError(f"unknown kind {kind!r}; use one of {', '.join(KINDS)}")
    return value


def check_amount(kind: str, amount: float | None) -> float | None:
    if amount is None:
        return None
    if kind not in AMOUNT_UNITS:
        takes = " and ".join(f"{k} ({u})" for k, u in AMOUNT_UNITS.items())
        raise LifestyleError(f"{kind} takes no amount; only {takes} do")
    if not math.isfinite(amount) or amount <= 0:
        raise LifestyleError("the amount must be a positive number")
    if amount > AMOUNT_MAX[kind]:
        raise LifestyleError(
            f"{amount:g} {AMOUNT_UNITS[kind]} looks like a mistake (at most {AMOUNT_MAX[kind]:g})"
        )
    return float(amount)


def check_time(text: str | None) -> time | None:
    """``HH:MM`` (24 hours) or None."""
    if text is None:
        return None
    try:
        value = time.fromisoformat(text.strip())
    except ValueError:
        raise LifestyleError(f"not a time of day: {text!r} (use HH:MM, e.g. 21:30)") from None
    return value.replace(second=0, microsecond=0)


def check_note(kind: str, note: str | None) -> str | None:
    note = " ".join(note.split()) if note else None
    if kind == "other" and not note:
        raise LifestyleError("kind other needs a --note saying what it was")
    return note


def add(
    conn: Any,
    day: date,
    kind: str,
    *,
    amount: float | None = None,
    at: time | None = None,
    note: str | None = None,
) -> tuple[Entry, bool]:
    """Log an entry. The same date and kind again (for ``other``: with the same note) returns
    the stored one (``False``: nothing new); delete it first to change it."""
    kind = check_kind(kind)
    amount = check_amount(kind, amount)
    note = check_note(kind, note)
    found = conn.execute(
        f"SELECT {LOG_COLUMNS} FROM lifestyle_log WHERE date = %s AND kind = %s"
        " AND (kind <> 'other' OR note = %s) ORDER BY id LIMIT 1",
        (day, kind, note),
    ).fetchone()
    if found is not None:
        return _entry(found), False
    row = conn.execute(
        "INSERT INTO lifestyle_log (date, kind, amount, time, note) VALUES (%s, %s, %s, %s, %s)"
        f" RETURNING {LOG_COLUMNS}",
        (day, kind, amount, at, note),
    ).fetchone()
    return _entry(row), True


def delete(conn: Any, entry_id: int) -> Entry:
    row = conn.execute(
        f"DELETE FROM lifestyle_log WHERE id = %s RETURNING {LOG_COLUMNS}", (entry_id,)
    ).fetchone()
    if row is None:
        raise LifestyleError(
            f"no lifestyle log entry #{entry_id}; coach athlete log show lists them"
        )
    return _entry(row)
