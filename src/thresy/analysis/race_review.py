"""A race looked at afterwards: pacing, heart rate, the result against a prediction made with the
data before the race, earlier races over about the same distance, and the nights until the
overnight HRV was back in its usual range. Runs only; the race's records are read once, earlier
races' one at a time.

**Which race.** ``RACE_DATE`` picks the race in ``races`` on that date (one with a linked run
first) and its run; without a linked run, the run Garmin marks as a race that day, else the
longest run that day. ``ACTIVITY`` (an id) picks that run and the race linked to it, if any.
The time is the race's official (or reported) time where ``races.result`` has one, else the
watch's timer time; the distance the race's ``distance_km``, else the watch's.

**Pacing.** Splits per kilometre from the records (:func:`thresy.analysis.activity.splits`),
each with the cost factor of its terrain (:func:`thresy.analysis.terrain.course_cost`, Minetti
2002). ``vs_even_s`` compares a split with even pace (the race time spread over the distance);
``vs_even_effort_s`` with even *effort*: the race time spread in proportion to distance
times cost factor, so a split up a hill is allowed its extra seconds. ``flat_pace_s_per_km`` is a
split's pace / its cost factor; its coefficient of variation over the full splits says how even
the effort was. The halves by distance (:func:`thresy.analysis.activity.halves`) get the same
flat-equivalent pace; the second half more than :data:`SPLIT_TOLERANCE_PCT` (2 %) slower in
flat-equivalent pace is a positive split, more than 2 % faster a negative split, else even.

**Heart rate.** Checked first (:func:`thresy.analysis.sensor.check`); with ``unreliable`` or no
heart rate only the verdict is given. Else: average and maximum, against the LTHR and the
maximum heart rate in force on race day, the mean of the last 20 minutes (Friel's LTHR window,
for races of 30 to 60 minutes) and the drift (:func:`thresy.analysis.activity.hr_drift`).

**Prediction.** :func:`thresy.analysis.predict.predict` for the race distance on race day, so
its inputs end the day before the race, with the race's own course and the watch's lowest
temperature (it reads above the air, so the heat factor is if anything too large). The result
against it in seconds and %, and whether it fell inside the predicted range.

**Earlier races.** Races with status ``done`` before this one whose distance is within
:data:`COMPARABLE_DISTANCE_PCT` (10 %), the newest :data:`COMPARABLE_LIMIT` (10), with their
time, pace and course cost factor (from their records, one at a time), the pace on the flat that
the cost factor implies, and this race's pace and flat pace placed among them (own history).

**Recovery.** The nights after the race (wake dates from the day after, up to
:data:`RECOVERY_NIGHTS`): overnight HRV against the lower edge of Garmin's balanced range
(``hrv_balanced_low``) of the same night. ``nights_below`` counts the nights with data below
the range before the first night back in it (``back_on``). One to three nights below is common
after a hard race.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from thresy.analysis import fitness_common as fc
from thresy.analysis.errors import AnalysisError
from thresy.analysis.own_history import own_history

SPLIT_M = 1000.0
SPLIT_TOLERANCE_PCT = 2.0
COMPARABLE_DISTANCE_PCT = 10.0
COMPARABLE_LIMIT = 10
RECOVERY_NIGHTS = 10
LAST_S = 20 * 60.0
LAST_MIN_S = 30 * 60.0
LAST_MAX_S = 60 * 60.0
MIN_FULL_SPLIT_SHARE = 0.9
"""A split shorter than this share of :data:`SPLIT_M` (the last one) is left out of the
evenness numbers."""


# Which race -------------------------------------------------------------------------------------


def _race_rows(conn: Any, where: str, value: Any) -> list[dict[str, Any]]:
    return conn.execute(
        f"""SELECT id, date, name, distance_km, elev_m, status, activity_id, result, priority
              FROM races WHERE {where}
             ORDER BY (activity_id IS NULL), (status = 'done') DESC, id""",
        (value,),
    ).fetchall()


def find(conn: Any, ref: str) -> tuple[dict[str, Any] | None, int]:
    """The race row (or None) and the run's activity id for ``ref`` (a date or an id)."""
    ref = ref.strip()
    if len(ref) == 10 and ref[4] == "-":
        day = _parse_day(ref)
        races = _race_rows(conn, "date = %s", day)
        race = dict(races[0]) if races else None
        if race and race["activity_id"]:
            return race, int(race["activity_id"])
        runs = conn.execute(
            """SELECT id FROM activities WHERE sport = 'run' AND local_date = %s
                ORDER BY (raw->'eventType'->>'typeKey' = 'race') DESC NULLS LAST,
                         has_records DESC, distance_m DESC NULLS LAST, id""",
            (day,),
        ).fetchall()
        if not runs:
            what = f"race {race['name']!r}" if race else "race"
            raise AnalysisError(f"no run on {day} for the {what}")
        return race, int(runs[0]["id"])
    try:
        activity_id = int(ref)
    except ValueError as exc:
        raise AnalysisError(f"not a race date (YYYY-MM-DD) or activity id: {ref!r}") from exc
    races = _race_rows(conn, "activity_id = %s", activity_id)
    return (dict(races[0]) if races else None), activity_id


