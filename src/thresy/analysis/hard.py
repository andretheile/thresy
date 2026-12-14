"""One definition of a hard session, for every evaluation that counts them (``hrv``,
``readiness``, ``quality``, ``load``).

A *session* is an activity, a planned workout marked done without an activity, or a race run
without an activity. Each is typed ``hard``, ``long`` or ``easy`` and says where that came from
(``source``) and why (``reasons``), by the first rule that applies:

1. **Race** (source ``race``, reason ``race``): a race in ``races`` that was run (status in
   :data:`RACE_STATUSES`, or an activity linked). It makes the linked activity hard, else the
   activity of the race's date whose distance is closest to the race's (the longest when the
   race has none), else it counts on its own.
2. **Plan** (source ``plan``, reason ``plan:<kind>``): an activity matched to a planned workout
   (as :func:`thresy.analysis.adherence.match` matches) takes the workout's kind: hard for
   :data:`HARD_KINDS`, long for :data:`LONG_KIND`, easy for every other kind, whatever Garmin
   says (the plan said what the session was for). A workout of a hard kind or ``long`` marked
   done without an activity counts too.
3. **Garmin** (source ``garmin``) for an activity without a planned workout (before the plan
   started, or an extra session), hard when at least one holds (else source ``none``, easy):

   * ``aerobic_te``: Garmin's aerobic training effect at least :data:`AEROBIC_TE_HARD`;
   * ``anaerobic_te``: Garmin's anaerobic training effect at least :data:`ANAEROBIC_TE_HARD`;
   * ``load_top_decile``: Garmin's training load at or above the :data:`LOAD_QUANTILE`
     quantile of the positive loads of every activity (all sports together) in the
     :data:`LOAD_HISTORY_DAYS` days up to the end of the period, with at least
     :data:`MIN_LOAD_HISTORY` of them (:func:`load_threshold`).

The training effects come from the summary columns, else from Garmin's summary in ``raw``.
Sessions without an activity count under every sport filter. Definitions:
docs/analysis.md#hard-sessions. Standard library and psycopg only.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from thresy.analysis import adherence
from thresy.analysis.fmt import rounded

Conn = Any
AUTO: Any = object()
"""Default of ``threshold``: :func:`load_threshold` of the period's last day."""

HARD_KINDS: tuple[str, ...] = ("threshold", "intervals", "hills", "tempo", "fartlek", "race")
"""Planned-workout kinds (``coach plan --kind``) that make a session hard."""
LONG_KIND = "long"
"""The kind of a long run: typed ``long``, counted apart from the hard sessions."""
RACE_STATUSES: tuple[str, ...] = ("done", "dnf")
"""Races that count: run (done) or started (dnf); a race with an activity linked counts too."""
AEROBIC_TE_HARD = 3.5
"""Garmin's aerobic training effect from which an unplanned session is hard (3.5 lies in
Garmin's "improving" band, 3.0-3.9; 4.0-4.9 is "highly improving")."""
ANAEROBIC_TE_HARD = 2.0
"""Garmin's anaerobic training effect from which an unplanned session is hard (2.0 starts
Garmin's "maintaining" band of anaerobic capacity)."""
LOAD_QUANTILE = 0.9
"""An unplanned session is hard when its training load is at or above this quantile of the
athlete's own loads (at or above, so that a value many sessions share at the top still counts;
loads of 0 are left out, so that sports Garmin gives no load do not lower the quantile)."""
LOAD_HISTORY_DAYS = 365
"""The quantile is taken over the activities of this many days up to the end of the period."""
MIN_LOAD_HISTORY = 20
"""Fewer activities with a load in that year: the load rule is not used."""


def load_threshold(conn: Conn, end: date) -> dict[str, Any]:
    """The training load from which an unplanned session is hard: the :data:`LOAD_QUANTILE`
    quantile of the positive loads of every activity in the :data:`LOAD_HISTORY_DAYS` days up
    to ``end``. ``training_load`` is None with fewer than :data:`MIN_LOAD_HISTORY` of them."""
    first = end - timedelta(days=LOAD_HISTORY_DAYS - 1)
    row = conn.execute(
        "SELECT percentile_cont(%s) WITHIN GROUP (ORDER BY training_load) AS p, count(*) AS n"
        " FROM activities WHERE training_load > 0 AND local_date BETWEEN %s AND %s",
        (LOAD_QUANTILE, first, end),
    ).fetchone()
    n = int(row["n"]) if row else 0
    value = float(row["p"]) if row and row["p"] is not None and n >= MIN_LOAD_HISTORY else None
    return {
        "training_load": rounded(value, 1),
        "quantile": LOAD_QUANTILE,
        "activities": n,
        "from": first,
        "to": end,
    }


