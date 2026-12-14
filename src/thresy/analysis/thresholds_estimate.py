"""Suggested thresholds, each with its evidence and the command that would store it. Nothing is
stored here: the coach (or the athlete) decides.

**Efforts** (runs): the races in ``races`` (status ``done``) with a linked run, the runs Garmin
marks as a race (summary ``eventType.typeKey`` = ``race``) and any activity given with
``--activity`` (a time trial), within the window (``--days``, default 365, up to today). Each is
read on its own (records one activity at a time).

* **LTHR**, two methods, ``method`` in the JSON:

  - ``friel_last_20min``: the mean heart rate over the last :data:`LTHR_LAST_S` (20 min) of timer
    time of an effort lasting :data:`LTHR_MIN_S` to :data:`LTHR_MAX_S` (30 to 60 min) by its
    records. Friel's field test is the last 20 minutes of a 30-minute solo time trial (J. Friel,
    *The Triathlete's Training Bible*); a race of 30 to 60 minutes is run at or a little above
    threshold, so its last 20 minutes give about the same.
  - ``race_from_min10`` (lower confidence): for races of :data:`LTHR_MAX_S` to
    :data:`LONG_MAX_S` (60 to 100 min), the mean heart rate from minute 10
    (:data:`LONG_SKIP_S`, the heart rate still rising before) to the end. The threshold is the
    intensity that can be raced for about an hour (J. Daniels, *Daniels' Running Formula*:
    threshold pace is about the pace one can race for 60 minutes), so a race of 60 to 100
    minutes is run at or a little below it, and its mean heart rate is typically at or a few
    beats below LTHR: a lower estimate. Used only when no effort gives the first method.

  The heart rate is checked first (:func:`thresy.analysis.sensor.check`); an effort whose heart
  rate is ``unreliable`` (or absent) gives none. The suggestion is the median over the efforts
  of the method used, rounded to whole bpm, valid from the newest one.
* **Threshold pace** (about one-hour race pace, the definition of ``threshold_pace_s_per_km``):
  any maximal effort of :data:`PACE_MIN_S` to :data:`LONG_MAX_S` (20 to 100 min): the efforts
  above (their official time where the race has one, else timer time) and the bests that
  :func:`thresy.analysis.predict.select` keeps as maximal (on the upper envelope of the window's
  races and bests). Each is put on flat ground with the cost factor of its course where it has
  records (as in ``predict``), and carried to one hour with Riegel's exponent 1.06: the distance
  for 3600 s is ``d · (3600 / t)^(1 / 1.06)``, and its pace is the threshold pace. Trail results
  and courses with a cost factor above :data:`thresy.analysis.predict.ROAD_MAX_COST` give none
  (the cost model underestimates them). The suggestion is the newest of these efforts (the
  faster on the same day), valid from its date, because a threshold should reflect current
  form; a note says when it is older than :data:`PACE_RECENT_DAYS` (90). The fastest of the
  window is shown as context (``fastest``).

**FTP** (rides): :func:`thresy.analysis.ride_power.ftp_estimate`, the function ``coach
analysis power-curve`` shows too: :data:`FTP_SHARE` (95 %) of the best 20-minute power in the
window (Coggan's 20-minute test) from the rides' records, or Garmin's ``maxAvgPower_1200`` for a
ride without power in its records; never below the best hour (``best_60min`` when the best 60
minutes reach 95 % of the best 20); ``low`` confidence when the best 20 minutes look not
all-out (short of what the 3-15 min bests predict, a flat curve from 20 to 30 min, or an hour
that close). Without a 20-minute best, critical power (Monod & Scherrer) from the 3-20 min
bests, ``low``. The critical power of the 3-20 min bests is given with it as the alternative,
and Garmin's own cycling FTP (``garmin_ftp``) beside it, never mixed in.

**CSS** (swims), critical swim speed after Wakayoshi et al. (1992) as coaches use it:
:func:`thresy.analysis.swim_css.from_bests`, the function ``coach analysis css`` uses without a
test: from the fastest 200 m and 400 m of continuous freestyle in pool swims of the window
(consecutive active lengths whose stroke is freestyle or unknown, a rest or another stroke
breaks the run; the pool length must divide the distance), ``CSS pace per 100 m = (T400 -
T200) / 2``. Bests from two different sessions are less sound than a test of both on one day;
the output says which, and ``low`` when the pair does not look like two maximal efforts.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from thresy.analysis import fmt, shared
from thresy.analysis.errors import AnalysisError

WINDOW_DAYS = 365
LTHR_MIN_S = 30 * 60.0
LTHR_MAX_S = 60 * 60.0
LTHR_LAST_S = 20 * 60.0
LONG_MAX_S = 100 * 60.0
LONG_SKIP_S = 10 * 60.0
PACE_MIN_S = 20 * 60.0
PACE_RECENT_DAYS = 90
"""The threshold pace comes from the newest maximal effort; older than this, a note says so."""
FRIEL = "friel_last_20min"
LONG_RACE = "race_from_min10"
LTHR_METHODS = {
    FRIEL: "Friel: mean heart rate of the last 20 min of a 30-60 min race",
    LONG_RACE: (
        "mean heart rate from minute 10 of a 60-100 min race: at or a little below LTHR, a lower"
        " estimate (lower confidence)"
    ),
}
RIEGEL_EXPONENT = 1.06
FTP_SHARE = 0.95
CSS_DISTANCES_M = (200.0, 400.0)
SPORTS = ("run", "ride", "swim")


# Runs: LTHR and threshold pace ------------------------------------------------------------------


def efforts(conn: Any, since: date, until: date, given: list[int]) -> list[dict[str, Any]]:
    """Race runs and given activities in the window, newest first, one row per activity."""
    rows = conn.execute(
        """SELECT a.id, a.local_date, a.name, a.sport, a.type, a.distance_m, a.has_records,
                  coalesce(a.duration_s, a.elapsed_s, a.moving_s) AS timer_s,
                  r.id AS race_id, r.name AS race_name, r.distance_km AS race_km,
                  r.result AS race_result,
                  CASE WHEN r.id IS NOT NULL THEN 'race'
                       WHEN a.id = ANY(%(given)s) THEN 'given'
                       ELSE 'garmin race' END AS origin
             FROM activities a
             LEFT JOIN LATERAL (SELECT * FROM races r WHERE r.activity_id = a.id
                                 AND r.status = 'done' ORDER BY r.id DESC LIMIT 1) r ON true
            WHERE (a.id = ANY(%(given)s))
               OR (a.sport = 'run' AND a.local_date BETWEEN %(lo)s AND %(hi)s
                   AND (r.id IS NOT NULL OR a.raw->'eventType'->>'typeKey' = 'race'))
            ORDER BY a.local_date DESC, a.id DESC""",
        {"given": given, "lo": since, "hi": until},
    ).fetchall()
    return [dict(r) for r in rows]


def pace_at_hour(distance_m: float, time_s: float) -> float:
    """Threshold pace in s/km: the effort carried to one hour with Riegel's 1.06."""
    d60 = distance_m * (3600.0 / time_s) ** (1 / RIEGEL_EXPONENT)
    return 3600.0 / d60 * 1000


