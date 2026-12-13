"""Planned against done: the planned workouts of a period matched to the activities.

The matching mirrors ``coach plan`` (:mod:`thresy.tools.plan`, which analysis must not import;
a test holds the two to the same answers):

1. A workout with status ``moved`` does not count: its copy on the new day carries the plan on
   (``plan show`` leaves moved rows out of its totals in the same way).
2. A workout's activity is the one linked to it (``activity_id``, set by ``coach plan done``,
   ``link`` or ``change --activity``).
3. A workout without a link whose day has come (status ``planned``, or ``done`` without an
   activity) takes the activity ``coach plan done ID --activity auto`` would link: the only run
   of that day that is not linked to any workout. Workouts of one day are taken in id order, so
   a run taken by the first is no longer free for the second. With several free runs that day
   ``--activity auto`` links nothing, and the workout is ``unclear`` here.

Beyond ``plan show``: rule 3 looks for a free activity of sport ``strength`` for a ``strength``
workout and for a free activity of another sport than run and strength for a ``cross`` workout
(``--activity auto`` only ever links runs). ``rest`` workouts are not sessions: they are not
counted, and an activity on a planned rest day is an extra.

States of a counted workout: ``done`` (status ``done``, or an activity linked or found by rule
3), ``skipped`` (status ``skipped``), ``missed`` (still ``planned``, its day is over and no
activity was found), ``unclear`` (rule 3 found several), ``open`` (its day is today or later
and nothing was done yet). An activity of the period that is neither linked nor found by rule
3 is an ``extra``.

Standard library and psycopg only.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from psycopg.rows import dict_row

from thresy.analysis.load_common import TIME_SQL, Conn, monday_of

STATES: tuple[str, ...] = ("done", "skipped", "missed", "unclear", "open")
"""States of a counted workout (see the module docstring)."""
NOT_COUNTED: tuple[str, ...] = ("moved", "rest")
"""States of workouts that are not counted: moved away, or a planned rest day."""
REST_KIND = "rest"
STRENGTH_KIND = "strength"
CROSS_KIND = "cross"


def _raw_number(column: str, key: str) -> str:
    """A summary column, else the same value from the Garmin summary in ``raw``."""
    return (
        f"coalesce({column}, CASE WHEN jsonb_typeof(raw->'{key}') = 'number'"
        f" THEN (raw->>'{key}')::float8 END) AS {column}"
    )


_ACTIVITY_COLUMNS = f"""id, local_date, start_local, start_utc, sport, is_run, type, name,
       distance_m, {TIME_SQL} AS time_s, elev_gain_m, avg_hr, training_load,
       {_raw_number("aerobic_te", "aerobicTrainingEffect")},
       {_raw_number("anaerobic_te", "anaerobicTrainingEffect")}"""


def _candidate(kind: str | None, activity: Mapping[str, Any]) -> bool:
    """Whether rule 3 may give ``activity`` to a workout of ``kind``."""
    if kind == STRENGTH_KIND:
        return activity["sport"] == "strength"
    if kind == CROSS_KIND:
        return not activity["is_run"] and activity["sport"] != "strength"
    return bool(activity["is_run"])


def _target_number(target: Mapping[str, Any] | None, key: str) -> float | None:
    value = (target or {}).get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def match(conn: Conn, start: date, end: date, today: date) -> dict[str, Any]:
    """The workouts and activities from ``start`` to ``end`` (local dates, both included),
    matched as the module docstring says. ``today`` decides which workouts are still open.

    Returns ``{"workouts": [...], "activities": [...]}``. Each workout has its row (``id``,
    ``date``, ``title``, ``kind``, ``status``, ``target``, ``activity_id``) plus ``state``,
    ``how`` (``linked``, ``auto`` or None) and ``activity`` (the matched activity or None).
    Each activity has ``workout_id`` (the workout it was matched to, or None) and ``extra``.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        workouts = cur.execute(
            """SELECT id, date, title, kind, status, target, activity_id FROM planned_workouts
                WHERE date BETWEEN %s AND %s ORDER BY date, id""",
            (start, end),
        ).fetchall()
        linked_ids = {
            r["activity_id"]
            for r in cur.execute(
                "SELECT DISTINCT activity_id FROM planned_workouts WHERE activity_id IS NOT NULL"
            ).fetchall()
        }
        own_links = [w["activity_id"] for w in workouts if w["activity_id"] is not None]
        activities = cur.execute(
            f"""SELECT {_ACTIVITY_COLUMNS} FROM activities
                 WHERE local_date BETWEEN %s AND %s OR id = ANY(%s)
                 ORDER BY start_utc NULLS LAST, id""",
            (start, end, own_links),
        ).fetchall()
    by_id = {a["id"]: dict(a, workout_id=None, extra=False) for a in activities}
    in_period = [a for a in by_id.values() if start <= a["local_date"] <= end]
    taken: set[int] = set(linked_ids)
    out = []
    for row in workouts:
        w = dict(row)
        w["target"] = dict(w["target"] or {})
        w["kind"] = (w["kind"] or None) and str(w["kind"])
        w.update(state=None, how=None, activity=None, candidates=[])
        if w["status"] == "moved":
            w["state"] = "moved"
        elif w["kind"] == REST_KIND:
            w["state"] = "rest"
        if w["activity_id"] is not None:
            w["how"] = "linked"
            w["activity"] = by_id.get(w["activity_id"])
            if w["activity"] is not None and w["activity"]["workout_id"] is None:
                w["activity"]["workout_id"] = w["id"]
        if w["state"] is None:
            if (
                w["activity_id"] is None
                and w["status"] in ("planned", "done")
                and (w["date"] <= today)
            ):
                free = [
                    a
                    for a in in_period
                    if a["local_date"] == w["date"]
                    and a["id"] not in taken
                    and _candidate(w["kind"], a)
                ]
                if len(free) == 1:
                    w["how"], w["activity"] = "auto", free[0]
                    free[0]["workout_id"] = w["id"]
                    taken.add(free[0]["id"])
                elif len(free) > 1:
                    w["candidates"] = [a["id"] for a in free]
            w["state"] = _state(w, today)
        out.append(w)
    for a in in_period:
        a["extra"] = a["id"] not in taken
    return {"workouts": out, "activities": in_period}


