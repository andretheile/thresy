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
  in SQL. A month's best depends on whether a hard effort happened that month: a month without
  one has a slow "best". So there is no first-to-latest trend of the bests (it would compare a
  race month with a base month); read the best months (:data:`BESTS_NOTE`).
* **Garmin's daily scores** (:func:`thresy.analysis.garmin_views.by_month`): the newest of the
  month of Garmin's VO2max with one decimal (``vo2max_precise``, from max metrics: the value
  Garmin keeps per day, not the one stamped on activities), endurance score and, for runs, hill
  score. Garmin's own estimates, shown beside the others; the text shows their columns only
  when a month has one.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from thresy.analysis import bests as bs
from thresy.analysis import fmt, periods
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
GARMIN_KEYS = ("vo2max_precise", "endurance_score", "hill_score")
"""Per-month keys of Garmin's daily scores (None when Garmin has none that month)."""
GARMIN_NOTE = (
    "precise: Garmin's daily VO2max with one decimal; endurance, hill: Garmin's endurance and"
    " hill score; the newest of the month, Garmin's own estimates"
)
BESTS_NOTE = (
    "a month's best depends on whether a hard effort happened that month: compare the best"
    " months, not the first and the last"
)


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
    from thresy.analysis import garmin_views

    since = periods.months_back(today, months)
    garmin = garmin_views.by_month(conn, sport, since, today)
    vo2 = vo2max_by_month(conn, sport, since, today)
    best = bests_by_month(conn, sport, since, today)
    kept, filt = ef.steady_sessions(conn, sport, since, today)
    ef_months = {m["month"]: m for m in ef.monthly(kept, sport, since, today)}
    rows = []
    for month in periods.month_list(since, today):
        v = vo2.get(month)
        e = ef_months.get(month)
        rows.append(
            {
                "month": month,
                "vo2max_median": fmt.rounded(v["median"]) if v else None,
                "vo2max_last": fmt.rounded(v["last"]) if v else None,
                "vo2max_n": v["n"] if v else 0,
                "ef_median": e["ef_median"] if e else None,
                "ef_n": e["n"] if e else 0,
                "bests": best.get(month, {}),
                **{k: garmin.get(month, {}).get(k) for k in GARMIN_KEYS},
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
            "change": fmt.rounded(last["vo2max_last"] - with_vo2[0]["vo2max_median"]),
            "own_history": own_history(
                last["vo2max_last"], [r["vo2max"] for r in every], better="higher", digits=1
            ),
        }
    return {
        "sport": sport,
        "from": since,
        "to": today,
        "months": rows,
        "vo2max": vo2_summary,
        "ef_trend": ef.trend(kept),
        "ef_filter": filt,
        "bests_note": BESTS_NOTE,
    }


def format_text(result: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    sport = result["sport"]
    kind = bs.KINDS[sport]
    shown = SHOWN[sport]
    lines = [f"{sport} fitness by month, {result['from']} to {result['to']}"]
    garmin = [k for k in GARMIN_KEYS if any(r.get(k) is not None for r in result["months"])]
    rows = [
        r
        for r in result["months"]
        if r["vo2max_last"] is not None
        or r["ef_median"] is not None
        or r["bests"]
        or any(r.get(k) is not None for k in garmin)
    ]
    if not rows:
        lines.append("no VO2max, steady sessions or bests in the period")
        return "\n".join(lines)
    columns = [("month", "month"), ("vo2", "VO2max"), ("ef", "EF")]
    columns += [(k, bs.label(kind, bs.key_size(k))) for k in shown]
    labels = {"vo2max_precise": "precise", "endurance_score": "endurance", "hill_score": "hill"}
    columns += [(k, labels[k]) for k in garmin]
    table_rows = []
    for r in rows:
        row = {
            "month": r["month"],
            "vo2": fmt.num(r["vo2max_last"], 1),
            "ef": fmt.num(r["ef_median"], 3 if sport == "run" else 2),
        }
        for k in shown:
            row[k] = bs.value_text(kind, r["bests"].get(k), with_pace=False)
        for k in garmin:
            row[k] = fmt.num(r.get(k), 1 if k == "vo2max_precise" else 0)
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
    lines.append(
        "VO2max: Garmin's newest estimate of the month; EF: median of steady sessions; bests:"
        f" {result['bests_note']}"
    )
    if garmin:
        lines.append(GARMIN_NOTE)
    return "\n".join(lines)
