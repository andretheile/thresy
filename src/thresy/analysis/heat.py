"""The athlete's own heat curve: efficiency of steady sessions against temperature.

**Sessions**: the steady aerobic sessions of :mod:`thresy.analysis.efficiency` (the same EF, the
same filter), so the curve compares like with like: easy running (or riding) at different
temperatures.

**Temperature** (``temp_source``):

* ``summary`` (default): Garmin's ``minTemperature`` of the activity summary;
* ``records``: the median of the per-second ``temp_c`` of the activity, computed in the database
  (one number per activity);
* ``weather``: the air temperature of Garmin's activity weather (``garmin_weather.temp_c``,
  the reading of a weather station near the start; :mod:`thresy.analysis.garmin_views`).

The first two come from the watch's own sensor. A watch on the wrist is warmed by the skin and
covered by a sleeve: it reads above the air, by several degrees, most in the cold and when
standing, least in a breeze or at speed. The lowest reading of a session is the one closest to
the air, so the summary's minimum is the default; the median of the records sits higher. The
bins are therefore in watch degrees: compare them with each other, not with a weather report. A
Garmin Tempe or another external sensor, where it was paired, reads the air. Garmin's activity
weather is the air at a station near the start, once per activity: it misses a run's own
microclimate (sun, shade, a valley) and the warming over a long session.

**Curve** (:func:`curve`): bins :data:`BIN_C` °C wide (``[0, 5)``, ``[5, 10)`` …); per bin the
number of sessions, the median EF and heart rate, and the pace at the common heart rate (runs:
the median heart rate of all sessions, ``pace = 60000 / (EF · HR)`` s/km) or the power at it
(rides: ``EF · HR``). The *best bin* is the bin with the highest median EF among those with at
least :data:`MIN_BIN_N` sessions; every bin's ``ef_vs_best_pct`` is its median against it.

**Warm slope**: the Theil-Sen slope of EF against temperature over the sessions from the best
bin's lower edge upwards, in % of the best bin's median per °C: how much each degree above the
athlete's best temperature costs. It needs :data:`MIN_SLOPE_SESSIONS` sessions spanning at least
:data:`BIN_C` °C.

**Adjusting EF** (:func:`adjust`, for ``coach analysis efficiency --heat-adjust``): the median EF
of the bins with at least :data:`MIN_BIN_N` sessions, interpolated linearly between the bin
centres (held flat beyond the outer ones), gives the athlete's EF at any temperature. A session's
adjusted EF = its EF · curve(reference) / curve(its temperature), with the median temperature of
the sessions as the reference.

**No temperature.** Many watches record none: their summaries have no ``minTemperature`` and
their records no ``temp_c``. Then the air temperature of Garmin's activity weather is used
instead, for every session (:func:`resolve`; ``temp_used`` says ``weather``): watch and air
degrees are never mixed in one curve. Only when neither exists does :func:`missing_temperature`
say which source is empty and whether another has data, and the way forward
(:data:`WEATHER_TEXT`): the activity feed :data:`WEATHER_FEED`, which the sync stores for new
activities and ``coach sync backfill --activity-feeds`` for older ones.
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any

import numpy as np

from thresy.analysis import fmt, periods, shared

BIN_C = 5.0
MIN_BIN_N = 3
MIN_SLOPE_SESSIONS = 6
TEMP_SOURCES = ("summary", "records", "weather")
WATCH_SOURCES = ("summary", "records")
WEATHER_FEED = "weather"
"""The Garmin activity feed with the air temperature (:mod:`thresy.garmin.feeds`)."""
WEATHER_TEXT = (
    f"Garmin's activity weather (feed {WEATHER_FEED!r}) has the air temperature, but none is"
    " stored for these sessions: the sync stores it for new activities, `coach sync backfill"
    " --since DATE --activity-feeds` for older ones"
)
SOURCE_TEXT = {
    "summary": "lowest watch reading; the watch reads above the air",
    "records": "median of records; the watch reads above the air",
    "weather": "air, Garmin's activity weather",
}


def set_temperatures(conn: Any, items: list[dict[str, Any]], source: str) -> None:
    """Set ``temp_c`` on each session from ``source`` (None when it has none)."""
    if source not in TEMP_SOURCES:
        raise ValueError(f"unknown temperature source {source!r}; use summary, records or weather")
    if source == "summary":
        for s in items:
            s["temp_c"] = s.get("temp_min_c")
        return
    if source == "weather":
        from thresy.analysis import garmin_views

        air = garmin_views.weather_temps(conn, [s["id"] for s in items])
        for s in items:
            s["temp_c"] = air.get(s["id"])
        return
    ids = [s["id"] for s in items]
    found = {}
    if ids:
        rows = conn.execute(
            """SELECT activity_id, percentile_cont(0.5) WITHIN GROUP (ORDER BY temp_c) AS t
                 FROM activity_records WHERE activity_id = ANY(%s) AND temp_c IS NOT NULL
                GROUP BY activity_id""",
            (ids,),
        ).fetchall()
        found = {r["activity_id"]: float(r["t"]) for r in rows}
    for s in items:
        s["temp_c"] = found.get(s["id"])


def bin_of(temp_c: float) -> float:
    """The lower edge of the bin a temperature falls in."""
    return math.floor(temp_c / BIN_C) * BIN_C


def curve(items: list[dict[str, Any]], sport: str) -> dict[str, Any]:
    """Bins, best bin and warm slope over sessions with ``ef`` and ``temp_c`` (module
    docstring)."""
    with_t = [s for s in items if s.get("temp_c") is not None]
    common_hr = shared.median(s["avg_hr"] for s in with_t)
    groups: dict[float, list[dict[str, Any]]] = {}
    for s in with_t:
        groups.setdefault(bin_of(s["temp_c"]), []).append(s)
    bins = []
    for lo in sorted(groups):
        group = groups[lo]
        ef = shared.median(s["ef"] for s in group)
        row: dict[str, Any] = {
            "from_c": lo,
            "to_c": lo + BIN_C,
            "centre_c": lo + BIN_C / 2,
            "n": len(group),
            "ef_median": fmt.rounded(ef, 3),
            "avg_hr_median": fmt.rounded(shared.median(s["avg_hr"] for s in group)),
        }
        if sport == "run":
            row["pace_at_hr_s_per_km"] = (
                fmt.rounded(60000 / (ef * common_hr)) if ef and common_hr else None
            )
        else:
            row["power_at_hr_w"] = fmt.rounded(ef * common_hr) if ef and common_hr else None
        bins.append(row)
    full = [b for b in bins if b["n"] >= MIN_BIN_N]
    best = max(full, key=lambda b: b["ef_median"]) if full else None
    for b in bins:
        b["ef_vs_best_pct"] = (
            round((b["ef_median"] / best["ef_median"] - 1) * 100, 1) if best else None
        )
    slope = None
    if best:
        warm = [s for s in with_t if s["temp_c"] >= best["from_c"]]
        temps = [s["temp_c"] for s in warm]
        if len(warm) >= MIN_SLOPE_SESSIONS and max(temps) - min(temps) >= BIN_C:
            raw = shared.theil_sen(temps, [s["ef"] for s in warm])
            if raw is not None:
                slope = {
                    "from_c": best["from_c"],
                    "n": len(warm),
                    "ef_pct_per_c": round(raw / best["ef_median"] * 100, 2),
                }
    return {
        "bins": bins,
        "best_bin": None if best is None else {k: best[k] for k in ("from_c", "to_c", "n")},
        "warm_slope": slope,
        "common_hr": fmt.rounded(common_hr),
        "sessions_with_temp": len(with_t),
    }


def ef_at(result: dict[str, Any], temp_c: float) -> float | None:
    """The curve's EF at ``temp_c``: interpolated between the centres of the bins with at least
    :data:`MIN_BIN_N` sessions, held flat beyond the outer ones."""
    full = [b for b in result["bins"] if b["n"] >= MIN_BIN_N]
    if len(full) < 2:
        return None
    xs = [b["centre_c"] for b in full]
    ys = [b["ef_median"] for b in full]
    return float(np.interp(temp_c, xs, ys))


def resolve(
    conn: Any, items: list[dict[str, Any]], source: str
) -> tuple[str | None, dict[str, Any] | None]:
    """Set ``temp_c`` from ``source``; when the watch has no temperature at all (neither in the
    summaries nor in the records), from Garmin's activity weather instead.

    Returns the source used (None when no session has a temperature) and
    :func:`missing_temperature` for the requested source (None when some session has one)."""
    set_temperatures(conn, items, source)
    if not items or any(s.get("temp_c") is not None for s in items):
        return source, None
    missing = missing_temperature(conn, items, source)
    if (
        missing is not None
        and source in WATCH_SOURCES
        and not missing["in_summary"]
        and not missing["in_records"]
        and missing["in_weather"]
    ):
        set_temperatures(conn, items, "weather")
        return "weather", None
    return None, missing


def adjust(
    conn: Any, items: list[dict[str, Any]], sport: str, *, temp_source: str = "summary"
) -> dict[str, Any]:
    """Set ``ef_adjusted`` on every session (see the module docstring); returns how."""
    used, missing = resolve(conn, items, temp_source)
    built = curve(items, sport)
    temps = [s["temp_c"] for s in items if s.get("temp_c") is not None]
    ref = shared.median(temps)
    ref_ef = ef_at(built, ref) if ref is not None else None
    adjusted = 0
    for s in items:
        s["ef_adjusted"] = s["ef"]
        if ref_ef is None or s.get("temp_c") is None:
            continue
        here = ef_at(built, s["temp_c"])
        if here:
            s["ef_adjusted"] = s["ef"] * ref_ef / here
            adjusted += 1
    if missing:
        text = f"heat: not adjusted, {missing['reason']}. {missing['way_forward']}"
    elif ref_ef is None:
        text = (
            f"heat: not adjusted, the curve needs two bins of {MIN_BIN_N} sessions with a"
            " temperature"
        )
    else:
        where = (
            "air, Garmin's activity weather: the watch recorded none"
            if used == "weather" and temp_source != "weather"
            else "air, Garmin's activity weather"
            if used == "weather"
            else f"watch, {temp_source}"
        )
        text = (
            f"heat: EF moved to {ref:.0f} °C ({where}) with the own curve,"
            f" {adjusted} of {fmt.quantity(len(items), 'session')}"
        )
    return {
        "reference_c": fmt.rounded(ref),
        "temp_source": temp_source,
        "temp_used": used,
        "adjusted": adjusted,
        "sessions": len(items),
        "bins": built["bins"],
        "no_temperature": missing,
        "text": text,
    }


def missing_temperature(
    conn: Any, items: list[dict[str, Any]], temp_source: str
) -> dict[str, Any] | None:
    """Why no session has a temperature, or None when some have one (or there are none)."""
    from thresy.analysis import garmin_views

    if not items or any(s.get("temp_c") is not None for s in items):
        return None
    ids = [s["id"] for s in items]
    in_summary = sum(1 for s in items if s.get("temp_min_c") is not None)
    in_records = conn.execute(
        """SELECT count(DISTINCT activity_id) AS n FROM activity_records
            WHERE activity_id = ANY(%s) AND temp_c IS NOT NULL""",
        (ids,),
    ).fetchone()["n"]
    in_weather = len(garmin_views.weather_temps(conn, ids))
    if temp_source == "weather":
        watch = (
            f": try --temp-source {'summary' if in_summary else 'records'}"
            if in_summary or in_records
            else ""
        )
        reason = (
            f"none of the {fmt.quantity(len(items), 'session')} has Garmin's activity weather"
            f" stored{watch}"
        )
    elif temp_source == "summary" and in_records:
        reason = (
            f"none of the {fmt.quantity(len(items), 'session')} has a temperature in its summary,"
            f" {in_records}"
            " have one in their records: try --temp-source records"
        )
    elif temp_source == "records" and in_summary:
        reason = (
            f"none of the {fmt.quantity(len(items), 'session')} has a temperature in its records,"
            f" {in_summary}"
            " have one in their summary: try --temp-source summary"
        )
    else:
        reason = (
            "the watch recorded no temperature: none of the "
            f"{fmt.quantity(len(items), 'session')} has one in"
            " its summary (minTemperature) or its records (temp_c)"
        )
    way_forward = WEATHER_TEXT
    if in_weather and temp_source != "weather":
        way_forward = (
            f"Garmin's activity weather has the air temperature of {in_weather} of them:"
            " --temp-source weather"
        )
    return {
        "sessions": len(items),
        "in_summary": in_summary,
        "in_records": in_records,
        "in_weather": in_weather,
        "reason": reason,
        "way_forward": way_forward,
    }


def heat(
    conn: Any, sport: str, *, today: date, months: int, temp_source: str = "summary"
) -> dict[str, Any]:
    """The heat curve of the steady sessions of the last ``months`` months."""
    from thresy.analysis import efficiency as ef

    since = periods.months_back(today, months)
    kept, filt = ef.steady_sessions(conn, sport, since, today)
    used, missing = resolve(conn, kept, temp_source)
    built = curve(kept, sport)
    return {
        "sport": sport,
        "unit": ef.UNITS[sport],
        "from": since,
        "to": today,
        "temp_source": temp_source,
        "temp_used": used,
        "filter": filt,
        **built,
        "sessions_without_temp": len(kept) - built["sessions_with_temp"],
        "no_temperature": missing,
    }


def format_text(result: dict[str, Any]) -> str:
    from thresy.analysis import efficiency as ef
    from thresy.analysis import fmt

    sport = result["sport"]
    used = result.get("temp_used") or result["temp_source"]
    source = SOURCE_TEXT[used]
    if used == "weather" and result["temp_source"] != "weather":
        source += ": the watch recorded none"
    lines = [
        f"{sport} EF ({result['unit']}) against temperature ({source}), steady sessions"
        f" {result['from']} to {result['to']}",
        ef.filter_text(result["filter"])
        + (
            f", {result['sessions_without_temp']} without temperature"
            if result["sessions_without_temp"]
            else ""
        ),
    ]
    if not result["bins"]:
        missing = result["no_temperature"]
        if missing:
            lines.append(f"no heat curve: {missing['reason']}")
            lines.append(missing["way_forward"])
        else:
            lines.append("no steady sessions with a temperature")
        return "\n".join(lines)
    at = "pace" if sport == "run" else "power"
    lines.append(
        fmt.table(
            [
                {
                    "t": f"{b['from_c']:.0f} to {b['to_c']:.0f}",
                    "n": b["n"],
                    "ef": fmt.num(b["ef_median"], 3 if sport == "run" else 2),
                    "vs": "-" if b["ef_vs_best_pct"] is None else f"{b['ef_vs_best_pct']:+.1f}%",
                    "hr": fmt.num(b["avg_hr_median"]),
                    "at": fmt.pace(b["pace_at_hr_s_per_km"])
                    if sport == "run"
                    else fmt.num(b["power_at_hr_w"], 0, "W"),
                }
                for b in result["bins"]
            ],
            [
                ("t", "°C"),
                ("n", "n"),
                ("ef", "EF"),
                ("vs", "vs best"),
                ("hr", "HR"),
                ("at", f"{at} at {fmt.num(result['common_hr'])}"),
            ],
        )
    )
    slope = result["warm_slope"]
    if slope:
        lines.append(
            f"from {slope['from_c']:.0f} °C up: {slope['ef_pct_per_c']:+.2f} % EF per °C"
            f" ({fmt.quantity(slope['n'], 'session')}, Theil-Sen)"
        )
    elif result["best_bin"] is None:
        lines.append(f"no bin has {MIN_BIN_N} sessions yet")
    return "\n".join(lines)