def _parse_day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise AnalysisError(f"not a date (YYYY-MM-DD): {text!r}") from exc


# Pacing -----------------------------------------------------------------------------------------


def pacing(df: Any, time_s: float, distance_m: float) -> dict[str, Any]:
    """Splits against even pace and even effort, and the halves (see the module docstring)."""
    import numpy as np

    from thresy.analysis import activity as act
    from thresy.analysis import terrain
    from thresy.analysis.data import smooth_altitude

    splits = act.splits(df, SPLIT_M)
    dist = df["dist"].to_numpy(dtype="float64")
    alt = smooth_altitude(df)
    has_alt = not np.isnan(alt).all()

    def cost(a: float, b: float) -> float:
        if not has_alt:
            return 1.0
        try:
            return terrain.course_cost(dist, alt, from_m=a, to_m=b)["cost_factor"]
        except AnalysisError:
            return 1.0

    watch_total = sum(s["time_s"] for s in splits) or 1.0
    # official time spread in proportion to the watch's splits: same shape, official total
    scale = time_s / watch_total
    weights = [s["dist_m"] * cost(s["start_m"], s["end_m"]) for s in splits]
    for s, w in zip(splits, weights, strict=True):
        s["cost_factor"] = round(w / s["dist_m"], 3)
    total_w = sum(weights) or 1.0
    total_d = sum(s["dist_m"] for s in splits) or 1.0
    rows = []
    for s, w in zip(splits, weights, strict=True):
        t = s["time_s"] * scale
        rows.append(
            {
                "n": s["n"],
                "start_m": s["start_m"],
                "end_m": s["end_m"],
                "dist_m": s["dist_m"],
                "time_s": round(t, 1),
                "pace_s_per_km": round(t / s["dist_m"] * 1000, 1),
                "avg_hr": s["avg_hr"],
                "ascent_m": s["ascent_m"],
                "descent_m": s["descent_m"],
                "cost_factor": s["cost_factor"],
                "flat_pace_s_per_km": round(t / s["dist_m"] * 1000 / s["cost_factor"], 1),
                "vs_even_s": round(t - time_s * s["dist_m"] / total_d, 1),
                "vs_even_effort_s": round(t - time_s * w / total_w, 1),
            }
        )
    full = [r for r in rows if r["dist_m"] >= MIN_FULL_SPLIT_SHARE * SPLIT_M]
    flat = [r["flat_pace_s_per_km"] for r in full]
    cv = None
    if len(flat) >= 2:
        cv = round(float(np.std(flat) / np.mean(flat) * 100), 1)
    out: dict[str, Any] = {
        "split_m": SPLIT_M,
        "even_pace_s_per_km": round(time_s / distance_m * 1000, 1),
        "splits": rows,
        "flat_pace_cv_pct": cv,
        "fastest": min(full, key=lambda r: r["flat_pace_s_per_km"])["n"] if full else None,
        "slowest": max(full, key=lambda r: r["flat_pace_s_per_km"])["n"] if full else None,
        "halves": None,
        "verdict": None,
    }
    h = act.halves(df)
    if h:
        mid = float(dist[-1]) / 2
        f1, f2 = cost(0.0, mid), cost(mid, float(dist[-1]))
        p1 = h["first"]["pace_s_per_km"] * scale if h["first"]["pace_s_per_km"] else None
        p2 = h["second"]["pace_s_per_km"] * scale if h["second"]["pace_s_per_km"] else None
        halves = {
            "first": {**h["first"], "cost_factor": f1},
            "second": {**h["second"], "cost_factor": f2},
            "pace_diff_s_per_km": h["pace_diff_s_per_km"],
            "hr_diff": h["hr_diff"],
        }
        if p1 and p2:
            flat1, flat2 = p1 / f1, p2 / f2
            change = (flat2 / flat1 - 1) * 100
            halves.update(
                flat_pace_first_s_per_km=round(flat1, 1),
                flat_pace_second_s_per_km=round(flat2, 1),
                flat_change_pct=round(change, 1),
            )
            if change > SPLIT_TOLERANCE_PCT:
                out["verdict"] = "positive split"
            elif change < -SPLIT_TOLERANCE_PCT:
                out["verdict"] = "negative split"
            else:
                out["verdict"] = "even"
        out["halves"] = halves
    return out