def read_effort(conn: Any, e: dict[str, Any]) -> dict[str, Any]:
    """LTHR and threshold pace from one effort (see the module docstring)."""
    import numpy as np

    from thresy.analysis import predict, sensor, terrain
    from thresy.analysis.data import get_activity, load_records, smooth_altitude

    result = dict(e.get("race_result") or {})
    time_s = result.get("time_s") or e["timer_s"]
    distance = e["race_km"] * 1000 if e.get("race_km") else e["distance_m"]
    out: dict[str, Any] = {
        "activity_id": e["id"],
        "local_date": e["local_date"],
        "name": e["race_name"] or e["name"],
        "origin": e["origin"],
        "sport": e["sport"],
        "activity_type": e.get("type"),
        "distance_m": fmt.rounded(distance),
        "time_s": fmt.rounded(time_s),
        "time_source": result.get("source", "watch") if result.get("time_s") else "watch",
        "timer_s": None,
        "terrain_factor": None,
        "lthr_bpm": None,
        "lthr_method": None,
        "hr_check": None,
        "pace60_s_per_km": None,
        "notes": [],
    }
    if e["sport"] != "run":
        out["notes"].append(f"a {e['sport']} activity: LTHR and pace are for runs here")
        return out
    df = None
    if e["has_records"]:
        df = load_records(conn, e["id"], ["dist", "speed", "hr", "cad", "power", "alt"])
        if df.empty:
            df = None
    if df is not None:
        alt = smooth_altitude(df)
        if not np.isnan(alt).all():
            try:
                cost = terrain.course_cost(df["dist"].to_numpy(dtype="float64"), alt)
                out["terrain_factor"] = cost["cost_factor"]
            except AnalysisError:
                pass
    # threshold pace
    factor = out["terrain_factor"] or 1.0
    if not (time_s and distance and PACE_MIN_S <= time_s <= LONG_MAX_S):
        out["notes"].append("not 20 to 100 min long: no threshold pace")
    elif e.get("type") in predict.TRAIL_TYPES:
        out["notes"].append(f"a trail result ({e['type']}): no threshold pace")
    elif factor > predict.ROAD_MAX_COST:
        out["notes"].append(
            f"a hilly course ({(factor - 1) * 100:+.1f} % for its gradients): no threshold pace"
        )
    else:
        out["pace60_s_per_km"] = round(pace_at_hour(distance, time_s / factor), 1)
    # LTHR
    if df is None:
        out["notes"].append("no per-second data: no LTHR")
        return out
    total = float(df["timer"].iloc[-1])
    out["timer_s"] = round(total)
    check = sensor.check(df, get_activity(conn, e["id"]))
    out["hr_check"] = check["verdict"]
    if LTHR_MIN_S <= total <= LTHR_MAX_S:
        method, start = FRIEL, total - LTHR_LAST_S
    elif LTHR_MAX_S < total <= LONG_MAX_S:
        method, start = LONG_RACE, LONG_SKIP_S
    else:
        out["notes"].append("timer time not 30 to 100 min: no LTHR")
        return out
    if check["verdict"] in ("unreliable", "none"):
        out["notes"].append(f"heart rate {check['verdict']}: no LTHR")
        return out
    hr = df.loc[df["timer"] >= start, "hr"].to_numpy(dtype="float64")
    hr = hr[~np.isnan(hr)]
    if hr.size:
        out["lthr_bpm"] = round(float(hr.mean()), 1)
        out["lthr_method"] = method
    return out


