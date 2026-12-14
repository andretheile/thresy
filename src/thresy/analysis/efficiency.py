"""The efficiency factor (EF) of steady aerobic sessions over time.

**EF** is output per heartbeat:

* runs: speed in metres per minute / average heart rate = metres per beat, with Garmin's
  grade-adjusted speed (``avg_gap_speed_mps``) where the summary has it, else the average speed
  (``speed_source`` says which);
* rides: power / average heart rate in W per bpm, with the normalized power where Garmin has it,
  else the average power; rides without power are left out (speed on a bike depends on wind,
  drafting and the road).

Everything comes from the summary columns and keys, one row per activity: no per-second data.

**Steady aerobic sessions** (:func:`steady`), because EF means something only at an easy,
even effort:

* at least :data:`MIN_DURATION_S` (20 min) of moving time;
* average heart rate at most :data:`STEADY_LTHR_SHARE` (90 %) of the lactate threshold heart rate
  in force today (zones 1-2 of the ``pct_lthr`` model); without one, at most
  :data:`STEADY_MAX_HR_SHARE` (80 %) of the maximum heart rate in force (stored, or observed from
  the data); without either, no cap (the output says so);
* at most :data:`MAX_HARD_SHARE` (10 %) of the time in Garmin's heart-rate zones 4 and 5
  (``hrTimeInZone_4`` + ``_5`` over all five), when the summary has zone times: an interval
  session can have a low average heart rate;
* runs on a treadmill or indoors (:data:`INDOOR_TYPES`) are left out: their speed is an
  estimate from the wrist or a foot pod.

**By month**: the median EF of the month's steady sessions, with the median heart rate and speed
or power. **Trend**: the Theil-Sen slope of EF against the date over all steady sessions (the
median of the slopes between every pair of sessions; a few sessions with a wrong heart rate do
not move it), per month and as a percent of the median EF; ``improving`` or ``declining`` from
:data:`TREND_FLAT_PCT_PER_MONTH` % per month, else ``flat``. It needs
:data:`MIN_TREND_SESSIONS` sessions over at least two months.

**Own history**: the latest month's median against the earlier months' medians, and the last
session's EF against every steady session of the window (:mod:`thresy.analysis.own_history`).

**Heat** (``heat_adjust``): each EF is moved to the median temperature of the sessions with the
athlete's own curve from :mod:`thresy.analysis.heat`, so a summer dip does not read as lost
fitness. Sessions without a temperature keep their EF.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from thresy.analysis import fmt, periods, shared
from thresy.analysis.output import speed_fields
from thresy.analysis.own_history import own_history

SPORTS = ("run", "ride")
MIN_DURATION_S = 1200.0
STEADY_LTHR_SHARE = 0.90
STEADY_MAX_HR_SHARE = 0.80
MAX_HARD_SHARE = 0.10
INDOOR_TYPES = ("treadmill_running", "indoor_running", "virtual_run")
TREND_FLAT_PCT_PER_MONTH = 0.5
MIN_TREND_SESSIONS = 6
DAYS_PER_MONTH = 30.44

UNITS = {"run": "m per beat", "ride": "W per bpm"}


def _zone_sql() -> str:
    return ", ".join(f"{shared.raw_number(f'hrTimeInZone_{k}')} AS z{k}" for k in range(1, 6))


def sessions(conn: Any, sport: str, since: date, until: date) -> list[dict[str, Any]]:
    """Every activity of ``sport`` with heart rate between ``since`` and ``until`` with its EF
    (None when it has none), zone share and temperatures; not yet filtered."""
    rows = conn.execute(
        f"""SELECT a.id, a.local_date, a.type, a.name, a.avg_hr, a.max_hr,
                   coalesce(a.moving_s, a.duration_s) AS time_s, a.distance_m,
                   a.avg_speed_mps, a.avg_gap_speed_mps, a.norm_power_w, a.avg_power_w,
                   {_zone_sql()},
                   {shared.raw_number("minTemperature")} AS temp_min_c,
                   {shared.raw_number("maxTemperature")} AS temp_max_c
              FROM activities a
             WHERE a.sport = %s AND a.local_date BETWEEN %s AND %s AND a.avg_hr > 0
             ORDER BY a.local_date, a.start_utc, a.id""",
        (sport, since, until),
    ).fetchall()
    out = []
    for r in rows:
        s = dict(r)
        zones = [s.pop(f"z{k}") for k in range(1, 6)]
        total = sum(z for z in zones if z)
        s["hard_share"] = round(((zones[3] or 0) + (zones[4] or 0)) / total, 3) if total else None
        s["ef"] = None
        if sport == "run":
            speed, source = s["avg_gap_speed_mps"], "gap"
            if not speed:
                speed, source = s["avg_speed_mps"], "avg"
            if not speed and s["distance_m"] and s["time_s"]:
                speed, source = s["distance_m"] / s["time_s"], "avg"
            s["speed_mps"] = speed
            s["speed_source"] = source if speed else None
            if speed:
                s["ef"] = speed * 60 / s["avg_hr"]
        else:
            power, source = s["norm_power_w"], "np"
            if not power:
                power, source = s["avg_power_w"], "avg"
            s["power_w"] = power
            s["power_source"] = source if power else None
            if power:
                s["ef"] = power / s["avg_hr"]
        out.append(s)
    return out


def hr_cap(conn: Any, sport: str, day: date) -> dict[str, Any]:
    """The average heart rate a steady session may have, and where it comes from."""
    from thresy.analysis import thresholds as th

    lthr = th.resolve(conn, "lthr", day, sport)
    if lthr is not None:
        return {
            "cap_bpm": round(lthr.value * STEADY_LTHR_SHARE, 1),
            "rule": f"{STEADY_LTHR_SHARE:.0%} of LTHR",
            "basis": "lthr",
            "basis_bpm": lthr.value,
            "basis_source": lthr.source,
        }
    max_hr = th.resolve(conn, "max_hr", day, sport)
    if max_hr is not None:
        return {
            "cap_bpm": round(max_hr.value * STEADY_MAX_HR_SHARE, 1),
            "rule": f"{STEADY_MAX_HR_SHARE:.0%} of max HR",
            "basis": "max_hr",
            "basis_bpm": max_hr.value,
            "basis_source": max_hr.source,
        }
    return {"cap_bpm": None, "rule": "no heart-rate cap: no LTHR or max HR in force"}


def steady(s: dict[str, Any], sport: str, cap_bpm: float | None) -> str | None:
    """Why a session is not a steady aerobic one, or None when it is (module docstring)."""
    if s["ef"] is None:
        return "no power" if sport == "ride" else "no speed"
    if (s["time_s"] or 0) < MIN_DURATION_S:
        return "shorter than 20 min"
    if sport == "run" and s["type"] in INDOOR_TYPES:
        return "indoors"
    if cap_bpm is not None and s["avg_hr"] > cap_bpm:
        return "heart rate above the cap"
    if s["hard_share"] is not None and s["hard_share"] > MAX_HARD_SHARE:
        return "too much time in zones 4-5"
    return None


def steady_sessions(
    conn: Any, sport: str, since: date, until: date, *, cap: dict[str, Any] | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The steady sessions and a summary of the filter (counts of each reason)."""
    cap = cap or hr_cap(conn, sport, until)
    found = sessions(conn, sport, since, until)
    kept, reasons = [], {}
    for s in found:
        why = steady(s, sport, cap["cap_bpm"])
        if why is None:
            kept.append(s)
        else:
            reasons[why] = reasons.get(why, 0) + 1
    return kept, {**cap, "sessions": len(found), "steady": len(kept), "left_out": reasons}


