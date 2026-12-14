"""Garmin's own numbers in one place: ``coach analysis garmin-status`` (docs/analysis/fitness.md).

Garmin's estimates as Garmin computed them, from the views of migration 0012
(:mod:`thresy.analysis.garmin_views`), each with its date: training status, acute and chronic
load (ACWR), load balance, training readiness, VO2max, endurance and hill score, race
predictions, lactate threshold and FTP. Over a window of ``days`` days ending on ``day``:

* **now**: the newest value on or before ``day``;
* **then**: the newest value on or before the day before the window (``day - days``), for the
  change over the window;
* training status: the days per status in the window; readiness: median, lowest and highest
  score of the window.

Garmin's codes (``PRODUCTIVE``, ``OPTIMAL``, ``HIGH_AEROBIC_OVERAGE``) stay codes in the JSON;
the text writes them as words.

Every number is Garmin's own estimate from Garmin's own models; thresy shows them as they are
and never mixes them with its own evaluations. A section without data is None and named in
``missing``.

Standard library only.
"""

from __future__ import annotations

import statistics
from collections import Counter
from datetime import date, timedelta
from typing import Any

from thresy.analysis import fmt
from thresy.analysis import garmin_views as gv

SOURCE = "Garmin's own estimates from Garmin's own models, as Garmin computed them"
SUFFIX = " · Garmin's estimate"
SECTIONS = (
    "training_status",
    "load",
    "load_balance",
    "readiness",
    "vo2max",
    "scores",
    "race_predictions",
    "thresholds",
)
BALANCE_PARTS = (
    ("aerobic_low", "load_aerobic_low"),
    ("aerobic_high", "load_aerobic_high"),
    ("anaerobic", "load_anaerobic"),
)
PREDICTIONS = (
    ("5k", "time_5k_s"),
    ("10k", "time_10k_s"),
    ("half", "time_half_s"),
    ("marathon", "time_marathon_s"),
)
DISTANCE_NAMES = {"5k": "5 km", "10k": "10 km", "half": "half", "marathon": "marathon"}


def words(code: Any) -> str | None:
    """Garmin's code as words: ``HIGH_AEROBIC_OVERAGE`` -> ``high aerobic overage``."""
    if code is None:
        return None
    return str(code).replace("_", " ").lower()


def _r(value: Any, digits: int = 0) -> float | None:
    return None if value is None else round(float(value), digits) + 0.0


def training_status(conn: Any, day: date, first: date) -> dict[str, Any] | None:
    now = gv.status_on(conn, day, "status_code")
    if now is None:
        return None
    window = [
        r for r in gv.status_series(conn, first, day) if r["status"] or r["status_code"] is not None
    ]
    counts = Counter(r["status"] or f"code {r['status_code']}" for r in window)
    return {
        "date": now["calendar_date"],
        "status": now["status"],
        "status_code": now["status_code"],
        "feedback": now["status_feedback"],
        "since": now["since_date"],
        "sport": now["sport"],
        "paused": now["training_paused"],
        "fitness_trend": now["fitness_trend"],
        "days_by_status": dict(counts.most_common()),
    }


