"""Training zones from the athlete's thresholds, and the time spent in each.

Zone models (the boundaries as fractions of the threshold they are built on):

* ``pct_max_hr`` (on ``max_hr``): Z1 < 60 %, Z2 60-70, Z3 70-80, Z4 80-90, Z5 >= 90 %.
* ``pct_lthr`` (on ``lthr``): Z1 < 85 %, Z2 85-90, Z3 90-95, Z4 95-100, Z5 >= 100 %.
* ``hrr`` (on ``max_hr`` and ``resting_hr``, Karvonen): resting + 60, 70, 80, 90 % of the
  reserve (max - resting) as the four boundaries.
* ``pct_ftp`` (on ``ftp_w``, Coggan): Z1 < 55 %, Z2 55-75, Z3 75-90, Z4 90-105, Z5 105-120,
  Z6 120-150, Z7 >= 150 %.
* ``pct_threshold_pace`` (on ``threshold_pace_s_per_km``, after Friel with his Z5a-c merged):
  pace as % of threshold pace, Z1 >= 129 %, Z2 114-129, Z3 106-114, Z4 100-106, Z5 < 100 %.

``pct_max_hr`` follows Garmin's default heart-rate zones and ``pct_lthr`` Friel's running
zones with Z5a-c merged. Every model's lowest and highest zone are open, so every sample with a
value falls into a zone. Boundaries are rounded to whole bpm, watts and seconds per km; a zone
holds values from its ``low`` (inclusive) to its ``high`` (exclusive). Pace zones run the other
way: Z1 is the slowest, so its ``low`` is the largest number of seconds per km.

**Which heart-rate model** when none is asked for (:func:`default_hr_model`): a stored value
beats an observed one. ``pct_lthr`` when an LTHR is in force for the sport (any stored source);
else ``hrr`` when maximum and resting heart rate are both stored (not observed); else
``pct_max_hr`` (:data:`DEFAULT_MODELS`), on the stored maximum heart rate or, without one, the
observed fallback of :mod:`thresy.analysis.thresholds` (labelled ``observed``, never treated as
measured). Power and pace have one model each.

Standard library and psycopg only (no pandas), so the bridge can use it.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import psycopg

from thresy.analysis import thresholds as th
from thresy.sports import PACE_PER_KM, display_metric

PCT_MAX_HR: tuple[float, ...] = (0.60, 0.70, 0.80, 0.90)
PCT_LTHR: tuple[float, ...] = (0.85, 0.90, 0.95, 1.00)
HRR: tuple[float, ...] = (0.60, 0.70, 0.80, 0.90)
PCT_FTP: tuple[float, ...] = (0.55, 0.75, 0.90, 1.05, 1.20, 1.50)
PCT_THRESHOLD_PACE: tuple[float, ...] = (1.29, 1.14, 1.06, 1.00)
"""Pace as a multiple of threshold pace, slowest boundary first."""

HR_MODELS: tuple[str, ...] = ("pct_max_hr", "pct_lthr", "hrr")
MODELS: dict[str, tuple[str, ...]] = {
    "hr": HR_MODELS,
    "power": ("pct_ftp",),
    "pace": ("pct_threshold_pace",),
}
DEFAULT_MODELS: dict[str, str] = {
    "hr": "pct_max_hr",
    "power": "pct_ftp",
    "pace": "pct_threshold_pace",
}
"""The model per kind when none is asked for. For heart rate this is the last resort:
:func:`default_hr_model` prefers ``pct_lthr`` and ``hrr`` when their thresholds are stored."""
HR_MODEL_PREFERENCE: tuple[str, ...] = ("pct_lthr", "hrr", "pct_max_hr")
"""The heart-rate models in the order :func:`default_hr_model` tries them."""

UNITS: dict[str, str] = {"hr": "bpm", "power": "w", "pace": "s_per_km"}
"""The unit of each kind's boundaries; JSON keys carry it (``low_bpm``, ``high_w``, ...)."""


