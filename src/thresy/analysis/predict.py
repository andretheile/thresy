"""A race-time prediction from the athlete's own maximal efforts, as a range.

**Candidates** (:func:`gather`): everything from the 365 days (:data:`WINDOW_DAYS`) before the
race day (``--date``, default today; results from the race day itself are never used, so a
prediction for a past race uses what was known before it):

* race results in ``races`` (status ``done``, with a time and a distance; the official time when
  there is one, else the watch time), for runs or races without a linked activity;
* the best 5 km, 10 km, half and marathon in Garmin's summaries (``fastestSplit_<m>``,
  :data:`BEST_DISTANCES_M`) of the activities that are not race candidates (a 5 km split of a
  10 km race is no 5 km race).

**Terrain.** Every candidate with per-second data is put onto flat ground: its time divided by
the cost factor of its course (:func:`thresy.analysis.terrain.course_cost`, Minetti et al. 2002)
over the whole race, or over the stretch where the best was run (found again in the records). A
candidate without records keeps its time (``terrain_factor`` null) and counts as road.

**Which candidates count** (:func:`select`); every one left out is listed with its reason:

1. *Road against trail: like with like.* Minetti's cost is measured on a treadmill; on
   technical ground, mud and long descents a race costs much more than it says, so a trail or
   mountain result does not translate to the road, nor a road result to the trail. A candidate
   on a course with a cost factor above :data:`ROAD_MAX_COST` (1.05, about +2 % gradient
   throughout or a rolling course with long climbs) or of a trail type (:data:`TRAIL_TYPES`)
   counts only when ``--course`` is itself such a course (cost factor above 1.05). For such a
   course the road results are left out when there are trail or hilly ones; without any, the
   road results are used and a note says the answer is likely too fast.
2. *Races always count; bests only when maximal.* A race marked done is a maximal effort on its
   day, even when it is slower than an earlier one: form changes, and the recency weights
   follow it. A best inside a training run may be far from all-out, so only bests are tested.
   Every candidate is carried to the target distance D with Riegel's exponent 1.06:
   ``flat time · (D / d)^1.06`` (``equivalent_s``). A best is compared with the fastest
   equivalent among the races within :data:`RACE_SPAN_DAYS` (90) days of it, the form of that
   time; without a race in that span, with the fastest of all candidates (``reference``). It
   counts when its equivalent is within :data:`ENVELOPE_PCT` (3 %) of the reference, widened by
   ``(longer / shorter distance)^``:data:`EXPONENT_SLACK` between the two: individual exponents
   differ from 1.06 (most runners lose more than 1.06 says over longer distances), so a half at
   the same effort as a 10 km looks a little slower than its 1.06 equivalent. The other bests
   are left out as sub-maximal.

**Weights**, for the inputs that count: a weight halves every :data:`HALF_LIFE_DAYS` days of age
(``0.5 ** (age / 90)``); a best from a training run counts :data:`BEST_WEIGHT` of a race. The
output gives every input's weight as a share of the total.

**The exponent.** Riegel's model t = a · d^b (Riegel 1981, "Athletic records and human
endurance", American Scientist 69:285-290) is fitted to the flat times of the inputs by weighted
least squares on log t = log a + b log d. The fitted b is used when the inputs span at least
:data:`MIN_DISTANCE_RATIO` in distance and b lies within :data:`EXPONENT_RANGE`; otherwise b =
:data:`RIEGEL_EXPONENT` (1.06) and only a is fitted.

**The prediction** for distance D on the flat is a · D^b, the weighted mean (in log time) of what
each input predicts with that b; times the cost factor of ``--course`` (an activity or a GPX
file, as in ``grades``) when given; times the heat factor for ``--temp``: :data:`HEAT_PCT_PER_C`
% per °C above :data:`HEAT_REF_C` °C. The heat factor approximates the slowing of recreational
marathoners with rising WBGT in Ely MR, Cheuvront SN, Roberts WO, Montain SJ (2007), "Impact of
weather on marathon-running performance", Med Sci Sports Exerc 39(3):487-493, where finishing
times rose steadily above WBGT 5-10 °C, more for slower runners than for the winners. WBGT is not
air temperature (in shade it is usually lower), and the inputs are not adjusted for their own
temperature, so in summer inputs a cool race is predicted slow rather than fast.

**The range** in log time is the square root of two parts: the weighted spread of what the
inputs predict for D (their weighted standard deviation around the prediction) and the
uncertainty of the exponent, :data:`EXPONENT_SD` · |log D - the inputs' weighted mean log
distance| (an assumption of this command for how far an individual's exponent strays). It is at
least ±:data:`MIN_RANGE_PCT` %, the day-to-day scatter of a race. With consistent inputs near D
it is a few per cent; it widens with scattered inputs and with distance from them.

**Garmin's own prediction** (``garmin_prediction``, :func:`garmin_prediction`): for 5 km, 10 km,
half and marathon, Garmin's newest race prediction dated before the race day
(``garmin_race_predictions``), shown beside thresy's with its date and the difference to the
flat-course time. It is Garmin's estimate from its own model and never an input of the fit.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np

from thresy.analysis import fmt, shared
from thresy.analysis.errors import AnalysisError
from thresy.analysis.output import speed_fields

WINDOW_DAYS = 365
HALF_LIFE_DAYS = 90.0
RACE_WEIGHT = 1.0
BEST_WEIGHT = 0.5
BEST_DISTANCES_M: tuple[int, ...] = (5000, 10000, 21098, 42195)
RIEGEL_EXPONENT = 1.06
EXPONENT_RANGE = (1.02, 1.15)
MIN_DISTANCE_RATIO = 1.5
ROAD_MAX_COST = 1.05
"""Courses with a higher Minetti cost factor count as hilly (see the module docstring)."""
TRAIL_TYPES = ("trail_running", "ultra_run", "obstacle_run")
"""Garmin activity types whose results do not translate to the road."""
ENVELOPE_PCT = 3.0
"""How much slower than its reference a best may be and still count as maximal."""
RACE_SPAN_DAYS = 90
"""A best is compared with the races within this many days of it (the form of that time)."""
EXPONENT_SLACK = 0.03
"""Extra room per log distance ratio for individual exponents (1.06 ± 0.03)."""
EXPONENT_SD = 0.02
MIN_RANGE_PCT = 2.0
OLD_RACE_DAYS = 180
"""When the newest race that counts is older than this, a note says form may have changed."""
HEAT_REF_C = 10.0
HEAT_PCT_PER_C = 0.4
COURSE_LENGTH_TOL = 0.05
"""A course whose length differs from the distance by more than 5 % gets a note."""


@dataclass
class Input:
    kind: str
    """``race`` or ``best``."""
    local_date: date
    distance_m: float
    time_s: float
    activity_id: int | None
    name: str | None
    source: str
    """``official``, ``reported`` or ``watch`` for races, ``fastestSplit`` for bests."""
    race_id: int | None = None
    age_days: int = 0
    weight: float = 0.0
    weight_share_pct: float = 0.0
    activity_type: str | None = None
    terrain_factor: float | None = None
    flat_time_s: float = 0.0
    equivalent_s: float | None = None
    """The flat time carried to the target distance with Riegel's 1.06 (:func:`select`)."""
    reference: dict[str, Any] | None = None
    """Bests: what their equivalent was compared with (:func:`select`)."""
    vs_envelope_pct: float | None = None
    used: bool = True
    reason: str | None = None
    residual_pct: float | None = None
    predicted_s: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out.pop("extra")
        out.update(self.extra)
        out["label"] = shared.distance_label(self.distance_m)
        out.update(speed_fields(self.distance_m / self.time_s, "run"))
        for key in ("time_s", "flat_time_s", "predicted_s", "equivalent_s"):
            out[key] = fmt.rounded(out[key])
        out["weight"] = round(self.weight, 4)
        return out


