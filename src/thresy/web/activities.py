"""The pages of every sport: the activities list with its sport filter (the runs page is its
run preset), one session of a sport other than running, and the gear.

Like :mod:`thresy.web.pages`, this module only selects, combines and formats: the numbers come
from the source, that is from the functions behind ``coach analysis activity`` (the summary,
the sport's own values, the swim's lengths). A run keeps its own page
(:func:`thresy.web.pages.run_page`).
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any

import numpy as np
import pandas as pd
from markupsafe import Markup

from thresy import sports
from thresy.analysis.data import Activity
from thresy.analysis.output import speed_fields
from thresy.web import charts, pages
from thresy.web.i18n import Lang
from thresy.web.pages import FULL_W, PHONE_W, shell, sport_filters, sport_name
from thresy.web.source import Source

DISTANCE_SPORTS = frozenset(sports.DISPLAY_METRICS)
"""Families whose sessions are told by their distance (the others by their time)."""
ASCENT_SPORTS = frozenset({sports.RUN, sports.RIDE, sports.WALK, sports.SKI})
"""Families whose ascent is worth a column."""
SMOOTH_S = 30
"""Speed, power and cadence are averaged over this many seconds before binning."""
NOTE_CHARS = 60
"""A logged session's note is shown in the list up to this length; a longer one is left out
(the coach has it, ``coach manual list``)."""


def _time(row: dict[str, Any] | Activity) -> float | None:
    """Moving time, else the timer time (as the runs page and ``thresy.analysis.weeks``)."""
    moving = row["moving_s"] if isinstance(row, dict) else row.moving_s
    duration = row["duration_s"] if isinstance(row, dict) else row.duration_s
    return moving if moving else duration


def _speed_text(lang: Lang, speed: float | None, sport: str) -> str | None:
    """``4:35 /km``, ``28.4 km/h``, ``1:52 /100 m``; None for a family shown by time."""
    if sport == sports.SWIM:
        pace = swim_pace(speed)
        return f"{lang.pace(pace)} /100 m" if pace else None
    shown = lang.speed(speed, sport)
    return f"{shown[0]} {shown[1]}" if shown else None


def swim_pace(speed: float | None) -> float | None:
    """Seconds per 100 m as ``coach analysis activity`` reports a swim (rounded to a tenth
    before the page rounds it to the second), so the list and the swim's page show the same
    pace."""
    return speed_fields(speed, sports.SWIM).get("pace_s_per_100m")


def logged_name(lang: Lang, r: dict[str, Any]) -> str:
    """A logged session by the athlete's word for it (``Bouldering``), else its sport."""
    kind = (r.get("logged_kind") or "").strip()
    return kind[:1].upper() + kind[1:] if kind else sport_name(lang, r["sport"])


# -- the list -----------------------------------------------------------------------------------