def envelope_bests(conn: Any, today: date, days: int, seen: set[int]) -> list[dict[str, Any]]:
    """Bests of 20 to 100 min that :func:`thresy.analysis.predict.select` keeps as maximal, as
    threshold-pace evidence (activities in ``seen`` are already efforts)."""
    from thresy.analysis import predict

    candidates = predict.gather(conn, today + timedelta(days=1), days=days)
    predict.select(candidates, 10000.0)
    out = []
    for i in candidates:
        if i.kind != "best" or not i.used or i.activity_id in seen:
            continue
        if not PACE_MIN_S <= i.time_s <= LONG_MAX_S:
            continue
        out.append(
            {
                "activity_id": i.activity_id,
                "local_date": i.local_date,
                "name": i.name,
                "origin": "best",
                "distance_m": i.distance_m,
                "time_s": round(i.time_s, 1),
                "terrain_factor": i.terrain_factor,
                "pace60_s_per_km": round(pace_at_hour(i.distance_m, i.flat_time_s), 1),
            }
        )
    return out


def _command(
    metric: str, value: str, sport: str, day: date, note: str, source: str = "estimate"
) -> str:
    return (
        f"coach athlete thresholds set {metric} {value} --sport {sport} --from {day.isoformat()}"
        f' --source {source} --note "{note}"'
    )


def _current(conn: Any, metric: str, sport: str, today: date) -> dict[str, Any] | None:
    from thresy.analysis import thresholds as th

    found = th.resolve(conn, metric, today, sport, observe=False)
    if found is None:
        return None
    return {
        "value": found.value,
        "text": found.text,
        "source": found.source,
        "valid_from": found.valid_from,
    }


