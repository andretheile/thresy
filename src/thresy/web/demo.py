"""A synthetic athlete for ``coach web demo`` and ``coach web run --demo``.

Everything here is invented and generated from a fixed seed: two and a bit years of runs
building towards a half marathon, nights of sleep with stages, HRV and resting heart rate, a
training plan, two races, two segments with their efforts, a morning briefing and the state of
the sync. The place is made up (coordinates near 10 N, 20 E are only used to draw shapes; no
map is ever shown) and so is every number.

"Today" is fixed (:data:`DEMO_NOW`), so the pages and their screenshots are the same on every
run. :class:`DemoSource` answers the dashboard's questions in the shapes of the library
functions that :class:`thresy.web.source.DbSource` calls; ``tests/web/test_demo_parity.py``
loads :func:`build` into a database and checks that both sources agree.

Scenarios: ``full`` (the default), ``new`` (an athlete who just connected Garmin: three runs,
last night not synced yet, no plan, races or segments) for the empty states, and ``trouble``
(``full`` with an expired Garmin login, so last night never arrived, and failing backups) for
the notices.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache, reduce
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from thresy.analysis.adherence import default_sport
from thresy.analysis.data import Activity, ascent_descent, prepare, smooth_altitude
from thresy.analysis.segments import SegmentDef
from thresy.tools.manual import session_dict

DEMO_NOW = datetime(2030, 4, 18, 7, 46, tzinfo=UTC)
"""A Thursday morning: the plan of the week is half done, last night has synced."""
DEMO_TODAY = DEMO_NOW.date()
DEMO_ZONE = ZoneInfo("UTC")
SEED = 20300418
HISTORY_START = date(2028, 1, 3)
NIGHTS_FROM = date(2029, 10, 1)
RECORDS_DAYS = 70
"""Runs of the last this many days have per-second data (older ones are summaries only, as
after an import of old history)."""
LAT0, LON0 = 10.0, 20.0
M_PER_DEG = 111_320.0
SCENARIOS = ("full", "new", "trouble")

NAMES = {
    "en": {
        "easy": "Easy run",
        "easy_strides": "Easy run with strides",
        "recovery": "Recovery jog",
        "threshold": "Threshold 3 × 10 min",
        "intervals": "Intervals 6 × 800 m",
        "long": "Long run",
        "long_fast": "Long run, fast finish",
        "tempo": "Tempo run",
        "rest": "Rest",
        "cycling": "Evening ride",
        "strength": "Strength",
        "ride_indoor": "Trainer: 3 × 10 min sweet spot",
        "ride_outdoor": "Weekend ride",
        "swim": "Pool swim",
        "hike": "Hike over the hills",
        "race_10k": "Spring 10K",
        "race_half": "Riverside Half Marathon",
        "seg_quarry": "Quarry Hill",
        "seg_ridge": "Ridge Road",
        "first_run": "First run with the new watch",
    },
    "de": {
        "easy": "Lockerer Lauf",
        "easy_strides": "Locker mit Steigerungen",
        "recovery": "Regenerationslauf",
        "threshold": "Schwelle 3 × 10 min",
        "intervals": "Intervalle 6 × 800 m",
        "long": "Langer Lauf",
        "long_fast": "Langer Lauf mit Endbeschleunigung",
        "tempo": "Tempolauf",
        "rest": "Ruhetag",
        "cycling": "Abendrunde Rad",
        "strength": "Kraft",
        "ride_indoor": "Rolle: 3 × 10 min Sweet Spot",
        "ride_outdoor": "Wochenendrunde Rad",
        "swim": "Schwimmen im Hallenbad",
        "hike": "Wanderung über die Hügel",
        "race_10k": "Frühlings-10-km",
        "race_half": "Halbmarathon am Fluss",
        "seg_quarry": "Steinbruch-Anstieg",
        "seg_ridge": "Kammweg",
        "first_run": "Erster Lauf mit der neuen Uhr",
    },
}

PLAN_TEXT = {
    "en": {
        "easy": ("Conversational pace; keep the heart rate low.", "<145"),
        "easy_strides": ("Easy, then 6 × 20 s strides with a full walk back.", "<145"),
        "recovery": ("Very easy, as short as feels right.", "<135"),
        "threshold": ("2 km warm-up, 3 × 10 min at threshold, 2 min jog between.", None),
        "intervals": ("2.5 km warm-up, 6 × 800 m, 2 min jog between.", None),
        "long": ("Steady and relaxed; eat something after 75 minutes.", "<150"),
        "long_fast": ("Steady, the last 5 km at half-marathon pace.", None),
        "tempo": ("2 km warm-up, 5 km at tempo pace, easy home.", None),
        "rest": ("Rest or an easy walk.", None),
    },
    "de": {
        "easy": ("Gesprächstempo, Puls niedrig halten.", "<145"),
        "easy_strides": ("Locker, danach 6 × 20 s Steigerungen, gehend zurück.", "<145"),
        "recovery": ("Sehr locker, so kurz wie es sich richtig anfühlt.", "<135"),
        "threshold": ("2 km einlaufen, 3 × 10 min an der Schwelle, 2 min Trabpause.", None),
        "intervals": ("2,5 km einlaufen, 6 × 800 m, 2 min Trabpause.", None),
        "long": ("Ruhig und gleichmäßig; nach 75 Minuten etwas essen.", "<150"),
        "long_fast": ("Gleichmäßig, die letzten 5 km im Halbmarathontempo.", None),
        "tempo": ("2 km einlaufen, 5 km im Tempo, locker nach Hause.", None),
        "rest": ("Pause oder ein lockerer Spaziergang.", None),
    },
}

PLAN_KIND = {
    "easy": "easy",
    "easy_strides": "strides",
    "recovery": "recovery",
    "threshold": "threshold",
    "intervals": "intervals",
    "long": "long",
    "long_fast": "long",
    "tempo": "tempo",
    "race": "race",
    "rest": "rest",
}


# -- the terrain and the routes --------------------------------------------------------------------


def terrain(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Altitude in metres at (x, y) metres east and north of home."""
    hill = 74 * np.exp(-((x - 1900) ** 2 + (y - 1300) ** 2) / (2 * 750.0**2))
    ridge = 38 * np.exp(-((x + 2600) ** 2) / (2 * 1500.0**2)) * (1 + 0.3 * np.sin(y / 900))
    rolling = 9 * np.sin(x / 650) * np.cos(y / 820) + 5 * np.sin((x + y) / 380)
    return 212 + hill + ridge + rolling


@dataclass(frozen=True)
class Template:
    """A closed loop through home: r(θ) = 1 + Σ a·cos(kθ + φ), scaled to the run's length."""

    harmonics: tuple[tuple[int, float, float], ...]
    rotation: float
    aspect: float = 1.0


TEMPLATES = {
    "river": Template(((2, 0.22, 0.3), (3, 0.08, 1.1), (5, 0.03, 2.0)), 0.2, 1.6),
    "hills": Template(((2, 0.12, 1.4), (3, 0.14, 0.2), (4, 0.05, 2.6)), 0.75, 1.1),
    "ridge": Template(((2, 0.30, 2.2), (3, 0.06, 0.9), (6, 0.03, 0.4)), 2.6, 1.4),
    "park": Template(((2, 0.05, 0.0), (4, 0.04, 1.0)), 1.3, 1.25),
    "town": Template(((2, 0.16, 0.8), (3, 0.10, 2.4), (5, 0.04, 1.7)), 4.0, 1.0),
}


def route_xy(template: Template, length_m: float, n: int = 1500) -> tuple[np.ndarray, np.ndarray]:
    """Points of a loop of about ``length_m`` metres starting and ending at home."""
    theta = np.linspace(0, 2 * np.pi, n)
    r = np.ones_like(theta)
    for k, a, phi in template.harmonics:
        r += a * np.cos(k * theta + phi)
    x = r * np.cos(theta) * template.aspect
    y = r * np.sin(theta)
    c, s = math.cos(template.rotation), math.sin(template.rotation)
    x, y = x * c - y * s, x * s + y * c
    x, y = x - x[0], y - y[0]  # through home
    perimeter = float(np.hypot(np.diff(x), np.diff(y)).sum())
    scale = length_m / perimeter
    return x * scale, y * scale


PARK_LAP_M = 1500.0
"""The interval sessions run laps of a small loop in the park, so the track crosses itself."""


def route_points(template: str, length_m: float) -> tuple[np.ndarray, np.ndarray]:
    """Points of a run's route: laps of the park loop, out and back along the valley road,
    or one loop of a template scaled to the distance."""
    if template == "park":
        lap_x, lap_y = route_xy(TEMPLATES["park"], PARK_LAP_M, n=600)
        laps = max(1, math.ceil(length_m / PARK_LAP_M))
        # a lap ends where it starts: drop the repeated point so the distance keeps growing
        x = np.r_[np.tile(lap_x[:-1], laps), lap_x[-1]]
        y = np.r_[np.tile(lap_y[:-1], laps), lap_y[-1]]
        return x, y
    if template == "outback":
        half = length_m / 2
        s = np.linspace(0, half, 800)
        x = s * 0.92
        y = 140 * np.sin(s / 650) + 60 * np.sin(s / 230)
        seg = np.hypot(np.diff(x), np.diff(y)).sum()
        x, y = x * half / seg, y * half / seg
        # back along the same road, on its other side
        return np.r_[x, x[::-1]], np.r_[y, y[::-1] - 4]
    return route_xy(TEMPLATES[template], length_m)


# -- sessions --------------------------------------------------------------------------------------


@dataclass
class RunSpec:
    """How one synthetic run goes; enough to regenerate its records."""

    id: int
    start_utc: datetime
    kind: str
    distance_m: float
    template: str
    fitness: float
    """1.0 today; slower paces further back."""
    seed: int
    stop_at_m: float | None = None


@dataclass
class SessionSpec:
    """How one synthetic session of another sport goes (a ride, a swim, a hike or strength
    work); enough to regenerate its records or lengths."""

    id: int
    start_utc: datetime
    kind: str
    """``ride_indoor``, ``ride_outdoor``, ``swim``, ``hike`` or ``strength``."""
    minutes: float
    seed: int
    distance_m: float = 0.0
    template: str = "ridge"


def paces(fitness: float) -> dict[str, float]:
    """Target speeds in m/s for one fitness level (1.0 = now)."""

    def speed(pace_s: float) -> float:
        return 1000.0 / (pace_s * fitness)

    return {
        "easy": speed(332),
        "recovery": speed(360),
        "long": speed(338),
        "tempo": speed(262),
        "threshold": speed(248),
        "interval": speed(229),
        "hm": speed(277),
        "race10": speed(259),
        "jog": speed(410),
        "stride": speed(205),
    }


def _phases(spec: RunSpec) -> list[tuple[str, str, float, float]]:
    """(intensity, unit, amount, speed): the session as steps; unit ``m`` or ``s``."""
    v = paces(spec.fitness)
    d = spec.distance_m
    k = spec.kind
    if k == "threshold":
        reps = []
        for i in range(3):
            reps.append(("active", "s", 600.0, v["threshold"]))
            if i < 2:
                reps.append(("recovery", "s", 120.0, v["jog"]))
        return [("warmup", "m", 2000.0, v["easy"]), *reps, ("cooldown", "m", 1e9, v["easy"])]
    if k == "intervals":
        reps = []
        for i in range(6):
            reps.append(("active", "m", 800.0, v["interval"]))
            if i < 5:
                reps.append(("recovery", "s", 120.0, v["jog"]))
        return [("warmup", "m", 2500.0, v["easy"]), *reps, ("cooldown", "m", 1e9, v["easy"])]
    if k == "tempo":
        return [
            ("warmup", "m", 2000.0, v["easy"]),
            ("active", "m", 5000.0, v["tempo"]),
            ("cooldown", "m", 1e9, v["easy"]),
        ]
    if k == "easy_strides":
        strides = []
        for _ in range(6):
            strides += [("active", "s", 20.0, v["stride"]), ("recovery", "s", 45.0, 1.2)]
        return [("warmup", "m", d - 900.0, v["easy"]), *strides, ("cooldown", "m", 1e9, v["jog"])]
    if k == "long_fast":
        return [("active", "m", d - 5000.0, v["long"]), ("active", "m", 1e9, v["hm"])]
    if k == "race":
        speed = v["race10"] if d < 15000 else v["hm"]
        return [("active", "m", 1e9, speed)]
    if k == "recovery":
        return [("active", "m", 1e9, v["recovery"])]
    if k == "long":
        return [("active", "m", 1e9, v["long"])]
    return [("active", "m", 1e9, v["easy"])]


