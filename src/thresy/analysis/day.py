"""How active and how stressful a day was, against the athlete's usual day of the same kind.

``coach analysis day`` shows one day or several; the night context adds the evening's day as
its ``day`` fact (:mod:`thresy.analysis.night_context`). Definitions and sources:
docs/analysis/recovery.md (day).

**The day.** The view ``daily_activity`` (migration 0014) holds Garmin's daily summary of each
calendar day. Its ``day`` is ``wellness_daily.wake_date``, and the sync stores in that row the
summary Garmin returns for the same date, so "the day D" is calendar day D, midnight to
midnight, and the night to D shares its row.

**Kind.** ``training`` when an activity of any sport (its ``local_date``) or a session logged
with ``coach manual`` (its ``date``) is on D, else ``rest``; ``sessions`` lists them with sport,
kind (Garmin's type, or the kind logged), duration and the activity's step count.

**Activity on a training day.** The day's totals (steps, active time, intensity minutes, floors,
calories, :data:`ACTIVITY_TOTALS`) mostly measure the session on a training day, so there they
are shown with the usual value but not judged. How active the day was besides the sessions is
judged instead: ``steps_outside_judged``, the steps outside the sessions against the same value
on the training days before that have it. When the day's steps outside the sessions cannot be
computed, the training day has no activity judgement (``activity_note`` says why). Rest days are
judged on their totals.

**The own normal.** Each value against the same measure on the days of the same kind among the
:data:`NORMAL_DAYS` before D (``D - 60`` to ``D - 1``), without partial days and days that lack
the value: ``median``, ``p10`` and ``p90`` (linear interpolation,
:func:`thresy.analysis.own_history.percentile`). ``high`` at or above p90 and above the median,
``low`` at or below p10 and below the median: the rule of the night context's stress, mirrored
for low, so a flat history has neither. With fewer than :data:`MIN_DAYS` such days a value is
not judged (``p10``, ``p90``, ``high`` and ``low`` are None).

**Partial days** (``partial``): today, and a past day until the sync has read its stats
``COACH_SYNC_STEPS_FINAL_AFTER_H`` hours after it ended (:mod:`thresy.analysis.provisional`,
the rule of the provisional resting heart rate). On such a day a total can still grow and a
lowest value still fall: a measure that only rises during a day is not judged low, one that
only falls (``bb_low``) not high, and the average stress not at all.

**Steps outside sessions** (``steps_outside_sessions``): the day's steps minus the step counts
of its activities (``steps`` of Garmin's activity summary; Garmin's daily count includes the
steps taken during activities). None, with the reason in ``steps_outside_note``, when an
activity of the day has no step count, a session was logged by hand (the watch may have counted
its steps or not), a multisport activity is on the day (its legs may be activities of their
own) or the activities hold more steps than the day.

**Body Battery** is judged against the own normal like every other value (``bb_low`` low:
lower than usual). ``in_low_band`` says whether the lowest value lay in Garmin's low band (at or
below :data:`BB_LOW`); it is information beside the value, never a flag or a finding on its own:
most days of most athletes reach it.

``findings`` say in short sentences what stood out: facts, never causes.

Standard library only.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from thresy.analysis import provisional
from thresy.analysis import recovery_common as rc
from thresy.analysis.own_history import percentile
from thresy.analysis.shared import raw_number

NORMAL_DAYS = rc.BASELINE_DAYS
"""A day is compared with the days of the same kind among this many days before it."""
MIN_DAYS = rc.MIN_BASELINE_VALUES
"""Fewer comparison days with a value than this: the value is not judged."""
HIGH_Q = 0.9
"""A value at or above this quantile of the comparison days (and above their median) is high."""
LOW_Q = 0.1
"""A value at or below this quantile of the comparison days (and below their median) is low."""
BB_LOW = 25
"""The top of Garmin's low band of Body Battery: Garmin's manuals split the range 0-100 into four
bands of reserve energy, 0-25 low, 26-50 medium, 51-75 high and 76-100 very high (Garmin Venu
owner's manual, "Body Battery"). Shown as ``in_low_band``, not judged."""

TRAINING, REST = "training", "rest"
UP, DOWN, BOTH, FIXED = "up", "down", "both", "fixed"
"""How a measure can still change during a partial day: it only rises (a total, a highest
value), only falls (a lowest value), either (an average), or not at all (Body Battery at
wake)."""


@dataclass(frozen=True)
class Measure:
    key: str
    digits: int
    changes: str


MEASURES: tuple[Measure, ...] = (
    Measure("steps", 0, UP),
    Measure("active_time_min", 1, UP),
    Measure("active_min", 1, UP),
    Measure("highly_active_min", 1, UP),
    Measure("sedentary_min", 1, UP),
    Measure("intensity_min", 0, UP),
    Measure("moderate_intensity_min", 0, UP),
    Measure("vigorous_intensity_min", 0, UP),
    Measure("floors_up", 1, UP),
    Measure("active_kcal", 0, UP),
    Measure("stress_avg", 0, BOTH),
    Measure("stress_max", 0, UP),
    Measure("stress_rest_min", 1, UP),
    Measure("stress_low_min", 1, UP),
    Measure("stress_medium_min", 1, UP),
    Measure("stress_high_min", 1, UP),
    Measure("bb_at_wake", 0, FIXED),
    Measure("bb_high", 0, UP),
    Measure("bb_low", 0, DOWN),
    Measure("bb_charged", 0, UP),
    Measure("bb_drained", 0, UP),
)
"""The measures judged, in output order. ``active_time_min`` is ``active_min`` plus
``highly_active_min`` (Garmin's two buckets of time on the move); the others are columns of
``daily_activity``."""

ACTIVITY_TOTALS = frozenset(
    {
        "steps",
        "active_time_min",
        "active_min",
        "highly_active_min",
        "sedentary_min",
        "intensity_min",
        "moderate_intensity_min",
        "vigorous_intensity_min",
        "floors_up",
        "active_kcal",
    }
)
"""The day's activity totals: on a training day the sessions are in them, so they are shown but
not judged there."""

NOTE = "facts about the day against the athlete's usual day of the same kind, not their causes"


# Reading ----------------------------------------------------------------------------------------

DAY_SQL = """
SELECT * FROM daily_activity WHERE day BETWEEN %s AND %s ORDER BY day
"""
SESSIONS_SQL = f"""
SELECT t.local_date AS date, t.sport, t.type AS kind, t.source, t.id AS activity_id,
       t.manual_id, coalesce(t.duration_s, t.moving_s) AS duration_s,
       {raw_number("steps")} AS steps
FROM training_log t LEFT JOIN activities a ON a.id = t.id
WHERE t.local_date BETWEEN %s AND %s
ORDER BY t.local_date, t.start_local NULLS LAST, t.id NULLS LAST, t.manual_id
"""
LATEST_SQL = """
SELECT max(day) AS day FROM daily_activity
WHERE day <= %s AND (steps IS NOT NULL OR stress_avg IS NOT NULL OR bb_low IS NOT NULL
                     OR active_min IS NOT NULL)
"""


def load(conn: Any, first: date, last: date) -> tuple[dict[date, dict], dict[date, list[dict]]]:
    """The ``daily_activity`` rows and the sessions (activities and logged ones) of ``first`` to
    ``last``, keyed by day."""
    rows = {r["day"]: dict(r) for r in conn.execute(DAY_SQL, (first, last)).fetchall()}
    sessions: dict[date, list[dict]] = {}
    for r in conn.execute(SESSIONS_SQL, (first, last)).fetchall():
        sessions.setdefault(r["date"], []).append(
            {
                "sport": r["sport"],
                "kind": r["kind"],
                "duration_s": rc.rounded(r["duration_s"], 0),
                "source": "manual" if r["manual_id"] is not None else "garmin",
                "activity_id": r["activity_id"],
                "manual_id": r["manual_id"],
                "steps": int(r["steps"]) if r["steps"] is not None else None,
            }
        )
    return rows, sessions


def partial_days(
    conn: Any, days: Iterable[date], zone: ZoneInfo, now: datetime | None = None
) -> set[date]:
    """The days among ``days`` whose numbers can still change (:mod:`provisional`)."""
    state = conn.execute(provisional.STATE_SQL, (provisional.WELLNESS_FETCHED,)).fetchone()
    return provisional.provisional_days(
        state["value"] if state else None,
        list(days),
        today=(now or datetime.now(UTC)).astimezone(zone).date(),
        zone=zone,
    )


def latest_with_data(conn: Any, day: date) -> date | None:
    """The newest day up to ``day`` with a daily summary."""
    row = conn.execute(LATEST_SQL, (day,)).fetchone()
    return row["day"] if row else None


# Judging ----------------------------------------------------------------------------------------


def _finite(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def values(row: Mapping[str, Any] | None) -> dict[str, float | None]:
    """The measures of one ``daily_activity`` row (all None without a row)."""
    row = row or {}
    out = {m.key: _finite(row.get(m.key)) for m in MEASURES if m.key != "active_time_min"}
    active, highly = out["active_min"], out["highly_active_min"]
    out["active_time_min"] = (
        None if active is None and highly is None else (active or 0) + (highly or 0)
    )
    return out


def has_data(row: Mapping[str, Any] | None) -> bool:
    return any(v is not None for v in values(row).values())


def judged(
    value: float | None,
    history: Iterable[float | None],
    *,
    digits: int = 0,
    partial: bool = False,
    changes: str = FIXED,
    judge: bool = True,
) -> dict[str, Any]:
    """``value`` against the comparison days' values (see the module docstring); with
    ``judge=False`` only the median and the range, never high or low."""
    xs = sorted(x for x in (_finite(h) for h in history) if x is not None)
    enough = len(xs) >= MIN_DAYS
    median = percentile(xs, 0.5)
    p10 = percentile(xs, LOW_Q) if enough else None
    p90 = percentile(xs, HIGH_Q) if enough else None
    high = low = None
    if judge and value is not None and p10 is not None and p90 is not None and median is not None:
        high = value >= p90 and value > median
        low = value <= p10 and value < median
        if partial and changes in (UP, BOTH):
            low = None  # the day is not over: a total can still grow
        if partial and changes in (DOWN, BOTH):
            high = None  # a lowest value can still fall, an average either way
    return {
        "value": rc.rounded(value, digits),
        "n": len(xs),
        "median": rc.rounded(median, digits),
        "p10": rc.rounded(p10, digits),
        "p90": rc.rounded(p90, digits),
        "high": high,
        "low": low,
    }


def kind_of(sessions: list[Mapping[str, Any]] | None) -> str:
    return TRAINING if sessions else REST


def steps_outside(
    steps: float | None, sessions: list[Mapping[str, Any]]
) -> tuple[int | None, int | None, str | None]:
    """``(steps in the activities, steps outside the sessions, why None)``."""
    if steps is None:
        return None, None, "no step count for the day"
    if any(s["source"] == "manual" for s in sessions):
        return None, None, "a session logged by hand: the watch may or may not have counted it"
    if any(s["sport"] == "multisport" for s in sessions):
        return None, None, "a multisport activity: its legs may be activities of their own"
    if any(s["steps"] is None for s in sessions):
        return None, None, "an activity without a step count"
    inside = sum(int(s["steps"]) for s in sessions)
    if inside > steps:
        return inside, None, "the activities hold more steps than the day"
    return inside, int(steps) - inside, None


def body_battery(v: Mapping[str, float | None]) -> dict[str, Any]:
    """The day's Body Battery; ``in_low_band``: the lowest value in Garmin's low band."""
    low = v["bb_low"]
    return {
        "at_wake": rc.rounded(v["bb_at_wake"], 0),
        "high": rc.rounded(v["bb_high"], 0),
        "low": rc.rounded(low, 0),
        "charged": rc.rounded(v["bb_charged"], 0),
        "drained": rc.rounded(v["bb_drained"], 0),
        "in_low_band": low <= BB_LOW if low is not None else None,
    }


def evaluate(
    day: date,
    rows: Mapping[date, Mapping[str, Any]],
    sessions: Mapping[date, list[Mapping[str, Any]]],
    partial: set[date],
) -> dict[str, Any]:
    """One day against the days of its kind before it (see the module docstring); ``rows`` and
    ``sessions`` must cover the :data:`NORMAL_DAYS` before ``day``."""
    own = values(rows.get(day))
    todays = list(sessions.get(day, []))
    kind = kind_of(todays)
    is_partial = day in partial
    first = day - timedelta(days=NORMAL_DAYS)
    compared = [
        d
        for d in rc.date_range(first, day - timedelta(days=1))
        if d in rows and d not in partial and kind_of(sessions.get(d)) == kind
    ]
    training = kind == TRAINING
    measures = {
        m.key: judged(
            own[m.key],
            (values(rows[d])[m.key] for d in compared),
            digits=m.digits,
            partial=is_partial,
            changes=m.changes,
            judge=not (training and m.key in ACTIVITY_TOTALS),
        )
        for m in MEASURES
    }
    inside, outside, why = steps_outside(own["steps"], todays)
    outside_judged = None
    if training:
        outside_judged = judged(
            outside,
            (steps_outside(values(rows[d])["steps"], sessions[d])[1] for d in compared),
            partial=is_partial,
            changes=UP,
        )
    out: dict[str, Any] = {
        "date": day,
        "weekday": day.strftime("%a"),
        "kind": kind,
        "partial": is_partial,
        "has_data": any(v is not None for v in own.values()),
        "sessions": todays,
        "comparison": {
            "kind": kind,
            "from": first,
            "to": day - timedelta(days=1),
            "days": sum(1 for d in compared if has_data(rows[d])),
        },
        "measures": measures,
        "step_goal": rc.rounded(_finite((rows.get(day) or {}).get("step_goal")), 0),
        "steps_in_sessions": inside,
        "steps_outside_sessions": outside,
        "steps_outside_note": why,
        "steps_outside_judged": outside_judged,
        "activity_note": activity_note(kind, outside, why),
        "body_battery": body_battery(own),
        "flags": [
            f"{key} {word}"
            for key, j in [*measures.items(), ("steps_outside_sessions", outside_judged)]
            if j is not None
            for word in ("high", "low")
            if j[word]
        ],
    }
    out["labels"] = labels(out)
    out["findings"] = findings(out)
    return out


def activity_note(kind: str, outside: int | None, why: str | None) -> str:
    """How the day's activity is judged, in words."""
    if kind == REST:
        return "a rest day: the day's totals are judged against the rest days"
    if outside is not None:
        return (
            "a training day: the totals include the sessions and are not judged; the steps"
            " outside the sessions are judged against the training days"
        )
    return (
        "a training day without steps outside the sessions"
        f" ({why or 'not known'}): its activity is not judged"
    )


def _any(flags: Iterable[bool | None]) -> bool | None:
    """True if any is true, False if every judged one is false, None if none was judged."""
    seen = [f for f in flags if f is not None]
    return any(seen) if seen else None


def unusually_active(result: Mapping[str, Any]) -> bool | None:
    """A rest day: steps or active time high. A training day: the steps outside the sessions
    high (None when they cannot be computed)."""
    if result["kind"] == TRAINING:
        judged_outside = result["steps_outside_judged"]
        return judged_outside["high"] if judged_outside else None
    m = result["measures"]
    return _any([m["steps"]["high"], m["active_time_min"]["high"]])


def stressful(result: Mapping[str, Any]) -> bool | None:
    m = result["measures"]
    return _any([m["stress_high_min"]["high"], m["stress_avg"]["high"]])


def labels(result: Mapping[str, Any]) -> list[str]:
    """Short words for what stood out: ``active`` (on a training day: besides the sessions),
    ``stressful``, ``BB low`` (lower than usual)."""
    out = []
    if unusually_active(result):
        out.append("active")
    if stressful(result):
        out.append("stressful")
    if result["measures"]["bb_low"]["low"]:
        out.append("BB low")
    return out


# Text -------------------------------------------------------------------------------------------


def steps_text(value: float | None) -> str:
    """``24800`` -> ``"24,800"``."""
    return "-" if value is None else f"{round(value):,}"


def minutes_text(value: float | None) -> str:
    """``220`` -> ``"3 h 40 min"``, ``45`` -> ``"45 min"``, ``120`` -> ``"2 h"``."""
    if value is None:
        return "-"
    total = round(value)
    hours, minutes = divmod(total, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h" + (f" {minutes} min" if minutes else "")


def _number(value: float | None) -> str:
    return "-" if value is None else f"{round(value)}"


def findings(result: Mapping[str, Any]) -> list[str]:
    """What stood out, in short sentences with the usual value (the median of the comparison
    days); facts, never causes."""
    m, kind, out = result["measures"], result["kind"], []

    def part(key: str, show: Any, unit: str, word: str = "high") -> str | None:
        j = m[key]
        if not j[word]:
            return None
        return f"{show(j['value'])}{unit} (usual {show(j['median'])})"

    if unusually_active(result) and kind == TRAINING:
        j = result["steps_outside_judged"]
        one = len(result["sessions"]) == 1
        out.append(
            f"an unusually active day besides the {'session' if one else 'sessions'}:"
            f" {steps_text(j['value'])} steps outside {'it' if one else 'them'}"
            f" (usual {steps_text(j['median'])})"
        )
    elif unusually_active(result):
        parts = [
            part("steps", steps_text, " steps"),
            part("active_time_min", minutes_text, " active"),
            part("intensity_min", _number, " intensity minutes"),
        ]
        out.append(f"an unusually active {kind} day: " + ", ".join(p for p in parts if p))
    if stressful(result):
        parts = [
            part("stress_high_min", _number, " min high stress"),
            part("stress_avg", _number, " average stress"),
        ]
        out.append("a stressful day: " + ", ".join(p for p in parts if p))
    bb, low = result["body_battery"], m["bb_low"]
    if low["low"]:
        band = f", in Garmin's low band ({BB_LOW} or less)" if bb["in_low_band"] else ""
        out.append(
            f"Body Battery lower than usual: {_number(bb['low'])} at its lowest"
            f" (usual {_number(low['median'])}){band}"
        )
    wake = m["bb_at_wake"]
    if wake["low"]:
        out.append(
            f"Body Battery at wake lower than usual: {_number(wake['value'])}"
            f" (usual {_number(wake['median'])})"
        )
    return out


# The evaluations --------------------------------------------------------------------------------


def constants() -> dict[str, Any]:
    return {
        "normal_days": NORMAL_DAYS,
        "min_days": MIN_DAYS,
        "low_quantile": LOW_Q,
        "high_quantile": HIGH_Q,
        "bb_low_band": BB_LOW,
    }


def days(
    conn: Any, last: date, n: int, *, zone: ZoneInfo, now: datetime | None = None
) -> dict[str, Any]:
    """The days ``last - n + 1`` to ``last``, each against its own normal."""
    first = last - timedelta(days=n - 1)
    since = first - timedelta(days=NORMAL_DAYS)
    rows, sessions = load(conn, since, last)
    partial = partial_days(conn, rc.date_range(since, last), zone, now)
    return {
        "from": first,
        "to": last,
        "days": [evaluate(d, rows, sessions, partial) for d in rc.date_range(first, last)],
        "constants": constants(),
        "note": NOTE,
    }


def day(conn: Any, on: date, *, zone: ZoneInfo, now: datetime | None = None) -> dict[str, Any]:
    """One day against its own normal; ``latest_with_data`` names the newest day with a daily
    summary when this one has none."""
    result = days(conn, on, 1, zone=zone, now=now)
    out = result["days"][0]
    if not out["has_data"]:
        out["latest_with_data"] = latest_with_data(conn, on)
    out["constants"] = result["constants"]
    out["note"] = NOTE
    return out


def night_fact(result: Mapping[str, Any]) -> dict[str, Any] | None:
    """The ``day`` fact of the night context: the evening's day, or None without a summary."""
    if not result["has_data"]:
        return None
    m = result["measures"]

    def pair(key: str) -> dict[str, Any]:
        j = m[key]
        return {"value": j["value"], "median": j["median"], "n": j["n"]}

    outside = result["steps_outside_judged"]
    return {
        "date": result["date"],
        "kind": result["kind"],
        "partial": result["partial"],
        "steps": pair("steps"),
        "steps_outside_sessions": (
            {"value": outside["value"], "median": outside["median"], "n": outside["n"]}
            if outside
            else None
        ),
        "active_time_min": pair("active_time_min"),
        "stress_high_min": pair("stress_high_min"),
        "bb_low": pair("bb_low"),
        "unusually_active": unusually_active(result),
        "high_stress": m["stress_high_min"]["high"],
        "bb_lower_than_usual": m["bb_low"]["low"],
        "bb_in_low_band": result["body_battery"]["in_low_band"],
        "findings": result["findings"],
    }