def session_row(r: dict[str, Any], lang: Lang, today: date, *, show_sport: bool) -> dict[str, Any]:
    """One line of an activities list: what the sport is told by (distance or time) on the
    right, the start, the speed as the sport shows it, power, heart rate and ascent below."""
    sport = r["sport"]
    t = _time(r)
    dist = r["distance_m"]
    by_distance = sport in DISTANCE_SPORTS and bool(dist)
    if not by_distance and r.get("manual"):
        big, unit = lang.hm_short(r["duration_s"]), "h"  # logged in whole minutes
    elif not by_distance:
        big, unit = lang.clock(r["duration_s"] or t), ""
    elif sport == sports.SWIM:
        big, unit = lang.int(dist), "m"
    else:
        big, unit = lang.km(dist, 1 if dist < 100_000 else 0), "km"
    facts = []
    if by_distance:
        if sport != sports.RUN:
            facts.append(lang.clock(t))
        speed = r.get("swim_speed_mps") or (dist / t if dist and t else None)
        speed_text = _speed_text(lang, speed, sport)
        if speed_text:
            facts.append(speed_text)
    manual = bool(r.get("manual"))
    if manual and r.get("rpe") is not None:
        facts.append(lang.t("rpe_value", rpe=r["rpe"]))
        facts.append(lang.t("srpe_value", load=lang.int(r["srpe_load"])))
    if r.get("avg_power_w") and sport == sports.RIDE:
        facts.append(f"{lang.int(r['avg_power_w'])} W")
    if r.get("avg_hr"):
        facts.append(f"{lang.int(r['avg_hr'])} {lang.t('unit_bpm')}")
    if sport in ASCENT_SPORTS and r.get("elev_gain_m"):
        facts.append(f"+{lang.int(r['elev_gain_m'])} m")
    day = r["local_date"]
    start = r.get("start_local")
    note = (r.get("note") or "").strip() if manual else ""
    return {
        "id": r["id"],
        "kind": "run" if sport == sports.RUN else "activity",
        "manual": manual,
        "note": note if note and len(note) <= NOTE_CHARS else None,
        "day": day.day,
        "month": lang.month(day.month, short=True),
        "date_text": lang.date(day, today=today),
        "weekday": lang.weekday(day, short=True),
        "start": start.strftime("%H:%M") if start else "",
        "name": logged_name(lang, r) if manual else r.get("name") or sport_name(lang, sport),
        "sport": sport,
        "sport_label": sport_name(lang, sport) if show_sport else None,
        "facts": facts,
        "big": big,
        "unit": unit,
        "time_s": t or 0.0,
        "distance_m": dist or 0.0,
    }


def activities_page(
    source: Source, lang: Lang, sport: str | None, year: int | None
) -> dict[str, Any] | None:
    """Every session of one year, of one sport family or of all; the run family is the runs
    page. None for a family that does not exist."""
    if sport is not None and sport not in sports.SPORTS:
        return None
    if sport == sports.RUN:
        return {**pages.runs_page(source, lang, year), "template": "runs.html"}
    today = source.today()
    frame = shell(source, lang)
    years = source.activity_years(sport)
    available = [y["year"] for y in years]
    if year not in available:
        year = available[0] if available else today.year
    rows = source.sessions(sport, date(year, 1, 1), date(year, 12, 31))
    with_distance = sport in DISTANCE_SPORTS
    months: list[dict[str, Any]] = []
    for r in rows:
        key = (r["local_date"].year, r["local_date"].month)
        if not months or months[-1]["key"] != key:
            months.append({"key": key, "name": lang.month(key[1]), "rows": [], "s": 0.0, "m": 0.0})
        row = session_row(r, lang, today, show_sport=sport is None)
        months[-1]["rows"].append(row)
        months[-1]["s"] += row["time_s"]
        months[-1]["m"] += row["distance_m"]
    for m in months:
        parts = [f"{lang.hm_short(m['s'])} h"]
        if with_distance:
            parts.insert(0, _distance_total(lang, m["m"], sport))
        m["total"] = " · ".join(parts)
    this = next((y for y in years if y["year"] == year), None)
    total = ""
    if this:
        parts = [lang.tn("n_activities", this["count"]), f"{lang.hm_short(this['time_s'])} h"]
        if with_distance:
            parts.insert(1, _distance_total(lang, this["distance_m"], sport))
        total = " · ".join(parts)
    title = (
        lang.t("activities_in_year", year=year)
        if sport is None
        else lang.t("sport_in_year", sport=sport_name(lang, sport, plural=True), year=year)
    )
    return {
        "page": "activities",
        "template": "activities.html",
        "sport": sport,
        "year": year,
        "years": [{"year": y["year"], "current": y["year"] == year} for y in years],
        "filters": sport_filters(lang, frame["sport_counts"], sport),
        "title": title,
        "total": total,
        "months": months,
        "empty": lang.t("activities_none") if sport is None else lang.t("sport_none"),
        **frame,
    }


def _distance_total(lang: Lang, metres: float, sport: str | None) -> str:
    if sport == sports.SWIM:
        return f"{lang.int(metres)} m"
    return f"{lang.km(metres, 0)} km"


# -- one session --------------------------------------------------------------------------------