def run_suggestions(
    conn: Any, read: list[dict[str, Any]], bests: list[dict[str, Any]], today: date
) -> list[dict[str, Any]]:
    from thresy.analysis import fmt

    out = []
    with_hr = [r for r in read if r["lthr_bpm"] is not None]
    method = FRIEL if any(r["lthr_method"] == FRIEL for r in with_hr) else LONG_RACE
    lthr = [r for r in with_hr if r["lthr_method"] == method]
    if lthr:
        value = round(shared.median(r["lthr_bpm"] for r in lthr))
        newest = max(r["local_date"] for r in lthr)
        if method == FRIEL:
            note = (
                f"median HR of the last 20 min of {fmt.quantity(len(lthr), 'race')} of 30-60 min,"
                f" to {newest}"
            )
        else:
            note = (
                f"median HR from min 10 of {fmt.quantity(len(lthr), 'race')} of 60-100 min,"
                f" to {newest};"
                " a lower estimate"
            )
        out.append(
            {
                "metric": "lthr",
                "sport": "run",
                "value": value,
                "text": f"{value} bpm",
                "valid_from": newest,
                "method": method,
                "method_text": LTHR_METHODS[method],
                "confidence": "normal" if method == FRIEL else "lower",
                "evidence": [
                    {
                        k: r[k]
                        for k in ("activity_id", "local_date", "name", "lthr_bpm", "lthr_method")
                    }
                    | {"used": r["lthr_method"] == method}
                    for r in with_hr
                ],
                "current": _current(conn, "lthr", "run", today),
                "command": _command("lthr", str(value), "run", newest, note),
            }
        )
    paced = [r for r in [*read, *bests] if r["pace60_s_per_km"] is not None]
    if paced:
        # the newest maximal effort (ties: the faster); the fastest of the window as context
        chosen = max(paced, key=lambda r: (r["local_date"], -r["pace60_s_per_km"]))
        fastest = min(paced, key=lambda r: r["pace60_s_per_km"])
        age = (today - chosen["local_date"]).days
        value = round(chosen["pace60_s_per_km"])
        text = fmt.pace(value)
        note = (
            f"{shared.distance_label(chosen['distance_m'])} in {fmt.duration(chosen['time_s'])} on"
            f" {chosen['local_date']}, carried to 1 h with Riegel 1.06"
        )
        out.append(
            {
                "metric": "threshold_pace_s_per_km",
                "sport": "run",
                "value": value,
                "text": f"{text}/km",
                "valid_from": chosen["local_date"],
                "method": "newest_maximal_effort_to_60min",
                "method_text": (
                    "the newest maximal effort of 20-100 min on flat ground, carried to one hour"
                    " (Riegel 1.06)"
                ),
                "recent": age <= PACE_RECENT_DAYS,
                "fastest": {
                    "value": round(fastest["pace60_s_per_km"]),
                    "text": f"{fmt.pace(round(fastest['pace60_s_per_km']))}/km",
                    "local_date": fastest["local_date"],
                    "distance_m": fastest["distance_m"],
                    "time_s": fastest["time_s"],
                    "activity_id": fastest["activity_id"],
                },
                "confidence": "normal",
                "evidence": [
                    {
                        k: r[k]
                        for k in (
                            "activity_id",
                            "local_date",
                            "name",
                            "origin",
                            "distance_m",
                            "time_s",
                            "terrain_factor",
                            "pace60_s_per_km",
                        )
                    }
                    for r in paced
                ],
                "current": _current(conn, "threshold_pace_s_per_km", "run", today),
                "command": _command(
                    "threshold_pace_s_per_km", text, "run", chosen["local_date"], note
                ),
            }
        )
    return out


# Rides: FTP -------------------------------------------------------------------------------------