# Heart rate -------------------------------------------------------------------------------------


def heart_rate(conn: Any, df: Any, activity: Any, day: date) -> dict[str, Any]:
    import numpy as np

    from thresy.analysis import activity as act
    from thresy.analysis import sensor
    from thresy.analysis import thresholds as th

    check = sensor.check(df, activity)
    out: dict[str, Any] = {"check": check["verdict"], "avg_hr": None}
    if check["verdict"] in ("unreliable", "none"):
        out["note"] = f"heart rate {check['verdict']}: not used"
        return out
    hr = df["hr"].to_numpy(dtype="float64")
    hr = hr[~np.isnan(hr)]
    total = float(df["timer"].iloc[-1])
    out["avg_hr"] = round(float(hr.mean()), 1)
    out["max_hr"] = round(float(hr.max()), 1)
    lthr = th.resolve(conn, "lthr", day, "run")
    max_hr = th.resolve(conn, "max_hr", day, "run")
    out["lthr"] = None if lthr is None else {"value": lthr.value, "source": lthr.source}
    out["avg_pct_of_lthr"] = None if lthr is None else round(out["avg_hr"] / lthr.value * 100, 1)
    out["max_hr_in_force"] = (
        None if max_hr is None else {"value": max_hr.value, "source": max_hr.source}
    )
    out["max_pct_of_max_hr"] = (
        None if max_hr is None else round(out["max_hr"] / max_hr.value * 100, 1)
    )
    out["last_20min_hr"] = None
    if LAST_MIN_S <= total <= LAST_MAX_S:
        last = df.loc[df["timer"] >= total - LAST_S, "hr"].to_numpy(dtype="float64")
        last = last[~np.isnan(last)]
        if last.size:
            out["last_20min_hr"] = round(float(last.mean()), 1)
    drift = act.hr_drift(df)
    out["drift_bpm"] = drift.get("drift_bpm")
    out["decoupling_pct"] = drift.get("decoupling_pct")
    return out


# Earlier races ----------------------------------------------------------------------------------