# Inputs -----------------------------------------------------------------------------------------


def _race_inputs(conn: Any, lo: date, hi: date) -> list[Input]:
    rows = conn.execute(
        """SELECT r.id, r.date, r.name, r.distance_km, r.activity_id, r.result,
                  a.sport, a.type, a.distance_m,
                  coalesce(a.duration_s, a.elapsed_s, a.moving_s) AS act_s
             FROM races r LEFT JOIN activities a ON a.id = r.activity_id
            WHERE r.status = 'done' AND r.date BETWEEN %s AND %s
            ORDER BY r.date""",
        (lo, hi),
    ).fetchall()
    out = []
    for r in rows:
        if r["sport"] not in (None, "run"):
            continue
        result = dict(r["result"] or {})
        time_s = result.get("time_s") or r["act_s"]
        watch = result.get("watch") or {}
        km = r["distance_km"] or watch.get("distance_km")
        distance = float(km) * 1000 if km else r["distance_m"]
        if not time_s or not distance:
            continue
        source = result.get("source") if result.get("time_s") else "watch"
        out.append(
            Input(
                kind="race",
                local_date=r["date"],
                distance_m=float(distance),
                time_s=float(time_s),
                activity_id=r["activity_id"],
                name=r["name"],
                source=source or "official",
                race_id=r["id"],
                activity_type=r["type"],
            )
        )
    return out