def garmin_reasons(activity: dict[str, Any], threshold: float | None) -> list[str]:
    """Why an activity without a planned workout is hard (empty: it is not), by rule 3 of the
    module docstring; ``threshold`` is :func:`load_threshold`'s ``training_load``."""
    reasons = []
    aerobic, anaerobic = activity.get("aerobic_te"), activity.get("anaerobic_te")
    if aerobic is not None and aerobic >= AEROBIC_TE_HARD:
        reasons.append("aerobic_te")
    if anaerobic is not None and anaerobic >= ANAEROBIC_TE_HARD:
        reasons.append("anaerobic_te")
    load = activity.get("training_load")
    if threshold is not None and load is not None and load > 0 and load >= threshold:
        reasons.append("load_top_decile")
    return reasons


def _plan_type(kind: str | None) -> str:
    return "hard" if kind in HARD_KINDS else "long" if kind == LONG_KIND else "easy"


def _session(**values: Any) -> dict[str, Any]:
    keys = ("date", "activity_id", "sport", "name", "distance_km", "time_s", "training_load",
            "aerobic_te", "anaerobic_te", "workout_id", "title", "kind", "how", "race",
            "type", "source", "reasons")  # fmt: skip
    return {key: values.get(key) for key in keys}


def classify(
    conn: Conn,
    start: date,
    end: date,
    *,
    today: date | None = None,
    sports: Sequence[str] | None = None,
    threshold: float | None = AUTO,
) -> list[dict[str, Any]]:
    """Every session from ``start`` to ``end`` (local dates, both included), typed ``hard``,
    ``long`` or ``easy`` by the rules of the module docstring, by date.

    Each session: ``date``, ``activity_id``, ``sport``, ``name``, ``distance_km``, ``time_s``,
    ``training_load``, ``aerobic_te``, ``anaerobic_te``, ``workout_id``, ``title`` and ``kind``
    (of the planned workout), ``how`` (``linked``, ``auto`` or ``marked``, for planned
    sessions), ``race`` (its name), ``type``, ``source`` (``race``, ``plan``, ``garmin`` or
    ``none``) and ``reasons``. ``sports`` keeps the activities of those families (sessions
    without an activity stay). ``today`` (default ``end``) decides which workouts may still be
    matched; ``threshold`` is the load from which rule 3 applies (default
    :func:`load_threshold` of ``end``; None switches the load rule off)."""
    if threshold is AUTO:
        threshold = load_threshold(conn, end)["training_load"]
    matched = adherence.match(conn, start, end, today or end)
    workouts = {w["id"]: w for w in matched["workouts"]}
    sessions: list[dict[str, Any]] = []
    by_activity: dict[int, dict[str, Any]] = {}
    for a in matched["activities"]:
        item = _session(
            date=a["local_date"],
            activity_id=a["id"],
            sport=a["sport"],
            name=a["name"],
            distance_km=round(float(a["distance_m"] or 0) / 1000, 1),
            time_s=round(float(a["time_s"] or 0)),
            training_load=a["training_load"],
            aerobic_te=a["aerobic_te"],
            anaerobic_te=a["anaerobic_te"],
        )
        w = workouts.get(a["workout_id"]) if a["workout_id"] is not None else None
        if w is not None:
            item.update(workout_id=w["id"], title=w["title"], kind=w["kind"], how=w["how"])
            item.update(type=_plan_type(w["kind"]), source="plan", reasons=[f"plan:{w['kind']}"])
        else:
            reasons = garmin_reasons(a, threshold)
            item.update(type="hard" if reasons else "easy", reasons=reasons)
            item["source"] = "garmin" if reasons else "none"
        sessions.append(item)
        by_activity[a["id"]] = item
    for w in matched["workouts"]:
        kind_type = _plan_type(w["kind"])
        if w["state"] == "done" and w["activity"] is None and kind_type != "easy":
            sessions.append(
                _session(
                    date=w["date"],
                    name=w["title"],
                    workout_id=w["id"],
                    title=w["title"],
                    kind=w["kind"],
                    how="marked",
                    type=kind_type,
                    source="plan",
                    reasons=[f"plan:{w['kind']}"],
                )
            )
    for r in _races(conn, start, end):
        target = by_activity.get(r["activity_id"]) or _race_activity(r, by_activity.values())
        if target is None:
            sessions.append(
                _session(
                    date=r["date"],
                    name=r["name"],
                    race=r["name"],
                    type="hard",
                    source="race",
                    reasons=["race"],
                )
            )
            continue
        target.update(type="hard", source="race", race=target["race"] or r["name"])
        target["reasons"] = ["race", *(x for x in target["reasons"] if x != "race")]
    if sports is not None:
        keep = set(sports)
        sessions = [s for s in sessions if s["activity_id"] is None or s["sport"] in keep]
    sessions.sort(key=lambda s: (s["date"], s["activity_id"] or 0))
    return sessions


