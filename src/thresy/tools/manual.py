"""``coach manual``: sessions the watch did not record, as the athlete tells the coach.

Bouldering, gym strength, yoga, a ride without the watch: the athlete says "90 min bouldering,
quite hard" in chat, and the coach stores it in ``manual_sessions`` with its own database role
(``coach_agent`` may INSERT, UPDATE and DELETE it). The load group counts the time of these
sessions, and their distance when given (:mod:`thresy.analysis.load_common`); a session rated
RPE :data:`thresy.analysis.hard.HARD_RPE` or more is a hard session
(:mod:`thresy.analysis.hard`), and a planned workout of the same sport can be fulfilled by one
(``coach plan done --manual ID``, or matched like an activity).

A row: ``date`` (the athlete's local date), ``start_time`` (local, optional), ``sport`` (a
family of :mod:`thresy.sports`), ``kind`` (free text such as bouldering, gym, yoga),
``duration_s``, ``distance_m`` (optional), ``rpe`` (session RPE on Foster's CR-10 scale, 1 to
10, optional; Foster et al. 2001), ``note``. Its session RPE load is RPE x minutes
(:func:`thresy.analysis.hard.srpe_load`), reported on its own and never added to Garmin's
training load.

Validation lives here, so that the command exits with code 2 before it touches the database;
the table has the same constraints.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta
from typing import Any

from thresy.analysis import fmt
from thresy.analysis.hard import HARD_RPE, rpe_hard, srpe_load
from thresy.sports import OTHER, SPORTS, STRENGTH, TYPE_SPORTS, sport_of
from thresy.tools.dates import WEEKDAYS, parse_day, short

MAX_DURATION_S = 24 * 3600
"""A longer session is refused as a typing mistake."""
MAX_KIND_LENGTH = 60
"""``--kind`` is a label; longer text belongs in ``--note``."""
RPE_RANGE = (1, 10)
"""Session RPE on Foster's CR-10 scale: 1 very, very easy, 5 hard, 7 very hard, 10 maximal."""
COLUMNS = "id, date, start_time, sport, kind, duration_s, distance_m, rpe, note, created_at"
WORD_SPORTS = {"gym": STRENGTH, "weights": STRENGTH, "lifting": STRENGTH}
"""Words athletes use that name no Garmin type, for the hint of an unknown sport."""

DURATION_HELP = "90min, 1:30 (hours:minutes), 1h30, 1.5h, or a number of minutes such as 45"
LOG_DAY_HELP = (
    "YYYY-MM-DD, today, yesterday, or a weekday such as mon (the last one, today included)"
)


class ManualError(ValueError):
    """The request cannot be carried out; the message says what to do instead."""


# Validation -------------------------------------------------------------------------------------


def check_sport(text: str) -> str:
    """A sport family; a Garmin type key such as ``bouldering`` gets a hint at its family."""
    value = text.strip().lower()
    if value in SPORTS:
        return value
    hint = ""
    key = value.replace(" ", "_")
    family = TYPE_SPORTS.get(key) or WORD_SPORTS.get(key)
    if family is None and key and sport_of(key) != OTHER:
        family = sport_of(key)
    if family is not None:
        hint = f" ({value} is {family}: give {family} and --kind {value})"
    raise ManualError(f"unknown sport {text!r}{hint}; use one of {', '.join(SPORTS)}")


_NUMBER = r"(\d+(?:[.,]\d+)?)"
_MINUTES = re.compile(rf"^{_NUMBER}(?:m|min|mins|minute|minutes)?$")
_HOURS = re.compile(rf"^{_NUMBER}(?:h|hr|hrs|hour|hours)$")
_HOURS_MINUTES = re.compile(r"^(\d+)h(\d{1,2})(?:m|min|mins)?$")
_CLOCK = re.compile(r"^(\d{1,2}):([0-5]\d)(?::([0-5]\d))?$")


