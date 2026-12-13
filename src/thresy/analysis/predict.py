"""A race-time prediction from the athlete's own results, as a range.

**Inputs** (:func:`gather`): everything from the 365 days (:data:`WINDOW_DAYS`) before the race
day (``--date``, default today; inputs from the race day itself are never used, so a prediction
for a past race uses what was known before it):

* race results in ``races`` (status ``done``, with a time and a distance; the official time when
  there is one, else the watch time), for runs or races without a linked activity;
* the season-style bests over 5 km, 10 km, half and marathon in Garmin's summaries
  (``fastestSplit_<m>``, :data:`BEST_DISTANCES_M`): the best of each in the window. A best set
  inside a race that is already an input is left out (a 5 km split of a 10 km race is no 5 km
  race): the best of the other activities counts.

**Weights.** Recent results count more: a weight halves every :data:`HALF_LIFE_DAYS` days of age
(``0.5 ** (age / 90)``); a best from a training run counts :data:`BEST_WEIGHT` of a race,
because it may not have been an all-out effort. The output gives every input's weight as a share
of the total.

**Terrain.** Every input with per-second data is put onto flat ground: its time divided by the
cost factor of its course (:func:`thresy.analysis.terrain.course_cost`, Minetti et al. 2002) over
the whole race, or over the stretch where the best was run (found again in the records). An
input without records keeps its time (``terrain_factor`` null). So a fast result on a net
downhill course does not make a rolling course look fast.

**The exponent.** Riegel's model t = a · d^b (Riegel 1981, "Athletic records and human
endurance", American Scientist 69:285-290) is fitted to the flat-equivalent times by weighted
least squares on log t = log a + b log d. The fitted b is used when the inputs span at least
:data:`MIN_DISTANCE_RATIO` in distance and b lies within :data:`EXPONENT_RANGE`; otherwise b =
:data:`RIEGEL_EXPONENT` (1.06) and only a is fitted. A best that is more than
:data:`SLOW_OUTLIER_PCT` % slower than the fit of the other inputs is left out as probably not
all-out, the slowest first, and the check is repeated (races are never left out; at least two
inputs stay).

**The prediction** for distance D on the flat is a · D^b; times the cost factor of ``--course``
(an activity or a GPX file, as in ``grades``) when given; times the heat factor for ``--temp``:
:data:`HEAT_PCT_PER_C` % per °C above :data:`HEAT_REF_C` °C. The heat factor approximates the
slowing of recreational marathoners with rising WBGT in Ely MR, Cheuvront SN, Roberts WO,
Montain SJ (2007), "Impact of weather on marathon-running performance", Med Sci Sports Exerc
39(3):487-493, where finishing times rose steadily above WBGT 5-10 °C, more for slower runners
than for the winners. WBGT is not air temperature (in shade it is usually lower), and the inputs
are not adjusted for their own temperature, so in summer inputs a cool race is predicted slow
rather than fast.

**The range** is one standard error of prediction in log time: the weighted scatter of the
inputs around the fit (s, with n - 2 degrees of freedom when b was fitted, n - 1 otherwise) and
the uncertainty of the line at D (``s² · (1 + 1/n + (log D - mean)² / Sxx)`` when b was fitted;
with b fixed ``s² · (1 + 1/n)`` plus (:data:`EXPONENT_SD` · (log D - mean))², an assumption of
this command for how far an individual's exponent strays from 1.06). It is at least
±:data:`MIN_RANGE_PCT` %, the day-to-day scatter of a race. About two predictions in three
should land inside it; it widens the further D lies from the inputs.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np

from thresy.analysis import fitness_common as fc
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
SLOW_OUTLIER_PCT = 5.0
EXPONENT_SD = 0.02
MIN_RANGE_PCT = 2.0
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
    terrain_factor: float | None = None
    flat_time_s: float = 0.0
    used: bool = True
    reason: str | None = None
    residual_pct: float | None = None
    predicted_s: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out.pop("extra")
        out.update(self.extra)
        out["label"] = fc.distance_label(self.distance_m)
        out.update(speed_fields(self.distance_m / self.time_s, "run"))
        for key in ("time_s", "flat_time_s", "predicted_s"):
            out[key] = fc.rounded(out[key])
        out["weight"] = round(self.weight, 4)
        return out


# Inputs -----------------------------------------------------------------------------------------


def _race_inputs(conn: Any, lo: date, hi: date) -> list[Input]:
    rows = conn.execute(
        """SELECT r.id, r.date, r.name, r.distance_km, r.activity_id, r.result,
                  a.sport, a.distance_m, coalesce(a.duration_s, a.elapsed_s, a.moving_s) AS act_s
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
        "SELECT has_records FROM activities WHERE id = %s", (item.activity_id,)
    ).fetchone()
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