def ftp_suggestion(
    conn: Any, since: date, until: date, today: date, *, curve: Any = None
) -> dict[str, Any] | None:
    """The FTP suggestion from the rides of the window (``curve``: a
    :class:`thresy.analysis.ride_power.Curve` of the same window already computed)."""
    from thresy.analysis import ride_common, ride_power

    found = ride_power.ftp_estimate(curve or ride_power.period_curve(conn, since, until))
    if found is None:
        return None
    value = found["value_w"]

    def item(best: dict[str, Any], key: str) -> dict[str, Any]:
        return {
            "activity_id": best["activity_id"],
            "local_date": best["local_date"],
            "name": best["name"],
            key: best["power_w"],
            "source": best["source"],
        }

    if found["method"] == ride_power.COGGAN:
        best = found["best_20min"]
        note = f"95 % of the best 20 min, {found['power_20min_w']:.0f} W on {best['local_date']}"
        evidence = [item({**best, "power_w": found["power_20min_w"]}, "power_20min_w")]
    elif found["method"] == ride_power.BEST_HOUR:
        hour = found["best_60min"]
        note = f"the best hour, {hour['power_w']:.0f} W on {hour['local_date']}: at least the FTP"
        evidence = [
            item(hour, "power_60min_w"),
            item({**found["best_20min"], "power_w": found["power_20min_w"]}, "power_20min_w"),
        ]
    else:
        note = f"critical power from the 3-20 min bests to {found['valid_from']}, no 20-min best"
        evidence = found["critical_power"]["points"]
    garmin = ride_common.garmin_ftp(conn, until)
    if garmin is not None:
        garmin["vs_estimate_pct"] = round((garmin["value_w"] - value) / value * 100, 1)
    return {
        "metric": "ftp_w",
        "sport": "ride",
        "value": value,
        "text": f"{value} W",
        "valid_from": found["valid_from"],
        "method": found["method"],
        "method_text": found["method_text"],
        "confidence": found["confidence"],
        "confidence_note": found["confidence_note"],
        "evidence": evidence,
        "critical_power": found["critical_power"],
        "max_effort_check": found["max_effort_check"],
        "curve_check": found["curve_check"],
        "garmin_ftp": garmin,
        "current": _current(conn, "ftp_w", "ride", today),
        "command": _command("ftp_w", str(value), "ride", found["valid_from"], note),
    }


# Swims: CSS -------------------------------------------------------------------------------------