def parse_duration(text: str) -> int:
    """Seconds from :data:`DURATION_HELP`: ``90min``, ``90``, ``1:30`` (hours and minutes;
    ``1:30:15`` with seconds), ``1h30``, ``1.5h``. A bare number is minutes."""
    value = text.strip().lower().replace(" ", "")
    seconds: float | None = None
    if match := _CLOCK.match(value):
        hours, minutes, secs = match.groups()
        seconds = int(hours) * 3600 + int(minutes) * 60 + int(secs or 0)
    elif match := _HOURS_MINUTES.match(value):
        if int(match[2]) >= 60:
            raise ManualError(f"not a duration: {text!r} (use {DURATION_HELP})")
        seconds = int(match[1]) * 3600 + int(match[2]) * 60
    elif match := _HOURS.match(value):
        seconds = float(match[1].replace(",", ".")) * 3600
    elif match := _MINUTES.match(value):
        seconds = float(match[1].replace(",", ".")) * 60
    if seconds is None:
        raise ManualError(f"not a duration: {text!r} (use {DURATION_HELP})")
    total = round(seconds)
    if total <= 0:
        raise ManualError(f"the duration must be positive: {text!r}")
    if total > MAX_DURATION_S:
        raise ManualError(f"{text!r} is more than 24 hours: log each day's session on its own")
    return total


def check_rpe(value: Any) -> int | None:
    """A whole number from 1 to 10, or None."""
    if value is None:
        return None
    text = str(value).strip()
    try:
        rpe = int(text)
    except ValueError:
        raise ManualError(
            f"--rpe takes a whole number from 1 to 10 (session RPE), not {text!r}"
        ) from None
    low, high = RPE_RANGE
    if not low <= rpe <= high:
        raise ManualError(f"--rpe must be from {low} to {high} (session RPE), not {rpe}")
    return rpe


def parse_time(text: str | None) -> time | None:
    """``HH:MM`` local time of day, or None."""
    if text is None:
        return None
    value = text.strip()
    match = re.match(r"^(\d{1,2})[:.](\d{2})$", value)
    if match and int(match[1]) < 24 and int(match[2]) < 60:
        return time(int(match[1]), int(match[2]))
    raise ManualError(f"--time takes the local time of day as HH:MM, not {text!r}")


def parse_distance(text: str | None) -> float | None:
    """Metres from ``12``, ``12km``, ``800m``, ``5k`` (a bare number up to 100 is km), or
    None."""
    if text is None:
        return None
    from thresy.analysis.errors import AnalysisError
    from thresy.analysis.shared import parse_distance as distance

    try:
        return distance(text)
    except AnalysisError as exc:
        raise ManualError(str(exc).replace("400, 3k, ", "")) from None


def check_kind(text: str | None) -> str | None:
    """A short label in lower case (spaces collapsed), or None for empty text."""
    if text is None:
        return None
    value = " ".join(text.split()).lower()
    if not value:
        return None
    if len(value) > MAX_KIND_LENGTH:
        raise ManualError(
            f"--kind is a short label (at most {MAX_KIND_LENGTH} characters); put the rest in"
            " --note"
        )
    return value


def check_note(text: str | None) -> str | None:
    if text is None:
        return None
    value = text.strip()
    return value or None


def parse_log_day(text: str, today: date) -> date:
    """A day to log: like :func:`thresy.tools.dates.parse_day`, but a weekday is the last such
    day (today included), since a session that is logged has happened. A future day is
    refused."""
    value = text.strip().lower()
    if value in WEEKDAYS:
        day = today - timedelta(days=(today.weekday() - WEEKDAYS[value]) % 7)
    else:
        try:
            day = parse_day(value, today)
        except ValueError:
            raise ManualError(f"not a date: {text!r} (use {LOG_DAY_HELP})") from None
    if day > today:
        raise ManualError(
            f"{day} lies in the future: log sessions that happened (plan the others with"
            " coach plan add)"
        )
    return day