def activity_page(source: Source, lang: Lang, activity_id: int) -> dict[str, Any] | None:
    """One session: a run gets the run page, every other family the page of its sport."""
    a = source.activity(activity_id)
    if a is None:
        return None
    if a.sport == sports.RUN:
        context = pages.run_page(source, lang, activity_id)
        return None if context is None else {**context, "template": "run.html"}
    return sport_page(source, lang, a)


def _stat(label: str, value: str | None, unit: str = "") -> dict[str, Any] | None:
    return {"label": label, "value": value, "unit": unit} if value else None


def _num(lang: Lang, value: Any, digits: int = 0) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)) or value == 0:
        return None
    return lang.num(float(value), digits)


def sport_page(source: Source, lang: Lang, a: Activity) -> dict[str, Any]:
    today = source.today()
    frame = shell(source, lang)
    extra = source.activity_extra(a.id)
    extras = source.sport_extras(a.id)
    sport = extras.get("sport") or a.sport
    out: dict[str, Any] = {
        "page": "activities",
        "nav_current": "activities" if frame["multisport"] else "runs",
        "template": "activity.html",
        "title": a.name or sport_name(lang, sport),
        "id": a.id,
        "sport": sport,
        "sport_label": sport_name(lang, sport),
        "back_label": sport_name(lang, sport, plural=True),
        "name": a.name or sport_name(lang, sport),
        "indoor": a.type in ("indoor_cycling", "virtual_ride", "indoor_rowing", "treadmill"),
        "date_long": lang.date_long(a.local_date)
        + ("" if a.local_date.year == today.year else f" {a.local_date.year}"),
        "start": a.start_local.strftime("%H:%M") if a.start_local else "",
        "year": a.local_date.year,
        "plan": [pages._workout(w, lang, today) for w in source.planned_for(a.id)],
        "has_records": False,
        **frame,
    }
    if sport == sports.SWIM:
        out.update(_swim(source, lang, a, extras))
        return out
    df = source.records(a.id) if a.has_records else pd.DataFrame()
    summary = source.sport_summary(a, extras, df) if not df.empty else None
    out["has_records"] = summary is not None
    out["records_note"] = summary is None and sport in DISTANCE_SPORTS
    out["hero"] = _hero(lang, a, sport)
    out.update(_stats(lang, a, sport, extra, extras, summary))
    if summary is not None:
        out.update(_charts(lang, a, sport, df, summary))
    return out


def _hero(lang: Lang, a: Activity, sport: str) -> list[dict[str, Any]]:
    t = _time(a)
    if sport in DISTANCE_SPORTS and a.distance_m:
        shown = lang.speed(a.distance_m / t if t else None, sport)
        label = "avg_speed" if sports.display_metric(sport) == sports.SPEED_KMH else "pace"
        hero = [
            (lang.t("distance"), lang.km(a.distance_m, 2 if a.distance_m < 20_000 else 1), "km"),
            (lang.t("moving_time"), lang.clock(t), ""),
            (lang.t(label), shown[0] if shown else "–", shown[1] if shown else ""),
        ]
    else:
        hero = [(lang.t("duration"), lang.clock(a.duration_s or t), "")]
        if a.avg_hr:
            hero.append((lang.t("avg_hr"), lang.int(a.avg_hr), lang.t("unit_bpm")))
        if a.distance_m:
            hero.append((lang.t("distance"), lang.km(a.distance_m, 2), "km"))
    return [{"label": label, "value": value, "unit": unit} for label, value, unit in hero]