def _best_inputs(conn: Any, lo: date, hi: date, races: list[Input]) -> list[Input]:
    from thresy.analysis import bests as bs

    race_activities = [r.activity_id for r in races if r.activity_id]
    found = bs.window_bests(conn, bs.KINDS["run"], lo, hi, exclude=race_activities)
    out = []
    for metres in BEST_DISTANCES_M:
        row = found.get(f"{bs.SPLIT_PREFIX}{metres}")
        if row is None:
            continue
        out.append(
            Input(
                kind="best",
                local_date=row["local_date"],
                distance_m=float(metres),
                time_s=float(row["value"]),
                activity_id=row["activity_id"],
                name=row["name"],
                source="fastestSplit",
            )
        )
    return out


def _terrain(conn: Any, item: Input) -> None:
    """Put an input onto flat ground with the cost factor of its course (records needed)."""
    from thresy.analysis import terrain

    item.flat_time_s = item.time_s
    if not item.activity_id:
        return
    has = conn.execute(
        "SELECT has_records, type FROM activities WHERE id = %s", (item.activity_id,)
    ).fetchone()
    if has:
        item.activity_type = has["type"]
    if not has or not has["has_records"]:
        return
    from_m = to_m = None
    if item.kind == "best":
        from thresy.analysis.bests import best_over_distance
        from thresy.analysis.data import load_records

        df = load_records(conn, item.activity_id, ["dist", "speed"])
        found = best_over_distance(
            df["dist"].to_numpy(dtype="float64"), df["timer"].to_numpy(dtype="float64"),
            item.distance_m,
        )  # fmt: skip
        if found is None:
            return
        from_m = float(df["dist"].iloc[found[1]])
        to_m = from_m + item.distance_m
    cost = terrain.activity_cost(conn, item.activity_id, from_m=from_m, to_m=to_m)
    if cost is None:
        return
    item.terrain_factor = cost["cost_factor"]
    item.extra["terrain_ascent_m"] = cost["ascent_m"]
    item.extra["terrain_descent_m"] = cost["descent_m"]
    item.flat_time_s = item.time_s / cost["cost_factor"]


def gather(conn: Any, day: date, *, terrain: bool = True, days: int = WINDOW_DAYS) -> list[Input]:
    """The candidates for a prediction on ``day``: races and bests from the ``days`` before it,
    with their flat-equivalent times (no selection, no weights yet: :func:`select`)."""
    hi = day - timedelta(days=1)
    lo = day - timedelta(days=days)
    races = _race_inputs(conn, lo, hi)
    inputs = races + _best_inputs(conn, lo, hi, races)
    for item in inputs:
        item.age_days = (day - item.local_date).days
        if terrain:
            _terrain(conn, item)
        else:
            item.flat_time_s = item.time_s
            if item.activity_id and item.activity_type is None:
                row = conn.execute(
                    "SELECT type FROM activities WHERE id = %s", (item.activity_id,)
                ).fetchone()
                item.activity_type = row["type"] if row else None
    return sorted(inputs, key=lambda i: (i.local_date, i.distance_m))


