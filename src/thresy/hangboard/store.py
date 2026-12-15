"""The athlete's hangboard rows: their boards (``hangboard_boards``) and their hangs
(``hangboard_sets``), migration 0013.

The commands write with the caller's role, like ``coach manual``: the coach runs them as
``coach_agent``, which may INSERT, UPDATE and DELETE both tables. Every hang group belongs to
one session: a logged session (``manual_sessions``, sport climb, kind hangboard, created here
when the athlete names none) or a Garmin activity. Nothing derived is stored: S20, grades and
the calibration are computed from the rows (:mod:`thresy.hangboard.history`).

Raises :class:`HangboardError` with a message for the athlete or the coach.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from thresy.hangboard import catalogue, history
from thresy.sports import CLIMB

HANGBOARD_KIND = "hangboard"
BOARD_COLUMNS = "id, board, label, is_default, note, created_at, removed_at"
SET_COLUMNS = (
    "id, date, manual_id, activity_id, planned_id, board, grip, hands, protocol, sets, reps,"
    " hang_s, rest_s, set_rest_s, added_kg, body_weight_kg, effort, failed_rep, note, created_at"
)
WEIGHT_HINT = (
    "store it with coach athlete thresholds set weight_kg KG (or pass --weight KG); a Garmin"
    " weigh-in within 30 days counts too"
)


class HangboardError(ValueError):
    """A request the database cannot carry out as asked."""


# Boards ----------------------------------------------------------------------------------------


def catalogue_board(key: str) -> catalogue.Board:
    """The catalogue board ``key``; :class:`HangboardError` naming the known ones otherwise."""
    try:
        return catalogue.board(key)
    except KeyError as exc:
        raise HangboardError(exc.args[0]) from exc


def board_dict(row: Mapping[str, Any]) -> dict[str, Any]:
    b = history.board_or_none(row["board"])
    return {
        "id": row["id"],
        "board": row["board"],
        "name": b.name if b else row["board"],
        "label": row["label"],
        "default": row["is_default"],
        "note": row["note"],
        "created_at": row["created_at"],
        "removed_at": row["removed_at"],
    }


def boards(conn: Any, *, removed: bool = False) -> list[dict[str, Any]]:
    """The athlete's boards, the default first; with ``removed`` also the removed ones."""
    where = "" if removed else "WHERE removed_at IS NULL"
    rows = conn.execute(
        f"""SELECT {BOARD_COLUMNS} FROM hangboard_boards {where}
             ORDER BY removed_at IS NOT NULL, is_default DESC, id"""
    ).fetchall()
    return [board_dict(r) for r in rows]


def add_board(
    conn: Any, key: str, *, label: str | None, default: bool, note: str | None
) -> tuple[dict[str, Any], bool]:
    """Add a board from the catalogue; returns it and whether it is new. The athlete's first
    board becomes the default; the same board and label again is the same board."""
    catalogue_board(key)
    if label is not None and not 1 <= len(label) <= 40:
        raise HangboardError("--label is 1 to 40 characters")
    with conn.transaction():
        same = conn.execute(
            f"""SELECT {BOARD_COLUMNS} FROM hangboard_boards
                 WHERE board = %s AND coalesce(label, '') = coalesce(%s, '')
                   AND removed_at IS NULL""",
            (key, label),
        ).fetchone()
        if same is not None:
            if default and not same["is_default"]:
                return _make_default(conn, same["id"]), False
            return board_dict(same), False
        first = not boards(conn)
        if default:
            conn.execute("UPDATE hangboard_boards SET is_default = false WHERE is_default")
        row = conn.execute(
            f"""INSERT INTO hangboard_boards (board, label, is_default, note)
                VALUES (%s, %s, %s, %s) RETURNING {BOARD_COLUMNS}""",
            (key, label, default or first, note),
        ).fetchone()
    return board_dict(row), True


def find_board(conn: Any, ref: str) -> dict[str, Any]:
    """One of the athlete's boards by id (``3`` or ``#3``), label or catalogue key."""
    active = boards(conn)
    text = ref.strip()
    if text.lstrip("#").isdigit():
        found = [b for b in active if b["id"] == int(text.lstrip("#"))]
    else:
        found = [b for b in active if b["label"] and b["label"].lower() == text.lower()]
        found = found or [b for b in active if b["board"] == text]
    if len(found) == 1:
        return found[0]
    if not found:
        mine = ", ".join(board_ref(b) for b in active) or "none yet"
        raise HangboardError(
            f"no board {ref!r} among the athlete's boards ({mine}); add one with coach"
            " hangboard my-board add KEY"
        )
    raise HangboardError(
        f"{ref!r} names several boards ({', '.join(board_ref(b) for b in found)}): give the id"
    )


