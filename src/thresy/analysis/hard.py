"""One definition of a hard session, for every evaluation that counts them (``hrv``,
``readiness``, ``quality``, ``load``).

A *session* is an activity, a session the athlete logged without a watch (``manual_sessions``,
``coach manual``), a planned workout marked done without either, or a race run without an
activity. Each is typed ``hard``, ``long`` or ``easy`` and says where that came from
(``source``) and why (``reasons``), by the first rule that applies:

1. **Race** (source ``race``, reason ``race``): a race in ``races`` that was run (status in
   :data:`RACE_STATUSES`, or an activity linked). It makes the linked activity hard, else the
   activity of the race's date whose distance is closest to the race's (the longest when the
   race has none), else a logged session of that date chosen the same way, else it counts on
   its own.
2. **Plan** (source ``plan``, reason ``plan:<kind>``): an activity or logged session matched to
   a planned workout (as :func:`thresy.analysis.adherence.match` matches) takes the workout's
   kind: hard for :data:`HARD_KINDS`, long for :data:`LONG_KIND`, easy for every other kind,
   whatever Garmin or the athlete's rating says (the plan said what the session was for). A
   workout of a hard kind or ``long`` marked done without an activity or logged session counts
   too.
3. **Garmin** (source ``garmin``) for an activity without a planned workout (before the plan
   started, or an extra session): hard with at least one intensity signal
   (:data:`INTENSITY_REASONS`):

   * ``zones_4_5``: at least :data:`HARD_Z45_MIN` minutes in Garmin's heart-rate zones 4 and 5;
   * ``anaerobic_te``: Garmin's anaerobic training effect at least :data:`ANAEROBIC_TE_HARD`;
   * ``garmin_label``: Garmin's training-effect label in :data:`HARD_LABELS`;

   else long with ``load_top_decile``: Garmin's training load at or above the
   :data:`LOAD_QUANTILE` quantile of the positive loads of every activity (all sports together)
   in the :data:`LOAD_HISTORY_DAYS` days up to the end of the period, with at least
   :data:`MIN_LOAD_HISTORY` of them (:func:`load_threshold`); a hard session at that load
   carries both reasons. Else easy (source ``none``).
4. **RPE** (source ``manual``) for a logged session without a planned workout: hard with reason
   ``rpe`` when the athlete rated it at least :data:`HARD_RPE` on the CR-10 scale of session
   RPE (Foster et al. 2001), else easy. An unrated logged session is easy (source ``none``):
   it has no Garmin numbers, and a guess would decide too much.

Every session with an activity also carries ``garmin_reasons``, rule 3's reasons whatever rule
typed it, and every logged session its ``rpe`` and ``srpe_load`` (RPE x minutes); an RPE of at
least :data:`HARD_RPE` is an intensity signal like Garmin's (:func:`signals_of`). A planned easy
session with an intensity signal is ``harder_than_planned``. Garmin's aerobic training effect is
shown (``aerobic_te``) but is no signal: it rises with duration, so steady and long runs reach
the values of hard ones.

Two questions are answered from the same classification: :func:`classify` (``quality``,
``load``) says which sessions were meant to be hard, :func:`hard_days` (``hrv``,
``readiness``) which days strained the body: a session typed hard or long, a race, or a session
with an intensity signal (Garmin's, or an RPE of at least :data:`HARD_RPE`), whatever the plan
said.

The training effects come from the summary columns, else from Garmin's summary in ``raw``;
zone times and the label from ``raw``. Sessions without an activity or logged session (a
workout marked done, a race on its own) count under every sport filter. Definitions:
docs/analysis.md#hard-sessions. Standard library and psycopg only.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from thresy.analysis import adherence
from thresy.analysis.fmt import rounded
from thresy.analysis.shared import raw_number

Conn = Any
AUTO: Any = object()
"""Default of ``threshold``: :func:`load_threshold` of the period's last day."""

