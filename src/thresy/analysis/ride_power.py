"""Ride power: the mean-maximal power curve, critical power and the FTP estimate.

**Mean-maximal power** (MMP): for each duration of :data:`CURVE_DURATIONS_S`, the highest
average power any ride of the period held for that long. Inside one ride it is
:func:`thresy.analysis.bests.best_power` (the rolling bests of ``bests --activity``): power
integrated over timer time (a sample's power holds until the next sample; a gap of more than
10 s is a watch pause and counts as no time; missing power counts as 0, as coasting does), and
the largest mean over any window of the duration that starts at a sample. The rides are read in
one query that streams one row per ride with its times and powers as arrays
(:func:`ride_curves`), so memory holds one ride at a time. On a laptop a year of rides (150
rides of 2.5 hours, 1.35 million records) took 3 to 8 s this way, and over 30 s with the same
sums done by SQL window functions over the samples.

A ride counts from its records when at least :data:`MIN_POWER_SHARE` of its samples have power.
A ride without such records (imported from summaries, or recorded without a power meter but
paired later) counts with Garmin's own bests from its summary (``maxAvgPower_<s>``) at the
durations Garmin reports (every duration here except 15 s, 3, 7 and 15 min); ``source`` says
which. The best of a duration names its ride, date and whether it was ridden indoors
(:mod:`thresy.analysis.ride_common`), and W/kg with the weight in force on its date.

**Critical power** (:func:`critical_power`): Monod and Scherrer's work-time model (Monod &
Scherrer 1965; applied to cycling by Moritani et al. 1981): the work a maximal effort can do
grows linearly with its duration, ``W = W' + CP · t``. A least-squares line through the bests of
:data:`CP_DURATIONS_S` (3 to 20 min) as work against time gives CP (the slope, in W) and W'
(the intercept, in J), and ``P(t) = CP + W' / t``. It needs :data:`CP_MIN_POINTS` points; a W'
of zero or less means the bests do not fall with duration as maximal efforts do (one steady ride
sets them all), and then there is no CP.

**FTP** (:func:`ftp_estimate`), one function for ``power-curve`` and ``thresholds-estimate
--sport ride``:

* ``coggan_95pct_20min``: :data:`FTP_SHARE` (95 %) of the best 20-minute power (Allen and
  Coggan's 20-minute test). It needs a maximal effort of 20 minutes or more, so the confidence
  is ``normal`` only when the best 20 minutes look all-out. Three checks, this project's own
  plausibility rules, set it to ``low`` (the FTP is then too low; a 20-minute test settles it):

  - CP and W' fitted to the 3 to 15 min bests predict a 20-minute power, and the best 20
    minutes fall below :data:`MAX_EFFORT_SHARE` (90 %) of it;
  - the curve is flat from 20 to 30 minutes: the best 30 minutes are within 2 %
    (:data:`FLAT_30MIN_SHARE`) of the best 20 minutes;
  - the best hour is at least 95 % of the best 20 minutes (see ``best_60min``).
* ``best_60min``: never below the best hour. Allen and Coggan define FTP as the highest power
  held for about an hour, so a ridden 60-minute best is a lower bound. When it is at least
  95 % of the best 20 minutes (at least what 95 % of the 20 minutes gives), the estimate is the
  best hour itself, ``low``: the 20 minutes were not all-out and the true FTP is probably
  higher.
* ``critical_power``: without a 20-minute best, CP from the 3 to 20 min bests, ``low``: the
  model is extrapolated and a 20-minute test settles it.
* The CP of all 3 to 20 min bests is always given next to it (``critical_power``) as the
  alternative estimate; CP tends to lie a little above FTP.

numpy is imported only when records are read.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from thresy.analysis import fmt, periods, shared
from thresy.analysis.ride_common import (
    PAUSE_GAP_S,
    Weights,
    garmin_ftp,
    garmin_ftp_text,
    indoor_sql,
    setting,
    weight_text,
)
from thresy.sports import RIDE

DURATIONS_S: tuple[int, ...] = (5, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600)
"""The durations of the curve as shown."""
CP_DURATIONS_S: tuple[int, ...] = (180, 300, 420, 600, 900, 1200)
"""The durations whose bests the critical-power model is fitted to (3 to 20 min)."""
CURVE_DURATIONS_S: tuple[int, ...] = tuple(sorted(set(DURATIONS_S) | set(CP_DURATIONS_S)))
"""Every duration computed."""
FTP_DURATION_S = 1200
FTP_SHARE = 0.95
HOUR_S = 3600
FLAT_30MIN_SHARE = 0.98
"""A best 30 minutes within 2 % of the best 20 minutes: the curve is flat, the 20 minutes were
probably not all-out (this project's plausibility check)."""
MIN_POWER_SHARE = 0.5
"""A ride's records count for power when this share of its samples has power (as
:data:`thresy.analysis.bests.MIN_POWER_SHARE`)."""
CP_MIN_POINTS = 3
MAX_EFFORT_SHARE = 0.90
"""A best 20 minutes below this share of the 20-minute power that the 3-15 min bests predict was
probably not all-out."""
DEFAULT_DAYS = 90
GARMIN_KEY = "maxAvgPower_{}"
COGGAN = "coggan_95pct_20min"
CP_METHOD = "critical_power"
BEST_HOUR = "best_60min"
METHOD_TEXT = {
    COGGAN: "Coggan: 95 % of the best 20-minute power",
    CP_METHOD: "critical power (Monod & Scherrer) from the 3-20 min bests",
    BEST_HOUR: "the best hour, at least: FTP is the power held for about an hour",
}


# Records ------------------------------------------------------------------------------------------

RECORDS_SQL = """
SELECT activity_id, count(*) AS samples, count(power_w) AS with_power,
       array_agg(elapsed_s ORDER BY ts) AS t, array_agg(power_w ORDER BY ts) AS p
  FROM activity_records
 WHERE activity_id = ANY(%(ids)s)
 GROUP BY activity_id
"""
"""One row per ride with its samples as two arrays, streamed: one ride in memory at a time."""


def record_curve(t: Any, p: Any, durations: tuple[int, ...] = CURVE_DURATIONS_S) -> dict:
    """The MMP of one ride from its elapsed times and powers (in record order), as
    :func:`thresy.analysis.bests.best_power` computes it on the timer time of
    :func:`thresy.analysis.data.prepare`: duration -> W, None when the ride is shorter."""
    import numpy as np

    from thresy.analysis.bests import best_power

    t = np.asarray(t, dtype="float64")
    p = np.asarray(p, dtype="float64")
    order = np.argsort(t, kind="stable")
    t, p = t[order], p[order]
    dt = np.clip(np.diff(t, prepend=t[:1]), 0.0, None)
    dt[dt > PAUSE_GAP_S] = 0.0
    timer = np.cumsum(dt)
    out: dict[int, float | None] = {}
    for d in durations:
        found = best_power(timer, p, d)
        out[d] = found[0] if found is not None else None
    return out


def ride_curves(conn: Any, since: date, until: date) -> list[dict[str, Any]]:
    """Every ride of the period with power: ``activity_id``, ``local_date``, ``name``, ``type``,
    ``indoor``, ``source`` (``records`` or ``garmin``) and ``mmp`` (duration -> W or None)."""
    garmin = ", ".join(
        f"{shared.raw_number(GARMIN_KEY.format(d))} AS g{d}" for d in CURVE_DURATIONS_S
    )
    rides = conn.execute(
        f"""SELECT a.id, a.local_date, a.name, a.type, a.has_records,
                   {indoor_sql()} AS indoor, {garmin}
              FROM activities a
             WHERE a.sport = %s AND a.local_date BETWEEN %s AND %s
             ORDER BY a.local_date, a.start_utc, a.id""",
        (RIDE, since, until),
    ).fetchall()
    recorded = [r["id"] for r in rides if r["has_records"]]
    from_records: dict[int, dict[int, float | None]] = {}
    if recorded:
        from psycopg.rows import tuple_row

        with conn.cursor(row_factory=tuple_row) as cur:
            stream = cur.stream(RECORDS_SQL, {"ids": recorded}, binary=True)
            for activity_id, samples, with_power, t, p in stream:
                if samples and with_power / samples >= MIN_POWER_SHARE:
                    from_records[activity_id] = record_curve(t, p)
    out = []
    for r in rides:
        rec = from_records.get(r["id"])
        if rec is not None:
            source = "records"
            mmp = {d: _w(rec[d]) for d in CURVE_DURATIONS_S}
        else:
            mmp = {d: _w(r[f"g{d}"]) for d in CURVE_DURATIONS_S}
            if not any(v is not None for v in mmp.values()):
                continue
            source = "garmin"
        out.append(
            {
                "activity_id": r["id"],
                "local_date": r["local_date"],
                "name": r["name"],
                "type": r["type"],
                "indoor": bool(r["indoor"]),
                "source": source,
                "mmp": mmp,
            }
        )
    return out


def _w(value: Any) -> float | None:
    if value is None:
        return None
    value = float(value)
    return value if value > 0 else None


# The curve ----------------------------------------------------------------------------------------


@dataclass
class Curve:
    """The bests of a period, per duration, from :func:`ride_curves`."""

    since: date
    until: date
    rides: list[dict[str, Any]]
    bests: dict[int, dict[str, Any]] = field(default_factory=dict)
    """Duration -> the best ride's ``power_w``, ``activity_id``, ``local_date``, ``name``,
    ``indoor``, ``source``."""

    @classmethod
    def build(cls, rides: list[dict[str, Any]], since: date, until: date) -> Curve:
        curve = cls(since, until, rides)
        curve.bests = _bests(rides)
        return curve

    def power(self, duration_s: int) -> float | None:
        best = self.bests.get(duration_s)
        return best["power_w"] if best else None


def _bests(rides: list[dict[str, Any]], *, indoor: bool | None = None) -> dict[int, dict]:
    out: dict[int, dict[str, Any]] = {}
    for d in CURVE_DURATIONS_S:
        candidates = [
            r
            for r in rides
            if r["mmp"].get(d) is not None and (indoor is None or r["indoor"] == indoor)
        ]
        if not candidates:
            continue
        top = max(candidates, key=lambda r: (r["mmp"][d], -r["local_date"].toordinal()))
        out[d] = {
            "power_w": round(top["mmp"][d], 1),
            "activity_id": top["activity_id"],
            "local_date": top["local_date"],
            "name": top["name"],
            "indoor": top["indoor"],
            "setting": setting(top["indoor"]),
            "source": top["source"],
        }
    return out


def period_curve(conn: Any, since: date, until: date) -> Curve:
    """The curve of the rides from ``since`` to ``until`` (local dates, both included)."""
    return Curve.build(ride_curves(conn, since, until), since, until)


# Critical power and FTP -------------------------------------------------------------------------


def critical_power(points: list[tuple[float, float]]) -> dict[str, Any]:
    """Monod and Scherrer's line ``W = W' + CP · t`` through ``(seconds, watts)`` bests, by least
    squares on work against time (see the module docstring)."""
    pts = sorted((float(t), float(p)) for t, p in points if p)
    out: dict[str, Any] = {"n": len(pts), "durations_s": [round(t) for t, _ in pts]}
    if len(pts) < CP_MIN_POINTS:
        out["note"] = f"needs bests at {CP_MIN_POINTS} durations from 3 to 20 min"
        return out
    ts = [t for t, _ in pts]
    work = [t * p for t, p in pts]
    n = len(pts)
    mt, mw = sum(ts) / n, sum(work) / n
    sxx = sum((t - mt) ** 2 for t in ts)
    sxy = sum((t - mt) * (w - mw) for t, w in zip(ts, work, strict=True))
    if sxx <= 0:
        out["note"] = "the bests are all of one duration"
        return out
    cp = sxy / sxx
    w_prime = mw - cp * mt
    ss_tot = sum((w - mw) ** 2 for w in work)
    ss_res = sum((w - (w_prime + cp * t)) ** 2 for t, w in zip(ts, work, strict=True))
    out.update(
        cp_w=round(cp, 1),
        w_prime_kj=round(w_prime / 1000, 2),
        r2=round(1 - ss_res / ss_tot, 4) if ss_tot > 0 else None,
    )
    if cp <= 0 or w_prime <= 0:
        out["note"] = (
            "the bests do not fall with duration as maximal efforts do (W' not positive):"
            " no critical power"
        )
        out["cp_w"] = None
    return out


def predicted(cp: dict[str, Any], seconds: float) -> float | None:
    """``CP + W' / t`` of a fit, or None."""
    if cp.get("cp_w") is None:
        return None
    return cp["cp_w"] + cp["w_prime_kj"] * 1000 / seconds


def _point(curve: Curve, d: int) -> dict[str, Any]:
    best = curve.bests[d]
    return {
        "duration_s": d,
        "power_w": best["power_w"],
        "activity_id": best["activity_id"],
        "local_date": best["local_date"],
    }


def _best(curve: Curve, d: int) -> dict[str, Any] | None:
    best = curve.bests.get(d)
    if best is None:
        return None
    return {k: best[k] for k in ("power_w", "activity_id", "local_date", "name", "source")}


def _curve_check(curve: Curve, p20: float) -> dict[str, Any]:
    """The 30- and 60-minute bests against the 20-minute best (module docstring)."""
    p30 = curve.bests.get(1800, {}).get("power_w")
    p60 = curve.bests.get(HOUR_S, {}).get("power_w")
    return {
        "power_30min_w": p30,
        "power_60min_w": p60,
        "share_30min": round(p30 / p20, 3) if p30 else None,
        "share_60min": round(p60 / p20, 3) if p60 else None,
        "flat_20_30": bool(p30 and p30 >= FLAT_30MIN_SHARE * p20),
        "hour_above_coggan": bool(p60 and p60 >= FTP_SHARE * p20),
    }


def ftp_estimate(curve: Curve) -> dict[str, Any] | None:
    """FTP from a period's curve (module docstring), or None without the bests it needs."""
    cp_points = [d for d in CP_DURATIONS_S if d in curve.bests]
    cp = critical_power([(d, curve.bests[d]["power_w"]) for d in cp_points])
    cp["points"] = [_point(curve, d) for d in cp_points]
    twenty = curve.bests.get(FTP_DURATION_S)
    if twenty is not None:
        p20 = twenty["power_w"]
        coggan = round(p20 * FTP_SHARE)
        shorter = [d for d in cp_points if d < FTP_DURATION_S]
        check = critical_power([(d, curve.bests[d]["power_w"]) for d in shorter])
        expected = predicted(check, FTP_DURATION_S)
        check_out: dict[str, Any] = {"from_durations_s": shorter, "predicted_20min_w": None}
        flat = _curve_check(curve, p20)
        reasons = []
        if expected is not None:
            share = p20 / expected
            check_out.update(predicted_20min_w=round(expected, 1), share=round(share, 3))
            if share < MAX_EFFORT_SHARE:
                reasons.append(
                    f"the best 20 min is {(1 - share) * 100:.0f} % below the {expected:.0f} W the"
                    " 3-15 min bests predict"
                )
        if flat["hour_above_coggan"]:
            reasons.append(
                f"the best hour ({flat['power_60min_w']:.0f} W) is {flat['share_60min'] * 100:.0f}"
                f" % of the best 20 min, at least the {coggan} W that 95 % of it gives"
            )
        elif flat["flat_20_30"]:
            reasons.append(
                f"the curve is flat from 20 to 30 min ({flat['power_30min_w']:.0f} W for 30 min,"
                f" {flat['share_30min'] * 100:.0f} % of the best 20 min)"
            )
        if reasons:
            confidence = "low"
            note = (
                "; ".join(reasons) + ": the 20 minutes were probably not all-out, so the true FTP"
                " is probably higher; a 20-minute test settles it"
            )
        elif expected is None:
            confidence = "normal"
            note = "from a 20-minute best; too few shorter bests to check that it was all-out"
        else:
            confidence = "normal"
            note = "from a 20-minute best that fits the shorter bests"
        out = {
            "value_w": coggan,
            "method": COGGAN,
            "method_text": METHOD_TEXT[COGGAN],
            "confidence": confidence,
            "confidence_note": note,
            "valid_from": twenty["local_date"],
            "power_20min_w": p20,
            "coggan_w": coggan,
            "best_20min": {k: twenty[k] for k in ("activity_id", "local_date", "name", "source")},
            "best_60min": _best(curve, HOUR_S),
            "max_effort_check": check_out,
            "curve_check": flat,
            "critical_power": cp,
        }
        if flat["hour_above_coggan"]:
            # never below a power ridden for an hour: FTP is the power held for about an hour
            hour = curve.bests[HOUR_S]
            out.update(
                value_w=round(hour["power_w"]),
                method=BEST_HOUR,
                method_text=METHOD_TEXT[BEST_HOUR],
                valid_from=hour["local_date"],
            )
        return out
    if cp.get("cp_w") is None:
        return None
    return {
        "value_w": round(cp["cp_w"]),
        "method": CP_METHOD,
        "method_text": METHOD_TEXT[CP_METHOD],
        "confidence": "low",
        "confidence_note": (
            "no effort of 20 min or more in the period: critical power from shorter bests,"
            " extrapolated; a 20-minute test settles it"
        ),
        "valid_from": max(p["local_date"] for p in cp["points"]),
        "power_20min_w": None,
        "coggan_w": None,
        "best_20min": None,
        "best_60min": None,
        "max_effort_check": None,
        "curve_check": None,
        "critical_power": cp,
    }


# power-curve ------------------------------------------------------------------------------------


def _side(best: dict[str, Any] | None) -> dict[str, Any] | None:
    if best is None:
        return None
    return {k: best[k] for k in ("power_w", "activity_id", "local_date")}


def _weight(weights: Weights, until: date, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The weight in force at the period's end, else the one of the newest best with a W/kg
    (a Garmin weigh-in near that best's day)."""
    found = weights.on(until)
    if found is not None:
        return found
    days = sorted({r["local_date"] for r in rows if r.get("w_per_kg") is not None}, reverse=True)
    return weights.on(days[0]) if days else None


def power_curve(
    conn: Any, *, since: date, until: date, today: date, compare_last_season: bool = False
) -> dict[str, Any]:
    """``coach analysis power-curve``: the period's curve, the FTP estimate, and with
    ``compare_last_season`` the same dates a year earlier."""
    from thresy.analysis import thresholds_estimate as te

    curve = period_curve(conn, since, until)
    weights = Weights(conn)
    last = None
    if compare_last_season:
        last = period_curve(conn, periods.shift_year(since, -1), periods.shift_year(until, -1))
    indoor = _bests(curve.rides, indoor=True)
    outdoor = _bests(curve.rides, indoor=False)
    ftp = te.ftp_suggestion(conn, since, until, today, curve=curve)
    rows = []
    for d in DURATIONS_S:
        best = curve.bests.get(d)
        row: dict[str, Any] = {"duration_s": d, "label": shared.duration_label(d)}
        if best is None:
            row.update(power_w=None, w_per_kg=None)
        else:
            row.update(best, w_per_kg=weights.w_per_kg(best["power_w"], best["local_date"]))
        row["indoor_best"] = _side(indoor.get(d))
        row["outdoor_best"] = _side(outdoor.get(d))
        if last is not None:
            then = last.bests.get(d)
            row["last_season"] = (
                None
                if then is None
                else {
                    **_side(then),  # type: ignore[dict-item]
                    "w_per_kg": weights.w_per_kg(then["power_w"], then["local_date"]),
                    "setting": then["setting"],
                }
            )
            now_w, then_w = row["power_w"], then["power_w"] if then else None
            row["vs_last_season_w"] = (
                round(now_w - then_w, 1) if now_w is not None and then_w is not None else None
            )
            row["vs_last_season_pct"] = periods.change_pct(now_w, then_w)
        rows.append(row)
    by_source = {"records": 0, "garmin": 0}
    for r in curve.rides:
        by_source[r["source"]] += 1
    result: dict[str, Any] = {
        "sport": RIDE,
        "period": {"from": since, "to": until, "days": (until - since).days + 1},
        "rides": len(curve.rides),
        "rides_by_source": by_source,
        "rides_indoor": sum(1 for r in curve.rides if r["indoor"]),
        "weight": _weight(weights, until, rows),
        "curve": rows,
        "ftp": ftp,
        "garmin_ftp": ftp.pop("garmin_ftp") if ftp else garmin_ftp(conn, until),
    }
    if last is not None:
        result["last_season"] = {
            "from": last.since,
            "to": last.until,
            "rides": len(last.rides),
            "ftp": ftp_estimate(last),
        }
    if not curve.rides:
        result["note"] = "no rides with power in the period (no power meter, or no rides)"
    return result


def format_text(result: dict[str, Any]) -> str:
    p = result["period"]
    lines = [f"ride power curve {p['from']} to {p['to']} ({fmt.quantity(p['days'], 'day')})"]
    if result.get("note"):
        lines.append(result["note"])
        if result.get("garmin_ftp"):
            lines.append(garmin_ftp_text(result["garmin_ftp"]))
        return "\n".join(lines)
    src = result["rides_by_source"]
    lines[0] += (
        f": {fmt.quantity(result['rides'], 'ride')} with power ({src['records']} from the"
        f" records, {src['garmin']} from Garmin's summary; {result['rides_indoor']} indoor)"
    )
    lines.append(weight_text(result["weight"]))
    has_kg = any(r["w_per_kg"] is not None for r in result["curve"])
    last = result.get("last_season")
    columns = [("label", "best"), ("power", "power")]
    if has_kg:
        columns.append(("kg", "W/kg"))
    columns += [("date", "date"), ("where", "where"), ("ride", "ride")]
    if last is not None:
        columns += [("then", str(last["from"].year)), ("vs", "change")]
    table = []
    for r in result["curve"]:
        if r["power_w"] is None and (last is None or r.get("last_season") is None):
            continue
        then = r.get("last_season")
        table.append(
            {
                "label": r["label"],
                "power": fmt.num(r["power_w"], 0, "W"),
                "kg": fmt.num(r["w_per_kg"], 1),
                "date": fmt.when(r.get("local_date")),
                "where": r.get("setting") or "-",
                "ride": (r.get("name") or "-")[:20],
                "then": fmt.num(then["power_w"], 0, "W") if then else "-",
                "vs": (
                    f"{r['vs_last_season_w']:+.0f} W ({r['vs_last_season_pct']:+.1f} %)"
                    if r.get("vs_last_season_w") is not None
                    else "-"
                ),
            }
        )
    lines.append(fmt.table(table, columns))
    lines.append(ftp_text(result["ftp"], result.get("garmin_ftp")))
    if last is not None:
        ftp = last["ftp"]
        lines.append(
            f"same dates {last['from'].year}: {fmt.quantity(last['rides'], 'ride')} with power"
            + (
                f", FTP estimate {ftp['value_w']} W ({ftp['method_text']})"
                if ftp
                else ", no FTP estimate"
            )
        )
    return "\n".join(lines)


def ftp_text(ftp: dict[str, Any] | None, garmin: dict[str, Any] | None = None) -> str:
    """The FTP suggestion of :func:`thresy.analysis.thresholds_estimate.ftp_suggestion`, and
    Garmin's own FTP beside it."""
    if ftp is None:
        line = "FTP estimate: none (no 20-min best and too few 3-20 min bests)"
        return line + (f"\n  {garmin_ftp_text(garmin)}" if garmin else "")
    lines = [
        f"FTP estimate: {ftp['text']} ({ftp['method_text']}; confidence {ftp['confidence']}:"
        f" {ftp['confidence_note']})"
    ]
    cur = ftp.get("current")
    lines.append(
        f"  in force: {cur['text']}, {cur['source']} from {cur['valid_from']}"
        if cur
        else "  in force: none stored"
    )
    cp = ftp.get("critical_power") or {}
    if cp.get("cp_w") is not None:
        lines.append(
            f"  critical power {cp['cp_w']:.0f} W, W' {cp['w_prime_kj']:.1f} kJ"
            f" (Monod & Scherrer, {cp['n']} bests of 3-20 min, r² {cp['r2']})"
        )
    elif cp.get("note"):
        lines.append(f"  critical power: {cp['note']}")
    if garmin:
        lines.append(f"  {garmin_ftp_text(garmin)}")
    lines.append(f"  {ftp['command']}")
    return "\n".join(lines)
