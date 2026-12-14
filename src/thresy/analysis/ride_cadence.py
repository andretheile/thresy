"""Pedalling cadence of rides: time in cadence bands, coasting, and cadence against power.

From the per-second records of one ride or of every ride of a period, aggregated in SQL (one row
per ride and band; no samples are loaded into Python). Each record stands for the timer time to
the next one (:func:`thresy.analysis.ride_common.sample_seconds_sql`).

* **Pedalling**: records with a cadence above 0 rpm. **Coasting**: records without cadence (0 or
  missing) while moving at 1 m/s or faster; on a trainer without speed nothing counts as
  coasting. A ride without a single cadence above 0 has no cadence sensor and is left out
  (``rides_without_cadence``).
* **Bands** (:data:`BANDS_RPM`): the pedalling time below 60, 60-69, 70-79, ... 100-109 and 110
  rpm or more, with its share of the pedalling time; the time-weighted mean and the band of the
  median.
* **Cadence against power**: the pedalling records with power, in the power zones of the FTP in
  force (Coggan's seven, :func:`thresy.analysis.zones.power_pct_ftp`) on the ride's day (the
  period's last day), else in bands of :data:`POWER_BAND_W` (50 W); per zone or band the time
  and the time-weighted mean cadence. Riders usually pedal faster as power rises; a cadence
  that stays low at high power means grinding.
"""

from __future__ import annotations

from datetime import date
from itertools import pairwise
from typing import Any

from thresy.analysis import fmt
from thresy.analysis.ride_common import MOVING_SPEED_MPS, ftp_on, sample_seconds_sql
from thresy.sports import RIDE

BANDS_RPM: tuple[int, ...] = (60, 70, 80, 90, 100, 110)
"""Upper edges of the cadence bands; the last band is open."""
POWER_BAND_W = 50
POWER_BANDS_W: tuple[int, ...] = tuple(range(POWER_BAND_W, 501, POWER_BAND_W))
DEFAULT_DAYS = 28


def _band_labels(edges: tuple[int, ...]) -> list[tuple[str, int | None, int | None]]:
    out: list[tuple[str, int | None, int | None]] = [(f"<{edges[0]}", None, edges[0])]
    for lo, hi in pairwise(edges):
        out.append((f"{lo}-{hi - 1}", lo, hi))
    out.append((f">={edges[-1]}", edges[-1], None))
    return out


def _sql() -> str:
    return f"""
WITH s AS (
  SELECT r.activity_id AS aid, r.cadence_rpm::float8 AS cad, r.power_w::float8 AS p,
         r.speed_mps AS v, {sample_seconds_sql()} AS dt
    FROM activity_records r
   WHERE r.activity_id = ANY(%(ids)s)
)
SELECT aid,
       CASE WHEN cad > 0 THEN width_bucket(cad, %(cad_edges)s::float8[]) END AS cband,
       CASE WHEN cad > 0 AND p IS NOT NULL THEN width_bucket(p, %(power_edges)s::float8[])
       END AS pband,
       (cad > 0) AS pedalling,
       sum(dt) AS time_s,
       sum(cad * dt) FILTER (WHERE cad > 0) AS cad_s,
       sum(dt) FILTER (WHERE coalesce(cad, 0) = 0 AND v >= {MOVING_SPEED_MPS}) AS coasting_s
  FROM s
 GROUP BY 1, 2, 3, 4
"""


def power_edges(ftp: dict[str, Any] | None) -> tuple[list[float], list[dict[str, Any]], str]:
    """The power band edges, their labels and the model: ``pct_ftp`` (the zones of the FTP) or
    ``watts`` (bands of :data:`POWER_BAND_W`)."""
    if ftp is not None:
        from thresy.analysis.zones import power_pct_ftp

        zone_set = power_pct_ftp(ftp["ftp_w"])
        labels = [{"band": z.name, "low_w": z.low, "high_w": z.high} for z in zone_set.zones]
        edges = [float(z.low) for z in zone_set.zones if z.low is not None]
        return edges, labels, "pct_ftp"
    labels = [
        {"band": label, "low_w": lo, "high_w": hi} for label, lo, hi in _band_labels(POWER_BANDS_W)
    ]
    return [float(x) for x in POWER_BANDS_W], labels, "watts"