@dataclass(frozen=True)
class Zone:
    n: int
    low: float | None
    """Inclusive lower boundary; None = open."""
    high: float | None
    """Exclusive upper boundary; None = open."""

    @property
    def name(self) -> str:
        return f"Z{self.n}"

    def contains(self, value: float) -> bool:
        return (self.low is None or value >= self.low) and (self.high is None or value < self.high)


@dataclass(frozen=True)
class ZoneSet:
    """The zones of one model for one kind (``hr``, ``power``, ``pace``)."""

    kind: str
    model: str
    zones: tuple[Zone, ...]
    basis: tuple[th.Threshold, ...] = field(default=())
    """The thresholds the boundaries were built on, with their sources."""

    @property
    def unit(self) -> str:
        return UNITS[self.kind]

    @property
    def source(self) -> str:
        """The sources of the basis, e.g. ``manual`` or ``manual+observed``."""
        return "+".join(dict.fromkeys(t.source for t in self.basis)) or "given"

    def zone_of(self, value: float | None) -> Zone | None:
        if value is None or not math.isfinite(value):
            return None
        for zone in self.zones:
            if zone.contains(value):
                return zone
        return None

    def as_dict(self) -> dict[str, Any]:
        unit = self.unit
        return {
            "kind": self.kind,
            "model": self.model,
            "unit": unit,
            "source": self.source,
            "basis": [t.as_dict() for t in self.basis],
            "zones": [
                {"zone": z.n, "name": z.name, f"low_{unit}": z.low, f"high_{unit}": z.high}
                for z in self.zones
            ],
        }


def _ascending(
    kind: str, model: str, bounds: Sequence[float], basis: Iterable[th.Threshold]
) -> ZoneSet:
    edges = [float(round(b)) for b in bounds]
    lows: list[float | None] = [None, *edges]
    highs: list[float | None] = [*edges, None]
    zones = tuple(Zone(i + 1, lo, hi) for i, (lo, hi) in enumerate(zip(lows, highs, strict=True)))
    return ZoneSet(kind, model, zones, tuple(basis))


def _need(value: float | None, what: str) -> float:
    if value is None or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{what} must be a positive number, not {value!r}")
    return float(value)


def hr_pct_max(max_hr: float, basis: Iterable[th.Threshold] = ()) -> ZoneSet:
    """Heart-rate zones as % of maximum heart rate (:data:`PCT_MAX_HR`)."""
    top = _need(max_hr, "max_hr")
    return _ascending("hr", "pct_max_hr", [f * top for f in PCT_MAX_HR], basis)


def hr_pct_lthr(lthr: float, basis: Iterable[th.Threshold] = ()) -> ZoneSet:
    """Heart-rate zones as % of lactate threshold heart rate (:data:`PCT_LTHR`)."""
    ref = _need(lthr, "lthr")
    return _ascending("hr", "pct_lthr", [f * ref for f in PCT_LTHR], basis)


def hr_reserve(max_hr: float, resting_hr: float, basis: Iterable[th.Threshold] = ()) -> ZoneSet:
    """Heart-rate zones from the heart-rate reserve (Karvonen, :data:`HRR`)."""
    top, rest = _need(max_hr, "max_hr"), _need(resting_hr, "resting_hr")
    if rest >= top:
        raise ValueError(f"resting_hr {rest:g} is not below max_hr {top:g}")
    return _ascending("hr", "hrr", [rest + f * (top - rest) for f in HRR], basis)


def power_pct_ftp(ftp_w: float, basis: Iterable[th.Threshold] = ()) -> ZoneSet:
    """Power zones as % of FTP (Coggan, :data:`PCT_FTP`)."""
    ref = _need(ftp_w, "ftp_w")
    return _ascending("power", "pct_ftp", [f * ref for f in PCT_FTP], basis)


def pace_pct_threshold(threshold_s_per_km: float, basis: Iterable[th.Threshold] = ()) -> ZoneSet:
    """Pace zones from threshold pace (:data:`PCT_THRESHOLD_PACE`); Z1 is the slowest."""
    ref = _need(threshold_s_per_km, "threshold_pace_s_per_km")
    edges = [float(round(f * ref)) for f in PCT_THRESHOLD_PACE]  # slowest first
    highs: list[float | None] = [None, *edges]
    lows: list[float | None] = [*edges, None]
    zones = tuple(Zone(i + 1, lo, hi) for i, (lo, hi) in enumerate(zip(lows, highs, strict=True)))
    return ZoneSet("pace", "pct_threshold_pace", zones, tuple(basis))