def comparable(
    conn: Any, race_id: int | None, activity_id: int, day: date, distance_m: float
) -> list[dict[str, Any]]:
    from thresy.analysis import terrain

    lo = distance_m / 1000 * (1 - COMPARABLE_DISTANCE_PCT / 100)
    hi = distance_m / 1000 * (1 + COMPARABLE_DISTANCE_PCT / 100)
    rows = conn.execute(
        """SELECT r.id, r.date, r.name, r.distance_km, r.activity_id,
                  (r.result->>'time_s')::float AS result_s, r.result->>'source' AS source,
                  a.duration_s, a.distance_m, a.has_records
             FROM races r LEFT JOIN activities a ON a.id = r.activity_id
            WHERE r.status = 'done' AND r.date < %s
              AND r.id IS DISTINCT FROM %s AND r.activity_id IS DISTINCT FROM %s
              AND coalesce(r.distance_km, a.distance_m / 1000) BETWEEN %s AND %s
            ORDER BY r.date DESC LIMIT %s""",
        (day, race_id, activity_id, lo, hi, COMPARABLE_LIMIT),
    ).fetchall()
    out = []
    for r in rows:
        time_s = r["result_s"] or r["duration_s"]
        dist = r["distance_km"] * 1000 if r["distance_km"] else r["distance_m"]
        if not time_s or not dist:
            continue
        cost = terrain.activity_cost(conn, r["activity_id"]) if r["has_records"] else None
        factor = cost["cost_factor"] if cost else None
        pace = time_s / dist * 1000
        out.append(
            {
                "race_id": r["id"],
                "date": r["date"],
                "name": r["name"],
                "distance_m": round(dist, 1),
                "time_s": round(time_s, 1),
                "time_source": r["source"] or "watch",
                "pace_s_per_km": round(pace, 1),
                "cost_factor": factor,
                "flat_pace_s_per_km": round(pace / factor, 1) if factor else None,
                "activity_id": r["activity_id"],
            }
        )
    return out


# Recovery ---------------------------------------------------------------------------------------


def recovery(conn: Any, day: date, today: date) -> dict[str, Any]:
    last = min(day + timedelta(days=RECOVERY_NIGHTS), today)
    rows = conn.execute(
        """SELECT wake_date, hrv_night_avg, hrv_balanced_low
             FROM wellness_daily WHERE wake_date > %s AND wake_date <= %s
            ORDER BY wake_date""",
        (day, last),
    ).fetchall()
    nights = []
    for r in rows:
        if r["hrv_night_avg"] is None or r["hrv_balanced_low"] is None:
            continue
        nights.append(
            {
                "wake_date": r["wake_date"],
                "hrv_night_avg": r["hrv_night_avg"],
                "hrv_balanced_low": r["hrv_balanced_low"],
                "in_range": r["hrv_night_avg"] >= r["hrv_balanced_low"],
            }
        )
    out: dict[str, Any] = {"nights": nights, "nights_below": None, "back_on": None}
    if not nights:
        out["note"] = "no overnight HRV with a range after the race"
        return out
    below = 0
    for n in nights:
        if n["in_range"]:
            out["back_on"] = n["wake_date"]
            break
        below += 1
    out["nights_below"] = below
    if out["back_on"] is None:
        out["note"] = f"still below the range after {below} night(s) with data"
    return out


# All --------------------------------------------------------------------------------------------


