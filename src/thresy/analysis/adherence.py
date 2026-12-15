"""Planned against done: the planned workouts of a period matched to the activities and to
the sessions the athlete logged without a watch (``manual_sessions``, ``coach manual``).

The matching mirrors ``coach plan`` (:mod:`thresy.tools.plan`, which analysis must not import;
a test holds the two to the same answers):

1. A workout with status ``moved`` does not count: its copy on the new day carries the plan on
   (``plan show`` leaves moved rows out of its totals in the same way).
2. A workout's session is the one linked to it: an activity (``activity_id``, set by
   ``coach plan done``, ``link`` or ``change --activity``) or a logged session (``manual_id``,
   set by ``coach plan done --manual``).
3. A workout without a link whose day has come (status ``planned``, or ``done`` without a
   session) takes the session ``coach plan done ID --activity auto`` would link: the only
   activity or logged session of that day and of the workout's sport (:func:`candidate`) that
   is not linked to any workout. Workouts of one day are taken in id order, so a session taken
   by the first is no longer free for the second. With several free sessions that day
   ``--activity auto`` links nothing, and the workout is ``unclear`` here.

The sport is ``planned_workouts.sport`` (run unless the plan says otherwise): a planned ride is
done by a ride, not by a run. A workout of kind ``cross`` and sport ``other`` (every ``cross``
workout written before workouts had a sport) is done by any sport but run and strength.
``rest`` workouts are not sessions: they are not counted, and a session on a planned rest day
is an extra.

Hangboard work is told apart from other climbing (:func:`candidate`). A workout of kind
``hangboard`` is done only by a hangboard session: a logged session of kind ``hangboard``, or a
session that ``hangboard_sets`` rows link to (``coach hangboard log --activity`` or
``--manual``). A climb workout of any other kind is not done by a logged session of kind
``hangboard``. A session with hangboard sets that is not a logged hangboard session (an
activity of indoor climbing with some hangs in it) may do either.

States of a counted workout: ``done`` (status ``done``, or a session linked or found by rule
3), ``skipped`` (status ``skipped``), ``missed`` (still ``planned``, its day is over and no
session was found), ``unclear`` (rule 3 found several), ``open`` (its day is today or later
and nothing was done yet). An activity or logged session of the period that is neither linked
nor found by rule 3 is an ``extra``.

Standard library and psycopg only.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from psycopg.rows import dict_row

from thresy.analysis.load_common import TIME_SQL, Conn
from thresy.analysis.periods import monday_of
from thresy.analysis.shared import raw_number

STATES: tuple[str, ...] = ("done", "skipped", "missed", "unclear", "open")
"""States of a counted workout (see the module docstring)."""
NOT_COUNTED: tuple[str, ...] = ("moved", "rest")
"""States of workouts that are not counted: moved away, or a planned rest day."""
REST_KIND = "rest"
STRENGTH_KIND = "strength"
CROSS_KIND = "cross"
HANGBOARD_KIND = "hangboard"
RUN = "run"
CLIMB = "climb"
OTHER = "other"
CROSS_EXCLUDED: tuple[str, ...] = ("run", "strength")
"""The sports that do not count for a ``cross`` workout of sport ``other``."""


def _raw_number(column: str, key: str) -> str:
    """A summary column, else the same value from the Garmin summary in ``raw``."""
    return f"coalesce({column}, {raw_number(key, None)}) AS {column}"


_ACTIVITY_COLUMNS = f"""id, local_date, start_local, start_utc, sport, is_run, type, name,
       distance_m, {TIME_SQL} AS time_s, elev_gain_m, avg_hr, training_load,
       {_raw_number("aerobic_te", "aerobicTrainingEffect")},
       {_raw_number("anaerobic_te", "anaerobicTrainingEffect")},
       EXISTS (SELECT FROM hangboard_sets h WHERE h.activity_id = activities.id)
         AS hangboard_sets"""


_MANUAL_COLUMNS = """id, date AS local_date, date + start_time AS start_local, sport,
       (sport = 'run') AS is_run, kind, distance_m, duration_s::float8 AS time_s, rpe,
       EXISTS (SELECT FROM hangboard_sets h WHERE h.manual_id = manual_sessions.id)
         AS hangboard_sets"""


def default_sport(kind: str | None) -> str:
    """The sport of a workout whose sport was not given: ``strength`` for kind strength,
    ``other`` for kind cross, ``climb`` for kind hangboard, else ``run`` (migration 0011 filled
    stored workouts the same way; its trigger, replaced by 0013, gives writers that set no sport
    the same answers)."""
    if kind == STRENGTH_KIND:
        return "strength"
    if kind == CROSS_KIND:
        return OTHER
    if kind == HANGBOARD_KIND:
        return CLIMB
    return RUN


def candidate(
    sport: str | None,
    kind: str | None,
    session_sport: str,
    session_kind: str | None = None,
    hangboard_sets: bool = False,
) -> bool:
    """Whether rule 3 may give a session of ``session_sport`` to a workout of ``sport`` and
    ``kind``: the same sport, or for a ``cross`` workout of sport ``other`` any sport but
    :data:`CROSS_EXCLUDED`. ``coach plan done --activity auto`` uses it too.

    Hangboard work (module docstring): a workout of kind ``hangboard`` takes only a hangboard
    session, one whose ``session_kind`` (a logged session's kind; None for an activity) is
    ``hangboard`` or that has ``hangboard_sets`` rows, whatever its sport. A climb workout of
    another kind takes no logged session of kind ``hangboard``; a session with hangboard sets
    and another kind (an activity) may still do it."""
    if kind == HANGBOARD_KIND:
        return session_kind == HANGBOARD_KIND or hangboard_sets
    sport = sport or default_sport(kind)
    if sport == CLIMB and session_kind == HANGBOARD_KIND:
        return False
    if sport == OTHER and kind == CROSS_KIND:
        return session_sport not in CROSS_EXCLUDED
    return session_sport == sport


def _candidate(w: Mapping[str, Any], session: Mapping[str, Any]) -> bool:
    return candidate(
        w.get("sport"),
        w["kind"],
        session["sport"],
        session.get("kind"),
        bool(session.get("hangboard_sets")),
    )


def read_manual(
    conn: Conn, start: date, end: date, ids: Sequence[int] = ()
) -> list[dict[str, Any]]:
    """The logged sessions from ``start`` to ``end`` (local dates) and those with ``ids``, by
    date and start; ``local_date``, ``start_local``, ``time_s`` and ``is_run`` named as for
    activities."""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            f"""SELECT {_MANUAL_COLUMNS} FROM manual_sessions
                 WHERE date BETWEEN %s AND %s OR id = ANY(%s)
                 ORDER BY date, start_time NULLS LAST, id""",
            (start, end, list(ids)),
        ).fetchall()


def _target_number(target: Mapping[str, Any] | None, key: str) -> float | None:
    value = (target or {}).get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def match(conn: Conn, start: date, end: date, today: date) -> dict[str, Any]:
    """The workouts and activities from ``start`` to ``end`` (local dates, both included),
    matched as the module docstring says. ``today`` decides which workouts are still open.

    Returns ``{"workouts": [...], "activities": [...], "manual": [...]}``. Each workout has its
    row (``id``, ``date``, ``title``, ``kind``, ``sport``, ``status``, ``target``,
    ``activity_id``, ``manual_id``) plus ``state``, ``how`` (``linked``, ``auto`` or None),
    ``activity`` and ``manual`` (the matched activity or logged session, or None),
    ``candidates`` and ``manual_candidates`` (the free activities and logged sessions of an
    unclear one). Each activity and logged session (:func:`read_manual`) has ``workout_id`` (the
    workout it was matched to, or None) and ``extra``.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        workouts = cur.execute(
            """SELECT id, date, title, kind, sport, status, target, activity_id, manual_id
                 FROM planned_workouts
                WHERE date BETWEEN %s AND %s ORDER BY date, id""",
            (start, end),
        ).fetchall()
        links = cur.execute(
            """SELECT array_agg(DISTINCT activity_id) FILTER (WHERE activity_id IS NOT NULL)
                        AS activities,
                      array_agg(DISTINCT manual_id) FILTER (WHERE manual_id IS NOT NULL)
                        AS manual
                 FROM planned_workouts"""
        ).fetchone()
        linked_ids = set(links["activities"] or []) if links else set()
        linked_manual = set(links["manual"] or []) if links else set()
        own_links = [w["activity_id"] for w in workouts if w["activity_id"] is not None]
        activities = cur.execute(
            f"""SELECT {_ACTIVITY_COLUMNS} FROM activities
                 WHERE local_date BETWEEN %s AND %s OR id = ANY(%s)
                 ORDER BY start_utc NULLS LAST, id""",
            (start, end, own_links),
        ).fetchall()
    own_manual = [w["manual_id"] for w in workouts if w["manual_id"] is not None]
    manual = read_manual(conn, start, end, own_manual)
    by_id = {a["id"]: dict(a, workout_id=None, extra=False) for a in activities}
    by_manual = {m["id"]: dict(m, workout_id=None, extra=False) for m in manual}
    in_period = [a for a in by_id.values() if start <= a["local_date"] <= end]
    manual_in_period = [m for m in by_manual.values() if start <= m["local_date"] <= end]
    taken: set[int] = set(linked_ids)
    taken_manual: set[int] = set(linked_manual)
    out = []
    for row in workouts:
        w = dict(row)
        w["target"] = dict(w["target"] or {})
        w["kind"] = (w["kind"] or None) and str(w["kind"])
        w.update(state=None, how=None, activity=None, manual=None, candidates=[])
        w["manual_candidates"] = []
        if w["status"] == "moved":
            w["state"] = "moved"
        elif w["kind"] == REST_KIND:
            w["state"] = "rest"
        if w["activity_id"] is not None:
            w["how"] = "linked"
            w["activity"] = by_id.get(w["activity_id"])
            if w["activity"] is not None and w["activity"]["workout_id"] is None:
                w["activity"]["workout_id"] = w["id"]
        elif w["manual_id"] is not None:
            w["how"] = "linked"
            w["manual"] = by_manual.get(w["manual_id"])
            if w["manual"] is not None and w["manual"]["workout_id"] is None:
                w["manual"]["workout_id"] = w["id"]
        if w["state"] is None:
            if (
                w["activity_id"] is None
                and w["manual_id"] is None
                and w["status"] in ("planned", "done")
                and (w["date"] <= today)
            ):
                free = [
                    a
                    for a in in_period
                    if a["local_date"] == w["date"] and a["id"] not in taken and _candidate(w, a)
                ]
                free_manual = [
                    m
                    for m in manual_in_period
                    if m["local_date"] == w["date"]
                    and m["id"] not in taken_manual
                    and _candidate(w, m)
                ]
                if len(free) + len(free_manual) == 1:
                    if free:
                        w["how"], w["activity"] = "auto", free[0]
                        taken.add(free[0]["id"])
                    else:
                        w["how"], w["manual"] = "auto", free_manual[0]
                        taken_manual.add(free_manual[0]["id"])
                    (free or free_manual)[0]["workout_id"] = w["id"]
                elif len(free) + len(free_manual) > 1:
                    w["candidates"] = [a["id"] for a in free]
                    w["manual_candidates"] = [m["id"] for m in free_manual]
            w["state"] = _state(w, today)
        out.append(w)
    for a in in_period:
        a["extra"] = a["id"] not in taken
    for m in manual_in_period:
        m["extra"] = m["id"] not in taken_manual
    return {"workouts": out, "activities": in_period, "manual": manual_in_period}


def _session(w: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The activity or logged session matched to a workout."""
    return w["activity"] if w["activity"] is not None else w["manual"]


def _state(w: Mapping[str, Any], today: date) -> str:
    if w["status"] == "skipped":
        return "skipped"
    if (
        w["status"] == "done"
        or _session(w) is not None
        or w["activity_id"] is not None
        or w["manual_id"] is not None
    ):
        return "done"
    if w["candidates"] or w["manual_candidates"]:
        return "unclear"
    return "open" if w["date"] >= today else "missed"


# The weekly view -------------------------------------------------------------------------------


def _activity_numbers(a: Mapping[str, Any] | None) -> tuple[float, float]:
    if a is None:
        return 0.0, 0.0
    return float(a["distance_m"] or 0) / 1000, float(a["time_s"] or 0)


def _counts(workouts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Counts and distances of counted workouts (moved and rest left out). The planned
    distance and time sum only the workouts that have such a target (None when none has)."""
    counted = [w for w in workouts if w["state"] in STATES]
    kms = [k for w in counted if (k := _target_number(w["target"], "distance_km")) is not None]
    mins = [m for w in counted if (m := _target_number(w["target"], "duration_min")) is not None]
    done = [w for w in counted if w["state"] == "done"]
    done_km = sum(_activity_numbers(_session(w))[0] for w in done)
    done_time = sum(_activity_numbers(_session(w))[1] for w in done)
    due = sum(w["state"] != "open" for w in counted)
    out: dict[str, Any] = {"planned": len(counted)}
    out.update({state: sum(w["state"] == state for w in counted) for state in STATES})
    out.update(
        {
            "done_without_activity": sum(_session(w) is None for w in done),
            "planned_km": round(sum(kms), 1) if kms else None,
            "planned_time_s": round(sum(mins) * 60) if mins else None,
            "with_planned_km": len(kms),
            "with_planned_time": len(mins),
            "done_km": round(done_km, 1),
            "done_time_s": round(done_time),
            "done_pct": round(len(done) / due * 100) if due else None,
        }
    )
    return out


def _extra(
    activities: Iterable[Mapping[str, Any]], manual: Iterable[Mapping[str, Any]] = ()
) -> dict[str, Any]:
    """The extra sessions: activities and logged sessions (counted together, by sport;
    ``manual_ids`` names the logged ones)."""
    extra = [a for a in activities if a["extra"]]
    extra_manual = [m for m in manual if m["extra"]]
    per_sport: dict[str, dict[str, Any]] = {}
    for a in [*extra, *extra_manual]:
        km, time_s = _activity_numbers(a)
        s = per_sport.setdefault(a["sport"], {"sport": a["sport"], "count": 0, "km": 0.0, "t": 0})
        s["count"] += 1
        s["km"] += km
        s["t"] += time_s
    sports = [
        {
            "sport": s["sport"],
            "count": s["count"],
            "distance_km": round(s["km"], 1),
            "time_s": round(s["t"]),
        }
        for s in sorted(per_sport.values(), key=lambda s: -s["t"])
    ]
    return {
        "count": len(extra) + len(extra_manual),
        "distance_km": round(sum(s["distance_km"] for s in sports), 1),
        "time_s": sum(s["time_s"] for s in sports),
        "per_sport": sports,
        "ids": [a["id"] for a in extra],
        "manual_ids": [m["id"] for m in extra_manual],
    }


def _plan_show(
    workouts: Sequence[Mapping[str, Any]],
    activities: Sequence[Mapping[str, Any]],
    today: date,
    manual: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """The totals ``coach plan show`` prints for the same days (``thresy.tools.plan``)."""
    counted = [w for w in workouts if w["status"] != "moved"]
    runs = [a for a in activities if a["is_run"]]
    return {
        "planned": len(counted),
        "done": sum(w["status"] == "done" for w in counted),
        "skipped": sum(w["status"] == "skipped" for w in counted),
        "moved": sum(w["status"] == "moved" for w in workouts),
        "open": sum(w["status"] == "planned" and w["date"] >= today for w in counted),
        "unmarked_past": sum(w["status"] == "planned" and w["date"] < today for w in counted),
        "planned_km": round(
            sum(_target_number(w["target"], "distance_km") or 0 for w in counted), 1
        ),
        "runs": len(runs),
        "run_km": round(sum(float(a["distance_m"] or 0) for a in runs) / 1000, 1),
        "run_time_s": round(sum(float(a["time_s"] or 0) for a in runs)),
        "run_ascent_m": round(sum(float(a["elev_gain_m"] or 0) for a in runs)),
        "other_activities": len(activities) - len(runs),
        "manual_sessions": len(manual),
        "manual_time_s": round(sum(float(m["time_s"] or 0) for m in manual)),
    }


def _per_kind(workouts: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    kinds: dict[str, list[Mapping[str, Any]]] = {}
    for w in workouts:
        if w["state"] in STATES:
            kinds.setdefault(w["kind"] or "none", []).append(w)
    return [{"kind": k, **_counts(ws)} for k, ws in sorted(kinds.items())]


def _workout_item(w: Mapping[str, Any]) -> dict[str, Any]:
    a = _session(w)
    logged = w["manual"]
    return {
        "id": w["id"],
        "date": w["date"],
        "kind": w["kind"],
        "title": w["title"],
        "status": w["status"],
        "state": w["state"],
        "how": w["how"],
        "activity_id": w["activity"]["id"] if w["activity"] else w["activity_id"],
        "planned_km": _target_number(w["target"], "distance_km"),
        "planned_time_s": round(m * 60)
        if (m := _target_number(w["target"], "duration_min")) is not None
        else None,
        "done_km": round(float(a["distance_m"] or 0) / 1000, 2) if a else None,
        "done_time_s": round(float(a["time_s"] or 0)) if a else None,
        "candidates": list(w["candidates"]),
        "sport": w["sport"],
        "manual_id": logged["id"] if logged else w["manual_id"],
        "manual_candidates": list(w["manual_candidates"]),
    }


def adherence(conn: Conn, today: date, n_weeks: int = 4) -> dict[str, Any]:
    """Planned against done in the last ``n_weeks`` Monday-to-Sunday weeks (the current one
    included, up to its Sunday so that what is still open shows), per week and per kind."""
    if n_weeks < 1:
        raise ValueError("--weeks must be at least 1")
    first = monday_of(today) - timedelta(weeks=n_weeks - 1)
    last = monday_of(today) + timedelta(days=6)
    matched = match(conn, first, last, today)
    plan_first = conn.execute("SELECT min(date) AS d FROM planned_workouts").fetchone()
    weeks = []
    for k in range(n_weeks):
        start = first + timedelta(weeks=k)
        end = start + timedelta(days=6)
        ws = [w for w in matched["workouts"] if start <= w["date"] <= end]
        acts = [a for a in matched["activities"] if start <= a["local_date"] <= end]
        logged = [m for m in matched["manual"] if start <= m["local_date"] <= end]
        weeks.append(
            {
                "from": start,
                "to": end,
                "week": start.isocalendar().week,
                **_counts(ws),
                "extra": _extra(acts, logged),
                "per_kind": _per_kind(ws),
                "workouts": [_workout_item(w) for w in ws if w["state"] in STATES],
                "plan_show": _plan_show(ws, acts, today, logged),
            }
        )
    return {
        "today": today,
        "from": first,
        "to": last,
        "plan_first_date": plan_first["d"] if plan_first else None,
        "weeks": weeks,
        "totals": {
            **_counts(matched["workouts"]),
            "extra": _extra(matched["activities"], matched["manual"]),
        },
        "per_kind": _per_kind(matched["workouts"]),
    }