def _state(w: Mapping[str, Any], today: date) -> str:
    if w["status"] == "skipped":
        return "skipped"
    if w["status"] == "done" or w["activity"] is not None or w["activity_id"] is not None:
        return "done"
    if w["candidates"]:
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
    done_km = sum(_activity_numbers(w["activity"])[0] for w in done)
    done_time = sum(_activity_numbers(w["activity"])[1] for w in done)
    due = sum(w["state"] != "open" for w in counted)
    out: dict[str, Any] = {"planned": len(counted)}
    out.update({state: sum(w["state"] == state for w in counted) for state in STATES})
    out.update(
        {
            "done_without_activity": sum(w["activity"] is None for w in done),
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


def _extra(activities: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    extra = [a for a in activities if a["extra"]]
    per_sport: dict[str, dict[str, Any]] = {}
    for a in extra:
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
        "count": len(extra),
        "distance_km": round(sum(s["distance_km"] for s in sports), 1),
        "time_s": sum(s["time_s"] for s in sports),
        "per_sport": sports,
        "ids": [a["id"] for a in extra],
    }


def _plan_show(
    workouts: Sequence[Mapping[str, Any]], activities: Sequence[Mapping[str, Any]], today: date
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
    }


def _per_kind(workouts: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    kinds: dict[str, list[Mapping[str, Any]]] = {}
    for w in workouts:
        if w["state"] in STATES:
            kinds.setdefault(w["kind"] or "none", []).append(w)
    return [{"kind": k, **_counts(ws)} for k, ws in sorted(kinds.items())]


def _workout_item(w: Mapping[str, Any]) -> dict[str, Any]:
    a = w["activity"]
    return {
        "id": w["id"],
        "date": w["date"],
        "kind": w["kind"],
        "title": w["title"],
        "status": w["status"],
        "state": w["state"],
        "how": w["how"],
        "activity_id": a["id"] if a else w["activity_id"],
        "planned_km": _target_number(w["target"], "distance_km"),
        "planned_time_s": round(m * 60)
        if (m := _target_number(w["target"], "duration_min")) is not None
        else None,
        "done_km": round(float(a["distance_m"] or 0) / 1000, 2) if a else None,
        "done_time_s": round(float(a["time_s"] or 0)) if a else None,
        "candidates": list(w["candidates"]),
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
        weeks.append(
            {
                "from": start,
                "to": end,
                "week": start.isocalendar().week,
                **_counts(ws),
                "extra": _extra(acts),
                "per_kind": _per_kind(ws),
                "workouts": [_workout_item(w) for w in ws if w["state"] in STATES],
                "plan_show": _plan_show(ws, acts, today),
            }
        )
    return {
        "today": today,
        "from": first,
        "to": last,
        "plan_first_date": plan_first["d"] if plan_first else None,
        "weeks": weeks,
        "totals": {**_counts(matched["workouts"]), "extra": _extra(matched["activities"])},
        "per_kind": _per_kind(matched["workouts"]),
    }