def _stats(
    lang: Lang,
    a: Activity,
    sport: str,
    extra: dict[str, Any],
    extras: dict[str, Any],
    summary: dict[str, Any] | None,
) -> dict[str, Any]:
    """The statline, and the note on where IF and TSS come from."""
    totals = (summary or {}).get("totals") or {}
    power = (summary or {}).get("power")
    if power is None and (extras.get("norm_power_w") is not None or a.avg_power_w):
        # no per-second data: Garmin's summary only
        garmin = extras.get("intensity_factor") is not None or extras.get("tss") is not None
        power = {
            "avg_power_w": a.avg_power_w,
            "max_power_w": extras.get("max_power_w"),
            "np_w": extras.get("norm_power_w"),
            "intensity_factor": extras.get("intensity_factor"),
            "tss": extras.get("tss"),
            "if_tss_source": "garmin" if garmin else None,
            "ftp_w": None,
        }
    bpm = lang.t("unit_bpm")
    rpm = totals.get("cadence_rpm") or extras.get("avg_cadence_rpm")
    spm = totals.get("cadence_spm") or a.avg_cadence_spm
    stats: list[dict[str, Any] | None] = []
    if power:
        stats += [
            _stat(lang.t("avg_power"), _num(lang, power.get("avg_power_w")), "W"),
            _stat(lang.t("norm_power"), _num(lang, power.get("np_w")), "W"),
            _stat(lang.t("intensity_factor"), _num(lang, power.get("intensity_factor"), 2)),
            _stat(lang.t("tss"), _num(lang, power.get("tss"))),
            _stat(lang.t("max_power"), _num(lang, power.get("max_power_w")), "W"),
        ]
    if sport in DISTANCE_SPORTS or rpm:
        if rpm and sport != sports.WALK:
            stats.append(_stat(lang.t("cadence"), _num(lang, rpm), lang.t("unit_rpm")))
        elif spm:
            stats.append(_stat(lang.t("cadence"), _num(lang, spm), "spm"))
    stats += [
        _stat(lang.t("avg_hr"), _num(lang, a.avg_hr), bpm)
        if sport in DISTANCE_SPORTS and a.distance_m
        else None,
        _stat(lang.t("max_hr"), _num(lang, a.max_hr), bpm),
    ]
    if sport in ASCENT_SPORTS and a.elev_gain_m:
        stats.append(_stat(lang.t("ascent"), _num(lang, a.elev_gain_m), "m"))
    vertical = (summary or {}).get("vertical") or {}
    if vertical.get("ascent_m_per_h"):
        stats.append(_stat(lang.t("climb_rate"), _num(lang, vertical["ascent_m_per_h"]), "m/h"))
    max_speed = extras.get("max_speed_mps")
    if sports.display_metric(sport) == sports.SPEED_KMH and max_speed:
        stats.append(_stat(lang.t("max_speed"), lang.num(max_speed * 3.6, 1), "km/h"))
    stats += [
        _stat(lang.t("sets"), _num(lang, extra.get("total_sets"))),
        _stat(lang.t("reps_total"), _num(lang, extra.get("total_reps"))),
        _stat(lang.t("calories"), _num(lang, extra.get("calories")), "kcal")
        if sport not in DISTANCE_SPORTS
        else None,
        _stat(lang.t("training_load"), _num(lang, extra.get("training_load"))),
        _stat(lang.t("training_effect"), _num(lang, extra.get("aerobic_te"), 1)),
    ]
    note = None
    if power and power.get("np_w"):
        source = power.get("if_tss_source")
        if source == "garmin":
            note = lang.t("power_from_garmin")
        elif source == "ftp":
            note = lang.t("power_from_ftp", ftp=lang.int(power.get("ftp_w")))
        else:
            note = lang.t("power_no_ftp")
    return {"stats": [s for s in stats if s], "power_note": note}


# -- charts over the session --------------------------------------------------------------------