def equivalent(item: Input, distance_m: float) -> float:
    """The flat time of ``item`` carried to ``distance_m`` with Riegel's 1.06."""
    return item.flat_time_s * (distance_m / item.distance_m) ** RIEGEL_EXPONENT


def rough(item: Input) -> str | None:
    """Why ``item`` is a trail or hilly result, or None for a road result."""
    if item.activity_type in TRAIL_TYPES:
        return f"a trail result ({item.activity_type})"
    if item.terrain_factor is not None and item.terrain_factor > ROAD_MAX_COST:
        return f"a hilly course ({(item.terrain_factor - 1) * 100:+.1f} % for its gradients)"
    return None


def select(inputs: list[Input], distance_m: float, course_cost: float | None = None) -> list[str]:
    """Mark the inputs that count (``used``) and weigh them; the others get a ``reason`` (see
    the module docstring). Returns notes on the choice."""
    notes: list[str] = []
    hilly_target = course_cost is not None and course_cost > ROAD_MAX_COST
    for i in inputs:
        i.used, i.reason, i.weight = True, None, 0.0
        i.reference, i.vs_envelope_pct = None, None
        i.equivalent_s = equivalent(i, distance_m)
    rough_ones = [i for i in inputs if rough(i)]
    if not hilly_target:
        for i in rough_ones:
            i.used = False
            i.reason = (
                f"{rough(i)}: the cost model underestimates technical ground and long descents,"
                " so it counts only for a hilly --course"
            )
    elif rough_ones:
        for i in inputs:
            if not rough(i):
                i.used = False
                i.reason = (
                    "a road result: the course is hilly, and there are trail or hilly results to"
                    " compare it with"
                )
    elif inputs:
        notes.append(
            "no trail or hilly results in the window: predicted from road results with the"
            " course's cost, which underestimates technical ground: likely too fast"
        )
    kept = [i for i in inputs if i.used]
    races = [i for i in kept if i.kind == "race"]
    for i in kept:
        if i.kind == "race":
            continue
        near = [r for r in races if abs((r.local_date - i.local_date).days) <= RACE_SPAN_DAYS]
        ref = min(near or kept, key=lambda x: x.equivalent_s)
        i.reference = {
            "kind": ref.kind,
            "label": shared.distance_label(ref.distance_m),
            "local_date": ref.local_date,
            "rule": f"races within {RACE_SPAN_DAYS} days" if near else "all candidates",
        }
        i.vs_envelope_pct = round((i.equivalent_s / ref.equivalent_s - 1) * 100, 1)
        ratio = max(i.distance_m, ref.distance_m) / min(i.distance_m, ref.distance_m)
        allowed = (1 + ENVELOPE_PCT / 100) * ratio**EXPONENT_SLACK
        if i.equivalent_s > ref.equivalent_s * allowed:
            i.used = False
            i.reason = (
                f"sub-maximal: {i.vs_envelope_pct:.1f} % slower than the {ref.kind}"
                f" {shared.distance_label(ref.distance_m)} of {ref.local_date} by Riegel"
                f" {RIEGEL_EXPONENT} (allowed {(allowed - 1) * 100:.1f} %;"
                f" {i.reference['rule']})"
            )
    for i in inputs:
        if i.used:
            base = RACE_WEIGHT if i.kind == "race" else BEST_WEIGHT
            i.weight = base * 0.5 ** (i.age_days / HALF_LIFE_DAYS)
    return notes


# The fit ----------------------------------------------------------------------------------------


@dataclass
class Fit:
    a: float
    """log a."""
    b: float
    fitted: bool
    reason: str
    n: int
    x_mean: float
    """The weighted mean log distance of the inputs."""

    def log_time(self, metres: float) -> float:
        return self.a + self.b * math.log(metres)