def review(conn: Any, ref: str, *, today: date, workspace: Any) -> dict[str, Any]:
    from thresy.analysis import predict as pr
    from thresy.analysis.data import get_activity, load_records

    race, activity_id = find(conn, ref)
    activity = get_activity(conn, activity_id)
    if activity is None:
        raise AnalysisError(f"no activity with id {activity_id}")
    sport = conn.execute("SELECT sport FROM activities WHERE id = %s", (activity_id,)).fetchone()
    if sport["sport"] != "run":
        raise AnalysisError(
            f"race-review covers runs; activity {activity_id} is a {sport['sport']}"
        )
    day = race["date"] if race else activity.local_date
    result = (race or {}).get("result") or {}
    time_s = result.get("time_s") or activity.duration_s
    time_source = result.get("source", "watch") if result.get("time_s") else "watch"
    distance = race["distance_km"] * 1000 if race and race["distance_km"] else activity.distance_m
    if not time_s or not distance:
        raise AnalysisError(f"activity {activity_id} has no time or distance")
    temp = conn.execute(
        "SELECT (raw->>'minTemperature')::float AS t FROM activities WHERE id = %s"
        " AND jsonb_typeof(raw->'minTemperature') = 'number'",
        (activity_id,),
    ).fetchone()
    temp_c = temp["t"] if temp else None
    out: dict[str, Any] = {
        "race": None,
        "activity": {
            "id": activity.id,
            "local_date": activity.local_date,
            "name": activity.name,
            "distance_m": activity.distance_m,
            "timer_s": activity.duration_s,
            "has_records": activity.has_records,
        },
        "date": day,
        "distance_m": round(distance, 1),
        "label": fc.distance_label(distance),
        "time_s": round(time_s, 1),
        "time_source": time_source,
        "pace_s_per_km": round(time_s / distance * 1000, 1),
        "temp_min_c": temp_c,
        "pacing": None,
        "heart_rate": None,
        "notes": [],
    }
    if race:
        out["race"] = {
            "id": race["id"],
            "name": race["name"],
            "date": race["date"],
            "distance_km": race["distance_km"],
            "status": race["status"],
            "priority": race["priority"],
            "place": result.get("place"),
        }
    else:
        out["notes"].append("no race entry for this run: the watch's time and distance are used")
    course = None
    if activity.has_records:
        df = load_records(conn, activity_id, ["dist", "speed", "hr", "cad", "power", "alt"])
        if not df.empty:
            out["pacing"] = pacing(df, time_s, distance)
            out["heart_rate"] = heart_rate(conn, df, activity, day)
            course = pr.course_for(conn, str(activity_id), workspace)
            del df
    if out["pacing"] is None:
        out["notes"].append("no per-second data: no splits, heart rate or course")
    prediction = pr.predict(conn, distance, day=day, course=course, temp_c=temp_c)
    p: dict[str, Any] = {
        "time_s": prediction.get("time_s"),
        "low_s": prediction.get("low_s"),
        "high_s": prediction.get("high_s"),
        "range_pct": prediction.get("range_pct"),
        "inputs_to": prediction["inputs_to"],
        "n_inputs": prediction.get("n_inputs", 0),
        "n_left_out": sum(1 for i in prediction["inputs"] if not i["used"]),
        "course_cost_factor": course["cost_factor"] if course else None,
        "heat": prediction["heat"],
        "notes": prediction["notes"],
    }
    if p["time_s"]:
        p["result_vs_prediction_s"] = round(time_s - p["time_s"], 1)
        p["result_vs_prediction_pct"] = round((time_s / p["time_s"] - 1) * 100, 1)
        p["within_range"] = bool(p["low_s"] <= time_s <= p["high_s"])
    out["prediction"] = p
    earlier = comparable(conn, race["id"] if race else None, activity_id, day, distance)
    for e in earlier:
        e["vs_this_pace_s_per_km"] = round(out["pace_s_per_km"] - e["pace_s_per_km"], 1)
    flat_here = None
    if course:
        flat_here = round(out["pace_s_per_km"] / course["cost_factor"], 1)
    out["course_cost_factor"] = course["cost_factor"] if course else None
    out["flat_pace_s_per_km"] = flat_here
    out["comparable"] = earlier
    out["own_history"] = (
        own_history(out["pace_s_per_km"], [e["pace_s_per_km"] for e in earlier], better="lower")
        if earlier
        else None
    )
    flats = [e["flat_pace_s_per_km"] for e in earlier if e["flat_pace_s_per_km"]]
    out["own_history_flat"] = (
        own_history(flat_here, flats, better="lower") if flat_here and flats else None
    )
    out["recovery"] = recovery(conn, day, today)
    return out


# Text -------------------------------------------------------------------------------------------


