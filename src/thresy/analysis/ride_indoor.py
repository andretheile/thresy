"""Power per heartbeat indoors against outdoors, from steady rides.

The rides are the steady aerobic rides of ``coach analysis efficiency``
(:func:`thresy.analysis.efficiency.steady_sessions`: at least 20 minutes, an average heart rate
under the cap from the LTHR or the maximum heart rate in force, at most 10 % of the time in
Garmin's zones 4 and 5), and their value is the same: power per heartbeat in W per bpm, the
normalized power where Garmin has it (else the average power) over the average heart rate,
from the summaries alone. Indoor or outdoor follows :mod:`thresy.analysis.ride_common`.

Per setting: the number of rides, the median W per bpm with its 10-90 % range, and the median
power and heart rate, so a difference that comes from riding harder on one side shows. The
difference is the indoor median against the outdoor one in percent; with fewer than
:data:`MIN_RIDES` rides on a side it is given but marked ``few``. Indoors the heart rate is
usually a few beats higher at the same power (heat: no airflow cools the rider), so a lower W
per bpm indoors is common and no loss of form.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from thresy.analysis import fmt, shared
from thresy.analysis.own_history import percentile
from thresy.analysis.ride_common import indoor_sql
from thresy.sports import RIDE

DEFAULT_DAYS = 365
MIN_RIDES = 3


def _side(items: list[dict[str, Any]]) -> dict[str, Any]:
    efs = sorted(s["ef"] for s in items)
    return {
        "n": len(items),
        "ef_median": fmt.rounded(shared.median(efs), 3),
        "ef_p10": fmt.rounded(percentile(efs, 0.1), 3),
        "ef_p90": fmt.rounded(percentile(efs, 0.9), 3),
        "power_w_median": fmt.rounded(shared.median(s["power_w"] for s in items)),
        "avg_hr_median": fmt.rounded(shared.median(s["avg_hr"] for s in items)),
        "rides": [
            {
                "activity_id": s["id"],
                "local_date": s["local_date"],
                "name": s["name"],
                "type": s["type"],
                "ef": round(s["ef"], 3),
                "power_w": s["power_w"],
                "power_source": s["power_source"],
                "avg_hr": s["avg_hr"],
            }
            for s in items
        ],
    }


def indoor_outdoor(conn: Any, since: date, until: date) -> dict[str, Any]:
    """``coach analysis indoor-outdoor`` (module docstring)."""
    from thresy.analysis import efficiency

    kept, filt = efficiency.steady_sessions(conn, RIDE, since, until)
    flags: dict[int, bool] = {}
    if kept:
        rows = conn.execute(
            f"SELECT a.id, {indoor_sql()} AS indoor FROM activities a WHERE a.id = ANY(%s)",
            ([s["id"] for s in kept],),
        ).fetchall()
        flags = {r["id"]: bool(r["indoor"]) for r in rows}
    indoor = _side([s for s in kept if flags.get(s["id"])])
    outdoor = _side([s for s in kept if not flags.get(s["id"])])
    diff = None
    if indoor["ef_median"] and outdoor["ef_median"]:
        diff = round((indoor["ef_median"] - outdoor["ef_median"]) / outdoor["ef_median"] * 100, 1)
    result: dict[str, Any] = {
        "sport": RIDE,
        "period": {"from": since, "to": until},
        "unit": "W per bpm",
        "filter": filt,
        "indoor": indoor,
        "outdoor": outdoor,
        "indoor_vs_outdoor_pct": diff,
        "few": indoor["n"] < MIN_RIDES or outdoor["n"] < MIN_RIDES,
    }
    if not kept:
        result["note"] = (
            "no steady rides with power and heart rate in the period"
            if filt["sessions"]
            else "no rides with heart rate in the period"
        )
    elif diff is None:
        missing = "indoor" if not indoor["n"] else "outdoor"
        result["note"] = f"no steady {missing} rides in the period: nothing to compare"
    return result


def format_text(result: dict[str, Any]) -> str:
    p = result["period"]
    f = result["filter"]
    lines = [
        f"power per heartbeat (W per bpm) of steady rides {p['from']} to {p['to']}:"
        f" {f['steady']} of {fmt.quantity(f['sessions'], 'ride')} with heart rate are steady"
        f" ({f['rule']})"
    ]
    rows = []
    for key in ("indoor", "outdoor"):
        side = result[key]
        rows.append(
            {
                "where": key,
                "n": side["n"],
                "ef": fmt.num(side["ef_median"], 2),
                "range": (f"{side['ef_p10']:.2f}-{side['ef_p90']:.2f}" if side["n"] else "-"),
                "power": fmt.num(side["power_w_median"], 0, "W"),
                "hr": fmt.num(side["avg_hr_median"]),
            }
        )
    lines.append(
        fmt.table(
            rows,
            [
                ("where", "where"),
                ("n", "rides"),
                ("ef", "W/bpm"),
                ("range", "10-90 %"),
                ("power", "power"),
                ("hr", "HR"),
            ],
        )
    )
    diff = result["indoor_vs_outdoor_pct"]
    if diff is not None:
        lines.append(
            f"indoor {diff:+.1f} % against outdoor"
            + (f" (few rides: fewer than {MIN_RIDES} on a side)" if result["few"] else "")
        )
    if result.get("note"):
        lines.append(result["note"])
    return "\n".join(lines)