# Time in zones ----------------------------------------------------------------------------------


def time_in_zones(
    zone_set: ZoneSet,
    values: Sequence[float | None],
    durations: float | Sequence[float] = 1.0,
) -> dict[str, Any]:
    """Time spent in each zone by a series of samples.

    ``values`` are in the zone set's unit (bpm, W, s/km); None or NaN counts as missing, so pass
    None for samples that should not count (standing still in a pace series, a flagged heart
    rate). ``durations`` is the seconds each sample stands for: one number for all (1 s
    records), or one per sample (e.g. the time to the next sample, without watch pauses).
    Returns the zones with ``time_s`` and ``share`` (of the time with a value), plus
    ``total_s`` (time with a value) and ``missing_s``."""
    n = len(values)
    if isinstance(durations, int | float):
        weights: Sequence[float] = [float(durations)] * n
    else:
        weights = durations
        if len(weights) != n:
            raise ValueError(f"{n} values but {len(weights)} durations")
    per_zone = [0.0] * len(zone_set.zones)
    missing = 0.0
    for value, dt in zip(values, weights, strict=True):
        zone = zone_set.zone_of(value)
        if zone is None:
            missing += dt
        else:
            per_zone[zone.n - 1] += dt
    total = sum(per_zone)
    zones = [
        {
            **entry,
            "time_s": round(seconds, 1),
            "share": round(seconds / total, 3) if total else None,
        }
        for entry, seconds in zip(zone_set.as_dict()["zones"], per_zone, strict=True)
    ]
    return {
        "kind": zone_set.kind,
        "model": zone_set.model,
        "source": zone_set.source,
        "zones": zones,
        "total_s": round(total, 1),
        "missing_s": round(missing, 1),
    }


# Zones in force -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class ZonesInForce:
    """The zones in force for a sport on a day; a kind without the thresholds it needs is None,
    with the reason in ``missing``."""

    sport: str | None
    day: date
    hr: ZoneSet | None
    power: ZoneSet | None
    pace: ZoneSet | None
    missing: Mapping[str, str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "sport": self.sport,
            "day": self.day,
            "hr": self.hr.as_dict() if self.hr else None,
            "power": self.power.as_dict() if self.power else None,
            "pace": self.pace.as_dict() if self.pace else None,
            "missing": dict(self.missing),
        }


def build_hr(model: str, values: Mapping[str, th.Threshold | None]) -> ZoneSet | str:
    """Heart-rate zones of ``model`` from resolved thresholds, or the reason they cannot be
    built."""
    max_hr, lthr, resting = values.get("max_hr"), values.get("lthr"), values.get("resting_hr")
    if model == "pct_max_hr":
        return hr_pct_max(max_hr.value, [max_hr]) if max_hr else "no max_hr stored or observed"
    if model == "pct_lthr":
        return hr_pct_lthr(lthr.value, [lthr]) if lthr else "no lthr stored"
    if model == "hrr":
        if not max_hr or not resting:
            return "hrr needs max_hr and resting_hr (stored or observed)"
        try:
            return hr_reserve(max_hr.value, resting.value, [max_hr, resting])
        except ValueError as exc:
            return str(exc)
    raise ValueError(f"unknown heart-rate model {model!r}; use one of {', '.join(HR_MODELS)}")


def _stored(t: th.Threshold | None) -> bool:
    return t is not None and t.source != th.OBSERVED