def cadence(
    conn: Any, rides: list[dict[str, Any]], *, ftp_day: date, since: date, until: date
) -> dict[str, Any]:
    """Cadence of ``rides`` (dicts with ``id``, ``local_date``, ``name``, ``type``), see the
    module docstring."""
    ftp = ftp_on(conn, ftp_day)
    edges, power_labels, model = power_edges(ftp)
    bands = _band_labels(BANDS_RPM)
    rows = []
    if rides:
        rows = conn.execute(
            _sql(),
            {
                "ids": [r["id"] for r in rides],
                "cad_edges": [float(x) for x in BANDS_RPM],
                "power_edges": edges,
            },
        ).fetchall()
    per_ride: dict[int, dict[str, float]] = {}
    band_s = [0.0] * len(bands)
    power_s = [0.0] * len(power_labels)
    power_cad = [0.0] * len(power_labels)
    for r in rows:
        item = per_ride.setdefault(r["aid"], {"pedalling_s": 0.0, "cad_s": 0.0, "coasting_s": 0.0})
        item["coasting_s"] += float(r["coasting_s"] or 0.0)
        if r["pedalling"]:
            item["pedalling_s"] += float(r["time_s"] or 0.0)
            item["cad_s"] += float(r["cad_s"] or 0.0)
    with_cadence = {aid for aid, v in per_ride.items() if v["pedalling_s"] > 0}
    for r in rows:
        if r["aid"] not in with_cadence or not r["pedalling"]:
            continue
        seconds = float(r["time_s"] or 0.0)
        band_s[r["cband"]] += seconds
        if r["pband"] is not None:
            power_s[r["pband"]] += seconds
            power_cad[r["pband"]] += float(r["cad_s"] or 0.0)
    pedalling = sum(per_ride[a]["pedalling_s"] for a in with_cadence)
    coasting = sum(per_ride[a]["coasting_s"] for a in with_cadence)
    cad_s = sum(per_ride[a]["cad_s"] for a in with_cadence)
    median_band = None
    if pedalling > 0:
        running = 0.0
        for (label, _, _), seconds in zip(bands, band_s, strict=True):
            running += seconds
            if running >= pedalling / 2:
                median_band = label
                break
    ride_rows = []
    for ride in rides:
        v = per_ride.get(ride["id"])
        has = ride["id"] in with_cadence
        ride_rows.append(
            {
                "activity_id": ride["id"],
                "local_date": ride["local_date"],
                "name": ride["name"],
                "has_cadence": has,
                "pedalling_s": round(v["pedalling_s"]) if v and has else None,
                "avg_cadence_rpm": round(v["cad_s"] / v["pedalling_s"]) if v and has else None,
                "coasting_share": (
                    round(v["coasting_s"] / (v["coasting_s"] + v["pedalling_s"]), 3)
                    if v and has
                    else None
                ),
            }
        )
    result: dict[str, Any] = {
        "sport": RIDE,
        "period": {"from": since, "to": until},
        "rides": len(with_cadence),
        "rides_without_cadence": len(rides) - len(with_cadence),
        "pedalling_s": round(pedalling),
        "coasting_s": round(coasting),
        "coasting_share": round(coasting / (coasting + pedalling), 3) if pedalling else None,
        "avg_cadence_rpm": round(cad_s / pedalling) if pedalling else None,
        "median_band": median_band,
        "bands": [
            {
                "band": label,
                "low_rpm": lo,
                "high_rpm": hi,
                "time_s": round(seconds),
                "share": round(seconds / pedalling, 3) if pedalling else None,
            }
            for (label, lo, hi), seconds in zip(bands, band_s, strict=True)
        ],
        "by_power": [
            {
                **label,
                "time_s": round(seconds),
                "share": round(seconds / sum(power_s), 3) if sum(power_s) else None,
                "avg_cadence_rpm": round(cad / seconds) if seconds else None,
            }
            for label, seconds, cad in zip(power_labels, power_s, power_cad, strict=True)
        ],
        "power_model": model,
        "ftp": ftp,
        "ride_list": ride_rows,
    }
    if not rides:
        result["note"] = "no ride with per-second data"
    elif not with_cadence:
        result["note"] = "no cadence in the records (no cadence sensor)"
    elif not sum(power_s):
        result["note"] = "no power in the records: no cadence against power"
    return result


def format_text(result: dict[str, Any], header: str) -> str:
    lines = [header]
    if not result["rides"]:
        lines.append(result["note"])
        return "\n".join(lines)
    lines.append(
        f"pedalling {fmt.duration(result['pedalling_s'])}, mean {result['avg_cadence_rpm']} rpm"
        f" (median in {result['median_band']}), coasting {fmt.duration(result['coasting_s'])}"
        f" ({result['coasting_share'] * 100:.0f} % of the riding time)"
    )
    if result["rides_without_cadence"]:
        lines.append(
            f"{fmt.quantity(result['rides_without_cadence'], 'ride')} without cadence left out"
        )
    lines.append(
        fmt.table(
            [
                {
                    "band": b["band"],
                    "time": fmt.duration(b["time_s"]),
                    "share": f"{b['share'] * 100:.0f}%" if b["share"] is not None else "-",
                }
                for b in result["bands"]
                if b["time_s"]
            ],
            [("band", "rpm"), ("time", "time"), ("share", "share")],
        )
    )
    used = [b for b in result["by_power"] if b["time_s"]]
    if used:
        basis = (
            f"zones of FTP {result['ftp']['ftp_w']:.0f} W"
            if result["ftp"]
            else f"{POWER_BAND_W} W bands, no FTP stored"
        )
        lines.append(f"cadence against power ({basis}):")
        lines.append(
            fmt.table(
                [
                    {
                        "band": b["band"],
                        "range": (
                            f"{fmt.num(b['low_w'])}-{fmt.num(b['high_w'])} W"
                            if b["low_w"] is not None and b["high_w"] is not None
                            else (
                                f"<{b['high_w']:.0f} W"
                                if b["low_w"] is None
                                else f">={b['low_w']:.0f} W"
                            )
                        ),
                        "time": fmt.duration(b["time_s"]),
                        "rpm": fmt.num(b["avg_cadence_rpm"]),
                    }
                    for b in used
                ],
                [("band", "power"), ("range", "range"), ("time", "time"), ("rpm", "rpm")],
            )
        )
    if result.get("note") and result["rides"]:
        lines.append(result["note"])
    return "\n".join(lines)