def session_row(s: dict[str, Any], sport: str) -> dict[str, Any]:
    out = {
        "activity_id": s["id"],
        "local_date": s["local_date"],
        "name": s["name"],
        "avg_hr": s["avg_hr"],
        "ef": round(s["ef"], 3),
    }
    if sport == "run":
        out.update(speed_fields(s["speed_mps"], sport), speed_source=s["speed_source"])
    else:
        out.update(power_w=s["power_w"], power_source=s["power_source"])
    if "ef_adjusted" in s:
        out["ef_adjusted"] = fmt.rounded(s["ef_adjusted"], 3)
        out["temp_c"] = s.get("temp_c")
    return out


def trend(kept: list[dict[str, Any]], key: str = "ef") -> dict[str, Any]:
    """The Theil-Sen slope of ``key`` against the date (module docstring)."""
    if len(kept) < MIN_TREND_SESSIONS:
        return {"n": len(kept), "note": f"needs {MIN_TREND_SESSIONS} steady sessions"}
    days = [s["local_date"].toordinal() for s in kept]
    if max(days) - min(days) < 2 * DAYS_PER_MONTH:
        return {"n": len(kept), "note": "needs sessions over at least two months"}
    values = [s[key] for s in kept]
    slope = shared.theil_sen(days, values)
    mid = shared.median(values)
    if slope is None or not mid:
        return {"n": len(kept), "note": "no slope"}
    per_month = slope * DAYS_PER_MONTH
    pct = per_month / mid * 100
    word = "flat"
    if pct >= TREND_FLAT_PCT_PER_MONTH:
        word = "improving"
    elif pct <= -TREND_FLAT_PCT_PER_MONTH:
        word = "declining"
    return {
        "n": len(kept),
        "slope_per_month": round(per_month, 5),
        "slope_pct_per_month": round(pct, 2),
        "direction": word,
        "method": "Theil-Sen",
    }