def board_ref(b: Mapping[str, Any]) -> str:
    """``#2 beastmaker-2000 "home"``."""
    label = f' "{b["label"]}"' if b.get("label") else ""
    return f"#{b['id']} {b['board']}{label}"


def _make_default(conn: Any, board_id: int) -> dict[str, Any]:
    conn.execute("UPDATE hangboard_boards SET is_default = false WHERE is_default")
    row = conn.execute(
        f"UPDATE hangboard_boards SET is_default = true WHERE id = %s RETURNING {BOARD_COLUMNS}",
        (board_id,),
    ).fetchone()
    return board_dict(row)


def set_default(conn: Any, ref: str) -> dict[str, Any]:
    with conn.transaction():
        return _make_default(conn, find_board(conn, ref)["id"])


def remove_board(conn: Any, ref: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Remove a board (its logged hangs stay); returns it and the new default, if the removed
    board was the default and exactly one board remains."""
    with conn.transaction():
        found = find_board(conn, ref)
        row = conn.execute(
            f"""UPDATE hangboard_boards SET removed_at = now(), is_default = false
                 WHERE id = %s RETURNING {BOARD_COLUMNS}""",
            (found["id"],),
        ).fetchone()
        promoted = None
        rest = boards(conn)
        if found["default"] and len(rest) == 1:
            promoted = _make_default(conn, rest[0]["id"])
    return board_dict(row), promoted


def default_board(conn: Any) -> dict[str, Any] | None:
    rows = boards(conn)
    return next((b for b in rows if b["default"]), None)


@dataclass(frozen=True)
class BoardChoice:
    """The board a command works on, and how it was chosen."""

    board: catalogue.Board
    mine: dict[str, Any] | None
    """The athlete's row, or None for a catalogue board they have not added."""


def choose_board(conn: Any, ref: str | None) -> BoardChoice:
    """``--board``: one of the athlete's boards (id, label or key) or any catalogue key;
    without it the athlete's default board."""
    if ref is None:
        mine = default_board(conn)
        if mine is None:
            active = boards(conn)
            if active:
                raise HangboardError(
                    "no default board: pass --board or set one with coach hangboard my-board"
                    f" default REF ({', '.join(board_ref(b) for b in active)})"
                )
            raise HangboardError(
                "the athlete has no board yet: add theirs with coach hangboard my-board add KEY"
                " (coach hangboard boards lists the catalogue)"
            )
        return BoardChoice(catalogue_board(mine["board"]), mine)
    try:
        mine = find_board(conn, ref)
    except HangboardError:
        known_keys = catalogue.keys()
        if ref in known_keys:
            return BoardChoice(catalogue_board(ref), None)
        raise
    return BoardChoice(catalogue_board(mine["board"]), mine)


# Body weight -----------------------------------------------------------------------------------


def body_weight(conn: Any, day: date, given: float | None) -> dict[str, Any]:
    """The weight for the hangs of ``day``: ``--weight``, else the stored ``weight_kg`` in force
    (climb), else Garmin's nearest weigh-in within 30 days. ``{weight_kg, source, ...}``."""
    from thresy.analysis import garmin_views
    from thresy.analysis import thresholds as th

    if given is not None:
        if not 25 <= given <= 200:
            raise HangboardError("--weight is 25 to 200 kg")
        return {"weight_kg": float(given), "source": "--weight"}
    found = th.resolve(conn, "weight_kg", day, CLIMB, observe=False)
    if found is not None:
        return {
            "weight_kg": float(found.value),
            "source": f"stored weight_kg ({found.source}, from {found.valid_from})",
        }
    weigh_in = garmin_views.body_weight(conn, day)
    if weigh_in is not None:
        return {
            "weight_kg": float(weigh_in["weight_kg"]),
            "source": f"Garmin weigh-in {weigh_in['date']}",
        }
    raise HangboardError(f"no body weight for {day}: {WEIGHT_HINT}")


# Sessions --------------------------------------------------------------------------------------


@dataclass
class SessionRef:
    """The session the hangs belong to."""

    manual_id: int | None
    activity_id: int | None
    date: date
    new: bool
    text: str
    data: dict[str, Any]


def activity_session(conn: Any, activity_id: int) -> SessionRef:
    row = conn.execute(
        """SELECT id, local_date, sport, type, start_local,
                  coalesce(nullif(moving_s, 0), duration_s) AS time_s
             FROM activities WHERE id = %s""",
        (activity_id,),
    ).fetchone()
    if row is None:
        raise HangboardError(
            f"there is no activity {activity_id} in the database (not synced yet? see coach"
            " analysis list)"
        )
    from thresy.analysis import fmt

    text = (
        f"activity {row['id']} {row['local_date']} {row['type']} ({row['sport']})"
        f" {fmt.duration(row['time_s'])}"
    )
    data = {
        "activity_id": row["id"],
        "date": row["local_date"],
        "sport": row["sport"],
        "type": row["type"],
        "time_s": round(float(row["time_s"] or 0)),
    }
    return SessionRef(None, row["id"], row["local_date"], False, text, data)


def manual_session(conn: Any, manual_id: int) -> SessionRef:
    from thresy.tools import manual

    try:
        session = manual.get(conn, manual_id)
    except manual.ManualError as exc:
        raise HangboardError(str(exc)) from exc
    return SessionRef(manual_id, None, session["date"], False, manual.line(session), session)


def new_session(
    conn: Any, *, day: date, duration_s: int, rpe: int | None, note: str | None
) -> SessionRef:
    """A logged session (climb, hangboard); the same day and duration again is the same one."""
    from thresy.tools import manual

    session, new = manual.add(
        conn,
        day=day,
        sport=CLIMB,
        kind=HANGBOARD_KIND,
        duration_s=duration_s,
        rpe=rpe,
        note=note,
    )
    return SessionRef(session["id"], None, session["date"], new, manual.line(session), session)


# Sets ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class NewSet:
    """A group of hangs to store."""

    date: date
    board: str
    grip: str
    hands: int
    protocol: str
    sets: int
    reps: int
    hang_s: float
    added_kg: float
    body_weight_kg: float
    effort: str
    rest_s: float | None = None
    set_rest_s: float | None = None
    failed_rep: int | None = None
    planned_id: int | None = None
    note: str | None = None


_SAME = (
    "date", "board", "grip", "hands", "protocol", "sets", "reps", "hang_s", "added_kg",
    "effort", "failed_rep",
)  # fmt: skip


def add_sets(
    conn: Any, session: SessionRef, groups: Sequence[NewSet]
) -> list[tuple[dict[str, Any], bool]]:
    """Store the groups in ``session``; a group identical to one already stored in the same
    session (same day, grip, hands, protocol, sets, reps, hang, load, effort and failed hang) is
    returned, not stored twice. Returns ``(row, new)`` pairs."""
    out = []
    with conn.transaction():
        for g in groups:
            values = {name: getattr(g, name) for name in _SAME}
            where = " AND ".join(f"{name} IS NOT DISTINCT FROM %s" for name in values)
            same = conn.execute(
                f"""SELECT {SET_COLUMNS} FROM hangboard_sets
                     WHERE manual_id IS NOT DISTINCT FROM %s
                       AND activity_id IS NOT DISTINCT FROM %s AND {where}
                     ORDER BY id LIMIT 1""",
                (session.manual_id, session.activity_id, *values.values()),
            ).fetchone()
            if same is not None:
                out.append((dict(same), False))
                continue
            row = conn.execute(
                f"""INSERT INTO hangboard_sets
                       (date, manual_id, activity_id, planned_id, board, grip, hands, protocol,
                        sets, reps, hang_s, rest_s, set_rest_s, added_kg, body_weight_kg, effort,
                        failed_rep, note)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s)
                    RETURNING {SET_COLUMNS}""",
                (
                    g.date,
                    session.manual_id,
                    session.activity_id,
                    g.planned_id,
                    g.board,
                    g.grip,
                    g.hands,
                    g.protocol,
                    g.sets,
                    g.reps,
                    g.hang_s,
                    g.rest_s,
                    g.set_rest_s,
                    g.added_kg,
                    g.body_weight_kg,
                    g.effort,
                    g.failed_rep,
                    g.note,
                ),
            ).fetchone()
            out.append((dict(row), True))
    return out


def set_rows(
    conn: Any, *, first: date | None = None, last: date | None = None
) -> list[dict[str, Any]]:
    """The stored hang groups between two days (both included; None: open), oldest first."""
    rows = conn.execute(
        f"""SELECT {SET_COLUMNS} FROM hangboard_sets
             WHERE (%s::date IS NULL OR date >= %s) AND (%s::date IS NULL OR date <= %s)
             ORDER BY date, id""",
        (first, first, last, last),
    ).fetchall()
    return [dict(r) for r in rows]


def hangs(conn: Any, *, last: date | None = None) -> list[history.Hang]:
    """Every stored hang group up to ``last``, for :mod:`thresy.hangboard.history`."""
    return [history.Hang.from_row(r) for r in set_rows(conn, last=last)]


def delete_set(conn: Any, set_id: int) -> dict[str, Any]:
    row = conn.execute(
        f"DELETE FROM hangboard_sets WHERE id = %s RETURNING {SET_COLUMNS}", (set_id,)
    ).fetchone()
    if row is None:
        raise HangboardError(f"there is no hang group #{set_id} (see coach hangboard list)")
    return dict(row)


# Neighbours and plans --------------------------------------------------------------------------


def hangboard_days(
    conn: Any, first: date, last: date, *, exclude_manual: int | None = None
) -> dict[date, list[str]]:
    """Days between ``first`` and ``last`` with hangboard work, done or planned: ``{day:
    [what]}``. Logged hangs, logged sessions of kind hangboard and planned hangboard workouts
    (status planned or done)."""
    found: dict[date, list[str]] = {}
    for r in conn.execute(
        """SELECT DISTINCT date FROM hangboard_sets
            WHERE date BETWEEN %s AND %s
              AND manual_id IS DISTINCT FROM %s""",
        (first, last, exclude_manual),
    ).fetchall():
        found.setdefault(r["date"], []).append("logged hangs")
    for r in conn.execute(
        """SELECT id, date FROM manual_sessions
            WHERE kind = %s AND date BETWEEN %s AND %s AND id IS DISTINCT FROM %s""",
        (HANGBOARD_KIND, first, last, exclude_manual),
    ).fetchall():
        if "logged hangs" not in found.get(r["date"], []):
            found.setdefault(r["date"], []).append(f"logged session #{r['id']}")
    for r in conn.execute(
        """SELECT id, date, status FROM planned_workouts
            WHERE kind = %s AND date BETWEEN %s AND %s AND status IN ('planned', 'done')""",
        (HANGBOARD_KIND, first, last),
    ).fetchall():
        found.setdefault(r["date"], []).append(f"planned #{r['id']} ({r['status']})")
    return found


def too_close(
    days: Sequence[date], others: Mapping[date, list[str]], min_days: int
) -> list[tuple[date, date, list[str]]]:
    """``(day, other day, what)`` for each day with hangboard work fewer than ``min_days``
    days away (the same day included)."""
    out = []
    for day in days:
        for other, what in sorted(others.items()):
            if abs((other - day).days) < min_days:
                out.append((day, other, what))
    return out


def planned_hangboard(conn: Any, workout_id: int) -> dict[str, Any]:
    """A planned workout of the hangboard plan, with ``target.hangboard``."""
    from thresy.tools import plan

    try:
        workout = plan.get(conn, workout_id)
    except plan.PlanError as exc:
        raise HangboardError(str(exc)) from exc
    prescription = (workout.get("target") or {}).get("hangboard")
    if workout.get("kind") != HANGBOARD_KIND or not isinstance(prescription, Mapping):
        raise HangboardError(
            f"planned workout #{workout_id} is not a session of the hangboard plan (kind"
            f" {workout.get('kind') or 'none'}); log the hangs with --set"
        )
    return workout


def mark_done(conn: Any, workout_id: int, session: SessionRef) -> tuple[dict[str, Any], str]:
    """Mark the planned workout done with ``session``; returns it and a line of text."""
    from thresy.tools import plan

    current = plan.get(conn, workout_id)
    linked = (session.manual_id is not None and current["manual_id"] == session.manual_id) or (
        session.activity_id is not None and current["activity_id"] == session.activity_id
    )
    if current["status"] == "done" and linked:
        return current, f"planned #{workout_id} was already done with this session"
    if session.manual_id is not None:
        row, _ = plan.mark(conn, workout_id, "done", manual_id=session.manual_id)
    else:
        row, _ = plan.mark(conn, workout_id, "done", activity=str(session.activity_id))
    return row, f"planned #{workout_id} {row['title']}: done"


def adjacent_window(days: Sequence[date], min_days: int) -> tuple[date, date]:
    return min(days) - timedelta(days=min_days - 1), max(days) + timedelta(days=min_days - 1)


__all__ = [
    "HANGBOARD_KIND",
    "BoardChoice",
    "HangboardError",
    "NewSet",
    "SessionRef",
    "activity_session",
    "add_board",
    "add_sets",
    "adjacent_window",
    "boards",
    "body_weight",
    "choose_board",
    "default_board",
    "delete_set",
    "find_board",
    "hangboard_days",
    "hangs",
    "manual_session",
    "mark_done",
    "new_session",
    "planned_hangboard",
    "remove_board",
    "set_default",
    "set_rows",
    "too_close",
]