def load(conn: Any, day: date, before: date) -> dict[str, Any] | None:
    def one(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        return {
            "date": row["calendar_date"],
            "acwr": _r(row["acwr"], 2),
            "acwr_status": row["acwr_status"],
            "acute_load": _r(row["acute_load"]),
            "chronic_load": _r(row["chronic_load"]),
            "chronic_load_min": _r(row["chronic_load_min"]),
            "chronic_load_max": _r(row["chronic_load_max"]),
        }

    now = one(gv.status_on(conn, day, "acwr"))
    if now is None:
        return None
    return {**now, "then": one(gv.status_on(conn, before, "acwr"))}


def load_balance(conn: Any, day: date) -> dict[str, Any] | None:
    row = gv.status_on(conn, day, "load_aerobic_low")
    if row is None:
        return None
    parts = []
    for name, column in BALANCE_PARTS:
        value, lo, hi = row[column], row[f"{column}_min"], row[f"{column}_max"]
        if value is None:
            continue
        position = None
        if lo is not None and hi is not None:
            position = "below" if value < lo else "above" if value > hi else "within"
        parts.append(
            {"part": name, "load": _r(value), "min": _r(lo), "max": _r(hi), "position": position}
        )
    return {
        "date": row["calendar_date"],
        "feedback": row["load_balance_feedback"],
        "parts": parts,
    }


def readiness(conn: Any, day: date, first: date) -> dict[str, Any] | None:
    scores = gv.readiness_scores(conn, first, day)
    newest = max(scores) if scores else None
    if newest is None:
        return None
    row = gv.readiness(conn, newest) or {}
    values = list(scores.values())
    return {
        "date": newest,
        "score": scores[newest],
        "level": row.get("level"),
        "feedback": row.get("feedback_short"),
        "window": {
            "n": len(values),
            "median": _r(statistics.median(values), 1),
            "min": min(values),
            "max": max(values),
        },
    }


def vo2max(conn: Any, day: date, before: date) -> dict[str, Any] | None:
    out = {}
    for sport in ("run", "ride"):
        now = gv.vo2max_on(conn, day, sport)
        if now is None:
            continue
        then = gv.vo2max_on(conn, before, sport)
        change = _r(now["vo2max"] - then["vo2max"], 1) if then else None
        out[sport] = {**now, "then": then, "change": change}
    return out or None


def scores(conn: Any, day: date, before: date) -> dict[str, Any] | None:
    now = gv.scores_on(conn, day)
    if not any(now.values()):
        return None
    then = gv.scores_on(conn, before)
    out = {}
    for key, found in now.items():
        if found is None:
            continue
        old = then.get(key)
        out[key] = {
            **found,
            "then": old,
            "change": found["value"] - old["value"] if old else None,
        }
    return out


def race_predictions(conn: Any, day: date, before: date) -> dict[str, Any] | None:
    now = gv.predictions_on(conn, day)
    if now is None:
        return None
    then = gv.predictions_on(conn, before)
    distances = []
    for name, column in PREDICTIONS:
        if not now[column]:
            continue
        old = then[column] if then and then[column] else None
        distances.append(
            {
                "distance": name,
                "time_s": _r(now[column]),
                "then_s": _r(old),
                "change_s": _r(now[column] - old) if old else None,
            }
        )
    return {
        "date": now["calendar_date"],
        "then_date": then["calendar_date"] if then else None,
        "distances": distances,
    }


def thresholds(conn: Any, day: date) -> dict[str, Any] | None:
    found = gv.thresholds(conn, day)
    if not any(found.values()):
        return None
    speed = found["lt_speed_mps"]
    if speed is not None:
        speed = {**speed, "pace_s_per_km": _r(1000 / speed["value"])}
    return {**found, "lt_speed_mps": speed}


def garmin_status(conn: Any, day: date, *, days: int = 28) -> dict[str, Any]:
    """Garmin's own numbers on ``day``, with the change over the ``days`` days before."""
    if days < 1:
        raise ValueError("days must be at least 1")
    first = day - timedelta(days=days - 1)
    before = day - timedelta(days=days)
    result: dict[str, Any] = {
        "date": day,
        "days": days,
        "from": first,
        "then_on_or_before": before,
        "source": SOURCE,
        "training_status": training_status(conn, day, first),
        "load": load(conn, day, before),
        "load_balance": load_balance(conn, day),
        "readiness": readiness(conn, day, first),
        "vo2max": vo2max(conn, day, before),
        "scores": scores(conn, day, before),
        "race_predictions": race_predictions(conn, day, before),
        "thresholds": thresholds(conn, day),
    }
    result["missing"] = [s for s in SECTIONS if result[s] is None]
    return result


# Text ------------------------------------------------------------------------------------------


def _signed(value: float | None, digits: int = 0) -> str:
    if value is None:
        return "-"
    shown = round(float(value), digits) + 0.0
    return ("+" if shown > 0 else "") + fmt.num(shown, digits)


def _then(days: int) -> str:
    return f"{days} days before"


def format_text(r: dict[str, Any]) -> str:
    days = r["days"]
    lines = [
        f"Garmin's own numbers on {r['date']}, window {days} days from {r['from']}: estimates"
        " from Garmin's own models as Garmin computed them, not thresy's"
    ]
    ts = r["training_status"]
    if ts:
        spread = ", ".join(f"{words(k)} {n}" for k, n in ts["days_by_status"].items())
        since = f", since {ts['since']}" if ts["since"] else ""
        paused = ", training paused" if ts["paused"] else ""
        lines.append(
            f"training status ({ts['date']}): {words(ts['status']) or ts['status_code']}"
            f"{since}{paused}" + (f"; days in the window: {spread}" if spread else "") + SUFFIX
        )
    ld = r["load"]
    if ld:
        span = ""
        if ld["chronic_load_min"] is not None and ld["chronic_load_max"] is not None:
            span = (
                f" (Garmin's range {fmt.num(ld['chronic_load_min'])} to"
                f" {fmt.num(ld['chronic_load_max'])})"
            )
        then = ld["then"]
        before = (
            f"; {_then(days)} ({then['date']}): ACWR {fmt.num(then['acwr'], 2)}, acute"
            f" {fmt.num(then['acute_load'])}, chronic {fmt.num(then['chronic_load'])}"
            if then
            else ""
        )
        status = f" {words(ld['acwr_status'])}" if ld["acwr_status"] else ""
        lines.append(
            f"load ({ld['date']}): ACWR {fmt.num(ld['acwr'], 2)}{status}, acute"
            f" {fmt.num(ld['acute_load'])}, chronic {fmt.num(ld['chronic_load'])}{span}{before}"
            + SUFFIX
        )
    lb = r["load_balance"]
    if lb:
        parts = ", ".join(
            f"{words(p['part'])} {fmt.num(p['load'])}"
            + (
                f" {p['position']} {fmt.num(p['min'])} to {fmt.num(p['max'])}"
                if p["position"]
                else ""
            )
            for p in lb["parts"]
        )
        feedback = f"; {words(lb['feedback'])}" if lb["feedback"] else ""
        lines.append(f"load balance, 4 weeks ({lb['date']}): {parts}{feedback}" + SUFFIX)
    rd = r["readiness"]
    if rd:
        w = rd["window"]
        level = f" {words(rd['level'])}" if rd["level"] else ""
        lines.append(
            f"training readiness ({rd['date']}): {rd['score']}{level}; the window: median"
            f" {fmt.num(w['median'], 1)}, {w['min']} to {w['max']} ({w['n']} days)" + SUFFIX
        )
    vo = r["vo2max"] or {}
    for sport, v in vo.items():
        then = (
            f", {_then(days)} {fmt.num(v['then']['vo2max'], 1)} ({_signed(v['change'], 1)})"
            if v["then"]
            else ""
        )
        lines.append(f"VO2max {sport} ({v['date']}): {fmt.num(v['vo2max'], 1)}{then}" + SUFFIX)
    sc = r["scores"] or {}
    for key, name in (("endurance_score", "endurance score"), ("hill_score", "hill score")):
        s = sc.get(key)
        if s:
            then = (
                f", {_then(days)} {s['then']['value']} ({_signed(s['change'])})"
                if s["then"]
                else ""
            )
            lines.append(f"{name} ({s['date']}): {s['value']}{then}" + SUFFIX)
    rp = r["race_predictions"]
    if rp:
        parts = ", ".join(
            f"{DISTANCE_NAMES[d['distance']]} {fmt.duration(d['time_s'])}"
            + (f" (was {fmt.duration(d['then_s'])})" if d["then_s"] else "")
            for d in rp["distances"]
        )
        was = f"; was: {rp['then_date']}" if rp["then_date"] else ""
        lines.append(f"race predictions ({rp['date']}{was}): {parts}" + SUFFIX)
    th = r["thresholds"]
    if th:
        parts = []
        hr, speed = th["lt_hr_bpm"], th["lt_speed_mps"]
        if hr or speed:
            lt = "lactate threshold"
            if hr:
                lt += f" {fmt.num(hr['value'])} bpm"
            if speed:
                lt += f" at {fmt.pace(speed['pace_s_per_km'])}/km"
            parts.append(f"{lt} ({(hr or speed)['date']})")
        for key, name in (("run_ftp_w", "running FTP"), ("ride_ftp_w", "cycling FTP")):
            if th[key]:
                parts.append(f"{name} {fmt.num(th[key]['value'])} W ({th[key]['date']})")
        lines.append("thresholds: " + ", ".join(parts) + SUFFIX)
    if r["missing"]:
        lines.append(
            "nothing stored for: "
            + ", ".join(m.replace("_", " ") for m in r["missing"])
            + " (the sync's Garmin feeds, see docs/garmin-views.md)"
        )
    return "\n".join(lines)