def _bins(df: pd.DataFrame, n: int, *, by_distance: bool) -> pd.DataFrame:
    """Means of ``n`` equal bins of distance (or of timer time): speed, power and cadence of
    the moving samples, smoothed over :data:`SMOOTH_S` seconds first."""
    from thresy.analysis.session_common import moving_mask

    axis = df["dist"] if by_distance else df["timer"]
    total = float(axis.iloc[-1])
    if total <= 0:
        return pd.DataFrame()
    bins = np.minimum((axis.to_numpy() / total * n).astype(int), n - 1)
    moving = pd.Series(moving_mask(df), index=df.index)

    def smooth(col: str, positive: bool = False) -> pd.Series:
        if col not in df or df[col].isna().all():
            return pd.Series(np.nan, index=df.index)
        values = df[col].where(moving)
        if positive:
            values = values.where(values > 0)
        return values.rolling(SMOOTH_S, center=True, min_periods=3).mean()

    cad = "cad_rpm" if "cad_rpm" in df and df["cad_rpm"].gt(0).any() else "cad"
    frame = pd.DataFrame(
        {
            "bin": bins,
            "dist": df["dist"],
            "timer": df["timer"],
            "alt": df.get("alt", np.nan),
            "hr": df.get("hr", np.nan),
            "speed": smooth("speed"),
            "power": smooth("power"),
            "cad": smooth(cad, positive=True),
        }
    )
    out = frame.groupby("bin").agg(
        dist=("dist", "max"),
        timer=("timer", "max"),
        alt=("alt", "mean"),
        hr=("hr", "mean"),
        speed=("speed", "mean"),
        power=("power", "mean"),
        cad=("cad", "mean"),
    )
    return out.reset_index(drop=True)


def _domain(values: list[float], min_span: float = 0.0) -> tuple[float, float] | None:
    """The middle 98 % of the values (as on the run page), widened around its middle to at
    least ``min_span``, so a steady effort does not fill the chart with noise."""
    finite = [v for v in values if v is not None and not math.isnan(v)]
    if not finite:
        return None
    lo, hi = float(np.percentile(finite, 1)), float(np.percentile(finite, 99))
    if hi - lo < min_span:
        mid = (lo + hi) / 2
        lo, hi = mid - min_span / 2, mid + min_span / 2
    return lo, hi


def _has(values: list[float]) -> bool:
    return sum(1 for v in values if v == v and v is not None) >= 2