def monthly(
    kept: list[dict[str, Any]], sport: str, since: date, until: date, key: str = "ef"
) -> list[dict[str, Any]]:
    by_month: dict[str, list[dict[str, Any]]] = {}
    for s in kept:
        by_month.setdefault(periods.month_key(s["local_date"]), []).append(s)
    out = []
    for month in periods.month_list(since, until):
        items = by_month.get(month, [])
        row: dict[str, Any] = {
            "month": month,
            "n": len(items),
            "ef_median": fmt.rounded(shared.median(s[key] for s in items), 3),
            "avg_hr_median": fmt.rounded(shared.median(s["avg_hr"] for s in items)),
        }
        if sport == "run":
            row.update(speed_fields(shared.median(s["speed_mps"] for s in items), sport))
        else:
            row["power_w_median"] = fmt.rounded(shared.median(s["power_w"] for s in items))
        out.append(row)
    return out


def efficiency(
    conn: Any,
    sport: str,
    *,
    today: date,
    months: int,
    heat_adjust: bool = False,
    temp_source: str = "summary",
) -> dict[str, Any]:
    """EF of the steady sessions of the last ``months`` months: by month, trend, own history."""
    since = periods.months_back(today, months)
    kept, filt = steady_sessions(conn, sport, since, today)
    key = "ef"
    heat_info = None
    if heat_adjust:
        from thresy.analysis import heat

        heat_info = heat.adjust(conn, kept, sport, temp_source=temp_source)
        key = "ef_adjusted"
    months_out = monthly(kept, sport, since, today, key)
    medians = [m for m in months_out if m["ef_median"] is not None]
    latest = None
    if medians:
        last = medians[-1]
        earlier = [m["ef_median"] for m in medians[:-1]]
        latest = {
            "month": last["month"],
            "ef_median": last["ef_median"],
            "n": last["n"],
            "own_history": own_history(last["ef_median"], earlier, better="higher", digits=3),
        }
    last_session = None
    if kept:
        s = kept[-1]
        last_session = {
            **session_row(s, sport),
            "own_history": own_history(s[key], [x[key] for x in kept], better="higher", digits=3),
        }
    return {
        "sport": sport,
        "unit": UNITS[sport],
        "from": since,
        "to": today,
        "filter": filt,
        "heat": heat_info,
        "months": months_out,
        "trend": trend(kept, key),
        "latest_month": latest,
        "last_session": last_session,
        "sessions": [session_row(s, sport) for s in kept],
    }


def filter_text(filt: dict[str, Any]) -> str:
    cap = (
        f"avg HR ≤ {filt['cap_bpm']:.0f} ({filt['rule']} {filt['basis_bpm']:.0f},"
        f" {filt['basis_source']})"
        if filt.get("cap_bpm") is not None
        else filt["rule"]
    )
    left = ", ".join(f"{k} {v}" for k, v in sorted(filt["left_out"].items()))
    return (
        f"steady: ≥ 20 min, {cap}, ≤ 10 % in Garmin zones 4-5, not indoors:"
        f" {filt['steady']} of {filt['sessions']}" + (f" (left out: {left})" if left else "")
    )


def format_text(result: dict[str, Any]) -> str:
    from thresy.analysis import fmt
    from thresy.analysis.own_history import own_history_text

    sport = result["sport"]
    what = (
        "grade-adjusted speed per heartbeat" if sport == "run" else "normalized power per heartbeat"
    )
    lines = [
        f"{sport} EF ({result['unit']}, {what}) {result['from']} to {result['to']}",
        filter_text(result["filter"]),
    ]
    if result["heat"]:
        lines.append(result["heat"]["text"])
    rows = [m for m in result["months"] if m["n"]]
    if not rows:
        lines.append("no steady sessions in the period")
        return "\n".join(lines)
    speed_col = ("pace", "pace") if sport == "run" else ("power", "power")
    lines.append(
        fmt.table(
            [
                {
                    "month": m["month"],
                    "n": m["n"],
                    "ef": fmt.num(m["ef_median"], 3 if sport == "run" else 2),
                    "hr": fmt.num(m["avg_hr_median"]),
                    "pace": m.get("speed_text") or "-",
                    "power": fmt.num(m.get("power_w_median"), 0, "W"),
                }
                for m in rows
            ],
            [("month", "month"), ("n", "n"), ("ef", "EF"), ("hr", "HR"), speed_col],
        )
    )
    t = result["trend"]
    if "direction" in t:
        lines.append(
            f"trend: {t['slope_pct_per_month']:+.1f} % per month over"
            f" {fmt.quantity(t['n'], 'session')}"
            f" (Theil-Sen): {t['direction']}"
        )
    else:
        lines.append(f"trend: {t['note']}")
    if result["latest_month"]:
        lm = result["latest_month"]
        lines.append(
            f"{lm['month']} median {lm['ef_median']:.3f} against the earlier months: "
            + own_history_text(lm["own_history"], lambda x: f"{x:.3f}")
        )
    return "\n".join(lines)