def simulate(spec: RunSpec) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """Per-second records (the columns of ``activity_records``) and laps of one run."""
    rng = np.random.default_rng(spec.seed)
    x_r, y_r = route_points(spec.template, spec.distance_m)
    seg = np.hypot(np.diff(x_r), np.diff(y_r))
    cum = np.r_[0.0, np.cumsum(seg)]
    alt_r = terrain(x_r, y_r)
    grade_r = np.gradient(alt_r, cum, edge_order=1)
    grade_r = np.convolve(grade_r, np.ones(9) / 9, mode="same")

    phases = _phases(spec)
    total = spec.distance_m
    grade_at = np.interp(np.arange(0, int(total) + 2, dtype=float), cum, grade_r).tolist()
    n_max = int(total / 0.6) + 600
    form = float(rng.normal(0, 3.0))  # how the heart rate runs on the day
    speed_noise = rng.normal(0, 0.035, n_max).tolist()
    hr_noise = rng.normal(0, 0.6, n_max).tolist()
    dist = 0.0
    hr = 96.0
    noise = 0.0
    rows_t, rows_d, rows_v, rows_hr = [], [], [], []
    laps: list[dict[str, Any]] = []
    t = 0
    stop_left = 0
    stopped = False
    for step_no, (intensity, unit, amount, target) in enumerate(phases, start=1):
        lap_start_t, lap_start_d = t, dist
        used = 0.0
        while dist < total and used < amount and t < n_max:
            g = grade_at[int(dist)]
            factor = 1 - 2.6 * g if g > 0 else 1 - 0.9 * g
            noise = 0.92 * noise + speed_noise[t]
            speed = max(0.6, target * min(1.08, factor) * (1 + noise))
            if spec.stop_at_m is not None and not stopped and dist >= spec.stop_at_m:
                stopped, stop_left = True, 34
            if stop_left > 0:
                speed = 0.0
                stop_left -= 1
            dist = min(total, dist + speed)
            # heart rate follows effort with a lag, and creeps up over long runs
            effort = 136 + form + 27 * (speed - 3.0) + 260 * max(g, -0.03)
            steady = (effort if speed > 0 else 118) + 0.045 * max(0, t - 1800) / 60
            tau = 22.0 if steady > hr else 38.0
            hr += (steady - hr) / tau + hr_noise[t]
            rows_t.append(t)
            rows_d.append(dist)
            rows_v.append(speed)
            rows_hr.append(hr)
            used += speed if unit == "m" else 1.0
            t += 1
        if t > lap_start_t:
            laps.append(
                {
                    "lap_no": len(laps) + 1,
                    "t0": lap_start_t,
                    "t1": t,
                    "d0": lap_start_d,
                    "d1": dist,
                    "intensity": intensity,
                    "wkt_step": step_no if len(phases) > 2 else None,
                }
            )
        if dist >= total:
            break

    t_arr = np.asarray(rows_t, dtype=float)
    d_arr = np.asarray(rows_d)
    x = np.interp(d_arr, cum, x_r) + rng.normal(0, 1.6, len(d_arr))
    y = np.interp(d_arr, cum, y_r) + rng.normal(0, 1.6, len(d_arr))
    alt = terrain(x, y) + np.cumsum(rng.normal(0, 0.03, len(d_arr)))
    hr_arr = np.clip(np.round(np.asarray(rows_hr)), 60, 205)
    speed_arr = np.asarray(rows_v)
    cad = np.where(
        speed_arr > 0.5, 158 + 8.5 * (speed_arr - 3.0) + rng.normal(0, 1.8, len(d_arr)), 0
    )
    ts = [spec.start_utc + timedelta(seconds=float(s)) for s in t_arr]
    df = pd.DataFrame(
        {
            "ts": ts,
            "elapsed_s": t_arr,
            "lat": np.round(LAT0 + y / M_PER_DEG, 7),
            "lon": np.round(LON0 + x / (M_PER_DEG * math.cos(math.radians(LAT0))), 7),
            "alt_m": np.round(alt, 1),
            "dist_m": np.round(d_arr, 1),
            "speed_mps": np.round(speed_arr, 3),
            "hr": hr_arr.astype(int),
            "cadence_spm": np.round(cad, 0),
            "power_w": None,
            "resp_rate": None,
            "temp_c": np.round(9.5 + 2.5 * t_arr / max(t_arr[-1], 1), 1),
        }
    )
    if spec.kind in ("easy", "long", "recovery", "race", "long_fast"):
        laps = _auto_laps(t_arr, d_arr)
    lap_rows = []
    for lap in laps:
        i0 = int(lap["t0"])
        i1 = min(int(lap["t1"]), len(df)) - 1
        duration = float(t_arr[i1] - t_arr[i0]) + 1
        dist_m = float(d_arr[i1] - (d_arr[i0 - 1] if i0 > 0 else 0.0))
        hr_part = hr_arr[i0 : i1 + 1]
        lap_rows.append(
            {
                "lap_no": lap["lap_no"],
                "start_utc": spec.start_utc + timedelta(seconds=float(t_arr[i0])),
                "duration_s": duration,
                "elapsed_s": duration,
                "dist_m": round(dist_m, 1),
                "avg_speed_mps": round(dist_m / duration, 3) if duration else None,
                "max_speed_mps": round(float(speed_arr[i0 : i1 + 1].max()), 3),
                "avg_hr": round(float(hr_part.mean()), 1),
                "max_hr": float(hr_part.max()),
                "avg_cadence_spm": round(float(cad[i0 : i1 + 1].mean()), 1),
                "avg_power_w": None,
                "ascent_m": None,
                "descent_m": None,
                "avg_temp_c": None,
                "intensity": lap["intensity"],
                "trigger": "distance" if lap.get("wkt_step") is None else "workout",
                "wkt_step": lap.get("wkt_step"),
            }
        )
    return df, lap_rows


def _auto_laps(t: np.ndarray, d: np.ndarray) -> list[dict[str, Any]]:
    out = []
    edges = list(range(1000, int(d[-1]) + 1, 1000))
    start = 0
    for edge in [*edges, None]:
        end = len(d) if edge is None else int(np.searchsorted(d, edge)) + 1
        if end - start > 5:
            out.append(
                {
                    "lap_no": len(out) + 1,
                    "t0": start,
                    "t1": min(end, len(d)),
                    "intensity": "active",
                    "wkt_step": None,
                }
            )
        start = end
    return out


# -- the whole athlete ----------------------------------------------------------------------------


@dataclass
class DemoData:
    scenario: str
    lang: str
    now: datetime
    activities: list[dict[str, Any]] = field(default_factory=list)
    specs: dict[int, RunSpec] = field(default_factory=dict)
    wellness: dict[date, dict[str, Any]] = field(default_factory=dict)
    levels: dict[date, list[dict[str, Any]]] = field(default_factory=dict)
    workouts: list[dict[str, Any]] = field(default_factory=list)
    races: list[dict[str, Any]] = field(default_factory=list)
    segments: list[SegmentDef] = field(default_factory=list)
    efforts: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    messages: list[dict[str, Any]] = field(default_factory=list)
    state: dict[str, dict[str, Any]] = field(default_factory=dict)
    sessions: dict[int, SessionSpec] = field(default_factory=dict)
    lengths: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    gear: list[dict[str, Any]] = field(default_factory=list)
    manual: list[dict[str, Any]] = field(default_factory=list)

    @property
    def today(self) -> date:
        return self.now.date()


