"""Fitness markers by month for one sport: Garmin's VO2max, the efficiency factor of steady
sessions and the best efforts.

* **VO2max**: Garmin's estimate stored with each activity (``activities.vo2max``, from the
  summary's ``vO2MaxValue``); per month the median and the newest value, aggregated in SQL. The
  newest value of the window also gets its place among all of the sport's values
  (``own_history``). Garmin estimates it from pace (or power) against heart rate, so heat, hills
  and a wrong heart rate move it as they move the EF.
* **EF**: the monthly median of :mod:`thresy.analysis.efficiency` (the same steady sessions) and
  its Theil-Sen trend.
* **Bests**: per month the best of Garmin's summary bests (:mod:`thresy.analysis.bests`) for the
  keys of :data:`TREND_KEYS` (runs: 1 km, 5 km, 10 km, half; rides: 1, 5, 20, 60 min of power),
  in SQL. A month without a hard effort has a slow "best", so read the best months, not every
  month. Per key ``first`` and ``last`` are the first and the newest month with a value, and
  ``change_pct`` the newest against the first (time: negative is faster).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from thresy.analysis import bests as bs
from thresy.analysis import fitness_common as fc
from thresy.analysis.own_history import own_history

SPORTS = ("run", "ride")
TREND_KEYS: dict[str, tuple[str, ...]] = {
    "run": ("fastestSplit_1000", "fastestSplit_5000", "fastestSplit_10000", "fastestSplit_21098"),
    "ride": ("maxAvgPower_60", "maxAvgPower_300", "maxAvgPower_1200", "maxAvgPower_3600"),
}
SHOWN = {
    "run": ("fastestSplit_5000", "fastestSplit_10000"),
    "ride": ("maxAvgPower_300", "maxAvgPower_1200"),
}
"""The keys the text shows; JSON has all of :data:`TREND_KEYS`."""


def vo2max_by_month(conn: Any, sport: str, since: date, until: date) -> dict[str, dict[str, Any]]:
    rows = conn.execute(
        """SELECT to_char(local_date, 'YYYY-MM') AS month, count(vo2max) AS n,
                  percentile_cont(0.5) WITHIN GROUP (ORDER BY vo2max) AS median,
                  (array_agg(vo2max ORDER BY start_utc DESC NULLS LAST, id DESC)
                     FILTER (WHERE vo2max IS NOT NULL))[1] AS last
             FROM activities
            WHERE sport = %s AND local_date BETWEEN %s AND %s AND vo2max > 0
            GROUP BY 1""",
        (sport, since, until),
    ).fetchall()
    return {r["month"]: dict(r) for r in rows}


def bests_by_month(
    conn: Any, sport: str, since: date, until: date
) -> dict[str, dict[str, dict[str, Any]]]:
    """month -> key -> the month's best (value, activity, date)."""
    kind = bs.KINDS[sport]
    sql = (
        bs.EFFORTS_SQL
        + f"""
SELECT DISTINCT ON (month, key) to_char(local_date, 'YYYY-MM') AS month, key, value,
       activity_id, local_date
  FROM e WHERE local_date >= %(lo)s AND key = ANY(%(keys)s)
 ORDER BY month, key, value {kind.order}, local_date
"""
    )
    rows = conn.execute(
        sql, bs.effort_params(kind, until, lo=since, keys=list(TREND_KEYS[sport]))
    ).fetchall()
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(r["month"], {})[r["key"]] = {
            kind.value_key: round(float(r["value"]), 1),
            "activity_id": r["activity_id"],
            "local_date": r["local_date"],
        }
    return out