def _charts(
    lang: Lang, a: Activity, sport: str, df: pd.DataFrame, summary: dict[str, Any]
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    by_distance = float(df["dist"].iloc[-1]) > 200 if "dist" in df and len(df) else False
    ds = _bins(df, 240, by_distance=by_distance)
    if ds.empty:
        return out
    if by_distance:
        x = ds["dist"].div(1000).tolist()
        x_fmt = None
        xs = [lang.num(v, 1) for v in x]
        x_label = "km"
    else:
        x = ds["timer"].div(60).tolist()
        x_fmt = lambda v: lang.hm_short(v * 60)  # noqa: E731
        xs = [lang.clock(v * 60) for v in x]
        x_label = lang.t("duration")
    metric = sports.display_metric(sport)
    bpm = lang.t("unit_bpm")
    series: list[dict[str, Any]] = []
    if metric == sports.SPEED_KMH:
        kmh = (ds["speed"] * 3.6).where(ds["speed"] > 0.5).tolist()
        series.append(
            {
                "key": "speed",
                "title": lang.t("profile_speed"),
                "unit": "km/h",
                "values": kmh,
                "fmt": lambda v: lang.num(v, 0),
                "read": lambda v: lang.num(v, 1),
                "domain": _domain(kmh, 10),
                "kind": "speed",
            }
        )
    elif metric in (sports.PACE_PER_KM, sports.PACE_PER_500M):
        metres, unit = (1000, "/km") if metric == sports.PACE_PER_KM else (500, "/500 m")
        pace = (metres / ds["speed"].where(ds["speed"] > 0.4)).tolist()
        series.append(
            {
                "key": "pace",
                "title": lang.t("profile_pace"),
                "unit": unit,
                "values": pace,
                "fmt": lang.pace,
                "read": lang.pace,
                "domain": _domain(pace),
                "kind": "pace",
                "invert": True,
            }
        )
    power = ds["power"].tolist()
    if _has(power):
        series.append(
            {
                "key": "power",
                "title": lang.t("profile_power"),
                "unit": "W",
                "values": power,
                "fmt": lambda v: lang.int(v),
                "read": lambda v: lang.int(v),
                "domain": _domain(power, 60),
                "kind": "power",
            }
        )
    cad = ds["cad"].tolist()
    if _has(cad) and sport != sports.WALK:
        unit = lang.t("unit_rpm") if sport in ("ride", "row", "paddle", "swim") else "spm"
        series.append(
            {
                "key": "cad",
                "title": lang.t("profile_cadence"),
                "unit": unit,
                "values": cad,
                "fmt": lambda v: lang.int(v),
                "read": lambda v: lang.int(v),
                "domain": _domain(cad, 30),
                "kind": "cad",
            }
        )
    hr = ds["hr"].tolist()
    if _has(hr):
        series.append(
            {
                "key": "hr",
                "title": lang.t("profile_hr"),
                "unit": bpm,
                "values": hr,
                "fmt": lambda v: lang.int(v),
                "read": lambda v: lang.int(v),
                "domain": _domain(hr, 20),
                "kind": "hr",
            }
        )
    alt = ds["alt"].tolist()
    if _has(alt):
        series.append(
            {
                "key": "alt",
                "title": lang.t("profile_alt"),
                "unit": "m",
                "values": alt,
                "fmt": lambda v: lang.int(v),
                "read": lambda v: lang.int(v),
                "domain": None,
                "kind": "alt",
                "area": True,
            }
        )
    chart_id = f"activity-{a.id}"
    out["profiles"] = [
        {
            "title": s["title"],
            "unit": s["unit"],
            "chart": charts.pair(
                charts.profile,
                PHONE_W,
                FULL_W,
                x_km=x,
                values=s["values"],
                lang=lang,
                kind=s["kind"],
                label=s["title"],
                fmt=s["fmt"],
                invert=s.get("invert", False),
                area=s.get("area", False),
                domain=s["domain"],
                chart_id=chart_id,
                h=104 if s["kind"] == "alt" else 112,
                x_fmt=x_fmt,
            ),
        }
        for s in series
    ]
    out["profile_data"] = {
        "x": [round(v, 3) for v in x],
        "xs": xs,
        "x_label": x_label,
        "keys": [s["key"] for s in series],
        **{
            s["key"]: [s["read"](v) if v == v and v is not None else "–" for v in s["values"]]
            for s in series
        },
        "labels": [s["title"] for s in series],
        "units": [s["unit"] for s in series],
        "hint": lang.t("profile_hint") if by_distance else lang.t("profile_hint_time"),
    }
    out["profile_title"] = lang.t("profile_activity")
    track = _track(lang, a, df, sport)
    if track is not None:
        out["track"] = track
    out.update(_splits(lang, sport, summary))
    out["climbs"] = [
        {
            "km": f"{lang.num(c['start_km'], 1)}–{lang.num(c['end_km'], 1)}",
            "gain": f"+{lang.int(c['gain_m'])} m",
            "grade": f"{lang.num(c['grade_pct'], 1)} %",
            "time": lang.clock(c["time_s"]),
            "hr": lang.int(c["avg_hr"]) if c.get("avg_hr") else "–",
        }
        for c in summary.get("climbs") or []
    ]
    return out


def _track(lang: Lang, a: Activity, df: pd.DataFrame, sport: str) -> Any:
    """The route's shape with distance marks, as on the run page (every 5 or 10 km on a
    ride)."""
    if "lat" not in df or df["lat"].notna().sum() <= 10:
        return None
    total = a.distance_m or 0
    if sport == sports.RIDE:
        step = 5 if total <= 60_000 else 10
    else:
        step = 1 if total <= 12_000 else 2 if total <= 26_000 else 5
    marks = []
    dist = df["dist"].to_numpy()
    for km in range(step, int(total / 1000) + 1, step):
        if total - km * 1000 < 400 * (5 if sport == sports.RIDE else 1):
            continue  # it would sit on the finish
        i = int(np.searchsorted(dist, km * 1000))
        if i < len(df) and not math.isnan(df["lat"].iloc[i]):
            marks.append((float(df["lat"].iloc[i]), float(df["lon"].iloc[i]), km))
    sub = df[["lat", "lon"]].dropna().iloc[:: max(1, len(df) // 900)]
    return charts.pair(
        charts.track,
        320,
        380,
        lat=sub["lat"].tolist(),
        lon=sub["lon"].tolist(),
        lang=lang,
        h=300,
        km_marks=marks,
    )


def _splits(lang: Lang, sport: str, summary: dict[str, Any]) -> dict[str, Any]:
    splits = summary.get("splits") or []
    if len(splits) < 2:
        return {}
    has_power = any(s.get("power_w") for s in splits)
    cad_key = "cadence_rpm" if any(s.get("cadence_rpm") for s in splits) else "cadence_spm"
    has_cad = sport != sports.WALK and any(s.get(cad_key) for s in splits)
    has_ascent = any((s.get("ascent_m") or 0) >= 1 for s in splits)
    metric = sports.display_metric(sport)
    full = max(s["dist_m"] for s in splits)
    rows = []
    for s in splits:
        partial = s["dist_m"] < full * 0.99
        shown = lang.speed(s["dist_m"] / s["time_s"] if s["time_s"] else None, sport)
        rows.append(
            {
                "n": lang.num(s["end_m"] / 1000, 1 if partial else 0),
                "speed": shown[0] if shown else "–",
                "power": lang.int(s["power_w"]) if s.get("power_w") else "–",
                "cad": lang.int(s[cad_key]) if s.get(cad_key) else "–",
                "hr": lang.int(s["avg_hr"]) if s.get("avg_hr") else "–",
                "ascent": f"+{lang.int(s['ascent_m'])}" if s.get("ascent_m") is not None else "–",
                "partial": partial,
            }
        )
    speed_head = lang.t("speed") + " km/h" if metric == sports.SPEED_KMH else lang.t("col_pace")
    return {
        "splits": rows,
        "split_cols": {
            "power": has_power,
            "cad": has_cad,
            "ascent": has_ascent,
            "speed": speed_head,
        },
    }


# -- swims --------------------------------------------------------------------------------------


def _swim(source: Source, lang: Lang, a: Activity, extras: dict[str, Any]) -> dict[str, Any]:
    """A pool swim: the summary, its sets (lengths of one stroke between rests) and every
    length; pace per 100 m over the active lengths."""
    result = source.swim(a, extras)["swim"]
    lengths = source.lengths(a.id)
    pool = result.get("pool_length_m")
    bpm = lang.t("unit_bpm")
    moving = result.get("moving_s") or result.get("time_s")
    pace = result.get("pace_s_per_100m")
    hero = [
        {"label": lang.t("distance"), "value": lang.int(result.get("distance_m")), "unit": "m"},
        {"label": lang.t("moving_time"), "value": lang.clock(moving), "unit": ""},
        {
            "label": lang.t("pace"),
            "value": lang.pace(pace) if pace else "–",
            "unit": "/100 m",
        },
    ]
    counts = result["lengths"]
    stats = [
        _stat(lang.t("pool"), _num(lang, pool), "m"),
        _stat(lang.t("lengths"), _num(lang, counts.get("active"))),
        _stat(lang.t("rests"), lang.clock(counts["rest_s"]) if counts.get("rest_s") else None),
        _stat(lang.t("strokes_per_length"), _num(lang, result.get("avg_strokes_per_length"), 1)),
        _stat(lang.t("swolf"), _num(lang, result.get("avg_swolf"))),
        _stat(lang.t("stroke_rate"), _num(lang, result.get("avg_stroke_rate")), "/min"),
        _stat(lang.t("avg_hr"), _num(lang, result.get("avg_hr")), bpm),
        _stat(lang.t("max_hr"), _num(lang, result.get("max_hr")), bpm),
    ]
    strokes = [
        f"{_stroke(lang, k)} {lang.int(n)}" for k, n in (counts.get("by_stroke") or {}).items()
    ]
    return {
        "hero": hero,
        "stats": [s for s in stats if s],
        "strokes": " · ".join(strokes),
        "sets": _sets(lang, lengths, pool),
        "lengths": [_length(lang, x, pool) for x in lengths] if pool else [],
        "lengths_sub": lang.t("lengths_sub", n=counts.get("active") or 0, pool=lang.int(pool))
        if pool
        else "",
    }


def _stroke(lang: Lang, stroke: str | None) -> str:
    key = f"stroke_{stroke or 'unknown'}"
    return lang.t(key) if key in _STROKES else (stroke or "–")


_STROKES = frozenset(
    f"stroke_{s}"
    for s in (
        "freestyle", "backstroke", "breaststroke", "butterfly", "drill", "mixed", "im", "unknown",
    )
)  # fmt: skip


def _length(lang: Lang, x: dict[str, Any], pool: float) -> dict[str, Any]:
    rest = x["length_type"] != "active"
    duration = x.get("duration_s")
    return {
        "n": x["length_no"],
        "rest": rest,
        "stroke": lang.t("rest") if rest else _stroke(lang, x.get("stroke")),
        "time": lang.clock(duration),
        "pace": "" if rest or not duration else lang.pace(duration / pool * 100),
        "strokes": lang.int(x["strokes"]) if x.get("strokes") else "",
    }


def _sets(lang: Lang, lengths: list[dict[str, Any]], pool: float | None) -> list[dict[str, Any]]:
    """Consecutive active lengths of one stroke, and the rests between them."""
    if not pool:
        return []
    out: list[dict[str, Any]] = []
    group: list[dict[str, Any]] = []

    def close() -> None:
        if not group:
            return
        time_s = sum(float(x["duration_s"] or 0) for x in group)
        counted = [x for x in group if x.get("strokes")]
        strokes = sum(int(x["strokes"]) for x in counted)
        swolf = (
            sum(float(x["duration_s"]) + int(x["strokes"]) for x in counted) / len(counted)
            if counted
            else None
        )
        out.append(
            {
                "rest": False,
                "what": f"{len(group)} × {lang.int(pool)} m",
                "stroke": _stroke(lang, group[0].get("stroke")),
                "time": lang.clock(time_s),
                "pace": lang.pace(time_s / (len(group) * pool) * 100) if time_s else "–",
                "strokes": lang.num(strokes / len(counted), 1) if counted else "–",
                "swolf": lang.int(swolf) if swolf else "–",
            }
        )
        group.clear()

    for x in lengths:
        if x["length_type"] != "active":
            close()
            out.append({"rest": True, "what": lang.t("rest"), "time": lang.clock(x["duration_s"])})
            continue
        if group and group[-1].get("stroke") != x.get("stroke"):
            close()
        group.append(x)
    close()
    return out


# -- gear ---------------------------------------------------------------------------------------


def gear_page(source: Source, lang: Lang) -> dict[str, Any]:
    """Shoes and bikes as Garmin Connect keeps them: distance (against the planned maximum),
    activities, first use; retired gear last and marked."""
    found = source.gear()

    def item(g: dict[str, Any]) -> dict[str, Any]:
        km = g.get("total_distance_km")
        max_km = g.get("max_distance_km")
        model = " ".join(x for x in (g.get("brand"), g.get("model")) if x)
        return {
            "name": g.get("name") or model or "–",
            "model": model if g.get("name") else "",
            "km": lang.km((km or 0) * 1000, 0),
            "of_max": lang.t("gear_of_max", km=lang.int(max_km)) if max_km else "",
            "meter": Markup(pages._meter(km or 0, max_km, 180)) if max_km else None,
            "over": bool(max_km and km and km >= max_km and not g.get("retired")),
            "uses": lang.tn("n_activities", int(g["total_activities"]))
            if g.get("total_activities") is not None
            else "",
            "since": lang.t("gear_since", date=lang.date_full(g["first_use_date"]))
            if g.get("first_use_date")
            else "",
            "retired": g.get("retired", False),
        }

    groups = [
        {"key": key, "title": lang.t(key), "entries": [item(g) for g in found.get(key, [])]}
        for key in ("shoes", "bikes")
    ]
    return {
        "page": "gear",
        "groups": groups,
        "any": any(g["entries"] for g in groups),
        **shell(source, lang),
    }