HARD_KINDS: tuple[str, ...] = ("threshold", "intervals", "hills", "tempo", "fartlek", "race")
"""Planned-workout kinds (``coach plan --kind``) that make a session hard."""
LONG_KIND = "long"
"""The kind of a long run: typed ``long``, counted apart from the hard sessions."""
RACE_STATUSES: tuple[str, ...] = ("done", "dnf")
"""Races that count: run (done) or started (dnf); a race with an activity linked counts too."""
HARD_Z45_MIN = 10
"""Minutes in Garmin's heart-rate zones 4 and 5 (``hrTimeInZone_4`` + ``_5``) from which an
unplanned session is hard: a threshold or interval session spends that long there, a steady
or long run seldom does."""
ANAEROBIC_TE_HARD = 2.0
"""Garmin's anaerobic training effect from which an unplanned session is hard (2.0 starts
Garmin's "maintaining" band of anaerobic capacity)."""
HARD_LABELS: tuple[str, ...] = ("LACTATE_THRESHOLD", "VO2MAX", "ANAEROBIC_CAPACITY", "SPEED")
"""Garmin's training-effect labels (``trainingEffectLabel``) that make an unplanned session
hard. ``TEMPO`` and ``AEROBIC_BASE`` are left out: Garmin gives them to steady runs, long runs
among them, by their aerobic effect, which rises with duration; ``RECOVERY`` is easy."""
INTENSITY_REASONS: tuple[str, ...] = ("zones_4_5", "anaerobic_te", "garmin_label", "rpe")
"""Reasons that say a session was intense: rule 3's Garmin signals and rule 4's RPE;
``load_top_decile`` alone says only that it was big (a long session)."""
HARD_RPE = 7
"""The session RPE from which a logged session is hard. Session RPE is the athlete's rating of
the whole session on Foster's modified CR-10 scale, asked about 30 minutes after it (Foster et
al. 2001): 5 is "hard", 7 "very hard", 10 "maximal". The cut at 7 ("very hard" or more) is
this project's choice, not a published one. A logged session has no heart rate, so its rating
is the only intensity signal there is."""
LOAD_QUANTILE = 0.9
"""An unplanned session without an intensity signal is long when its training load is at or
above this quantile of the athlete's own loads (at or above, so that a value many sessions
share at the top still counts; loads of 0 are left out, so that sports Garmin gives no load do
not lower the quantile)."""
LOAD_HISTORY_DAYS = 365
"""The quantile is taken over the activities of this many days up to the end of the period."""
MIN_LOAD_HISTORY = 20
"""Fewer activities with a load in that year: the load rule is not used."""


def load_threshold(conn: Conn, end: date) -> dict[str, Any]:
    """The training load of ``load_top_decile``: the :data:`LOAD_QUANTILE` quantile of the
    positive loads of every activity in the :data:`LOAD_HISTORY_DAYS` days up to ``end``.
    ``training_load`` is None with fewer than :data:`MIN_LOAD_HISTORY` of them."""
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
    """Rule 3's reasons for an activity (empty: none), the intensity signals first; the keys
    used are ``z45_min``, ``anaerobic_te``, ``te_label`` and ``training_load``. ``threshold``
    is :func:`load_threshold`'s ``training_load``."""
    reasons = []
    z45, anaerobic = activity.get("z45_min"), activity.get("anaerobic_te")
    if z45 is not None and z45 >= HARD_Z45_MIN:
        reasons.append("zones_4_5")
    if anaerobic is not None and anaerobic >= ANAEROBIC_TE_HARD:
        reasons.append("anaerobic_te")
    if activity.get("te_label") in HARD_LABELS:
        reasons.append("garmin_label")
    load = activity.get("training_load")
    if threshold is not None and load is not None and load > 0 and load >= threshold:
        reasons.append("load_top_decile")
    return reasons


def _plan_type(kind: str | None) -> str:
    return "hard" if kind in HARD_KINDS else "long" if kind == LONG_KIND else "easy"


def intense(reasons: Sequence[str]) -> bool:
    """Whether reasons hold an intensity signal (:data:`INTENSITY_REASONS`)."""
    return any(r in INTENSITY_REASONS for r in reasons)


def rpe_hard(rpe: Any) -> bool:
    """Whether a session RPE makes a logged session hard (:data:`HARD_RPE`)."""
    return rpe is not None and rpe >= HARD_RPE


def signals_of(session: dict[str, Any]) -> list[str]:
    """The intensity and size signals of a session whatever rule typed it: its Garmin reasons,
    and ``rpe`` for a logged session rated at least :data:`HARD_RPE`."""
    return [*session["garmin_reasons"], *(["rpe"] if rpe_hard(session.get("rpe")) else [])]


def _session(**values: Any) -> dict[str, Any]:
    keys = ("date", "activity_id", "sport", "name", "distance_km", "time_s", "training_load",
            "aerobic_te", "anaerobic_te", "z45_min", "te_label", "workout_id", "title", "kind",
            "how", "race", "type", "source", "reasons", "garmin_reasons",
            "harder_than_planned", "manual_id", "rpe", "srpe_load")  # fmt: skip
    out = {key: values.get(key) for key in keys}
    out["reasons"] = out["reasons"] or []
    out["garmin_reasons"] = out["garmin_reasons"] or []
    out["harder_than_planned"] = False
    return out