def fitness(conn: Any, sport: str, *, today: date, months: int) -> dict[str, Any]:
    """Markers by month for ``sport`` over the last ``months`` calendar months."""
    from thresy.analysis import efficiency as ef

    kind = bs.KINDS[sport]
    since = fc.months_back(today, months)
    vo2 = vo2max_by_month(conn, sport, since, today)
    best = bests_by_month(conn, sport, since, today)
    kept, filt = ef.steady_sessions(conn, sport, since, today)
    ef_months = {m["month"]: m for m in ef.monthly(kept, sport, since, today)}
    rows = []
    for month in fc.month_list(since, today):
        v = vo2.get(month)
        e = ef_months.get(month)
        rows.append(
            {
                "month": month,
                "vo2max_median": fc.rounded(v["median"]) if v else None,
                "vo2max_last": fc.rounded(v["last"]) if v else None,
                "vo2max_n": v["n"] if v else 0,
                "ef_median": e["ef_median"] if e else None,
                "ef_n": e["n"] if e else 0,
                "bests": best.get(month, {}),
            }
        )
    with_vo2 = [r for r in rows if r["vo2max_last"] is not None]
    vo2_summary = None
    if with_vo2:
        every = conn.execute(
            "SELECT vo2max FROM activities WHERE sport = %s AND vo2max > 0 AND local_date <= %s",
            (sport, today),
        ).fetchall()
        last = with_vo2[-1]
        vo2_summary = {
            "first_month": with_vo2[0]["month"],
            "first": with_vo2[0]["vo2max_median"],
            "last_month": last["month"],
            "last": last["vo2max_last"],
            "change": fc.rounded(last["vo2max_last"] - with_vo2[0]["vo2max_median"]),
            "own_history": own_history(
                last["vo2max_last"], [r["vo2max"] for r in every], better="higher", digits=1
            ),
        }
    trends = {}
    for key in TREND_KEYS[sport]:
        months_with = [(r["month"], r["bests"][key]) for r in rows if key in r["bests"]]
        if not months_with:
            continue
        (m0, first), (m1, last_b) = months_with[0], months_with[-1]
        a, b = first[kind.value_key], last_b[kind.value_key]
        size = bs.key_size(key)
        trends[key] = {
            "label": bs.label(kind, size),
            "first_month": m0,
            "first": a,
            "last_month": m1,
            "last": b,
            "change_pct": round((b - a) / a * 100, 1),
            "months": len(months_with),
        }
    return {
        "sport": sport,
        "from": since,
        "to": today,
        "months": rows,
        "vo2max": vo2_summary,
        "ef_trend": ef.trend(kept),
        "ef_filter": filt,
        "bests_trend": trends,
    }


def format_text(result: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    sport = result["sport"]
    kind = bs.KINDS[sport]
    shown = SHOWN[sport]
    lines = [f"{sport} fitness by month, {result['from']} to {result['to']}"]
    rows = [
        r
        for r in result["months"]
        if r["vo2max_last"] is not None or r["ef_median"] is not None or r["bests"]
    ]
    if not rows:
        lines.append("no VO2max, steady sessions or bests in the period")
        return "\n".join(lines)
    columns = [("month", "month"), ("vo2", "VO2max"), ("ef", "EF")]
    columns += [(k, bs.label(kind, bs.key_size(k))) for k in shown]
    table_rows = []
    for r in rows:
        row = {
            "month": r["month"],
            "vo2": fmt.num(r["vo2max_last"], 1),
            "ef": fmt.num(r["ef_median"], 3 if sport == "run" else 2),
        }
        for k in shown:
            row[k] = bs.value_text(kind, r["bests"].get(k), with_pace=False)
        table_rows.append(row)
    lines.append(fmt.table(table_rows, columns))
    v = result["vo2max"]
    if v:
        lines.append(
            f"VO2max {v['first']:g} ({v['first_month']}) to {v['last']:g} ({v['last_month']}),"
            f" rank {v['own_history']['rank']} of {v['own_history']['n']} values ever"
        )
    t = result["ef_trend"]
    if "direction" in t:
        lines.append(f"EF {t['slope_pct_per_month']:+.1f} % per month: {t['direction']}")
    for item in result["bests_trend"].values():
        if item["months"] > 1:
            unit = "s" if kind.value_key == "time_s" else "W"
            first = fmt.duration(item["first"]) if unit == "s" else f"{item['first']:.0f} W"
            last = fmt.duration(item["last"]) if unit == "s" else f"{item['last']:.0f} W"
            lines.append(
                f"best {item['label']}: {first} ({item['first_month']}) to {last}"
                f" ({item['last_month']}), {item['change_pct']:+.1f} %"
            )
    lines.append("VO2max: Garmin's newest estimate of the month; EF: median of steady sessions")
    return "\n".join(lines)
