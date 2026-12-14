"""One table of records: Garmin's personal records next to the bests found in the activity
summaries (all time, this season, last season).

Garmin's records (``personal_records``, synced from Garmin or imported from the old bot) are
matched to a distance by their label (:data:`PR_DISTANCES`): ``1k``, ``1mi``, ``5k``, ``10k``,
``half_marathon`` and ``marathon`` from Garmin, and the old bot's computed records
(``computed_<label>``, source ``computed``) by the same words. Records that are no distance
(longest run, longest ride, step counts, record types without a known label) are listed apart
with their value and unit (:func:`other_unit`).

The bests come from :func:`thresy.analysis.bests.season_bests` (period = the season so far).
A Garmin record can be faster than every best in the summaries: Garmin keeps records from
before the synced history, and computes them its own way.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from thresy.analysis import bests as bs
from thresy.analysis import fitness_common as fc
from thresy.analysis.output import speed_fields

PR_DISTANCES: dict[str, int] = {
    "1k": 1000,
    "1km": 1000,
    "1mi": 1609,
    "mile": 1609,
    "5k": 5000,
    "10k": 10000,
    "half_marathon": 21098,
    "half": 21098,
    "hm": 21098,
    "marathon": 42195,
    "fm": 42195,
}
"""Record labels that are a running distance, and its metres (the ``fastestSplit`` key)."""

OTHER_SPORTS: dict[str, str] = {"longest_run_m": "run", "longest_ride": "ride"}
"""Records that belong to one family; everything else (steps, unknown types) to every sport."""


def other_unit(label: str) -> str:
    """``m`` for distances (longest run or ride), ``steps``, else ``value``."""
    if label.startswith("longest") or label.endswith("_m"):
        return "m"
    if "steps" in label:
        return "steps"
    return "value"


def _pr(row: dict[str, Any]) -> dict[str, Any]:
    distance = PR_DISTANCES[row["label"].lower()]
    out: dict[str, Any] = {"time_s": row["value"]}
    if row["value"]:
        out.update(speed_fields(distance / float(row["value"]), "run"))
    out.update(
        local_date=row["date"],
        activity_id=row["activity_id"],
        activity_name=row["activity_name"],
        source=row["source"],
        key=row["key"],
    )
    return out


def records(conn: Any, sport: str, today: date) -> dict[str, Any]:
    """The records table for ``sport`` (``run`` or ``ride``) on ``today``."""
    found = conn.execute(
        "SELECT key, label, value, activity_id, activity_name, date, source"
        " FROM personal_records ORDER BY key"
    ).fetchall()
    by_distance: dict[int, list[dict[str, Any]]] = {}
    others = []
    for row in found:
        label = (row["label"] or "").lower()
        if label in PR_DISTANCES and row["value"]:
            by_distance.setdefault(PR_DISTANCES[label], []).append(_pr(row))
            continue
        family = OTHER_SPORTS.get(label)
        if label in PR_DISTANCES or (family is not None and family != sport):
            continue
        unit = other_unit(label)
        value = row["value"]
        others.append(
            {
                "key": row["key"],
                "label": row["label"],
                "value": value,
                "unit": unit,
                "distance_km": round(value / 1000, 2) if unit == "m" and value else None,
                "local_date": row["date"],
                "activity_id": row["activity_id"],
                "activity_name": row["activity_name"],
                "source": row["source"],
                "sport": family or "all",
            }
        )
    season = bs.season_bests(conn, sport, since=None, until=today)
    kind = bs.KINDS[sport]
    best_rows = {b[kind.size_key]: b for b in season["bests"]}
    sizes = sorted(set(best_rows) | (set(by_distance) if sport == "run" else set()))
    rows = []
    for size in sizes:
        b = best_rows.get(size)
        prs = sorted(
            by_distance.get(size, []) if sport == "run" else [],
            key=lambda p: (p["source"] != "garmin_pr", p["time_s"]),
        )
        garmin = next((p for p in prs if p["source"] == "garmin_pr"), None)
        ever = b["all_time"] if b else None
        diff = None
        if garmin and ever and garmin["time_s"]:
            diff = round(garmin["time_s"] - ever["time_s"], 1)
        rows.append(
            {
                "key": b["key"] if b else f"{bs.SPLIT_PREFIX}{size}",
                kind.size_key: size,
                "label": bs.label(kind, size),
                "garmin_pr": garmin,
                "other_prs": [p for p in prs if p is not garmin],
                "all_time": ever,
                "season": b["period"] if b else None,
                "last_season": b["last_season"] if b else None,
                "pr_vs_all_time_s": diff,
            }
        )
    return {
        "sport": sport,
        "season": season["period"],
        "last_season": season["last_season"],
        "rows": rows,
        "other_records": others,
    }


def format_text(result: dict[str, Any]) -> str:
    from thresy.analysis import fmt

    kind = bs.KINDS[result["sport"]]
    year = result["season"]["from"].year

    def cell(item: dict[str, Any] | None) -> str:
        if not item:
            return "-"
        return f"{bs.value_text(kind, item, with_pace=False)} {fmt.when(item['local_date'])}"

    lines = [f"{result['sport']} records: Garmin's records and the bests in the summaries"]
    if result["rows"]:
        columns = [("what", "")]
        if result["sport"] == "run":
            columns.append(("pr", "Garmin record"))
        columns += [
            ("ever", "best in data"),
            ("season", str(year)),
            ("last", str(year - 1)),
        ]
        lines.append(
            fmt.table(
                [
                    {
                        "what": r["label"],
                        "pr": cell(r["garmin_pr"]),
                        "ever": cell(r["all_time"]),
                        "season": bs.value_text(kind, r["season"], with_pace=False),
                        "last": bs.value_text(kind, r["last_season"], with_pace=False),
                    }
                    for r in result["rows"]
                ],
                columns,
            )
        )
        extra = [(r["label"], p) for r in result["rows"] for p in r["other_prs"]]
        for what, p in extra:
            lines.append(
                f"{what}: {fmt.duration(p['time_s'])} on {fmt.when(p['local_date'])}"
                f" ({p['source']}, {p['key']})"
            )
    else:
        lines.append("no records and no bests in the data")
    if result["other_records"]:
        parts = []
        for o in result["other_records"]:
            if o["unit"] == "m" and o["distance_km"] is not None:
                value = f"{o['distance_km']:.1f} km"
            else:
                value = fc.rounded(o["value"], 0)
                value = f"{value:g} {o['unit']}" if value is not None else "-"
            parts.append(f"{o['label']} {value} ({fmt.when(o['local_date'])})")
        lines.append("other records: " + "; ".join(parts))
    return "\n".join(lines)