def _races(conn: Conn, start: date, end: date) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT date, name, distance_km, activity_id FROM races WHERE date BETWEEN %s AND %s"
        " AND (status = ANY(%s) OR activity_id IS NOT NULL) ORDER BY date, id",
        (start, end, list(RACE_STATUSES)),
    ).fetchall()


def _race_activity(race: dict[str, Any], sessions: Any) -> dict[str, Any] | None:
    """The activity of the race's date closest to its distance (the longest without one)."""
    same_day = [s for s in sessions if s["date"] == race["date"]]
    if not same_day:
        return None
    km = race["distance_km"]
    if km:
        return min(same_day, key=lambda s: abs((s["distance_km"] or 0) - float(km)))
    return max(same_day, key=lambda s: (s["distance_km"] or 0, s["time_s"] or 0))


def hard_sessions(
    conn: Conn,
    since: date,
    until: date,
    sports: Sequence[str] | None = None,
    *,
    today: date | None = None,
    threshold: float | None = AUTO,
) -> list[dict[str, Any]]:
    """The hard sessions from ``since`` to ``until``: :func:`classify` without the long and
    easy ones."""
    return [
        s
        for s in classify(conn, since, until, today=today, sports=sports, threshold=threshold)
        if s["type"] == "hard"
    ]


def hard_days(
    conn: Conn,
    start: date,
    end: date,
    *,
    today: date | None = None,
    threshold: float | None = AUTO,
) -> dict[date, dict[str, Any]]:
    """The days from ``start`` to ``end`` with at least one hard session (every sport), keyed
    by date: ``date``, ``reasons`` (of its hard sessions, ``race`` first), ``race`` (its name),
    ``planned`` (the planned kinds that made it hard), ``activity_ids`` and ``training_load``
    (the day's largest, of every activity that day)."""
    sessions = classify(conn, start, end, today=today, threshold=threshold)
    largest: dict[date, float] = {}
    for s in sessions:
        if s["training_load"] is not None:
            largest[s["date"]] = max(largest.get(s["date"], 0.0), float(s["training_load"]))
    out: dict[date, dict[str, Any]] = {}
    for s in sessions:
        if s["type"] != "hard":
            continue
        day = out.setdefault(
            s["date"],
            {"date": s["date"], "reasons": [], "race": None, "planned": [], "activity_ids": []},
        )
        for reason in s["reasons"]:
            if reason not in day["reasons"]:
                day["reasons"].append(reason)
        if "race" in day["reasons"]:
            day["reasons"] = ["race", *(x for x in day["reasons"] if x != "race")]
        day["race"] = day["race"] or s["race"]
        if s["kind"] and f"plan:{s['kind']}" in s["reasons"] and s["kind"] not in day["planned"]:
            day["planned"].append(s["kind"])
        if s["activity_id"] is not None:
            day["activity_ids"].append(s["activity_id"])
    for day, e in out.items():
        e["training_load"] = rounded(largest.get(day), 1)
    return dict(sorted(out.items()))


def rules() -> dict[str, Any]:
    """The constants of the rules, for the JSON output (``rules``)."""
    return {
        "hard_kinds": list(HARD_KINDS),
        "long_kind": LONG_KIND,
        "race_statuses": list(RACE_STATUSES),
        "aerobic_te_min": AEROBIC_TE_HARD,
        "anaerobic_te_min": ANAEROBIC_TE_HARD,
        "load_quantile": LOAD_QUANTILE,
        "load_history_days": LOAD_HISTORY_DAYS,
        "min_load_history": MIN_LOAD_HISTORY,
    }