def _intensity(conn: Conn, ids: Sequence[int]) -> dict[int, dict[str, Any]]:
    """Minutes in Garmin's heart-rate zones 4 and 5 and the training-effect label, by id."""
    if not ids:
        return {}
    rows = conn.execute(
        f"""SELECT id, {raw_number("hrTimeInZone_4", None)} AS z4,
                   {raw_number("hrTimeInZone_5", None)} AS z5,
                   raw->>'trainingEffectLabel' AS label
              FROM activities WHERE id = ANY(%s)""",
        (list(ids),),
    ).fetchall()
    out = {}
    for r in rows:
        zones = [float(v) for v in (r["z4"], r["z5"]) if v is not None]
        z45 = sum(zones) / 60 if zones else None
        out[r["id"]] = {"z45_min": z45, "te_label": r["label"] or None}
    return out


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
    ``training_load``, ``aerobic_te``, ``anaerobic_te``, ``z45_min`` (minutes in heart-rate
    zones 4 and 5), ``te_label`` (Garmin's training-effect label), ``workout_id``, ``title`` and
    ``kind`` (of the planned workout), ``how`` (``linked``, ``auto`` or ``marked``, for planned
    sessions), ``race`` (its name), ``type``, ``source`` (``race``, ``plan``, ``garmin``,
    ``manual`` or ``none``), ``reasons``, ``garmin_reasons`` (rule 3's, for every activity),
    ``harder_than_planned`` (a planned easy session with an intensity signal), and for a logged
    session ``manual_id``, ``rpe`` and ``srpe_load`` (its ``name`` is the kind the athlete
    named). ``sports`` keeps the activities and logged sessions of those families (sessions
    without either stay). ``today`` (default ``end``) decides which workouts may still be
    matched; ``threshold`` is the load of ``load_top_decile`` (default :func:`load_threshold` of
    ``end``; None switches it off)."""
    if threshold is AUTO:
        threshold = load_threshold(conn, end)["training_load"]
    matched = adherence.match(conn, start, end, today or end)
    workouts = {w["id"]: w for w in matched["workouts"]}
    sessions: list[dict[str, Any]] = []
    by_activity: dict[int, dict[str, Any]] = {}
    extra = _intensity(conn, [a["id"] for a in matched["activities"]])
    for a in matched["activities"]:
        signals = extra.get(a["id"], {})
        z45 = signals.get("z45_min")
        garmin = garmin_reasons({**a, **signals}, threshold)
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
            z45_min=rounded(z45, 1),
            te_label=signals.get("te_label"),
            garmin_reasons=garmin,
        )
        w = workouts.get(a["workout_id"]) if a["workout_id"] is not None else None
        if w is not None:
            item.update(workout_id=w["id"], title=w["title"], kind=w["kind"], how=w["how"])
            item.update(type=_plan_type(w["kind"]), source="plan", reasons=[f"plan:{w['kind']}"])
        elif garmin:
            item.update(type="hard" if intense(garmin) else "long", source="garmin")
            item["reasons"] = list(garmin)
        else:
            item.update(type="easy", source="none")
        sessions.append(item)
        by_activity[a["id"]] = item
    logged = []
    for m in matched["manual"]:
        item = _session(
            date=m["local_date"],
            manual_id=m["id"],
            sport=m["sport"],
            name=m["kind"],
            distance_km=round(float(m["distance_m"] or 0) / 1000, 1),
            time_s=round(float(m["time_s"] or 0)),
            rpe=m["rpe"],
            srpe_load=srpe_load(m["rpe"], m["time_s"]),
        )
        w = workouts.get(m["workout_id"]) if m["workout_id"] is not None else None
        if w is not None:
            item.update(workout_id=w["id"], title=w["title"], kind=w["kind"], how=w["how"])
            item.update(type=_plan_type(w["kind"]), source="plan", reasons=[f"plan:{w['kind']}"])
        elif rpe_hard(m["rpe"]):
            item.update(type="hard", source="manual", reasons=["rpe"])
        else:
            item.update(type="easy", source="manual" if m["rpe"] is not None else "none")
        sessions.append(item)
        logged.append(item)
    for w in matched["workouts"]:
        kind_type = _plan_type(w["kind"])
        if (
            w["state"] == "done"
            and w["activity"] is None
            and w["manual"] is None
            and kind_type != "easy"
        ):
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
        target = by_activity.get(r["activity_id"]) or _race_activity(
            r, [*by_activity.values(), *logged]
        )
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
    for s in sessions:
        s["harder_than_planned"] = (
            s["source"] == "plan" and s["type"] == "easy" and intense(signals_of(s))
        )
    if sports is not None:
        keep = set(sports)
        sessions = [
            s
            for s in sessions
            if (s["activity_id"] is None and s["manual_id"] is None) or s["sport"] in keep
        ]
    sessions.sort(key=lambda s: (s["date"], s["activity_id"] or 0, s["manual_id"] or 0))
    return sessions


def srpe_load(rpe: Any, time_s: Any) -> float | None:
    """Session RPE load: RPE x minutes (Foster et al. 2001), None without a rating."""
    if rpe is None or time_s is None:
        return None
    return round(float(rpe) * float(time_s) / 60, 1)


def _races(conn: Conn, start: date, end: date) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT date, name, distance_km, activity_id FROM races WHERE date BETWEEN %s AND %s"
        " AND (status = ANY(%s) OR activity_id IS NOT NULL) ORDER BY date, id",
        (start, end, list(RACE_STATUSES)),
    ).fetchall()


def _race_activity(race: dict[str, Any], sessions: Any) -> dict[str, Any] | None:
    """The session of the race's date closest to its distance (the longest without one),
    activities before logged sessions."""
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


def strain(session: dict[str, Any]) -> list[str]:
    """Why a session strained the body (empty: it did not): its own reasons when it is typed
    hard or long (a race, the plan, rule 3 or 4), and its :func:`signals_of` (Garmin's reasons, a
    hard RPE) whatever the plan said."""
    own = session["reasons"] if session["type"] in ("hard", "long") else []
    return list(dict.fromkeys([*own, *signals_of(session)]))


def hard_days(
    conn: Conn,
    start: date,
    end: date,
    *,
    today: date | None = None,
    threshold: float | None = AUTO,
) -> dict[date, dict[str, Any]]:
    """The days from ``start`` to ``end`` that strained the body (every sport), keyed by date:
    a day with a session typed hard or long, a race, or a session with an intensity signal
    (Garmin's, or a hard RPE) or ``load_top_decile`` whatever the plan said (:func:`strain`).

    Each day: ``date``, ``type`` (``hard`` with a race, a hard session or an intensity signal,
    else ``long``), ``reasons`` (of its sessions, ``race`` first), ``race`` (its name),
    ``planned`` (the planned kinds typed hard or long), ``activity_ids``, ``manual_ids`` (the
    logged sessions that strained), ``rpe`` (their highest rating, None without one) and
    ``training_load`` (the day's largest, of every activity that day)."""
    sessions = classify(conn, start, end, today=today, threshold=threshold)
    largest: dict[date, float] = {}
    for s in sessions:
        if s["training_load"] is not None:
            largest[s["date"]] = max(largest.get(s["date"], 0.0), float(s["training_load"]))
    out: dict[date, dict[str, Any]] = {}
    for s in sessions:
        reasons = strain(s)
        if not reasons:
            continue
        day = out.setdefault(
            s["date"],
            {
                "date": s["date"],
                "type": "long",
                "reasons": [],
                "race": None,
                "planned": [],
                "activity_ids": [],
                "training_load": None,
                "manual_ids": [],
                "rpe": None,
            },
        )
        if s["type"] == "hard" or intense(signals_of(s)):
            day["type"] = "hard"
        for reason in reasons:
            if reason not in day["reasons"]:
                day["reasons"].append(reason)
        if "race" in day["reasons"]:
            day["reasons"] = ["race", *(x for x in day["reasons"] if x != "race")]
        day["race"] = day["race"] or s["race"]
        planned = s["kind"] and s["type"] != "easy" and f"plan:{s['kind']}" in s["reasons"]
        if planned and s["kind"] not in day["planned"]:
            day["planned"].append(s["kind"])
        if s["activity_id"] is not None:
            day["activity_ids"].append(s["activity_id"])
        if s["manual_id"] is not None:
            day["manual_ids"].append(s["manual_id"])
            if s["rpe"] is not None:
                day["rpe"] = max(day["rpe"] or 0, s["rpe"])
    for day, e in out.items():
        e["training_load"] = rounded(largest.get(day), 1)
    return dict(sorted(out.items()))


def rules() -> dict[str, Any]:
    """The constants of the rules, for the JSON output (``rules``)."""
    return {
        "hard_kinds": list(HARD_KINDS),
        "long_kind": LONG_KIND,
        "race_statuses": list(RACE_STATUSES),
        "zones_4_5_min": HARD_Z45_MIN,
        "anaerobic_te_min": ANAEROBIC_TE_HARD,
        "hard_labels": list(HARD_LABELS),
        "load_quantile": LOAD_QUANTILE,
        "load_history_days": LOAD_HISTORY_DAYS,
        "min_load_history": MIN_LOAD_HISTORY,
        "hard_rpe": HARD_RPE,
    }