def gather(conn: Any, day: date, *, terrain: bool = True) -> list[Input]:
    """The inputs for a prediction on ``day``: races and bests from the window before it, with
    their weights and flat-equivalent times."""
    hi = day - timedelta(days=1)
    lo = day - timedelta(days=WINDOW_DAYS)
    races = _race_inputs(conn, lo, hi)
    inputs = races + _best_inputs(conn, lo, hi, races)
    for item in inputs:
        item.age_days = (day - item.local_date).days
        base = RACE_WEIGHT if item.kind == "race" else BEST_WEIGHT
        item.weight = base * 0.5 ** (item.age_days / HALF_LIFE_DAYS)
        if terrain:
            _terrain(conn, item)
        else:
            item.flat_time_s = item.time_s
    return sorted(inputs, key=lambda i: (i.local_date, i.distance_m))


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
    sxx: float
    s: float | None

    def log_time(self, metres: float) -> float:
        return self.a + self.b * math.log(metres)

    def sigma(self, metres: float) -> float:
        """One standard error of prediction in log time at ``metres`` (module docstring)."""
        dx = math.log(metres) - self.x_mean
        s2 = (self.s or 0.0) ** 2
        if self.fitted:
            return math.sqrt(s2 * (1 + 1 / self.n + dx * dx / self.sxx))
        return math.sqrt(s2 * (1 + 1 / self.n) + (EXPONENT_SD * dx) ** 2)


def fit(inputs: list[Input]) -> Fit:
    """Weighted Riegel fit over the used inputs (see the module docstring)."""
    used = [i for i in inputs if i.used]
    if not used:
        raise AnalysisError("no inputs to fit")
    x = np.log([i.distance_m for i in used])
    y = np.log([i.flat_time_s for i in used])
    w = np.array([i.weight for i in used])
    w = w / w.sum() * len(used)
    n = len(used)
    xm = float((w * x).sum() / w.sum())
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
        ym = float((w * y).sum() / w.sum())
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
    a = float((w * (y - b * x)).sum() / w.sum())
    dof = n - (2 if fitted else 1)
    s = None
    if dof > 0:
        r = y - (a + b * x)
        s = math.sqrt(float((w * r * r).sum()) / dof)
    return Fit(a=a, b=b, fitted=fitted, reason=reason, n=n, x_mean=xm, sxx=sxx, s=s)


def fit_with_outliers(inputs: list[Input]) -> Fit:
    """:func:`fit`, leaving out bests slower than the fit of the other inputs by more than
    :data:`SLOW_OUTLIER_PCT` (one at a time, the slowest first, at least two inputs kept)."""
    while True:
        used = [i for i in inputs if i.used]
        if len(used) <= 2:
            return fit(inputs)
        worst, worst_pct = None, SLOW_OUTLIER_PCT
        for i in used:
            if i.kind != "best":
                continue
            i.used = False  # the fit of the others
            others = fit(inputs)
            i.used = True
            pct = (i.flat_time_s / math.exp(others.log_time(i.distance_m)) - 1) * 100
            if pct > worst_pct:
                worst, worst_pct = i, pct
        if worst is None:
            return fit(inputs)
        worst.used = False
        worst.reason = (
            f"{worst_pct:.1f} % slower than the fit of the others: probably not an all-out effort"
        )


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
    notes = []
    result: dict[str, Any] = {
        "distance_m": round(distance_m, 1),
        "label": fc.distance_label(distance_m),
        "date": day,
        "inputs_from": day - timedelta(days=WINDOW_DAYS),
        "inputs_to": day - timedelta(days=1),
        "course": course,
        "heat": heat(temp_c),
        "inputs": [],
        "notes": notes,
    }
    if not inputs:
        result.update(time_s=None, low_s=None, high_s=None)
        notes.append(
            f"no race results or best efforts from {result['inputs_from']} to"
            f" {result['inputs_to']}: nothing to predict from"
        )
        return result
    model = fit_with_outliers(inputs)
    total = sum(i.weight for i in inputs if i.used)
    course_factor = course["cost_factor"] if course else 1.0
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
    half = max(model.sigma(distance_m), math.log(1 + MIN_RANGE_PCT / 100))
    if course and abs(course["length_km"] * 1000 / distance_m - 1) > COURSE_LENGTH_TOL:
        notes.append(
            f"the course measures {course['length_km']:.2f} km, the prediction is for"
            f" {distance_m / 1000:.2f} km: its cost factor is applied as it is"
        )
    longest = max(i.distance_m for i in inputs if i.used)
    if distance_m > longest * 1.5:
        notes.append(
            f"{fc.distance_label(distance_m)} is far beyond the longest input"
            f" ({fc.distance_label(longest)}): endurance over the extra distance is a guess"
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
            "scatter_pct": None if model.s is None else round((math.exp(model.s) - 1) * 100, 1),
        },
        n_inputs=sum(1 for i in inputs if i.used),
        inputs=[i.as_dict() for i in inputs],
    )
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
        return "\n".join([f"{head}: no prediction", *result["notes"]])
    ex = result["exponent"]
    lines = [
        f"{head}: {fmt.duration(result['time_s'])} ({result['speed_text']}), likely"
        f" {fmt.duration(result['low_s'])} to {fmt.duration(result['high_s'])}"
        f" (±{result['range_pct']:.1f} %)",
        f"exponent {ex['b']:.3f}: {ex['reason']}; flat-course time"
        f" {fmt.duration(result['flat_time_s'])}",
    ]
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
                ("pred", "predicts"),
                ("w", "weight"),
            ],
        )
    )
    lines.extend(
        f"left out: {i['local_date']} {i['label']}: {i['reason']}"
        for i in result["inputs"]
        if not i["used"]
    )
    lines.extend(result["notes"])
    return "\n".join(lines)