def default_hr_model(values: Mapping[str, th.Threshold | None]) -> tuple[str, str]:
    """The heart-rate model to use when none is asked for, and why, from the resolved
    ``lthr``, ``max_hr`` and ``resting_hr``: a stored value beats an observed one.

    ``pct_lthr`` when an LTHR is in force (LTHR is never observed); else ``hrr`` when maximum
    and resting heart rate are both stored; else ``pct_max_hr`` (on an observed maximum when
    none is stored)."""
    lthr, max_hr, resting = values.get("lthr"), values.get("max_hr"), values.get("resting_hr")
    if lthr is not None:
        where = f"for {lthr.sport}" if lthr.sport else "for every sport"
        return "pct_lthr", f"lthr is stored {where} ({lthr.source})"
    if _stored(max_hr) and _stored(resting):
        return "hrr", "no lthr stored; max_hr and resting_hr are both stored"
    if max_hr is None:
        return "pct_max_hr", "no lthr stored, and no max_hr stored or observed"
    if max_hr.source == th.OBSERVED:
        return "pct_max_hr", "no lthr or max_hr stored; max_hr is observed"
    return "pct_max_hr", "no lthr stored; resting_hr is not stored, so no heart-rate reserve"


def zones_in_force(
    conn: psycopg.Connection[Any],
    sport: str | None,
    day: date,
    *,
    hr_model: str | None = None,
) -> ZonesInForce:
    """The zones for ``sport`` (None: from the values for every sport only) on ``day``, built
    from the thresholds in force then (:func:`thresy.analysis.thresholds.resolve`, observed
    fallbacks included), each with its basis and source.

    Heart rate: ``hr_model``, else :func:`default_hr_model` (a stored LTHR, then stored maximum
    and resting heart rate, then the maximum heart rate, observed if need be). Power: from
    ``ftp_w`` for the sport. Pace: from ``threshold_pace_s_per_km``, only for sports shown as
    pace per km (run, walk)."""
    if hr_model is not None and hr_model not in HR_MODELS:
        known = ", ".join(HR_MODELS)
        raise ValueError(f"unknown heart-rate model {hr_model!r}; use one of {known}")
    needed = {"max_hr", "lthr", "resting_hr", "ftp_w", "threshold_pace_s_per_km"}
    values = {name: th.resolve(conn, name, day, sport) for name in sorted(needed)}
    model = hr_model or default_hr_model(values)[0]
    missing: dict[str, str] = {}
    hr = build_hr(model, values)
    if isinstance(hr, str):
        missing["hr"], hr = hr, None
    ftp = values["ftp_w"]
    power = power_pct_ftp(ftp.value, [ftp]) if ftp else None
    if power is None:
        missing["power"] = "no ftp_w stored" + (f" for {sport}" if sport else "")
    pace = None
    if sport is not None and display_metric(sport) == PACE_PER_KM:
        threshold = values["threshold_pace_s_per_km"]
        if threshold:
            pace = pace_pct_threshold(threshold.value, [threshold])
        else:
            missing["pace"] = f"no threshold_pace_s_per_km stored for {sport}"
    else:
        missing["pace"] = "pace zones are for run and walk"
    return ZonesInForce(sport, day, hr, power, pace, missing)


def zones_text(zone_set: ZoneSet) -> str:
    """One line: ``HR zones (pct_max_hr; max_hr 190 bpm manual) bpm: Z1 <114 · Z2 114-132 · …``."""
    label = {"hr": "HR", "power": "power", "pace": "pace"}[zone_set.kind]
    basis = ", ".join(f"{t.metric} {t.text} {t.source}" for t in zone_set.basis)

    def show(value: float | None) -> str:
        if value is None:
            return ""
        if zone_set.kind == "pace":
            total = round(value)
            return f"{total // 60}:{total % 60:02d}"
        return f"{value:.0f}"

    parts = []
    for z in zone_set.zones:
        if z.low is None:
            text = f"<{show(z.high)}" if zone_set.kind != "pace" else f"faster than {show(z.high)}"
        elif z.high is None:
            text = f">={show(z.low)}" if zone_set.kind != "pace" else f"{show(z.low)} or slower"
        else:
            hi = z.high - 1 if zone_set.kind != "pace" else z.high
            text = f"{show(z.low)}-{show(hi)}"
        parts.append(f"{z.name} {text}")
    unit = {"hr": " bpm", "power": " W", "pace": " /km"}[zone_set.kind]
    head = f"{zone_set.model}; {basis}" if basis else zone_set.model
    return f"{label} zones ({head}){unit}: " + " · ".join(parts)