def fit(inputs: list[Input]) -> Fit:
    """Weighted Riegel fit over the used inputs (see the module docstring)."""
    used = [i for i in inputs if i.used]
    if not used:
        raise AnalysisError("no inputs to fit")
    x = np.log([i.distance_m for i in used])
    y = np.log([i.flat_time_s for i in used])
    w = np.array([i.weight for i in used])
    w = w / w.sum()
    n = len(used)
    xm = float((w * x).sum())
    sxx = float((w * (x - xm) ** 2).sum())
    ratio = math.exp(float(x.max() - x.min()))
    b = RIEGEL_EXPONENT
    fitted = False
    if ratio < MIN_DISTANCE_RATIO:
        reason = (
            f"Riegel's {RIEGEL_EXPONENT}: the inputs span too few distances to fit it"
            f" (need a ratio of {MIN_DISTANCE_RATIO:g})"
        )
    else:
        ym = float((w * y).sum())
        slope = float((w * (x - xm) * (y - ym)).sum() / sxx)
        lo, hi = EXPONENT_RANGE
        if lo <= slope <= hi:
            b, fitted = slope, True
            reason = f"fitted to {n} inputs"
        else:
            reason = (
                f"Riegel's {RIEGEL_EXPONENT}: the fitted {slope:.3f} lies outside {lo}-{hi}"
                " (inputs of unequal effort)"
            )
    a = float((w * (y - b * x)).sum())
    return Fit(a=a, b=b, fitted=fitted, reason=reason, n=n, x_mean=xm)


def spread(inputs: list[Input], model: Fit, distance_m: float) -> tuple[float, float]:
    """The two parts of the range in log time: the weighted standard deviation of what the used
    inputs predict for ``distance_m``, and the exponent's uncertainty there."""
    used = [i for i in inputs if i.used]
    w = np.array([i.weight for i in used])
    w = w / w.sum()
    logs = np.array([math.log(i.flat_time_s) + model.b * math.log(distance_m / i.distance_m)
                     for i in used])  # fmt: skip
    centre = model.log_time(distance_m)
    scatter = math.sqrt(float((w * (logs - centre) ** 2).sum()))
    return scatter, EXPONENT_SD * abs(math.log(distance_m) - model.x_mean)


# The prediction ---------------------------------------------------------------------------------


def heat(temp_c: float | None) -> dict[str, Any] | None:
    if temp_c is None:
        return None
    above = max(0.0, temp_c - HEAT_REF_C)
    pct = above * HEAT_PCT_PER_C
    return {
        "temp_c": temp_c,
        "ref_c": HEAT_REF_C,
        "pct_per_c": HEAT_PCT_PER_C,
        "slowing_pct": round(pct, 1),
        "factor": round(1 + pct / 100, 4),
        "source": "Ely et al. 2007, Med Sci Sports Exerc 39(3):487-493 (approximation)",
    }


def garmin_prediction(conn: Any, distance_m: float, day: date) -> dict[str, Any] | None:
    """Garmin's newest prediction for ``distance_m`` dated before ``day`` (like the inputs,
    nothing from the race day itself), or None: not one of Garmin's distances, or none stored."""
    from thresy.analysis import garmin_views

    found = garmin_views.prediction_for(conn, distance_m, day)
    if found is None:
        return None
    return {**found, "source": "Garmin's own estimate (race predictor), not part of the fit"}


