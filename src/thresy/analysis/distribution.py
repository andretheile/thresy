"""The intensity distribution per week or month in a 3-zone model, from Garmin's summaries.

Source: the time Garmin counted in each of its five heart-rate zones (``hrTimeInZone_1`` to
``_5`` in ``activities.raw``, seconds, in the watch's zones at the time of the activity).
They are mapped to three zones (:data:`GARMIN_TO_THREE`): Garmin zones 1-3 (below 80 % of
maximum heart rate with Garmin's default zones) are low, zone 4 (80-90 %) moderate, zone 5
(90 % and above) high, the nearest Garmin boundaries to the first and second ventilatory
thresholds that the 3-zone model (Seiler and Kjerland 2006, Seiler 2010) puts at about 82 % and
87 % of maximum heart rate.

Each period is classified by the order of its three shares and the polarization index of Treff
et al. 2019 (:func:`classify`). Aggregated in SQL per period. Definitions, sources and limits:
docs/analysis/load.md#distribution. Standard library and psycopg only.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from psycopg.rows import dict_row

from thresy.analysis.load_common import TIME_SQL, Conn, monday_of, sport_clause, sports_label

GARMIN_ZONES = 5
GARMIN_TO_THREE: dict[int, int] = {1: 1, 2: 1, 3: 1, 4: 2, 5: 3}
"""Garmin heart-rate zone -> zone of the 3-zone model (1 low, 2 moderate, 3 high)."""
ZONE_NAMES: tuple[str, ...] = ("low", "moderate", "high")
POLARIZATION_INDEX_MIN = 2.0
"""Treff et al. 2019: a distribution with zone 1 > zone 3 > zone 2 is polarized when the
polarization index is above 2.00."""
MIN_CLASSIFY_S = 3600
"""A period with less zone time than this is not classified."""
DEFAULT_WEEKS = 8
LABELS: tuple[str, ...] = ("polarized", "pyramidal", "threshold", "high_intensity", "low_only")


def polarization_index(low: float, moderate: float, high: float) -> float | None:
    """Treff et al. 2019: ``log10(Z1 / Z2 * Z3 * 100)`` with the zones as fractions of the
    total. None when zone 2 or zone 3 is 0 (the index is not defined there)."""
    total = low + moderate + high
    if total <= 0 or moderate <= 0 or high <= 0 or low <= 0:
        return None
    f1, f2, f3 = low / total, moderate / total, high / total
    return round(math.log10(f1 / f2 * f3 * 100), 2)


def classify(low: float, moderate: float, high: float) -> str | None:
    """The shape of a distribution (times or shares of the three zones):

    * ``threshold``: zone 2 at least as large as zone 1 and zone 3;
    * ``high_intensity``: zone 3 the largest;
    * zone 1 the largest: ``polarized`` when zone 3 > zone 2 and the polarization index is
      above :data:`POLARIZATION_INDEX_MIN` (or zone 2 is 0), ``low_only`` when zones 2 and 3
      are both 0, otherwise ``pyramidal``.

    None without any zone time."""
    if low + moderate + high <= 0:
        return None
    if moderate >= low and moderate >= high:
        return "threshold"
    if high > low and high >= moderate:
        return "high_intensity"
    if moderate == 0 and high == 0:
        return "low_only"
    if high > moderate:
        pi = polarization_index(low, moderate, high)
        if pi is None or pi > POLARIZATION_INDEX_MIN:
            return "polarized"
    return "pyramidal"


def _zone_sql(i: int) -> str:
    key = f"hrTimeInZone_{i}"
    return (
        f"CASE WHEN jsonb_typeof(raw->'{key}') = 'number' THEN (raw->>'{key}')::float8 END AS z{i}"
    )


def _periods(today: date, weeks: int | None, months: int | None) -> list[tuple[date, date]]:
    if months is not None:
        if months < 1:
            raise ValueError("--months must be at least 1")
        out = []
        first = date(today.year, today.month, 1)
        for _ in range(months):
            nxt = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
            out.append((first, nxt - timedelta(days=1)))
            first = date(first.year - (first.month == 1), (first.month - 2) % 12 + 1, 1)
        return out[::-1]
    n = DEFAULT_WEEKS if weeks is None else weeks
    if n < 1:
        raise ValueError("--weeks must be at least 1")
    monday = monday_of(today)
    return [
        (monday - timedelta(weeks=k), monday - timedelta(weeks=k) + timedelta(days=6))
        for k in range(n - 1, -1, -1)
    ]


def distribution(
    conn: Conn,
    today: date,
    *,
    weeks: int | None = None,
    months: int | None = None,
    sports: Sequence[str] | None = None,
) -> dict[str, Any]:
    """The 3-zone distribution per week (default :data:`DEFAULT_WEEKS`) or per month."""
    if weeks is not None and months is not None:
        raise ValueError("give --weeks or --months, not both")
    periods = _periods(today, weeks, months)
    start, end = periods[0][0], min(periods[-1][1], today)
    where, params = sport_clause(sports)
    unit = "month" if months is not None else "week"
    zones = ", ".join(_zone_sql(i) for i in range(1, GARMIN_ZONES + 1))
    sums = ", ".join(f"sum(z{i}) AS z{i}" for i in range(1, GARMIN_ZONES + 1))
    has_zones = " OR ".join(f"z{i} IS NOT NULL" for i in range(1, GARMIN_ZONES + 1))
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            f"""SELECT date_trunc('{unit}', local_date)::date AS period, count(*) AS n,
                       count(*) FILTER (WHERE {has_zones}) AS with_zones,
                       coalesce(sum(time_s), 0) AS time_s, {sums}
                  FROM (SELECT local_date, {TIME_SQL} AS time_s, {zones} FROM activities
                         WHERE local_date BETWEEN %s AND %s AND {where}) a
                 GROUP BY 1""",
            [start, end, *params],
        ).fetchall()
    by_period = {r["period"]: r for r in rows}
    out = []
    for lo, hi in periods:
        r = by_period.get(lo) or {}
        garmin = [float(r.get(f"z{i}") or 0) for i in range(1, GARMIN_ZONES + 1)]
        n, with_zones = int(r.get("n") or 0), int(r.get("with_zones") or 0)
        activity_time = float(r.get("time_s") or 0)
        three = [0.0, 0.0, 0.0]
        for i, seconds in enumerate(garmin, start=1):
            three[GARMIN_TO_THREE[i] - 1] += seconds
        total = sum(three)
        label = classify(*three) if total >= MIN_CLASSIFY_S else None
        out.append(
            {
                "from": lo,
                "to": hi,
                "partial": hi > today,
                "activities": n,
                "with_zones": with_zones,
                "without_zones": n - with_zones,
                "activity_time_s": round(activity_time),
                "zone_time_s": round(total),
                "garmin_zones_s": [round(s) for s in garmin],
                **{f"{name}_s": round(s) for name, s in zip(ZONE_NAMES, three, strict=True)},
                **{
                    f"{name}_pct": round(s / total * 100, 1) if total else None
                    for name, s in zip(ZONE_NAMES, three, strict=True)
                },
                "polarization_index": polarization_index(*three),
                "label": label,
            }
        )
    all_three = [sum(p[f"{name}_s"] for p in out) for name in ZONE_NAMES]
    all_total = sum(all_three)
    return {
        "today": today,
        "sport": sports_label(sports),
        "period": unit,
        "source": "garmin_hr_zones",
        "mapping": {str(k): ZONE_NAMES[v - 1] for k, v in GARMIN_TO_THREE.items()},
        "periods": out,
        "total": {
            "zone_time_s": round(all_total),
            **{
                f"{name}_pct": round(s / all_total * 100, 1) if all_total else None
                for name, s in zip(ZONE_NAMES, all_three, strict=True)
            },
            "polarization_index": polarization_index(*all_three),
            "label": classify(*all_three) if all_total >= MIN_CLASSIFY_S else None,
        },
    }