def _week_volume(monday: date, rng: random.Random) -> float:
    """Planned kilometres of a week: a slow build over two years, cutbacks every fourth week,
    a break in late summer 2029 and a block towards the half marathon in May 2030."""
    days = (monday - HISTORY_START).days
    base = 31 + 14 * min(days / 730, 1.0) + 14 * max(0.0, min((days - 770) / 70, 1.0))
    if date(2029, 8, 13) <= monday <= date(2029, 8, 26):
        return 0.0  # a calf niggle: two weeks off
    if date(2029, 8, 27) <= monday <= date(2029, 9, 9):
        base *= 0.55
    if (days // 7 + 1) % 4 == 3:
        base *= 0.72
    if monday == date(2030, 3, 11):  # the week of the 10K
        base *= 0.75
    return base * rng.uniform(0.9, 1.08)


def _fitness(day: date) -> float:
    """Pace factor (1.0 = today): about 6 % slower two years ago."""
    days = (DEMO_TODAY - day).days
    return (
        1.0
        + 0.06 * min(max(days, 0) / 830, 1.0)
        + (0.03 if date(2029, 8, 13) <= day <= date(2029, 9, 30) else 0.0)
    )


def _week_sessions(monday: date, volume: float, rng: random.Random) -> list[tuple[int, str, float]]:
    """(weekday, kind, km) of one week."""
    if volume <= 0:
        return []
    long_km = min(24.0, max(12.0, round(volume * 0.34)))
    quality = "threshold" if (monday.isocalendar().week % 2) else "intervals"
    if monday >= date(2030, 2, 18) and monday.isocalendar().week % 3 == 0:
        quality = "tempo"
    q_km = 11.0 if quality == "threshold" else 10.0 if quality == "intervals" else 10.5
    rest = max(volume - long_km - q_km, 14.0)
    weights = {2: 0.36, 3: 0.33, 5: 0.31} if volume < 62 else {2: 0.31, 3: 0.3, 4: 0.15, 5: 0.24}
    easy_days = list(weights)
    parts = [rest * weights[wd] * rng.uniform(0.9, 1.1) for wd in easy_days]
    sessions = [(1, quality, q_km)]
    for wd, km in zip(easy_days, parts, strict=True):
        kind = "easy_strides" if wd == 3 else ("recovery" if wd == 4 else "easy")
        sessions.append((wd, kind, max(5.0, round(km, 1))))
    long_kind = "long_fast" if monday >= date(2030, 3, 25) and monday.toordinal() % 2 else "long"
    sessions.append((6, long_kind, long_km))
    return sessions


TEMPLATE_FOR = {
    "threshold": "river",
    "intervals": "park",
    "tempo": "river",
    "easy": None,
    "easy_strides": "town",
    "recovery": "outback",
    "long": "ridge",
    "long_fast": "river",
    "race": "town",
}


def _activity_row(
    spec: RunSpec, name: str, *, summary: dict[str, Any] | None, rng: random.Random
) -> dict[str, Any]:
    start_local = spec.start_utc.replace(tzinfo=None)
    if summary is None:
        v = paces(spec.fitness)
        speed = {
            "threshold": v["easy"] * 1.12,
            "intervals": v["easy"] * 1.1,
            "tempo": v["easy"] * 1.13,
            "long": v["long"],
            "long_fast": v["long"] * 1.04,
            "race": v["race10"],
            "recovery": v["recovery"],
        }.get(spec.kind, v["easy"])
        moving = spec.distance_m / speed * rng.uniform(0.98, 1.03)
        hilly = {"hills": 16, "ridge": 13, "town": 9, "river": 5, "park": 4, "outback": 7}[
            spec.template
        ]
        avg_hr = {
            "threshold": 152, "intervals": 150, "tempo": 154, "long": 141, "long_fast": 146,
            "race": 171, "recovery": 128,
        }.get(spec.kind, 137) + rng.uniform(-3, 3)  # fmt: skip
        summary = {
            "distance_m": float(round(spec.distance_m)),
            "duration_s": float(round(moving + rng.uniform(5, 25))),
            "moving_s": float(round(moving)),
            "avg_hr": round(avg_hr),
            "max_hr": round(
                avg_hr + {"intervals": 22, "threshold": 17, "race": 13}.get(spec.kind, 11)
            ),
            "elev_gain_m": round(spec.distance_m / 1000 * hilly * rng.uniform(0.8, 1.2)),
            "avg_cadence_spm": round(160 + rng.uniform(-3, 5)),
        }
        summary["elev_loss_m"] = summary["elev_gain_m"]
    duration = summary["duration_s"]
    hard = spec.kind in ("threshold", "intervals", "tempo", "race", "long_fast")
    return {
        "id": spec.id,
        "start_utc": spec.start_utc,
        "start_local": start_local,
        "local_date": start_local.date(),
        "type": "running",
        "is_run": True,
        "name": name,
        **summary,
        "elapsed_s": round(duration + rng.uniform(10, 60), 1),
        "avg_power_w": None,
        "vo2max": round(49.0 / spec.fitness, 1),
        "aerobic_te": round(3.4 if hard else 2.6 + rng.uniform(-0.3, 0.4), 1),
        "anaerobic_te": round(2.1 if spec.kind == "intervals" else 0.6 + rng.uniform(0, 0.6), 1),
        "training_load": round(duration / 60 * (1.9 if hard else 1.2)),
        "calories": round(spec.distance_m / 1000 * 68),
        "location": None,
        "has_records": False,
        "source": "demo",
        "sport": "run",
    }


def _summary_from_records(df: pd.DataFrame) -> dict[str, Any]:
    p = prepare(
        df.rename(
            columns={"elapsed_s": "t", "dist_m": "dist", "speed_mps": "speed", "alt_m": "alt"}
        )
    )
    timer = float(p["timer"].iloc[-1])
    standing = float(p["still_s"].sum())
    up, down = ascent_descent(smooth_altitude(p))
    moving_cad = df.loc[df["speed_mps"] > 1.0, "cadence_spm"]
    return {
        "distance_m": float(round(df["dist_m"].iloc[-1])),
        "duration_s": float(round(timer + 1)),
        "moving_s": float(round(timer + 1 - standing)),
        "avg_hr": round(float(df["hr"].mean())),
        "max_hr": float(df["hr"].max()),
        "elev_gain_m": round(up),
        "elev_loss_m": round(down),
        "avg_cadence_spm": round(float(moving_cad.mean())) if len(moving_cad) else None,
    }


def _start_time(day: date, kind: str, rng: random.Random) -> datetime:
    if kind in ("long", "long_fast"):
        clock = time(8, rng.randrange(10, 50))
    elif kind == "race":
        clock = time(9, 30)
    elif day.weekday() == 5:
        clock = time(9, rng.randrange(0, 50))
    else:
        clock = (
            time(6, rng.randrange(5, 55)) if rng.random() < 0.75 else time(18, rng.randrange(0, 50))
        )
    return datetime.combine(day, clock, tzinfo=UTC)


def _build_runs(
    data: DemoData, rng: random.Random
) -> list[tuple[date, str, float, int | None, str]]:
    """Fill ``data.activities`` and ``data.specs``; returns the schedule of the last weeks
    (day, kind, km, activity id or None, status) for the plan."""
    names = NAMES[data.lang]
    today = data.today
    next_id = 7_000_001
    schedule = []
    monday = HISTORY_START
    this_monday = today - timedelta(days=today.weekday())
    while monday <= this_monday + timedelta(days=7):
        volume = _week_volume(monday, rng)
        for wd, kind, km in _week_sessions(monday, volume, rng):
            day = monday + timedelta(days=wd)
            if monday == date(2030, 3, 11) and wd == 6:
                kind, km = "race", 10.0
            if monday == date(2030, 3, 11) and wd == 5:
                kind, km = "easy_strides", 6.0
            this_week = monday == this_monday
            if this_week and wd == 1:
                kind = "threshold"
            if this_week and wd == 6:
                kind = "long_fast"
            skipped = rng.random() < 0.06 and day < today and kind != "race" and not this_week
            if day > today or (day == today and data.now.hour < 17):
                schedule.append((day, kind, km, None, "planned"))
                continue
            if skipped:
                schedule.append((day, kind, km, None, "skipped"))
                continue
            template = TEMPLATE_FOR[kind] or rng.choice(["river", "hills", "town", "hills"])
            if kind in ("long", "long_fast") and rng.random() < 0.4:
                template = "hills"
            if template == "town" and day.weekday() == 5:
                template = "outback"  # Saturdays out and back along the valley road
            spec = RunSpec(
                id=next_id,
                start_utc=_start_time(day, kind, rng),
                kind=kind,
                distance_m=km * 1000 * rng.uniform(0.99, 1.03) if kind != "race" else 10_050.0,
                template=template,
                fitness=_fitness(day) * (0.975 if kind == "race" else 1.0),
                seed=SEED + next_id,
                stop_at_m=km * 1000 * 0.43 if rng.random() < 0.3 and kind != "race" else None,
            )
            next_id += 1
            with_records = (today - day).days < RECORDS_DAYS
            summary = None
            if with_records:
                df, _ = simulate(spec)
                summary = _summary_from_records(df)
            name = names["race_10k"] if kind == "race" else names[kind]
            row = _activity_row(spec, name, summary=summary, rng=rng)
            row["has_records"] = with_records
            data.activities.append(row)
            data.specs[spec.id] = spec
            schedule.append((day, kind, km, spec.id, "done"))
            if kind in ("easy", "easy_strides") and day.weekday() == 5 and rng.random() < 0.25:
                data.activities.append(_other_activity(next_id, day, names["cycling"], rng))
                next_id += 1
        monday += timedelta(days=7)
    data.activities.sort(key=lambda a: a["start_utc"])
    return schedule


def _other_activity(activity_id: int, day: date, name: str, rng: random.Random) -> dict[str, Any]:
    start = datetime.combine(day, time(16, rng.randrange(0, 59)), tzinfo=UTC)
    duration = rng.uniform(3000, 5400)
    return {
        "id": activity_id,
        "start_utc": start,
        "start_local": start.replace(tzinfo=None),
        "local_date": day,
        "type": "road_biking",
        "sport": "ride",
        "is_run": False,
        "name": name,
        "distance_m": float(round(duration * 7.1)),
        "duration_s": float(round(duration)),
        "moving_s": float(round(duration - 120)),
        "elapsed_s": round(duration + 300, 1),
        "avg_hr": 124.0,
        "max_hr": 151.0,
        "elev_gain_m": 240.0,
        "elev_loss_m": 238.0,
        "avg_cadence_spm": None,
        "avg_power_w": None,
        "vo2max": None,
        "aerobic_te": 2.4,
        "anaerobic_te": 0.3,
        "training_load": 60.0,
        "calories": 700.0,
        "location": None,
        "has_records": False,
        "source": "demo",
    }


# -- other sports ----------------------------------------------------------------------------------

SPORT_IDS = 7_200_001
"""Sessions of other sports count from here, so the runs keep their ids."""
SPORT_WEEKS = 12
"""Other sports in the last this many weeks: rides, swims, strength and one hike."""
DEMO_FTP_W = 250.0
"""The functional threshold power the demo's watch used for IF and TSS (not stored)."""
SPORT_TYPES = {
    "ride_indoor": ("indoor_cycling", "ride"),
    "ride_outdoor": ("road_biking", "ride"),
    "swim": ("lap_swimming", "swim"),
    "hike": ("hiking", "walk"),
    "strength": ("strength_training", "strength"),
}
SPORT_COLUMNS = (
    "sport", "avg_speed_mps", "max_speed_mps", "avg_gap_speed_mps", "avg_cadence_rpm",
    "max_power_w", "norm_power_w", "intensity_factor", "tss", "pool_length_m", "pool_length_unit",
    "active_lengths", "strokes", "avg_strokes_per_length", "avg_stroke_rate", "avg_swolf",
    "total_sets", "total_reps",
)  # fmt: skip
"""The sport columns of ``activities`` that the demo fills where they apply."""
POOL_M = 25.0


def _lag(
    target: np.ndarray, start: float, rng: np.random.Generator, up: float, down: float
) -> np.ndarray:
    """Heart rate that follows a target with a lag (faster up than down), with a little noise."""
    out = np.empty_like(target)
    hr = start
    noise = rng.normal(0, 0.5, len(target))
    for i, steady in enumerate(target):
        hr += (steady - hr) / (up if steady > hr else down) + noise[i]
        out[i] = hr
    return np.clip(np.round(out), 55, 200)


def _ride_power(n: int) -> np.ndarray:
    """Target watts of the trainer session: warm-up, 3 x 10 min at 94 % of FTP with 4 min easy
    between, steady to the end, cool-down."""
    target = np.full(n, 0.7 * DEMO_FTP_W)
    warm = min(600, n)
    target[:warm] = np.linspace(0.5, 0.76, warm) * DEMO_FTP_W
    for k in range(3):
        a = 600 + k * 840
        target[a : min(a + 600, n)] = 0.94 * DEMO_FTP_W
        target[min(a + 600, n) : min(a + 840, n)] = 0.6 * DEMO_FTP_W
    cool = max(0, n - 420)
    target[cool:] = np.linspace(0.66, 0.48, n - cool) * DEMO_FTP_W
    return target


def simulate_session(spec: SessionSpec) -> pd.DataFrame:
    """Per-second records (the columns of ``activity_records``) of a ride or a hike."""
    rng = np.random.default_rng(spec.seed)
    if spec.kind == "ride_indoor":
        n = int(spec.minutes * 60)
        t = np.arange(n, dtype=float)
        smooth = np.convolve(rng.normal(0, 7, n + 4), np.ones(5) / 5, mode="valid")[:n]
        power = np.clip(np.round(_ride_power(n) + smooth + rng.normal(0, 6, n)), 0, None)
        cadence = np.round(87 + (power - 175) * 0.04 + rng.normal(0, 1.8, n))
        speed = np.round(1.47 * np.cbrt(power), 3)  # the trainer's virtual speed
        hr = _lag(88 + 0.3 * power + 0.02 * t / 60, 82.0, rng, 18.0, 30.0)
        return pd.DataFrame(
            {
                "ts": [spec.start_utc + timedelta(seconds=float(s)) for s in t],
                "elapsed_s": t,
                "lat": None,
                "lon": None,
                "alt_m": None,
                "dist_m": np.round(np.cumsum(speed), 1),
                "speed_mps": speed,
                "hr": hr.astype(int),
                "cadence_spm": None,
                "power_w": power,
                "resp_rate": None,
                "temp_c": None,
                "cadence_rpm": cadence,
            }
        )
    ride = spec.kind == "ride_outdoor"
    relief = 1.0 if ride else 3.2  # the hike goes where the hills are steeper

    def height(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        return 212 + relief * (terrain(x, y) - 212)

    x_r, y_r = route_points(spec.template, spec.distance_m)
    cum = np.r_[0.0, np.cumsum(np.hypot(np.diff(x_r), np.diff(y_r)))]
    grade_r = np.convolve(
        np.gradient(height(x_r, y_r), cum, edge_order=1), np.ones(9) / 9, mode="same"
    )
    total = spec.distance_m
    grade_at = np.interp(np.arange(0, int(total) + 2, dtype=float), cum, grade_r).tolist()
    n_max = int(spec.minutes * 60 * 1.6) + 1200
    noise_at = rng.normal(0, 0.03, n_max).tolist()
    stop_at, stop_s = (total * 0.46, 40) if ride else (total * 0.55, 720)
    t_list, d_list, v_list, g_list = [], [], [], []
    dist, noise, stop_left, stopped, t = 0.0, 0.0, 0, False, 0
    while dist < total and t < n_max:
        g = grade_at[int(dist)]
        if ride:
            factor = 1 - 7.0 * g if g > 0 else min(1.75, 1 - 5.0 * g)
            base = 8.3
        else:
            factor = 1 - 4.0 * g if g > 0 else 1 + 1.2 * g
            base = 1.3
        noise = 0.95 * noise + noise_at[t]
        speed = max(0.45 if not ride else 2.0, base * factor * (1 + noise))
        if not stopped and dist >= stop_at:
            stopped, stop_left = True, stop_s
        if stop_left > 0:
            speed, stop_left = 0.0, stop_left - 1
        dist = min(total, dist + speed)
        t_list.append(t)
        d_list.append(dist)
        v_list.append(speed)
        g_list.append(g)
        t += 1
    t_arr = np.asarray(t_list, dtype=float)
    d_arr = np.asarray(d_list)
    v_arr = np.asarray(v_list)
    g_arr = np.asarray(g_list)
    x = np.interp(d_arr, cum, x_r) + rng.normal(0, 1.6, len(d_arr))
    y = np.interp(d_arr, cum, y_r) + rng.normal(0, 1.6, len(d_arr))
    alt = height(x, y) + np.cumsum(rng.normal(0, 0.03, len(d_arr)))
    moving = v_arr > 0
    if ride:
        effort = 112 + 4.0 * (v_arr - 8.3) + 520 * np.maximum(g_arr, 0)
        hr = _lag(np.where(moving, effort, 100.0), 90.0, rng, 20.0, 35.0)
        pedalling = moving & (g_arr > -0.025)
        cadence_rpm = np.where(pedalling, np.round(84 + rng.normal(0, 3, len(d_arr))), 0)
        cadence_spm = None
    else:
        effort = np.minimum(98 + 480 * np.maximum(g_arr, 0) + 12 * (v_arr - 1.3), 156)
        hr = _lag(np.where(moving, effort, 84.0), 80.0, rng, 25.0, 45.0)
        cadence_rpm = None
        cadence_spm = np.where(moving, np.round(104 + rng.normal(0, 3, len(d_arr))), 0)
    return pd.DataFrame(
        {
            "ts": [spec.start_utc + timedelta(seconds=float(s)) for s in t_arr],
            "elapsed_s": t_arr,
            "lat": np.round(LAT0 + y / M_PER_DEG, 7),
            "lon": np.round(LON0 + x / (M_PER_DEG * math.cos(math.radians(LAT0))), 7),
            "alt_m": np.round(alt, 1),
            "dist_m": np.round(d_arr, 1),
            "speed_mps": np.round(v_arr, 3),
            "hr": hr.astype(int),
            "cadence_spm": cadence_spm,
            "power_w": None,
            "resp_rate": None,
            "temp_c": np.round(14.0 + 4.0 * t_arr / max(t_arr[-1], 1), 1),
            "cadence_rpm": cadence_rpm,
        }
    )


SWIM_SETS = (
    # (stroke, lengths, then rest in seconds)
    ("freestyle", 4, 0), ("backstroke", 2, 0), ("breaststroke", 2, 30),
    ("freestyle", 4, 20), ("freestyle", 4, 20), ("freestyle", 4, 20), ("freestyle", 4, 30),
    ("drill", 4, 30),
    ("freestyle", 8, 30), ("freestyle", 8, 30),
    ("backstroke", 4, 25), ("freestyle", 4, 0), ("breaststroke", 2, 0),
)  # fmt: skip
SWIM_LENGTH_S = {"freestyle": 24.5, "backstroke": 29.0, "breaststroke": 31.5, "drill": 36.0}
SWIM_STROKES = {"freestyle": 18, "backstroke": 21, "breaststroke": 12, "drill": None}


def simulate_swim(spec: SessionSpec) -> list[dict[str, Any]]:
    """The pool lengths of one swim (the columns of ``activity_lengths``), rests included."""
    rng = np.random.default_rng(spec.seed)
    rows: list[dict[str, Any]] = []
    t = 0.0
    sets = list(SWIM_SETS)
    if spec.minutes > 45:
        sets[8:8] = [("freestyle", 8, 30), ("freestyle", 8, 30)]
    for stroke, count, rest in sets:
        for _ in range(count):
            duration = round(SWIM_LENGTH_S[stroke] * float(rng.uniform(0.95, 1.07)), 1)
            base = SWIM_STROKES[stroke]
            strokes = None if base is None else int(base + rng.integers(-1, 3))
            rows.append(
                {
                    "length_no": len(rows) + 1,
                    "start_utc": spec.start_utc + timedelta(seconds=t),
                    "duration_s": duration,
                    "elapsed_s": duration,
                    "length_type": "active",
                    "stroke": stroke,
                    "strokes": strokes,
                    "avg_speed_mps": round(POOL_M / duration, 3),
                    "avg_stroke_rate": round(strokes / duration * 60, 1) if strokes else None,
                }
            )
            t += duration
        if rest:
            duration = float(rest + int(rng.integers(0, 8)))
            rows.append(
                {
                    "length_no": len(rows) + 1,
                    "start_utc": spec.start_utc + timedelta(seconds=t),
                    "duration_s": duration,
                    "elapsed_s": duration,
                    "length_type": "idle",
                    "stroke": None,
                    "strokes": None,
                    "avg_speed_mps": 0.0,
                    "avg_stroke_rate": None,
                }
            )
            t += duration
    return rows


def _sport_row(spec: SessionSpec, name: str, rng: random.Random) -> dict[str, Any]:
    """The ``activities`` row of a session of another sport, its summary computed from the
    simulated records or lengths as Garmin would."""
    type_key, sport = SPORT_TYPES[spec.kind]
    start_local = spec.start_utc.replace(tzinfo=None)
    row: dict[str, Any] = {
        "id": spec.id,
        "start_utc": spec.start_utc,
        "start_local": start_local,
        "local_date": start_local.date(),
        "type": type_key,
        "sport": sport,
        "is_run": False,
        "name": name,
        "avg_cadence_spm": None,
        "avg_power_w": None,
        "vo2max": None,
        "location": None,
        "has_records": False,
        "source": "demo",
        **{c: None for c in SPORT_COLUMNS if c != "sport"},
    }
    if spec.kind == "swim":
        lengths = simulate_swim(spec)
        active = [x for x in lengths if x["length_type"] == "active"]
        moving = sum(x["duration_s"] for x in active)
        timer = sum(x["duration_s"] for x in lengths)
        counted = [x for x in active if x["strokes"]]
        strokes = sum(x["strokes"] for x in counted)
        row.update(
            distance_m=len(active) * POOL_M,
            duration_s=float(round(timer)),
            moving_s=float(round(moving)),
            elapsed_s=float(round(timer + 30)),
            avg_hr=float(round(rng.uniform(124, 132))),
            max_hr=float(round(rng.uniform(146, 154))),
            elev_gain_m=None,
            elev_loss_m=None,
            avg_speed_mps=round(len(active) * POOL_M / moving, 3),
            max_speed_mps=round(max(x["avg_speed_mps"] for x in active), 3),
            pool_length_m=POOL_M,
            pool_length_unit="meter",
            active_lengths=len(active),
            strokes=strokes,
            avg_strokes_per_length=round(strokes / len(counted), 1),
            avg_stroke_rate=round(strokes / sum(x["duration_s"] for x in counted) * 60, 1),
            avg_swolf=round(sum(x["duration_s"] + x["strokes"] for x in counted) / len(counted), 1),
            aerobic_te=2.6,
            anaerobic_te=0.4,
            training_load=float(round(moving / 60 * 1.3)),
            calories=float(round(len(active) * POOL_M / 100 * 38)),
        )
        return row
    if spec.kind == "strength":
        minutes = spec.minutes
        row.update(
            distance_m=None,
            duration_s=float(round(minutes * 60)),
            moving_s=None,
            elapsed_s=float(round(minutes * 60 + 90)),
            avg_hr=float(round(rng.uniform(102, 112))),
            max_hr=float(round(rng.uniform(136, 146))),
            elev_gain_m=None,
            elev_loss_m=None,
            total_sets=int(rng.randrange(12, 17)),
            total_reps=int(rng.randrange(110, 171)),
            aerobic_te=1.6,
            anaerobic_te=0.8,
            training_load=float(round(minutes * 0.6)),
            calories=float(round(minutes * 6.5)),
        )
        return row
    from thresy.analysis.effort import normalized_power

    df = simulate_session(spec)
    p = prepare(
        df.rename(
            columns={
                "elapsed_s": "t",
                "dist_m": "dist",
                "speed_mps": "speed",
                "alt_m": "alt",
                "power_w": "power",
            }
        )
    )
    timer = float(p["timer"].iloc[-1]) + 1
    still = float(p["still_s"].sum())
    hr = df["hr"]
    row.update(
        distance_m=float(round(df["dist_m"].iloc[-1])),
        duration_s=float(round(timer)),
        moving_s=float(round(timer - still)),
        elapsed_s=float(round(timer + 60)),
        avg_hr=float(round(hr.mean())),
        max_hr=float(hr.max()),
        avg_speed_mps=round(float(df["dist_m"].iloc[-1]) / (timer - still), 3),
        max_speed_mps=round(float(df["speed_mps"].max()), 3),
        calories=float(round(timer / 60 * (11 if spec.kind != "hike" else 6))),
    )
    if spec.kind == "ride_indoor":
        power = df["power_w"].astype(float)
        np_w = normalized_power(p) or 0.0
        intensity = np_w / DEMO_FTP_W
        row.update(
            elev_gain_m=None,
            elev_loss_m=None,
            avg_power_w=float(round(power.mean())),
            max_power_w=float(power.max()),
            norm_power_w=float(round(np_w)),
            intensity_factor=round(intensity, 3),
            tss=round(timer / 3600 * intensity**2 * 100, 1),
            avg_cadence_rpm=float(round(df["cadence_rpm"][df["cadence_rpm"] > 0].mean())),
            aerobic_te=3.3,
            anaerobic_te=1.1,
            training_load=float(round(timer / 60 * 1.7)),
        )
        return row
    up, down = ascent_descent(smooth_altitude(p))
    row.update(elev_gain_m=float(round(up)), elev_loss_m=float(round(down)))
    if spec.kind == "ride_outdoor":
        rpm = df["cadence_rpm"].astype(float)
        row.update(
            avg_cadence_rpm=float(round(rpm[rpm > 0].mean())),
            aerobic_te=2.9,
            anaerobic_te=0.5,
            training_load=float(round(timer / 60 * 1.1)),
        )
    else:
        spm = df["cadence_spm"].astype(float)
        row.update(
            avg_cadence_spm=float(round(spm[spm > 0].mean())),
            aerobic_te=2.2,
            anaerobic_te=0.1,
            training_load=float(round(timer / 60 * 0.6)),
        )
    return row


def _build_sports(data: DemoData) -> None:
    """Rides, swims, strength work and a hike in the last weeks, from their own random
    stream and their own ids, so the runs and everything built from them stay as they are:
    a pool swim most Mondays, a trainer ride with power most Wednesdays, strength work on some
    Thursdays, a ride outdoors every other Saturday and one hike."""
    names = NAMES[data.lang]
    rng = random.Random(SEED + 2)
    today = data.today
    monday = today - timedelta(days=today.weekday()) - timedelta(weeks=SPORT_WEEKS - 1)
    plan: list[tuple[date, time, str]] = []
    for week in range(SPORT_WEEKS):
        start = monday + timedelta(weeks=week)
        if rng.random() < 0.85:
            plan.append((start, time(7, rng.randrange(0, 20)), "swim"))
        if rng.random() < 0.8:
            plan.append((start + timedelta(days=2), time(18, rng.randrange(30, 55)), "ride_indoor"))
        if rng.random() < 0.6:
            plan.append((start + timedelta(days=3), time(19, rng.randrange(0, 30)), "strength"))
        if week % 2 == 1:
            plan.append((start + timedelta(days=5), time(14, rng.randrange(0, 40)), "ride_outdoor"))
    plan.append((date(2030, 3, 29), time(9, 30), "hike"))
    next_id = SPORT_IDS
    for day, clock, kind in sorted(plan):
        start = datetime.combine(day, clock, tzinfo=UTC)
        if start > data.now:
            continue
        minutes, distance, template = {
            "swim": (rng.uniform(38, 52), 0.0, "ridge"),
            "ride_indoor": (rng.uniform(62, 70), 0.0, "ridge"),
            "strength": (rng.uniform(32, 46), 0.0, "ridge"),
            "ride_outdoor": (0.0, rng.uniform(38_000, 56_000), rng.choice(["ridge", "river"])),
            "hike": (0.0, 13_400.0, "hills"),
        }[kind]
        if kind in ("ride_outdoor", "hike"):
            minutes = distance / (8.0 if kind == "ride_outdoor" else 1.2) / 60
        spec = SessionSpec(
            id=next_id,
            start_utc=start,
            kind=kind,
            minutes=minutes,
            seed=SEED + next_id,
            distance_m=distance,
            template=template,
        )
        next_id += 1
        name = names["swim" if kind == "swim" else kind]
        row = _sport_row(spec, name, rng)
        row["has_records"] = kind not in ("swim", "strength") and (
            (today - day).days < RECORDS_DAYS
        )
        data.activities.append(row)
        data.sessions[spec.id] = spec
        if kind == "swim":
            data.lengths[spec.id] = simulate_swim(spec)
    data.activities.sort(key=lambda a: (a["start_utc"], a["id"]))


LOGGED = {
    "en": {
        "bouldering": "bouldering",
        "gym": "gym",
        "yoga": "yoga",
        "plan": "Bouldering",
        "plan_text": "Easy moves on the slab, a few problems in the cave; stop while fresh.",
        "notes": [
            "Slab & overhang circuit",
            "Projected the blue problem in the cave",
            "Long evening with friends: warmed up on the easy wall, three goes at the roof"
            " problem, fingers done after that, so no campus board today",
        ],
        "yoga_note": "Hips and hamstrings",
    },
    "de": {
        "bouldering": "Bouldern",
        "gym": "Kraftraum",
        "yoga": "Yoga",
        "plan": "Bouldern",
        "plan_text": "Lockere Züge an der Platte, ein paar Boulder in der Höhle; frisch aufhören.",
        "notes": [
            "Platte & Überhang im Wechsel",
            "Den blauen Boulder in der Höhle projektiert",
            "Langer Abend mit Freunden: an der leichten Wand aufgewärmt, drei Versuche am Dach,"
            " danach waren die Finger durch, also heute kein Campusboard",
        ],
        "yoga_note": "Hüfte und hintere Oberschenkel",
    },
}
"""What the demo athlete calls its logged sessions, in its own words (``kind`` and ``note``)."""


def _build_manual(data: DemoData) -> None:
    """Sessions the demo athlete logged in chat, without the watch (``coach manual add``):
    bouldering most Monday evenings with RPE 6-8, one gym session it did not rate and one yoga
    session, from their own random stream. This week's bouldering fulfilled a planned workout
    (``coach plan done --manual``)."""
    words = LOGGED[data.lang]
    rng = random.Random(SEED + 3)
    today = data.today
    this_monday = today - timedelta(days=today.weekday())
    monday = this_monday - timedelta(weeks=SPORT_WEEKS - 1)
    rows: list[tuple[date, time, str, str, int, int | None, str | None]] = []
    for week in range(SPORT_WEEKS):
        day = monday + timedelta(weeks=week)
        if day != this_monday and rng.random() > 0.85:
            continue
        minutes = rng.randrange(75, 110, 5)
        rpe = rng.choice([6, 7, 8])
        # a short note now and then, one too long for the list
        note = {0: words["notes"][0], 4: words["notes"][2], 8: words["notes"][1]}.get(len(rows))
        rows.append(
            (day, time(19, rng.choice([0, 15, 30])), "climb", "bouldering", minutes, rpe, note)
        )
    rows.append((date(2030, 3, 28), time(12, 15), "strength", "gym", 55, None, None))
    rows.append((date(2030, 4, 7), time(17, 0), "mobility", "yoga", 50, 3, words["yoga_note"]))
    rows.sort()
    for n, (day, clock, sport, kind, minutes, rpe, note) in enumerate(rows, start=1):
        data.manual.append(
            {
                "id": n,
                "date": day,
                "start_time": clock,
                "sport": sport,
                "kind": words[kind],
                "duration_s": minutes * 60,
                "distance_m": None,
                "rpe": rpe,
                "note": note,
                "created_at": datetime.combine(day, clock, tzinfo=UTC) + timedelta(hours=3),
            }
        )
    linked = next(m for m in data.manual if m["date"] == this_monday)
    created = datetime.combine(this_monday - timedelta(days=3), time(18, 0), tzinfo=UTC)
    data.workouts.append(
        {
            "id": max((w["id"] for w in data.workouts), default=0) + 1,
            "date": this_monday,
            "title": words["plan"],
            "kind": "technique",
            "description": words["plan_text"],
            "target": {"duration_min": 90},
            "status": "done",
            "activity_id": None,
            "created_at": created,
            "updated_at": linked["created_at"],
            "sport": "climb",
            "manual_id": linked["id"],
        }
    )


def _build_gear(data: DemoData) -> None:
    """Shoes and bikes as Garmin Connect keeps them (invented makes and models)."""

    def item(n: int, kind: str, name: str, model: str, status: str, first: date,
             max_km: float | None, km: float, uses: int) -> dict[str, Any]:  # fmt: skip
        return {
            "uuid": f"00000000-0000-4000-8000-{n:012d}",
            "name": name,
            "brand": "Trailwise" if kind == "SHOES" else "Velomade",
            "model": model,
            "type": kind,
            "status": status,
            "first_use_date": first,
            "max_distance_m": max_km * 1000 if max_km else None,
            "total_distance_m": km * 1000,
            "total_activities": uses,
            "notes": None,
            "source": "demo",
        }

    names = {
        "en": ("Daily trainers", "Race shoes", "Old trainers", "Road bike", "Trainer bike"),
        "de": ("Alltagsschuhe", "Wettkampfschuhe", "Alte Trainingsschuhe", "Rennrad", "Rollenrad"),
    }[data.lang]
    data.gear = [
        item(1, "SHOES", names[0], "Cruise 4", "ACTIVE", date(2029, 11, 2), 800, 612.4, 74),
        item(2, "SHOES", names[1], "Rocket Pro", "ACTIVE", date(2030, 2, 20), 500, 96.8, 9),
        item(3, "SHOES", names[2], "Cruise 3", "RETIRED", date(2029, 2, 10), 800, 841.0, 102),
        item(4, "BIKE", names[3], "Allroad 2", "ACTIVE", date(2028, 5, 1), None, 3420.5, 61),
        item(5, "BIKE", names[4], "Steel Classic", "ACTIVE", date(2029, 12, 1), None, 382.2, 14),
    ]


def _complete(data: DemoData) -> None:
    """Every activity row with every sport column (None where it does not apply)."""
    for row in data.activities:
        for column in SPORT_COLUMNS:
            row.setdefault(column, None)


def _build_plan(data: DemoData, schedule: list[tuple[date, str, float, int | None, str]]) -> None:
    """Planned workouts from three weeks back to the end of next week, with rest days."""
    texts = PLAN_TEXT[data.lang]
    names = NAMES[data.lang]
    today = data.today
    first = today - timedelta(days=today.weekday() + 21)
    last = today - timedelta(days=today.weekday()) + timedelta(days=13)
    by_day = {d: (k, km, aid, st) for d, k, km, aid, st in schedule}
    created = datetime.combine(first - timedelta(days=2), time(19, 0), tzinfo=UTC)
    v = paces(1.0)
    pace_text = {
        "threshold": _pace_range(1000 / v["threshold"]),
        "intervals": _pace_range(1000 / v["interval"]),
        "tempo": _pace_range(1000 / v["tempo"]),
        "long_fast": _pace_range(1000 / v["hm"]),
        "easy": "5:20-5:45",
        "easy_strides": "5:20-5:45",
        "long": "5:25-5:50",
        "recovery": "5:50-6:20",
    }
    day = first
    wid = 1
    while day <= last:
        kind, km, aid, status = by_day.get(day, ("rest", 0.0, None, "planned"))
        if kind == "race":
            day += timedelta(days=1)
            continue
        if kind == "rest" and day.weekday() != 0:
            day += timedelta(days=1)
            continue
        if kind == "rest" and day < today:
            status = "done"
        description, hr = texts.get(kind, texts["easy"])
        this_week = today - timedelta(days=today.weekday()) <= day <= today
        if this_week and kind in LONG_DESCRIPTIONS[data.lang]:
            # the coach wrote at length for today's session and for Tuesday's blocks
            description = LONG_DESCRIPTIONS[data.lang][kind]
        target: dict[str, Any] = {}
        if kind != "rest":
            target["distance_km"] = round(km, 1)
            target["pace"] = pace_text.get(kind, "5:20-5:45")
            if hr:
                target["hr"] = hr
        data.workouts.append(
            {
                "id": wid,
                "date": day,
                "title": names.get(kind, kind),
                "kind": PLAN_KIND.get(kind, "other"),
                "description": description,
                "target": target,
                "status": status,
                "activity_id": aid,
                "created_at": created,
                "updated_at": created,
                "sport": default_sport(PLAN_KIND.get(kind, "other")),
                "manual_id": None,
            }
        )
        wid += 1
        day += timedelta(days=1)


def _pace_range(seconds: float) -> str:
    lo, hi = seconds - 5, seconds + 5
    return f"{int(lo // 60)}:{int(lo % 60):02d}-{int(hi // 60)}:{int(hi % 60):02d}"


def _build_nights(data: DemoData, rng: random.Random, first: date) -> None:
    hard_days = {
        a["local_date"]
        for a in data.activities
        if data.specs.get(a["id"])
        and data.specs[a["id"]].kind
        in ("threshold", "intervals", "long", "long_fast", "race", "tempo")
    }
    base = 62.0
    day = first
    while day <= data.today:
        base += rng.gauss(0, 0.35) + (62.5 - base) * 0.04
        sick = date(2030, 2, 3) <= day <= date(2030, 2, 6)
        after_hard = (day - timedelta(days=1)) in hard_days
        hrv = base + rng.gauss(0, 4.2) - (5.5 if after_hard else 0) - (13 if sick else 0)
        rhr = 47 + rng.gauss(0, 0.9) + (1.6 if after_hard else 0) + (5 if sick else 0)
        bed = datetime.combine(day - timedelta(days=1), time(22, 30), tzinfo=UTC) + timedelta(
            minutes=rng.gauss(18, 22)
        )
        length_min = rng.gauss(452, 32) - (35 if sick else 0)
        levels = _night_levels(bed, length_min, rng)
        totals = {"deep": 0, "light": 0, "rem": 0, "awake": 0}
        for lv in levels:
            totals[lv["stage"]] += round((lv["end_utc"] - lv["start_utc"]).total_seconds())
        sleep_s = totals["deep"] + totals["light"] + totals["rem"]
        score = int(
            max(48, min(95, 42 + sleep_s / 3600 * 6.4 - totals["awake"] / 300 + rng.gauss(0, 3)))
        )
        end = levels[-1]["end_utc"]
        week = [w["hrv_night_avg"] for d, w in data.wellness.items() if (day - d).days < 7]
        weekly = (sum(week) + hrv) / (len(week) + 1)
        low, high = round(base - 8), round(base + 8)
        status = "BALANCED" if low <= weekly <= high else ("UNBALANCED" if weekly > high else "LOW")
        data.wellness[day] = {
            "wake_date": day,
            "sleep_score": score,
            "sleep_s": sleep_s,
            "deep_s": totals["deep"],
            "light_s": totals["light"],
            "rem_s": totals["rem"],
            "awake_s": totals["awake"],
            "sleep_start_utc": levels[0]["start_utc"],
            "sleep_end_utc": end,
            "hrv_night_avg": round(hrv),
            "hrv_weekly_avg": round(weekly),
            "hrv_status": status,
            "hrv_balanced_low": float(low),
            "hrv_balanced_high": float(high),
            "resting_hr": float(round(rhr)),
            "steps": int(rng.gauss(11500, 2600)) if day < data.today else int(rng.gauss(900, 200)),
            "stress_avg": float(round(rng.gauss(27, 5))),
            "body_battery_charged": int(min(100, max(20, rng.gauss(68, 10)))),
            "sleep_synced_at": end + timedelta(minutes=rng.uniform(12, 40)),
        }
        data.levels[day] = levels
        day += timedelta(days=1)


def _night_levels(bed: datetime, length_min: float, rng: random.Random) -> list[dict[str, Any]]:
    """Sleep stages in cycles of about 90 minutes: more deep sleep early, more REM late."""
    out: list[dict[str, Any]] = []
    t = bed
    end = bed + timedelta(minutes=length_min)
    cycle = 0

    def add(stage: str, minutes: float) -> None:
        nonlocal t
        minutes = max(2.0, minutes)
        stop = min(end, t + timedelta(minutes=minutes))
        if stop <= t:
            return
        if out and out[-1]["stage"] == stage:
            out[-1]["end_utc"] = stop
        else:
            out.append({"start_utc": t, "end_utc": stop, "stage": stage})
        t = stop

    add("light", rng.uniform(8, 18))
    while t < end:
        late = cycle / 5
        add("deep", rng.gauss(38 - 26 * late, 6))
        add("light", rng.gauss(26 + 10 * late, 6))
        add("rem", rng.gauss(12 + 22 * late, 5))
        if rng.random() < 0.45:
            add("awake", rng.uniform(2, 7))
        add("light", rng.gauss(10, 4))
        cycle += 1
    if out[-1]["stage"] != "awake":
        out.append({"start_utc": t, "end_utc": t + timedelta(minutes=4), "stage": "awake"})
    level_raw = {"deep": 0, "light": 1, "rem": 2, "awake": 3}
    for lv in out:
        lv["start_utc"] = lv["start_utc"].replace(second=0, microsecond=0)
        lv["end_utc"] = lv["end_utc"].replace(second=0, microsecond=0)
        lv["level_raw"] = level_raw[lv["stage"]]
    return [lv for lv in out if lv["end_utc"] > lv["start_utc"]]


def _build_races(data: DemoData) -> None:
    names = NAMES[data.lang]
    race_run = next(
        (a for a in data.activities if a["is_run"] and a["local_date"] == date(2030, 3, 17)), None
    )
    result = None
    if race_run is not None:
        t = race_run["duration_s"]
        result = {
            "time_s": round(t),
            "time": _clock(t),
            "source": "official",
            "place": "41 / 612",
            "watch": {
                "activity_id": race_run["id"],
                "distance_km": round(race_run["distance_m"] / 1000, 2),
                "time_s": race_run["duration_s"],
                "moving_s": race_run["moving_s"],
                "elapsed_s": race_run["elapsed_s"],
                "avg_hr": race_run["avg_hr"],
                "elev_gain_m": race_run["elev_gain_m"],
            },
        }
    data.races = [
        {
            "id": 1,
            "date": date(2030, 3, 17),
            "name": names["race_10k"],
            "distance_km": 10.0,
            "elev_m": 35.0,
            "location": None,
            "start_time_local": time(9, 30),
            "priority": "B",
            "goal": "sub 43:30",
            "status": "done",
            "activity_id": race_run["id"] if race_run else None,
            "result": result,
            "url": None,
            "notes": None,
        },
        {
            "id": 2,
            "date": date(2030, 5, 26),
            "name": names["race_half"],
            "distance_km": 21.1,
            "elev_m": 60.0,
            "location": None,
            "start_time_local": time(9, 0),
            "priority": "A",
            "goal": "1:37:30",
            "status": "planned",
            "activity_id": None,
            "result": None,
            "url": None,
            "notes": None,
        },
    ]


def _clock(seconds: float) -> str:
    total = round(seconds)
    h, rest = divmod(total, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _build_segments(data: DemoData, rng: random.Random) -> None:
    names = NAMES[data.lang]
    lon_scale = M_PER_DEG * math.cos(math.radians(LAT0))
    data.segments = [
        SegmentDef(
            key="quarry",
            name=names["seg_quarry"],
            start_lat=LAT0 + 700 / M_PER_DEG,
            start_lon=LON0 + 1100 / lon_scale,
            end_lat=LAT0 + 1300 / M_PER_DEG,
            end_lon=LON0 + 1900 / lon_scale,
            tol_m=30,
            dist_min_m=1200,
            dist_max_m=1600,
        ),
        SegmentDef(
            key="ridge",
            name=names["seg_ridge"],
            start_lat=LAT0 - 900 / M_PER_DEG,
            start_lon=LON0 - 1300 / lon_scale,
            end_lat=LAT0 + 600 / M_PER_DEG,
            end_lon=LON0 - 2500 / lon_scale,
            tol_m=30,
            dist_min_m=1900,
            dist_max_m=2300,
        ),
    ]
    shapes = {"quarry": (1380.0, 71.0, 492.0), "ridge": (2090.0, 47.0, 655.0)}
    for seg in data.segments:
        dist_m, gain, base_s = shapes[seg.key]
        efforts = []
        for a in data.activities:
            spec = data.specs.get(a["id"])
            if spec is None:
                continue
            on_route = spec.template == "hills" if seg.key == "quarry" else spec.template == "ridge"
            if not on_route or rng.random() < 0.55:  # not every run on the route takes the climb
                continue
            push = rng.random() < 0.18
            dur = base_s * spec.fitness * rng.uniform(0.97, 1.05) * (0.9 if push else 1.0)
            hr = (149 if not push else 164) + rng.gauss(0, 3)
            efforts.append(
                {
                    "activity_id": a["id"],
                    "start_utc": a["start_utc"] + timedelta(seconds=rng.uniform(900, 2400)),
                    "duration_s": round(dur, 1),
                    "dist_m": round(dist_m * rng.uniform(0.99, 1.01), 1),
                    "gain_m": round(gain + rng.gauss(0, 1.2), 1),
                    "avg_hr": round(hr, 1),
                    "max_hr": round(hr + rng.uniform(5, 11), 1),
                    "hr_last60": round(hr + rng.uniform(3, 8), 1),
                    "pace_s_per_km": round(dur / dist_m * 1000, 1),
                }
            )
        data.efforts[seg.key] = efforts


BRIEFING = {
    "en": (
        "Good morning! You slept {sleep} and your HRV ({hrv} ms) sits right in your usual"
        " range, so Tuesday's threshold session has been absorbed well.\n\n"
        "**Today:** easy {km} km at 5:20–5:45/km with 6 × 20 s strides at the end, heart rate"
        " under 145. Keep it genuinely relaxed: Sunday's long run with the last 5 km at"
        " half-marathon pace is the key session of the week.\n\n"
        "Five and a half weeks to the half marathon, and you are on track."
    ),
    "de": (
        "Guten Morgen! Du hast {sleep} geschlafen, und deine HRV ({hrv} ms) liegt mitten in"
        " deinem üblichen Bereich: die Schwelleneinheit vom Dienstag ist gut verdaut.\n\n"
        "**Heute:** locker {km} km bei 5:20–5:45/km, am Ende 6 × 20 s Steigerungen, Puls unter"
        " 145. Wirklich locker bleiben: der lange Lauf am Sonntag mit den letzten 5 km im"
        " Halbmarathontempo ist die wichtigste Einheit der Woche.\n\n"
        "Noch fünfeinhalb Wochen bis zum Halbmarathon, und du bist auf Kurs."
    ),
}
DEBRIEF = {
    "en": (
        "Nice and easy yesterday: {km} km at {pace}/km with the heart rate where it belongs."
        " And Tuesday's three threshold blocks were clean:\n\n"
        "| Block | Pace | HR |\n|---|---:|---:|\n{rows}\n\n"
        "Thursday stays easy, and Sunday's long run with the fast finish is the key session."
    ),
    "de": (
        "Schön locker gestern: {km} km bei {pace}/km, der Puls genau da, wo er hingehört."
        " Und die drei Schwellenblöcke vom Dienstag waren sauber:\n\n"
        "| Block | Pace | Puls |\n|---|---:|---:|\n{rows}\n\n"
        "Der Donnerstag bleibt locker, die wichtigste Einheit ist der lange Lauf am Sonntag"
        " mit der schnellen Endphase."
    ),
}
LONG_DESCRIPTIONS = {
    "en": {
        "easy_strides": (
            "Easy on the river loop, conversational the whole way: if you cannot talk in full"
            " sentences, slow down. Keep the heart rate under 145; on the rise after the bridge"
            " let it drift to 150 at most and walk a few steps if it goes higher. It is meant to"
            " be mild and windy this morning, so start into the wind and come home with it at"
            " your back.\n\n"
            "Afterwards, on the flat stretch by the boathouse, 6 × 20 s strides: smooth and"
            " quick, about 5K effort, never a sprint, with a full walk back in between (at least"
            " a minute). Leave the strides out if the calves still feel Tuesday or the path is"
            " wet and slippery.\n\n"
            "Wear the light trainers, not the racing shoes: they stay in the cupboard until the"
            " long run on Sunday. Stop early and walk home if anything twinges; one easy day too"
            " few costs nothing, a niggle five weeks before the half marathon costs a lot. Eat"
            " something within half an hour afterwards."
        ),
        "threshold": (
            "2 km warm-up at an easy jog, then three blocks of 10 minutes at threshold with"
            " 2 minutes of easy jogging between them. The blocks should feel comfortably hard:"
            " a few words are possible, a conversation is not. Do not chase the pace on the"
            " rise in the second block; hold the effort and let the pace drop a little. The"
            " heart rate should settle around 160 to 166 and not climb past 170.\n\n"
            "If the first block already feels like a race, turn the session into an easy run"
            " and we move the blocks to Thursday. Cool down with 2 km easy, then stretch calves"
            " and hips. Everyday trainers; drink before you leave, it will be warm in the"
            " evening."
        ),
    },
    "de": {
        "easy_strides": (
            "Locker auf der Flussrunde, die ganze Zeit im Gesprächstempo: wenn ganze Sätze"
            " nicht mehr gehen, langsamer. Puls unter 145; am Anstieg nach der Brücke darf er"
            " bis 150 steigen, darüber ein paar Schritte gehen. Heute Morgen soll es mild und"
            " windig sein, also gegen den Wind los und mit Rückenwind zurück.\n\n"
            "Danach auf dem flachen Stück am Bootshaus 6 × 20 s Steigerungen: locker und"
            " schnell, etwa 5-km-Tempo, nie ein Sprint, dazwischen ganz zurückgehen (mindestens"
            " eine Minute). Die Steigerungen weglassen, wenn die Waden den Dienstag noch spüren"
            " oder der Weg nass und rutschig ist.\n\n"
            "Die leichten Trainingsschuhe, nicht die Wettkampfschuhe: die bleiben bis zum langen"
            " Lauf am Sonntag im Schrank. Früher aufhören und nach Hause gehen, wenn irgendetwas"
            " zwickt; ein lockerer Tag zu wenig kostet nichts, eine Zerrung fünf Wochen vor dem"
            " Halbmarathon viel. Innerhalb einer halben Stunde danach etwas essen."
        ),
        "threshold": (
            "2 km locker einlaufen, dann drei Blöcke à 10 Minuten an der Schwelle mit je"
            " 2 Minuten lockerem Traben dazwischen. Die Blöcke sollen sich angenehm hart"
            " anfühlen: ein paar Worte gehen, ein Gespräch nicht. Am Anstieg im zweiten Block"
            " nicht der Pace hinterherlaufen, sondern die Anstrengung halten und die Pace etwas"
            " fallen lassen. Der Puls sollte sich bei 160 bis 166 einpendeln und nicht über 170"
            " steigen.\n\n"
            "Fühlt sich schon der erste Block wie ein Wettkampf an, wird daraus ein lockerer"
            " Lauf, und die Blöcke wandern auf Donnerstag. 2 km locker auslaufen, dann Waden und"
            " Hüfte dehnen. Normale Trainingsschuhe; vor dem Start trinken, abends wird es warm."
        ),
    },
}


def _laps_frame(
    laps: list[dict[str, Any]], activity_id: int, first_ts: pd.Timestamp | None
) -> pd.DataFrame:
    """Laps shaped like :func:`thresy.analysis.data.load_laps` returns them."""
    df = pd.DataFrame(laps)
    if df.empty:
        return df
    df.insert(0, "activity_id", activity_id)
    for col in df.columns:
        if col not in ("start_utc", "intensity", "trigger"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df["start_utc"] = pd.to_datetime(df["start_utc"], utc=True)
    if first_ts is not None:
        df["t_start"] = (df["start_utc"] - pd.Timestamp(first_ts)).dt.total_seconds()
        nxt = df["t_start"].shift(-1)
        own = df["t_start"] + df["elapsed_s"].fillna(df["duration_s"])
        df["t_end"] = nxt.where(nxt.notna(), own)
    return df


def _block_rows(data: DemoData, row: dict[str, Any], lang: str) -> str:
    """The reps of one structured run as Markdown table rows, as the coach reports them
    (from the same analysis as the run's page)."""
    from thresy.analysis import intervals
    from thresy.analysis.data import RECORD_COLUMNS

    raw, laps = simulate(data.specs[row["id"]])
    df = prepare(raw.rename(columns=RECORD_COLUMNS))
    result = intervals.analyze(_activity(row), df, _laps_frame(laps, row["id"], df["ts"].iloc[0]))
    lines = []
    for rep in result["reps"]:
        pace = round(rep["pace_s_per_km"])
        lines.append(f"| {rep['n']} | {pace // 60}:{pace % 60:02d} | {round(rep['avg_hr'])} |")
    return "\n".join(lines)


def _build_messages(data: DemoData) -> None:
    night = data.wellness.get(data.today)
    today_plan = next((w for w in data.workouts if w["date"] == data.today), None)
    km = today_plan["target"].get("distance_km", 10) if today_plan else 10
    sleep_s = night["sleep_s"] if night else 0
    minutes = round(sleep_s / 60)
    sleep = f"{minutes // 60} h {minutes % 60:02d} min"
    km_text = f"{km:g}".replace(".", ",") if data.lang == "de" else f"{km:g}"
    yesterday = [a for a in data.activities if a["local_date"] == data.today - timedelta(days=1)]
    monday = data.today - timedelta(days=data.today.weekday())
    blocks = next(
        (
            a
            for a in data.activities
            if monday <= a["local_date"] < data.today
            and a["id"] in data.specs
            and data.specs[a["id"]].kind == "threshold"
        ),
        None,
    )
    if yesterday and blocks is not None:
        a = yesterday[-1]
        pace = round((a["moving_s"] or a["duration_s"]) / (a["distance_m"] / 1000))
        dkm = f"{a['distance_m'] / 1000:.1f}"
        data.messages.append(
            {
                "ts": a["start_utc"] + timedelta(seconds=a["elapsed_s"] + 600),
                "text": DEBRIEF[data.lang].format(
                    km=dkm.replace(".", ",") if data.lang == "de" else dkm,
                    pace=f"{pace // 60}:{pace % 60:02d}",
                    rows=_block_rows(data, blocks, data.lang),
                ),
                "trigger": "post_run",
            }
        )
    data.messages.append(
        {
            "ts": datetime.combine(data.today, time(7, 12), tzinfo=UTC),
            "text": BRIEFING[data.lang].format(
                sleep=sleep, hrv=night["hrv_night_avg"] if night else "–", km=km_text
            ),
            "trigger": "morning_briefing",
        }
    )


def _build_state(data: DemoData, *, new: bool = False) -> None:
    now = data.now
    data.state = {
        "sync_status": {
            "last_attempt_at": (now - timedelta(minutes=4)).isoformat(),
            "last_success_at": (now - timedelta(minutes=4)).isoformat(),
            "consecutive_failures": 0,
        },
        "garmin_auth": {"status": "ok", "last_ok_at": (now - timedelta(minutes=4)).isoformat()},
        "garmin_rate_limit": {},
        "backup_status": {}
        if new
        else {
            "last_success_at": datetime.combine(now.date(), time(3, 31), tzinfo=UTC).isoformat(),
            "last_attempt_at": datetime.combine(now.date(), time(3, 30), tzinfo=UTC).isoformat(),
            "failures_in_row": 0,
            "restore_check": {
                "at": (now - timedelta(days=3, hours=4)).isoformat(),
                "ok": True,
                "source": "scheduled",
                "detail": "restored into a scratch database",
            },
        },
    }


def _build_new(data: DemoData, rng: random.Random) -> None:
    """An athlete who connected Garmin four days ago: three runs, two nights, no plan."""
    names = NAMES[data.lang]
    today = data.today
    for n, (days_back, kind, km) in enumerate(
        ((9, "easy", 6.2), (6, "easy", 8.1), (2, "long", 12.4))
    ):
        day = today - timedelta(days=days_back)
        spec = RunSpec(
            id=7_100_001 + n,
            start_utc=_start_time(day, kind, rng),
            kind=kind,
            distance_m=km * 1000,
            template=["town", "river", "hills"][n],
            fitness=1.04,
            seed=SEED + 7_100_001 + n,
        )
        df, _ = simulate(spec)
        row = _activity_row(
            spec,
            names["first_run"] if n == 0 else names[kind],
            summary=_summary_from_records(df),
            rng=rng,
        )
        row["has_records"] = True
        data.activities.append(row)
        data.specs[spec.id] = spec
    _build_nights(data, rng, today - timedelta(days=3))
    # last night has not synced yet
    data.wellness.pop(today, None)
    data.levels.pop(today, None)
    _build_state(data, new=True)


@lru_cache(maxsize=4)
def build(scenario: str = "full", lang: str = "en") -> DemoData:
    """The synthetic athlete (cached; treat the result as read-only)."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown demo scenario {scenario!r}; use one of: {', '.join(SCENARIOS)}")
    lang = lang if lang in NAMES else "en"
    rng = random.Random(SEED)
    data = DemoData(scenario=scenario, lang=lang, now=DEMO_NOW, levels={})
    if scenario == "new":
        _build_new(data, rng)
        _complete(data)
        return data
    schedule = _build_runs(data, rng)
    _build_plan(data, schedule)
    _build_nights(data, rng, NIGHTS_FROM)
    _build_races(data)
    _build_segments(data, rng)
    _build_messages(data)
    _build_state(data)
    _build_sports(data)
    _build_gear(data)
    _build_manual(data)
    _complete(data)
    if scenario == "trouble":
        _make_trouble(data)
    return data


def _make_trouble(data: DemoData) -> None:
    """Everything that should catch the owner's eye: the Garmin login has expired a day ago
    (so last night never arrived), and the last two backups failed."""
    now = data.now
    data.wellness.pop(data.today, None)
    data.levels.pop(data.today, None)
    data.messages = [m for m in data.messages if m["trigger"] != "morning_briefing"]
    last_ok = (now - timedelta(hours=26)).isoformat()
    data.state["sync_status"] = {
        "last_attempt_at": (now - timedelta(minutes=6)).isoformat(),
        "last_success_at": last_ok,
        "consecutive_failures": 31,
        "last_error": "Garmin login needed",
        "last_error_kind": "auth",
        "last_error_at": (now - timedelta(minutes=6)).isoformat(),
    }
    data.state["garmin_auth"] = {"status": "login_failed", "reason": "the session expired"}
    data.state["backup_status"] = {
        **data.state["backup_status"],
        "last_success_at": (now - timedelta(days=2, hours=4)).isoformat(),
        "failures_in_row": 2,
        "last_error": "upload refused: the bucket's quota is exceeded",
    }


# -- the source ------------------------------------------------------------------------------------

_ACTIVITY_FIELDS = (
    "id", "start_utc", "start_local", "local_date", "type", "is_run", "name", "distance_m",
    "duration_s", "moving_s", "avg_hr", "max_hr", "elev_gain_m", "elev_loss_m",
    "avg_cadence_spm", "avg_power_w", "has_records", "sport",
)  # fmt: skip


def _activity(row: dict[str, Any]) -> Activity:
    return Activity(**{k: row[k] for k in _ACTIVITY_FIELDS})


class DemoSource:
    """:class:`thresy.web.source.Source` over :func:`build`."""

    demo = True

    def __init__(self, scenario: str = "full", lang: str = "en") -> None:
        self.data = build(scenario, lang)
        self.zone = DEMO_ZONE
        self._by_id = {a["id"]: a for a in self.data.activities}

    def now(self) -> datetime:
        return self.data.now

    def today(self) -> date:
        return self.data.today

    # wellness ------------------------------------------------------------------------------------

    def night(self, wake_date: date) -> dict[str, Any]:
        row = self.data.wellness.get(wake_date)
        levels = self.data.levels.get(wake_date, [])
        synced = bool(row and row["sleep_s"])
        out: dict[str, Any] = {
            "wake_date": wake_date,
            "synced": synced,
            "sleep_synced_at": row["sleep_synced_at"] if row else None,
        }
        if not synced:
            nights = [d for d, w in self.data.wellness.items() if w["sleep_s"]]
            out["latest_synced"] = max(nights) if nights else None
            return out
        assert row is not None

        def local(ts: datetime | None) -> datetime | None:
            return None if ts is None else ts.astimezone(UTC).replace(tzinfo=None)

        totals: dict[str, float] = {}
        for lv in levels:
            totals[lv["stage"]] = (
                totals.get(lv["stage"], 0.0) + (lv["end_utc"] - lv["start_utc"]).total_seconds()
            )
        out.update(
            sleep={
                "start_local": local(row["sleep_start_utc"]),
                "end_local": local(row["sleep_end_utc"]),
                "sleep_s": row["sleep_s"],
                "score": row["sleep_score"],
                "deep_s": row["deep_s"],
                "light_s": row["light_s"],
                "rem_s": row["rem_s"],
                "awake_s": row["awake_s"],
                "stages_from_levels_s": {k: round(v) for k, v in totals.items()},
            },
            garmin_hrv={
                "night_avg": row["hrv_night_avg"],
                "weekly_avg": row["hrv_weekly_avg"],
                "status": row["hrv_status"],
                "balanced_low": row["hrv_balanced_low"],
                "balanced_high": row["hrv_balanced_high"],
            },
            resting_hr=row["resting_hr"],
            levels=[
                {
                    "start_local": local(lv["start_utc"]),
                    "end_local": local(lv["end_utc"]),
                    "stage": lv["stage"],
                }
                for lv in levels
            ],
        )
        return out

    def wellness(self, end: date, days: int) -> dict[str, Any]:
        from thresy.analysis.wellness import COLUMNS

        start = end - timedelta(days=days - 1)
        daily = []
        for n in range(days):
            day = start + timedelta(days=n)
            r = dict(self.data.wellness.get(day, {"wake_date": day}))
            hrv, low, high = (
                r.get("hrv_night_avg"),
                r.get("hrv_balanced_low"),
                r.get("hrv_balanced_high"),
            )
            r["below_range"] = bool(hrv is not None and low is not None and hrv < low)
            r["above_range"] = bool(hrv is not None and high is not None and hrv > high)
            daily.append({k: r.get(k) for k in (*COLUMNS, "below_range", "above_range")})

        def mean(values: list[Any], digits: int = 1) -> float | None:
            vals = [float(v) for v in values if v is not None]
            return round(float(np.mean(vals)), digits) if vals else None

        def block(items: list[dict[str, Any]]) -> dict[str, Any]:
            return {
                "hrv": mean([d["hrv_night_avg"] for d in items]),
                "resting_hr": mean([d["resting_hr"] for d in items]),
                "sleep_s": mean([d["sleep_s"] for d in items], 0),
                "sleep_score": mean([d["sleep_score"] for d in items]),
                "nights": sum(1 for d in items if d["sleep_s"]),
            }

        last7 = [d for d in daily if d["wake_date"] > end - timedelta(days=7)]
        prev7 = [
            d for d in daily if end - timedelta(days=14) < d["wake_date"] <= end - timedelta(days=7)
        ]
        latest = next((d for d in reversed(daily) if d["hrv_night_avg"] is not None), None)
        return {
            "from": start,
            "to": end,
            "days": days,
            "summary": {
                "last7": block(last7),
                "prev7": block(prev7),
                "period": block(daily),
                "nights_below_range": sum(d["below_range"] for d in daily),
                "nights_above_range": sum(d["above_range"] for d in daily),
                "days_without_sleep": sum(1 for d in daily if not d["sleep_s"]),
                "latest_hrv": latest,
            },
            "daily": daily,
        }

    # running -------------------------------------------------------------------------------------

    def _logged(self, start: date, end: date) -> list[dict[str, Any]]:
        return [m for m in self.data.manual if start <= m["date"] <= end]

    def _totals(self, start: date, end: date) -> dict[str, Any]:
        """``thresy.analysis.weeks`` for runs: the runs and the runs logged by hand."""
        from thresy.analysis import weeks

        rows = [a for a in self.data.activities if a["is_run"] and start <= a["local_date"] <= end]
        logged = [m for m in self._logged(start, end) if m["sport"] == "run"]
        row = weeks._add(_activity_sums(rows), _logged_sums(logged))
        return {"from": start, "to": end, **weeks._values(row)}

    def weeks(self, today: date, n_weeks: int) -> dict[str, Any]:
        monday = today - timedelta(days=today.weekday())
        out = []
        for k in range(n_weeks - 1, -1, -1):
            start = monday - timedelta(weeks=k)
            end = min(start + timedelta(days=6), today)
            out.append({"week": start.isocalendar().week, **self._totals(start, end)})
        try:
            same_day = today.replace(year=today.year - 1)
        except ValueError:
            same_day = today.replace(year=today.year - 1, day=28)
        return {
            "today": today,
            "runs_only": True,
            "weeks": out,
            "ytd": self._totals(date(today.year, 1, 1), today),
            "ytd_last_year": self._totals(date(today.year - 1, 1, 1), same_day),
        }

    def plan_week(self, monday: date, weeks: int, today: date) -> dict[str, Any]:
        last = monday + timedelta(days=7 * weeks - 1)
        workouts = [
            dict(w, target=dict(w["target"]))
            for w in self.data.workouts
            if monday <= w["date"] <= last
        ]
        workouts.sort(key=lambda w: (w["date"], w["id"]))
        acts = [a for a in self.data.activities if monday <= a["local_date"] <= last]
        linked: dict[int, list[int]] = {}
        linked_manual: dict[int, list[int]] = {}
        for w in workouts:
            if w["activity_id"]:
                linked.setdefault(w["activity_id"], []).append(w["id"])
            if w["manual_id"]:
                linked_manual.setdefault(w["manual_id"], []).append(w["id"])
        logged = sorted(
            self._logged(monday, last),
            key=lambda m: (m["date"], m["start_time"] is None, m["start_time"] or time(), m["id"]),
        )
        manual = [session_dict(m, linked_manual.get(m["id"], [])) for m in logged]
        days = []
        for offset in range((last - monday).days + 1):
            day = monday + timedelta(days=offset)
            items = []
            for a in acts:
                if a["local_date"] != day:
                    continue
                time_s = a["moving_s"] if a["moving_s"] is not None else a["duration_s"]
                item = {
                    "id": a["id"],
                    "local_date": a["local_date"],
                    "start_local": a["start_local"],
                    "type": a["type"],
                    "is_run": a["is_run"],
                    "name": a["name"],
                    "distance_m": a["distance_m"],
                    "time_s": time_s,
                    "avg_hr": a["avg_hr"],
                    "elev_gain_m": a["elev_gain_m"],
                }
                item["pace_s_per_km"] = (
                    time_s / (a["distance_m"] / 1000)
                    if a["is_run"] and a["distance_m"] and time_s
                    else None
                )
                item["linked_to"] = linked.get(a["id"], [])
                items.append(item)
            days.append(
                {
                    "date": day,
                    "workouts": [w for w in workouts if w["date"] == day],
                    "activities": items,
                    "manual": [m for m in manual if m["date"] == day],
                }
            )
        counted = [w for w in workouts if w["status"] != "moved"]
        runs = [i for d in days for i in d["activities"] if i["is_run"]]
        all_acts = [i for d in days for i in d["activities"]]
        planned_km = sum(
            float(w["target"]["distance_km"])
            for w in counted
            if isinstance(w["target"].get("distance_km"), int | float)
        )
        totals = {
            "planned": len(counted),
            "done": sum(w["status"] == "done" for w in counted),
            "skipped": sum(w["status"] == "skipped" for w in counted),
            "moved": sum(w["status"] == "moved" for w in workouts),
            "open": sum(w["status"] == "planned" and w["date"] >= today for w in counted),
            "unmarked_past": sum(w["status"] == "planned" and w["date"] < today for w in counted),
            "planned_km": round(planned_km, 1),
            "runs": len(runs),
            "run_km": round(sum((a["distance_m"] or 0) for a in runs) / 1000, 1),
            "run_time_s": round(sum((a["time_s"] or 0) for a in runs)),
            "run_ascent_m": round(sum((a["elev_gain_m"] or 0) for a in runs)),
            "other_activities": len(all_acts) - len(runs),
            "manual_sessions": len(manual),
            "manual_time_s": round(sum(m["duration_s"] for m in manual)),
        }
        return {"from": monday, "to": last, "today": today, "days": days, "totals": totals}

    def runs(
        self, *, since: date | None = None, until: date | None = None, limit: int | None = None
    ) -> list[Activity]:
        rows = [
            a
            for a in self.data.activities
            if a["is_run"]
            and (since is None or a["local_date"] >= since)
            and (until is None or a["local_date"] <= until)
        ]
        rows.sort(key=lambda a: (-a["start_utc"].timestamp(), a["id"]))
        if limit:
            rows = rows[:limit]
        return [_activity(a) for a in rows]

    def run_years(self) -> list[dict[str, Any]]:
        years: dict[int, dict[str, Any]] = {}
        for a in self.data.activities:
            if not a["is_run"]:
                continue
            y = years.setdefault(
                a["local_date"].year, {"year": a["local_date"].year, "runs": 0, "distance_m": 0.0}
            )
            y["runs"] += 1
            y["distance_m"] += a["distance_m"] or 0.0
        return sorted(years.values(), key=lambda y: -y["year"])

    def activity(self, activity_id: int) -> Activity | None:
        row = self._by_id.get(activity_id)
        return None if row is None else _activity(row)

    def activity_extra(self, activity_id: int) -> dict[str, Any]:
        row = self._by_id.get(activity_id)
        keys = (
            "aerobic_te", "anaerobic_te", "training_load", "calories", "vo2max", "total_sets",
            "total_reps",
        )  # fmt: skip
        return {k: row[k] for k in keys} if row else {}

    def raw_records(self, activity_id: int) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
        row = self._by_id.get(activity_id)
        if row is None or not row["has_records"]:
            return pd.DataFrame(), []
        if activity_id in self.data.sessions:
            return _simulated_session(activity_id, self.data.scenario, self.data.lang), []
        spec = self.data.specs.get(activity_id)
        if spec is None:
            return pd.DataFrame(), []
        return _simulated(spec.id, self.data.scenario, self.data.lang)

    def records(self, activity_id: int) -> pd.DataFrame:
        from thresy.analysis.data import RECORD_COLUMNS

        raw, _ = self.raw_records(activity_id)
        if raw.empty:
            return prepare(pd.DataFrame(columns=list(RECORD_COLUMNS.values())))
        return prepare(raw.rename(columns=RECORD_COLUMNS))

    def laps(self, activity_id: int, first_ts: pd.Timestamp | None) -> pd.DataFrame:
        _, laps = self.raw_records(activity_id)
        return _laps_frame(laps, activity_id, first_ts)

    def daily_distance(self, since: date, until: date) -> list[tuple[date, float]]:
        out: dict[date, float] = {}
        for a in self.data.activities:
            if a["is_run"] and since <= a["local_date"] <= until and (a["distance_m"] or 0) > 0:
                out[a["local_date"]] = out.get(a["local_date"], 0.0) + a["distance_m"]
        return sorted(out.items())

    # plan, races, segments ------------------------------------------------------------------------

    def races(self, today: date) -> list[dict[str, Any]]:
        return sorted((dict(r) for r in self.data.races), key=lambda r: (r["date"], r["id"]))

    def segments(self) -> list[SegmentDef]:
        return sorted(self.data.segments, key=lambda s: s.key)

    def segment_history(self, seg: SegmentDef) -> dict[str, Any]:
        from thresy.analysis.segments import with_derived

        rows = []
        for e in sorted(self.data.efforts.get(seg.key, []), key=lambda e: e["start_utc"]):
            activity = self.activity(e["activity_id"])
            row = with_derived(e)
            row["start_local"] = activity.local(e["start_utc"]) if activity else None
            row["activity_name"] = activity.name if activity else None
            row["pace_at_hr"] = None
            rows.append(row)
        best = min(rows, key=lambda r: r["duration_s"]) if rows else None
        return {
            "segment": seg.as_dict(),
            "count": len(rows),
            "activities": len({r["activity_id"] for r in rows}),
            "best": best,
            "efforts": rows,
        }

    def activity_efforts(self, activity_id: int) -> list[dict[str, Any]]:
        from thresy.analysis.segments import with_derived

        out = []
        for seg in self.segments():
            for e in self.data.efforts.get(seg.key, []):
                if e["activity_id"] == activity_id:
                    item = {k: v for k, v in e.items() if k != "activity_id"}
                    out.append(with_derived({"segment_key": seg.key, "segment": seg.name, **item}))
        return sorted(out, key=lambda e: e["start_utc"])

    def planned_for(self, activity_id: int) -> list[dict[str, Any]]:
        return [dict(w) for w in self.data.workouts if w["activity_id"] == activity_id]

    def coach_message(self) -> dict[str, Any] | None:
        if not self.data.messages:
            return None
        return dict(max(self.data.messages, key=lambda m: m["ts"]))

    def state(self) -> dict[str, Any]:
        return {k: dict(v) for k, v in self.data.state.items()}

    def counts(self) -> dict[str, Any]:
        runs = [a for a in self.data.activities if a["is_run"]]
        return {
            "runs": len(runs),
            "with_records": sum(1 for a in runs if a["has_records"]),
            "first_run": min((a["local_date"] for a in runs), default=None),
            "last_run": max((a["local_date"] for a in runs), default=None),
            "nights": sum(1 for w in self.data.wellness.values() if w["sleep_s"]),
            "logged": len(self.data.manual),
        }

    # every sport ---------------------------------------------------------------------------------

    def sport_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for a in [*self.data.activities, *self.data.manual]:
            counts[a["sport"]] = counts.get(a["sport"], 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))

    def _sport_totals(self, start: date, end: date) -> dict[str, Any]:
        """``thresy.analysis.weeks`` with ``by_sport`` over every family, logged sessions
        included."""
        from thresy.analysis import weeks
        from thresy.analysis.load_common import add_srpe

        groups: dict[str, list[dict[str, Any]]] = {}
        for a in self.data.activities:
            if start <= a["local_date"] <= end:
                groups.setdefault(a["sport"], []).append(a)
        by_sport = {
            sport: {"sport": sport, **_activity_sums(items)} for sport, items in groups.items()
        }
        logged: dict[str, list[dict[str, Any]]] = {}
        for m in self._logged(start, end):
            logged.setdefault(m["sport"], []).append(m)
        for sport, items in logged.items():
            by_sport[sport] = weeks._add(
                by_sport.get(sport), {"sport": sport, **_logged_sums(items)}
            )
        rows = list(by_sport.values())
        rows.sort(key=lambda r: (-float(r["time_s"]), r["sport"]))
        longest = [float(r["longest_m"]) for r in rows if r["longest_m"]]
        values = weeks._values(
            {
                "runs": sum(int(r["runs"]) for r in rows),
                "distance_m": sum(float(r["distance_m"]) for r in rows),
                "time_s": sum(float(r["time_s"]) for r in rows),
                "ascent_m": sum(float(r["ascent_m"]) for r in rows),
                "longest_m": max(longest) if longest else None,
                "manual_sessions": sum(int(r.get("manual_sessions") or 0) for r in rows),
                "srpe_load": reduce(add_srpe, (r.get("srpe_load") for r in rows), None),
                "without_rpe": sum(int(r.get("without_rpe") or 0) for r in rows),
            }
        )
        per_sport = []
        for r in rows:
            v = weeks._values(r)
            per_sport.append({"sport": r["sport"], "activities": v.pop("runs"), **v})
        return {
            "from": start,
            "to": end,
            **values,
            "activities": values["runs"],
            "per_sport": per_sport,
        }

    def sport_weeks(self, today: date, n_weeks: int) -> dict[str, Any]:
        from thresy.analysis.periods import same_day_last_year

        monday = today - timedelta(days=today.weekday())
        out = []
        for k in range(n_weeks - 1, -1, -1):
            start = monday - timedelta(weeks=k)
            end = min(start + timedelta(days=6), today)
            out.append({"week": start.isocalendar().week, **self._sport_totals(start, end)})
        return {
            "today": today,
            "runs_only": False,
            "weeks": out,
            "ytd": self._sport_totals(date(today.year, 1, 1), today),
            "ytd_last_year": self._sport_totals(
                date(today.year - 1, 1, 1), same_day_last_year(today)
            ),
            "sport": "all",
        }

    def activity_years(self, sport: str | None) -> list[dict[str, Any]]:
        years: dict[int, dict[str, Any]] = {}
        for a in self.data.activities:
            if sport is not None and a["sport"] != sport:
                continue
            year = a["local_date"].year
            y = years.setdefault(year, {"year": year, "count": 0, "time_s": 0.0, "distance_m": 0.0})
            y["count"] += 1
            y["time_s"] += _time_s(a) or 0.0
            y["distance_m"] += a["distance_m"] or 0.0
        for m in self.data.manual:
            if sport is not None and m["sport"] != sport:
                continue
            year = m["date"].year
            y = years.setdefault(year, {"year": year, "count": 0, "time_s": 0.0, "distance_m": 0.0})
            y["count"] += 1
            y["time_s"] += float(m["duration_s"])
            y["distance_m"] += m["distance_m"] or 0.0
        return sorted(years.values(), key=lambda y: -y["year"])

    def sessions(self, sport: str | None, since: date, until: date) -> list[dict[str, Any]]:
        rows = [
            {
                **{k: a[k] for k in SESSION_KEYS},
                "manual_id": None,
                "rpe": None,
                "srpe_load": None,
                "logged_kind": None,
                "note": None,
                "swim_speed_mps": self._swim_speed(a) if a["sport"] == "swim" else None,
                "manual": False,
            }
            for a in self.data.activities
            if since <= a["local_date"] <= until and (sport is None or a["sport"] == sport)
        ]
        for m in self.data.manual:
            if not since <= m["date"] <= until or (sport is not None and m["sport"] != sport):
                continue
            rows.append(
                {
                    "id": None,
                    "start_utc": None,
                    "start_local": datetime.combine(m["date"], m["start_time"])
                    if m["start_time"]
                    else None,
                    "local_date": m["date"],
                    "sport": m["sport"],
                    "type": m["kind"] or m["sport"],
                    "distance_m": m["distance_m"],
                    "duration_s": float(m["duration_s"]),
                    "moving_s": None,
                    "avg_hr": None,
                    "elev_gain_m": None,
                    "avg_power_w": None,
                    "has_records": False,
                    "source": "manual",
                    "name": None,
                    "manual_id": m["id"],
                    "rpe": m["rpe"],
                    "srpe_load": m["rpe"] * m["duration_s"] / 60 if m["rpe"] is not None else None,
                    "logged_kind": m["kind"],
                    "note": m["note"],
                    "swim_speed_mps": None,
                    "manual": True,
                }
            )
        # as the database: newest day first, then the latest start (none last), then the ids
        rows.sort(key=lambda r: (r["manual_id"] is None, r["manual_id"] or 0))
        rows.sort(key=lambda r: (r["id"] is None, r["id"] or 0))
        rows.sort(
            key=lambda r: (r["start_local"] is not None, r["start_local"] or datetime.min),
            reverse=True,
        )
        rows.sort(key=lambda r: r["local_date"], reverse=True)
        return rows

    def _swim_speed(self, a: dict[str, Any]) -> float | None:
        """The speed over the active lengths, as :meth:`swim` and the database source (None
        without lengths)."""
        from thresy.web.source import swim_speed

        active = [x for x in self.data.lengths.get(a["id"], []) if x["length_type"] == "active"]
        return swim_speed(
            len(active), float(sum(x["duration_s"] for x in active)), a.get("pool_length_m")
        )

    def sport_extras(self, activity_id: int) -> dict[str, Any]:
        from thresy.analysis.session_common import EXTRA_COLUMNS

        row = self._by_id[activity_id]
        return {
            **{k: row.get(k) for k in EXTRA_COLUMNS},
            "min_temp_c": None,
            "max_temp_c": None,
        }

    def sport_summary(
        self, activity: Activity, extras: dict[str, Any], df: pd.DataFrame
    ) -> dict[str, Any]:
        from thresy.web.source import summarize_sport

        return summarize_sport(_NoThresholds(), activity, extras, df)

    def swim(self, activity: Activity, extras: dict[str, Any]) -> dict[str, Any]:
        """``thresy.analysis.session_activity.swim_summary`` over the demo's lengths."""
        from thresy.analysis.output import speed_fields

        lengths = self.lengths(activity.id)
        active = [x for x in lengths if x["length_type"] == "active"]
        idle = [x for x in lengths if x["length_type"] == "idle"]
        active_s = float(sum(x["duration_s"] for x in active))
        by_stroke: dict[str, int] = {}
        for x in active:
            key = x["stroke"] or "unknown"
            by_stroke[key] = by_stroke.get(key, 0) + 1
        pool = extras.get("pool_length_m")
        speed = None
        pace_basis = None
        if active and pool and active_s > 0:
            speed = len(active) * pool / active_s
            pace_basis = "active lengths"
        else:
            time_s = activity.moving_s or activity.duration_s
            if activity.distance_m and time_s:
                speed = activity.distance_m / time_s
                pace_basis = "summary (distance / moving time)"
        return {
            "activity": activity.as_dict(),
            "sport": "swim",
            "swim": {
                "distance_m": activity.distance_m,
                "time_s": activity.duration_s,
                "moving_s": activity.moving_s,
                **speed_fields(speed, "swim"),
                "pace_basis": pace_basis,
                "pool_length_m": pool,
                "pool_length_unit": extras.get("pool_length_unit"),
                "lengths": {
                    "total": len(lengths),
                    "active": len(active),
                    "rest": len(idle),
                    "active_s": round(active_s, 1),
                    "rest_s": round(float(sum(x["duration_s"] for x in idle)), 1),
                    "by_stroke": dict(sorted(by_stroke.items(), key=lambda kv: (-kv[1], kv[0]))),
                },
                "garmin_active_lengths": extras.get("active_lengths"),
                "avg_swolf": extras.get("avg_swolf"),
                "avg_stroke_rate": extras.get("avg_stroke_rate"),
                "avg_strokes_per_length": extras.get("avg_strokes_per_length"),
                "strokes": extras.get("strokes"),
                "avg_hr": activity.avg_hr,
                "max_hr": activity.max_hr,
            },
        }

    def lengths(self, activity_id: int) -> list[dict[str, Any]]:
        return [dict(x) for x in self.data.lengths.get(activity_id, [])]

    def gear(self) -> dict[str, list[dict[str, Any]]]:
        kinds = {"shoes": ("SHOES", "SHOE", "RUNNING_SHOES"), "bikes": ("BIKE", "BICYCLE", "BIKES")}
        out = {}
        for view, types in kinds.items():
            rows = [
                {
                    "uuid": g["uuid"],
                    "name": g["name"],
                    "brand": g["brand"],
                    "model": g["model"],
                    "status": g["status"],
                    "first_use_date": g["first_use_date"],
                    "max_distance_km": g["max_distance_m"] / 1000 if g["max_distance_m"] else None,
                    "total_distance_km": g["total_distance_m"] / 1000
                    if g["total_distance_m"] is not None
                    else None,
                    "total_activities": g["total_activities"],
                    "retired": (g["status"] or "").upper() == "RETIRED",
                }
                for g in self.data.gear
                if (g["type"] or "").upper() in types
            ]
            rows.sort(key=lambda r: (r["name"] or "", r["uuid"]))
            rows.sort(key=lambda r: r["first_use_date"] or date.min, reverse=True)
            rows.sort(key=lambda r: r["retired"])
            out[view] = rows
        return out


SESSION_KEYS = (
    "id", "start_utc", "start_local", "local_date", "sport", "type", "distance_m", "duration_s",
    "moving_s", "avg_hr", "elev_gain_m", "avg_power_w", "has_records", "source", "name",
)  # fmt: skip


def _time_s(a: dict[str, Any]) -> float | None:
    """Moving time, else the timer time (as ``thresy.analysis.weeks``)."""
    return a["moving_s"] if a["moving_s"] else a["duration_s"]


def _activity_sums(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """A row of ``thresy.analysis.weeks``' activity query over these activities."""
    dists = [a["distance_m"] for a in rows if a["distance_m"] is not None]
    return {
        "runs": len(rows),
        "distance_m": float(sum(dists)),
        "time_s": float(sum(_time_s(a) or 0 for a in rows)),
        "ascent_m": float(sum(a["elev_gain_m"] or 0 for a in rows)),
        "longest_m": max(dists, default=None),
    }


def _logged_sums(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """A row of ``thresy.analysis.weeks``' query of logged sessions over these sessions."""
    dists = [m["distance_m"] for m in rows if m["distance_m"] is not None]
    rated = [m for m in rows if m["rpe"] is not None]
    return {
        "runs": len(rows),
        "distance_m": float(sum(dists)),
        "time_s": float(sum(m["duration_s"] for m in rows)),
        "ascent_m": 0.0,
        "longest_m": max(dists, default=None),
        "manual_sessions": len(rows),
        "srpe_load": float(sum(m["rpe"] * m["duration_s"] / 60 for m in rated)) if rated else None,
        "without_rpe": len(rows) - len(rated),
    }


class _NoThresholds:
    """A stand-in connection for the library functions that look up a stored threshold (FTP
    for IF and TSS): the demo athlete has stored none."""

    def execute(self, *args: Any, **kwargs: Any) -> _NoThresholds:
        return self

    def fetchone(self) -> None:
        return None

    def fetchall(self) -> list[Any]:
        return []


@lru_cache(maxsize=16)
def _simulated(
    activity_id: int, scenario: str, lang: str
) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    return simulate(build(scenario, lang).specs[activity_id])


@lru_cache(maxsize=16)
def _simulated_session(activity_id: int, scenario: str, lang: str) -> pd.DataFrame:
    return simulate_session(build(scenario, lang).sessions[activity_id])