def format_text(r: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    name = r["race"]["name"] if r["race"] else (r["activity"]["name"] or "run")
    lines = [
        f"{name}, {r['date']}: {r['label']} in {fmt.duration(r['time_s'])} ({r['time_source']}),"
        f" {fmt.pace(r['pace_s_per_km'])}/km"
        + (f", course cost x{r['course_cost_factor']:.3f}" if r["course_cost_factor"] else "")
    ]
    lines += r["notes"]
    pc = r["pacing"]
    if pc:
        lines.append(
            f"pacing (even {fmt.pace(pc['even_pace_s_per_km'])}/km; vs even effort allows for"
            " the terrain):"
        )
        lines.append(
            fmt.table(
                [
                    {
                        "n": s["n"],
                        "pace": fmt.pace(s["pace_s_per_km"]),
                        "hr": fmt.num(s["avg_hr"]),
                        "updown": f"+{s['ascent_m']:.0f}/-{s['descent_m']:.0f}",
                        "cost": f"{s['cost_factor']:.2f}",
                        "flat": fmt.pace(s["flat_pace_s_per_km"]),
                        "even": fmt.signed_duration(s["vs_even_s"]),
                        "effort": fmt.signed_duration(s["vs_even_effort_s"]),
                    }
                    for s in pc["splits"]
                ],
                [
                    ("n", "km"),
                    ("pace", "pace"),
                    ("hr", "HR"),
                    ("updown", "m up/down"),
                    ("cost", "cost"),
                    ("flat", "flat pace"),
                    ("even", "vs even"),
                    ("effort", "vs even effort"),
                ],
            )
        )
        h = pc["halves"]
        if h and "flat_change_pct" in h:
            lines.append(
                f"halves on the flat: {fmt.pace(h['flat_pace_first_s_per_km'])} then"
                f" {fmt.pace(h['flat_pace_second_s_per_km'])}/km ({h['flat_change_pct']:+.1f} %):"
                f" {pc['verdict']}; flat pace varied {pc['flat_pace_cv_pct']} % (CV)"
            )
    hr = r["heart_rate"]
    if hr:
        if hr["avg_hr"] is None:
            lines.append(f"heart rate: {hr['note']}")
        else:
            parts = [f"heart rate ({hr['check']}): avg {hr['avg_hr']:.0f}"]
            if hr["avg_pct_of_lthr"]:
                parts.append(f"{hr['avg_pct_of_lthr']:.0f} % of LTHR")
            parts.append(f"max {hr['max_hr']:.0f}")
            if hr["max_pct_of_max_hr"]:
                parts.append(f"{hr['max_pct_of_max_hr']:.0f} % of max")
            if hr["last_20min_hr"]:
                parts.append(f"last 20 min {hr['last_20min_hr']:.0f}")
            if hr["drift_bpm"] is not None:
                parts.append(f"drift {hr['drift_bpm']:+.0f} bpm")
            lines.append(", ".join(parts))
    p = r["prediction"]
    if p["time_s"]:
        inside = "inside" if p["within_range"] else "outside"
        lines.append(
            f"prediction from the data up to {p['inputs_to']}: {fmt.duration(p['time_s'])}"
            f" ({fmt.duration(p['low_s'])} to {fmt.duration(p['high_s'])}); result"
            f" {fmt.signed_duration(p['result_vs_prediction_s'])}"
            f" ({p['result_vs_prediction_pct']:+.1f} %), {inside} the range;"
            f" {p['n_inputs']} input(s), {p['n_left_out']} left out (coach analysis predict"
            f" --date {r['date']} lists them)"
        )
    else:
        lines.append("prediction: " + "; ".join(p["notes"]))
    if r["comparable"]:
        lines.append("earlier races over about the same distance:")
        lines.append(
            fmt.table(
                [
                    {
                        "date": e["date"].isoformat(),
                        "name": (e["name"] or "")[:28],
                        "time": fmt.duration(e["time_s"]),
                        "pace": fmt.pace(e["pace_s_per_km"]),
                        "cost": f"{e['cost_factor']:.3f}" if e["cost_factor"] else "-",
                        "flat": fmt.pace(e["flat_pace_s_per_km"]),
                    }
                    for e in r["comparable"]
                ],
                [
                    ("date", "date"),
                    ("name", "race"),
                    ("time", "time"),
                    ("pace", "pace"),
                    ("cost", "cost"),
                    ("flat", "flat pace"),
                ],
            )
        )
        oh = r["own_history"]
        lines.append(f"this pace: rank {oh['rank']} of {oh['n'] + 1}")
        if r["own_history_flat"]:
            ohf = r["own_history_flat"]
            lines.append(f"this pace on the flat: rank {ohf['rank']} of {ohf['n'] + 1}")
    else:
        lines.append("no earlier race within 10 % of the distance")
    rec = r["recovery"]
    if rec["nights"]:
        back = (
            f"back in range on {rec['back_on']} after {rec['nights_below']} night(s) below"
            if rec["back_on"]
            else rec["note"]
        )
        lines.append(f"overnight HRV after the race: {back} (1-3 nights below is common)")
    else:
        lines.append(f"recovery: {rec['note']}")
    return "\n".join(lines)