# Rows ---------------------------------------------------------------------------------------------


def session_dict(row: Mapping[str, Any], workouts: Sequence[int] = ()) -> dict[str, Any]:
    """A row of :data:`COLUMNS` as the JSON object of every command; ``workouts`` are the
    planned workouts linked to it."""
    start: time | None = row["start_time"]
    duration = int(row["duration_s"])
    rpe = row["rpe"]
    return {
        "id": row["id"],
        "date": row["date"],
        "start_time": start.strftime("%H:%M") if start else None,
        "start_local": datetime.combine(row["date"], start) if start else None,
        "sport": row["sport"],
        "kind": row["kind"],
        "duration_s": duration,
        "distance_m": row["distance_m"],
        "rpe": rpe,
        "srpe_load": srpe_load(rpe, duration),
        "hard": rpe_hard(rpe),
        "note": row["note"],
        "created_at": row["created_at"],
        "workout_ids": list(workouts),
    }


def _links(conn: Any, ids: Sequence[int]) -> dict[int, list[int]]:
    if not ids:
        return {}
    rows = conn.execute(
        "SELECT id, manual_id FROM planned_workouts WHERE manual_id = ANY(%s) ORDER BY id",
        (list(ids),),
    ).fetchall()
    out: dict[int, list[int]] = {}
    for r in rows:
        out.setdefault(r["manual_id"], []).append(r["id"])
    return out


def get(conn: Any, session_id: int) -> dict[str, Any]:
    row = conn.execute(
        f"SELECT {COLUMNS} FROM manual_sessions WHERE id = %s", (session_id,)
    ).fetchone()
    if row is None:
        raise ManualError(f"there is no logged session #{session_id} (see coach manual list)")
    return session_dict(row, _links(conn, [session_id]).get(session_id, []))