def predict(
    conn: Any,
    distance_m: float,
    *,
    day: date,
    course: dict[str, Any] | None = None,
    temp_c: float | None = None,
    terrain: bool = True,
) -> dict[str, Any]:
    """The prediction for ``distance_m`` on ``day`` (see the module docstring). ``course`` is a
    :func:`thresy.analysis.terrain.course_cost` result with a ``label``."""
    if distance_m <= 0:
        raise AnalysisError("the distance must be positive")
    inputs = gather(conn, day, terrain=terrain)
    course_factor = course["cost_factor"] if course else 1.0
    notes = select(inputs, distance_m, course_factor if course else None)
    result: dict[str, Any] = {
        "distance_m": round(distance_m, 1),
        "label": shared.distance_label(distance_m),
        "date": day,
        "inputs_from": day - timedelta(days=WINDOW_DAYS),
        "inputs_to": day - timedelta(days=1),
        "course": course,
        "heat": heat(temp_c),
        "garmin_prediction": garmin_prediction(conn, distance_m, day),
        "inputs": [],
        "notes": notes,
    }
    if not any(i.used for i in inputs):
        result.update(time_s=None, low_s=None, high_s=None, inputs=[i.as_dict() for i in inputs])
        if inputs:
            notes.append(
                "no road results to predict from: every candidate is a trail or hilly result"
                " (give the hilly race course with --course to use them)"
            )
        else:
            notes.append(
                f"no race results or best efforts from {result['inputs_from']} to"
                f" {result['inputs_to']}: nothing to predict from"
            )
        return result
    model = fit(inputs)
    total = sum(i.weight for i in inputs if i.used)
    heat_factor = result["heat"]["factor"] if result["heat"] else 1.0
    for i in inputs:
        i.weight_share_pct = round(i.weight / total * 100, 1) if i.used else 0.0
        fitted_here = math.exp(model.log_time(i.distance_m))
        i.residual_pct = round((i.flat_time_s / fitted_here - 1) * 100, 1)
        i.predicted_s = (
            i.flat_time_s * (distance_m / i.distance_m) ** model.b * course_factor * heat_factor
        )
    flat = math.exp(model.log_time(distance_m))
    time_s = flat * course_factor * heat_factor
    scatter, exponent_part = spread(inputs, model, distance_m)
    half = max(math.hypot(scatter, exponent_part), math.log(1 + MIN_RANGE_PCT / 100))
    counted_races = [i for i in inputs if i.used and i.kind == "race"]
    if not counted_races:
        notes.append("no race results count: predicted from bests only, which may not be all-out")
    else:
        newest = min(counted_races, key=lambda i: i.age_days)
        if newest.age_days > OLD_RACE_DAYS:
            notes.append(
                f"the newest race ({shared.distance_label(newest.distance_m)}) is from"
                f" {newest.local_date}, {fmt.quantity(newest.age_days, 'day')} ago: if form has"
                " changed since, so has the answer"
            )
    if course and abs(course["length_km"] * 1000 / distance_m - 1) > COURSE_LENGTH_TOL:
        notes.append(
            f"the course measures {course['length_km']:.2f} km, the prediction is for"
            f" {distance_m / 1000:.2f} km: its cost factor is applied as it is"
        )
    longest = max(i.distance_m for i in inputs if i.used)
    if distance_m > longest * 1.5:
        notes.append(
            f"{shared.distance_label(distance_m)} is far beyond the longest input"
            f" ({shared.distance_label(longest)}): endurance over the extra distance is a guess"
        )
    if any(i.terrain_factor is None for i in inputs if i.used) and terrain:
        notes.append("inputs without per-second data are taken as run on flat ground")
    result.update(
        time_s=round(time_s, 1),
        low_s=round(time_s * math.exp(-half), 1),
        high_s=round(time_s * math.exp(half), 1),
        range_pct=round((math.exp(half) - 1) * 100, 1),
        flat_time_s=round(flat, 1),
        **speed_fields(distance_m / time_s, "run"),
        exponent={
            "b": round(model.b, 3),
            "fitted": model.fitted,
            "reason": model.reason,
            "riegel": RIEGEL_EXPONENT,
            "uncertainty_pct": round((math.exp(exponent_part) - 1) * 100, 1),
        },
        scatter_pct=round((math.exp(scatter) - 1) * 100, 1),
        n_inputs=sum(1 for i in inputs if i.used),
        n_left_out=sum(1 for i in inputs if not i.used),
        inputs=[i.as_dict() for i in inputs],
    )
    g = result["garmin_prediction"]
    if g is not None:
        g["vs_flat_time_s"] = round(g["time_s"] - flat, 1)
        g["vs_flat_time_pct"] = round((g["time_s"] / flat - 1) * 100, 1)
    return result