def css_suggestion(
    conn: Any, since: date, until: date, today: date, *, found: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    """The CSS suggestion: from the swim bests of the window, or from ``found`` (a result of
    :func:`thresy.analysis.swim_css.from_tests`)."""
    from thresy.analysis import fmt, swim_css

    if found is None:
        found = swim_css.from_bests(conn, since, until)
    if found is None or found.get("pace_s_per_100m") is None:
        return None
    t200, t400 = found["t200_s"], found["t400_s"]
    value = round((t400 - t200) / 2)
    text = fmt.pace(value)
    if found["source"] == "test":
        note = f"CSS test: 400 m {fmt.duration(t400)}, 200 m {fmt.duration(t200)}"
    else:
        note = f"200 m {fmt.duration(t200)}, 400 m {fmt.duration(t400)}" + (
            " in one session" if found["same_session"] else " from two sessions"
        )
    return {
        "metric": "css_s_per_100m",
        "sport": "swim",
        "value": value,
        "text": f"{text}/100m",
        "valid_from": found["valid_from"],
        "method": swim_css.METHOD,
        "method_text": swim_css.METHOD_TEXT,
        "confidence": found["confidence"],
        "same_session": found["same_session"],
        "source": found["source"],
        "css_mps": found["css_mps"],
        "ratio_400_200": found["ratio"],
        "notes": found["notes"],
        "evidence": found["evidence"],
        "current": _current(conn, "css_s_per_100m", "swim", today),
        "command": _command(
            "css_s_per_100m",
            text,
            "swim",
            found["valid_from"],
            note,
            source="manual" if found["source"] == "test" else "estimate",
        ),
    }


# All --------------------------------------------------------------------------------------------


def estimate(
    conn: Any,
    *,
    today: date,
    sport: str | None = None,
    days: int = WINDOW_DAYS,
    given: list[int] | None = None,
) -> dict[str, Any]:
    """Suggestions for ``sport`` (None: every sport with data) from the last ``days`` days."""
    since = today - timedelta(days=days)
    suggestions: list[dict[str, Any]] = []
    read: list[dict[str, Any]] = []
    bests: list[dict[str, Any]] = []
    if sport in (None, "run"):
        read = [read_effort(conn, e) for e in efforts(conn, since, today, given or [])]
        bests = envelope_bests(conn, today, days, {r["activity_id"] for r in read})
        suggestions += run_suggestions(conn, read, bests, today)
    if sport in (None, "ride"):
        ftp = ftp_suggestion(conn, since, today, today)
        if ftp:
            suggestions.append(ftp)
    if sport in (None, "swim"):
        css = css_suggestion(conn, since, today, today)
        if css:
            suggestions.append(css)
    for s in suggestions:
        cur = s["current"]
        s["change"] = None if cur is None else round(s["value"] - cur["value"], 1)
    return {
        "from": since,
        "to": today,
        "sport": sport or "all",
        "suggestions": suggestions,
        "efforts": read,
        "bests": bests,
        "stored": False,
    }


def format_text(result: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    lines = [
        f"suggested thresholds from {result['from']} to {result['to']} (nothing was stored;"
        " run a command below to store one)"
    ]
    if not result["suggestions"]:
        lines.append(
            "no evidence: no races or time trials of 20-100 min, no maximal bests of that length,"
            " no 20-min power, no swim bests in the window (a time trial counts with"
            " --activity ID)"
        )
    for s in result["suggestions"]:
        cur = s["current"]
        now = (
            f"now {cur['text']}, {cur['source']} from {cur['valid_from']}" if cur else "none stored"
        )
        lines.append(f"{s['metric']} ({s['sport']}): {s['text']} ({now}). {s['method_text']}")
        if s.get("fastest"):
            f = s["fastest"]
            lines.append(
                f"  fastest in the window: {f['text']} ({shared.distance_label(f['distance_m'])} in"
                f" {fmt.duration(f['time_s'])} on {f['local_date']})"
            )
        if s.get("recent") is False:
            lines.append(
                f"  no maximal effort in the last {PACE_RECENT_DAYS} days: this one is older,"
                " form may have changed"
            )
        if s.get("confidence") == "low":
            why = s.get("confidence_note") or "; ".join(s.get("notes") or [])
            lines.append(f"  confidence low: {why}")
        cp = s.get("critical_power") or {}
        if cp.get("cp_w") is not None and s.get("method") != "critical_power":
            lines.append(
                f"  alternative: critical power {cp['cp_w']:.0f} W (Monod & Scherrer, {cp['n']}"
                " bests of 3-20 min)"
            )
        if s.get("garmin_ftp"):
            from thresy.analysis.ride_common import garmin_ftp_text

            lines.append(f"  {garmin_ftp_text(s['garmin_ftp'])}")
        lines.append(f"  {s['command']}")
    rows = [*result["efforts"], *result["bests"]]
    if rows:
        lines.append("efforts read (HR: last 20 min, or from min 10 of a 60-100 min race):")
        lines.append(
            fmt.table(
                [
                    {
                        "date": e["local_date"].isoformat(),
                        "what": f"{e['origin']}: {(e['name'] or '')[:24]}",
                        "dist": fmt.km(e["distance_m"], 1) if e["distance_m"] else "-",
                        "time": fmt.duration(e["time_s"]),
                        "terrain": "-"
                        if e["terrain_factor"] is None
                        else f"{(e['terrain_factor'] - 1) * 100:+.1f}%",
                        "hr": fmt.num(e.get("lthr_bpm")),
                        "check": e.get("hr_check") or "-",
                        "pace": fmt.pace(e["pace60_s_per_km"]),
                    }
                    for e in rows
                ],
                [
                    ("date", "date"),
                    ("what", "effort"),
                    ("dist", "km"),
                    ("time", "time"),
                    ("terrain", "terrain"),
                    ("hr", "HR"),
                    ("check", "HR check"),
                    ("pace", "1 h pace"),
                ],
            )
        )
        for e in result["efforts"]:
            for note in e["notes"]:
                lines.append(f"{e['local_date']} {e['activity_id']}: {note}")
    return "\n".join(lines)