def add(
    conn: Any,
    *,
    day: date,
    sport: str,
    duration_s: int,
    kind: str | None = None,
    start_time: time | None = None,
    rpe: int | None = None,
    distance_m: float | None = None,
    note: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Store a session; returns it and whether it is new. The same date, sport, kind, start
    and duration again is the same session: it is returned, not stored twice."""
    same = conn.execute(
        f"""SELECT {COLUMNS} FROM manual_sessions
             WHERE date = %s AND sport = %s AND kind IS NOT DISTINCT FROM %s
               AND start_time IS NOT DISTINCT FROM %s AND duration_s = %s
             ORDER BY id LIMIT 1""",
        (day, sport, kind, start_time, duration_s),
    ).fetchone()
    if same is not None:
        return session_dict(same, _links(conn, [same["id"]]).get(same["id"], [])), False
    row = conn.execute(
        f"""INSERT INTO manual_sessions
                   (date, start_time, sport, kind, duration_s, distance_m, rpe, note)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING {COLUMNS}""",
        (day, start_time, sport, kind, duration_s, distance_m, rpe, note),
    ).fetchone()
    return session_dict(row), True


def listing(conn: Any, first: date, last: date) -> list[dict[str, Any]]:
    """The sessions from ``first`` to ``last`` (local dates, both included), oldest first."""
    rows = conn.execute(
        f"""SELECT {COLUMNS} FROM manual_sessions WHERE date BETWEEN %s AND %s
             ORDER BY date, start_time NULLS LAST, id""",
        (first, last),
    ).fetchall()
    links = _links(conn, [r["id"] for r in rows])
    return [session_dict(r, links.get(r["id"], [])) for r in rows]


def change(conn: Any, session_id: int, values: Mapping[str, Any]) -> dict[str, Any]:
    """Set the columns in ``values`` (already checked; None clears an optional column)."""
    get(conn, session_id)
    allowed = ("date", "start_time", "sport", "kind", "duration_s", "distance_m", "rpe", "note")
    sets = {k: v for k, v in values.items() if k in allowed}
    if not sets:
        raise ManualError("nothing to change: give at least one option")
    assignments = ", ".join(f"{name} = %s" for name in sets)
    conn.execute(
        f"UPDATE manual_sessions SET {assignments} WHERE id = %s", (*sets.values(), session_id)
    )
    return get(conn, session_id)


def delete(conn: Any, session_id: int) -> dict[str, Any]:
    """Delete a session; planned workouts linked to it lose the link (``workout_ids`` names
    them) and keep their status."""
    current = get(conn, session_id)
    conn.execute("DELETE FROM manual_sessions WHERE id = %s", (session_id,))
    return current


def garmin_same_day(conn: Any, day: date, sport: str) -> list[dict[str, Any]]:
    """Activities of the same date and sport: perhaps the same session, recorded after all."""
    rows = conn.execute(
        """SELECT id, type, start_local, coalesce(nullif(moving_s, 0), duration_s) AS time_s
             FROM activities WHERE local_date = %s AND sport = %s ORDER BY start_utc, id""",
        (day, sport),
    ).fetchall()
    return [
        {
            "activity_id": r["id"],
            "type": r["type"],
            "start_local": r["start_local"],
            "time_s": round(float(r["time_s"] or 0)),
        }
        for r in rows
    ]


def planned_same_day(
    conn: Any, day: date, sport: str, kind: str | None = None
) -> list[dict[str, Any]]:
    """Planned workouts of that date still waiting for a session of this sport and kind (the
    rule of ``coach plan done --activity auto``, which keeps hangboard sessions and other
    climbing apart: :func:`thresy.analysis.adherence.candidate`)."""
    from thresy.analysis.adherence import candidate

    rows = conn.execute(
        """SELECT id, title, kind, sport FROM planned_workouts
            WHERE date = %s AND status = 'planned' AND activity_id IS NULL
              AND manual_id IS NULL AND coalesce(kind, '') <> 'rest'
            ORDER BY id""",
        (day,),
    ).fetchall()
    return [dict(r) for r in rows if candidate(r["sport"], r["kind"], sport, kind)]


# Text -------------------------------------------------------------------------------------------


def what(session: Mapping[str, Any]) -> str:
    """``climb, bouldering``: the sport and the kind (the sport alone without a kind)."""
    kind = session.get("kind")
    return f"{session['sport']}, {kind}" if kind and kind != session["sport"] else session["sport"]


def line(session: Mapping[str, Any], *, with_date: bool = True) -> str:
    """``#5 Tue 2030-03-05 18:00 climb, bouldering · 1:30:00 · RPE 8 (hard) · sRPE 720``."""
    bits = [f"#{session['id']}"]
    if with_date:
        bits.append(short(session["date"]))
    if session.get("start_time"):
        bits.append(session["start_time"])
    text = " ".join(bits) + f" {what(session)} · {fmt.duration(session['duration_s'])}"
    if session.get("distance_m"):
        text += f" · {session['distance_m'] / 1000:.1f} km"
    if session.get("rpe") is not None:
        text += f" · RPE {session['rpe']}" + (" (hard)" if session["hard"] else "")
        text += f" · sRPE {fmt.num(session['srpe_load'])}"
    else:
        text += " · no RPE"
    if session.get("note"):
        text += f' · "{session["note"]}"'
    if session.get("workout_ids"):
        text += " (planned " + ", ".join(f"#{i}" for i in session["workout_ids"]) + ")"
    return text


def totals(sessions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Count, time, session RPE load (None when no session is rated) and the hard ones of a
    list of sessions."""
    rated = [s for s in sessions if s["rpe"] is not None]
    return {
        "sessions": len(sessions),
        "time_s": sum(int(s["duration_s"]) for s in sessions),
        "srpe_load": round(sum(float(s["srpe_load"]) for s in rated)) if rated else None,
        "without_rpe": len(sessions) - len(rated),
        "hard": sum(bool(s["hard"]) for s in sessions),
        "hard_rpe": HARD_RPE,
    }