def course_for(conn: Any, spec: str, workspace: Any) -> dict[str, Any]:
    """The cost of ``--course`` (an activity or a GPX file, ``REF[@FROM-TO]`` as in grades)."""
    from thresy.analysis import grades, terrain

    loaded, lo, hi = grades.load_course(conn, spec, workspace)
    cost = terrain.course_cost(
        loaded.dist,
        loaded.alt,
        from_m=None if lo is None else lo * 1000,
        to_m=None if hi is None else hi * 1000,
    )
    return {"label": loaded.label, "kind": loaded.kind, "elevation_source": loaded.source, **cost}


# Text -------------------------------------------------------------------------------------------


def format_text(result: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    head = f"{result['label']} on {result['date']}"
    if result.get("time_s") is None:
        left = [
            f"left out: {i['local_date']} {i['kind']} {i['label']}: {i['reason']}"
            for i in result["inputs"]
        ]
        lines = [f"{head}: no prediction", *result["notes"], *left]
        if result.get("garmin_prediction"):
            lines.append(garmin_text(result["garmin_prediction"]))
        return "\n".join(lines)
    ex = result["exponent"]
    lines = [
        f"{head}: {fmt.duration(result['time_s'])} ({result['speed_text']}), likely"
        f" {fmt.duration(result['low_s'])} to {fmt.duration(result['high_s'])}"
        f" (±{result['range_pct']:.1f} %)",
        f"exponent {ex['b']:.3f}: {ex['reason']}; flat-course time"
        f" {fmt.duration(result['flat_time_s'])}; range from the inputs' spread"
        f" {result['scatter_pct']:.1f} % and the exponent {ex['uncertainty_pct']:.1f} %",
    ]
    if result.get("garmin_prediction"):
        lines.append(garmin_text(result["garmin_prediction"]))
    if result["course"]:
        co = result["course"]
        lines.append(
            f"course {co['label']}: {co['length_km']:.2f} km, +{co['ascent_m']}/-{co['descent_m']}"
            f" m, {(co['cost_factor'] - 1) * 100:+.1f} % for its gradients (Minetti et al. 2002)"
        )
    if result["heat"]:
        h = result["heat"]
        lines.append(
            f"{h['temp_c']:g} °C: +{h['slowing_pct']:.1f} % ({h['pct_per_c']:g} % per °C above"
            f" {h['ref_c']:g} °C, after Ely et al. 2007)"
        )
    lines.append(f"inputs {result['inputs_from']} to {result['inputs_to']}:")
    lines.append(
        fmt.table(
            [
                {
                    "date": i["local_date"].isoformat(),
                    "what": f"{i['kind']} {i['label']}",
                    "time": fmt.duration(i["time_s"]),
                    "terrain": "-"
                    if i["terrain_factor"] is None
                    else f"{(i['terrain_factor'] - 1) * 100:+.1f}%",
                    "env": "-" if i["vs_envelope_pct"] is None else f"{i['vs_envelope_pct']:+.1f}%",
                    "pred": fmt.duration(i["predicted_s"]) if i["used"] else "left out",
                    "w": f"{i['weight_share_pct']:.0f}%" if i["used"] else "-",
                }
                for i in result["inputs"]
            ],
            [
                ("date", "date"),
                ("what", "input"),
                ("time", "time"),
                ("terrain", "terrain"),
                ("env", "vs ref"),
                ("pred", "predicts"),
                ("w", "weight"),
            ],
        )
    )
    lines.extend(
        f"left out: {i['local_date']} {i['kind']} {i['label']}: {i['reason']}"
        for i in result["inputs"]
        if not i["used"]
    )
    lines.extend(result["notes"])
    return "\n".join(lines)


def garmin_text(g: dict[str, Any]) -> str:
    """The line of Garmin's own prediction."""
    from thresy.analysis import fmt

    line = f"Garmin's own prediction ({g['date']}): {fmt.duration(g['time_s'])}"
    if g.get("vs_flat_time_pct") is not None:
        word = "slower" if g["vs_flat_time_s"] > 0 else "faster"
        line += (
            f", {abs(g['vs_flat_time_pct']):.1f} % {word} than thresy's flat-course time"
            if abs(g["vs_flat_time_s"]) >= 0.5
            else ", the same as thresy's flat-course time"
        )
    return line + " (Garmin's estimate, not part of the fit)"
