"""Apple Health data, as an app or a shortcut on the iPhone sends it (docs/apple-health.md).

Apple Health has no server to ask: the data leaves the phone only when something on it sends them.
:func:`parse` reads the JSON of the app Health Auto Export (its export versions 1 and 2) and the
lines of an iPhone Shortcut, :func:`store` writes it. The same days are sent again and again, so
every rule here is made for repeats:

* **Days.** A metric's points are combined per local day of the phone: totals added up, resting
  heart rate and the like averaged, weight and VO2max the last one. Totals never decrease (a
  day sent in the morning is partial), other values are replaced by the newer ones. All of
  them go to ``apple_health_daily``; steps, resting heart rate, active calories and floors
  also to ``wellness_daily``.
* **Nights** are filed under the day of waking up, like Garmin's. The longer version of a night
  stays: an export that begins at midnight holds only the second half of its first night.
* **Workouts** become activities with ``source = 'apple_health'``. The id comes from the start
  time, so a workout sent again updates its own row.
* **Garmin first.** A night or a day's summary that did not come from Apple Health is never
  touched, and a workout that overlaps a stored activity is left out: with both on one wrist,
  or a Garmin watch that also writes into Apple Health, it is the same session.

Everything is translated into the payload shapes that :mod:`thresy.store` takes, so the store's
rules hold here too, and is marked with ``"source": "apple_health"`` there. Only the metrics of
:data:`METRICS`, sleep and workouts are read. Whatever else the app sends (cycle, medication,
nutrition, blood glucose, symptoms, ...), the names of the devices and the routes of workouts
are neither stored nor logged.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from thresy import store as db_store
from thresy.store import Conn

SOURCE = "apple_health"

ID_BASE = 4_000_000_000_000_000
"""Activity ids are this plus the start in Unix seconds: far above Garmin's ids (11 digits
today) and still exact as a JavaScript number (below 2**53)."""

NEW_ACTIVITY_MAX_AGE = timedelta(hours=48)
"""``new_activity`` only for workouts that began at most this long ago, as in the sync."""

SLEEP_GAP = timedelta(hours=2)
"""Sleep segments further apart than this belong to different sleeps (a nap, the next night)."""


class PayloadError(ValueError):
    """The input is not an export of Health Auto Export, nor what a shortcut sends."""


# Units ----------------------------------------------------------------------------------------

METRES = {"m": 1.0, "km": 1000.0, "mi": 1609.344, "yd": 0.9144, "ft": 0.3048, "cm": 0.01}
KILOCALORIES = {"kcal": 1.0, "cal": 1.0, "kj": 1 / 4.184}  # "Cal" is Apple's kilocalorie
KILOGRAMS = {"kg": 1.0, "g": 0.001, "lb": 0.45359237, "lbs": 0.45359237, "st": 6.35029318}
MINUTES = {"min": 1.0, "hr": 60.0, "h": 60.0, "s": 1 / 60}
MILLISECONDS = {"ms": 1.0, "s": 1000.0}
PERCENT = {"%": 1.0}
"""A share of at most 1 is read as a fraction (0.97 is 97 %), see :func:`_convert`."""


@dataclass(frozen=True)
class Metric:
    column: str
    """The column of ``apple_health_daily``."""
    combine: str
    """How the points of a day become one number: ``sum``, ``mean`` or ``last``."""
    low: float
    high: float
    """Values outside this range are measuring or unit errors and are left out."""
    units: Mapping[str, float] | None = None
    """Unit (lower case) -> factor to the column's unit; None: the metric has only one unit."""


METRICS: dict[str, Metric] = {
    "step_count": Metric("steps", "sum", 0, 300_000),
    "walking_running_distance": Metric("distance_m", "sum", 0, 500_000, METRES),
    "active_energy": Metric("active_kcal", "sum", 0, 30_000, KILOCALORIES),
    "apple_exercise_time": Metric("exercise_min", "sum", 0, 1440, MINUTES),
    "apple_stand_hour": Metric("stand_hours", "sum", 0, 24),
    "flights_climbed": Metric("floors_up", "sum", 0, 2000),
    "resting_heart_rate": Metric("resting_hr", "mean", 20, 200),
    "heart_rate_variability": Metric("hrv_sdnn_ms", "mean", 1, 500, MILLISECONDS),
    "blood_oxygen_saturation": Metric("spo2_pct", "mean", 50, 100, PERCENT),
    "respiratory_rate": Metric("respiratory_rate", "mean", 4, 60),
    "vo2_max": Metric("vo2max", "last", 5, 100),
    "weight_body_mass": Metric("weight_kg", "last", 20, 400, KILOGRAMS),
    "body_fat_percentage": Metric("body_fat_pct", "last", 2, 75, PERCENT),
}
"""The metrics read, by the name Health Auto Export gives them."""

ALIASES = {
    "active_energy_burned": "active_energy",
    "body_mass": "weight_body_mass",
    "distance": "walking_running_distance",
    "exercise_time": "apple_exercise_time",
    "heart_rate_variability_sdnn": "heart_rate_variability",
    "oxygen_saturation": "blood_oxygen_saturation",
    "stand_hour": "apple_stand_hour",
    "steps": "step_count",
    "vo2max": "vo2_max",
}

COLUMNS = tuple(m.column for m in METRICS.values())
TOTALS = frozenset(m.column for m in METRICS.values() if m.combine == "sum")


def _number(value: Any) -> float | None:
    """A finite number, also as the text a shortcut makes of it: ``52,5`` on a German iPhone."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    if isinstance(value, str) and "." not in value:
        value = value.replace(",", ".")
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _convert(value: Any, unit: Any, units: Mapping[str, float] | None) -> float | None:
    """``value`` in the unit that ``units`` leads to; None for a unit it does not know."""
    number = _number(value)
    if number is None or units is None:
        return number
    factor = units.get(str(unit or "").strip().lower())
    if factor is None:
        return None
    if units is PERCENT and number <= 1:
        factor = 100
    return number * factor


def _within(value: float | None, low: float, high: float) -> float | None:
    return value if value is not None and low <= value <= high else None


# Times ----------------------------------------------------------------------------------------

_TIME = re.compile(
    r"(\d{4}-\d\d-\d\d)(?:[T ](\d\d:\d\d(?::\d\d)?)(?:\.\d+)?\s*(Z|[+-]\d\d:?\d\d)?)?"
)


def _time(value: Any, zone: ZoneInfo) -> datetime | None:
    """``2030-01-02 07:00:00 +0100`` as an aware datetime in the phone's own offset; without an
    offset (or without a time) in ``zone``. ``.date()`` is therefore the phone's local day."""
    match = _TIME.fullmatch(value.strip()) if isinstance(value, str) else None
    if match is None:
        return None
    day, clock, offset = match.groups()
    try:
        parsed = datetime.fromisoformat(f"{day}T{clock or '00:00'}{offset or ''}")
        parsed = parsed if parsed.tzinfo else parsed.replace(tzinfo=zone)
        parsed.astimezone(UTC)  # OverflowError at the edges of the calendar
    except (ValueError, OverflowError):
        return None
    return parsed


def _epoch_ms(value: datetime, *, local: bool) -> int:
    """Garmin's two ways to write a time: milliseconds since 1970 of the moment, or of the
    clock on the wall."""
    moment = value.replace(tzinfo=UTC) if local else value
    return int(moment.timestamp() * 1000)


# The payload ----------------------------------------------------------------------------------


@dataclass
class Parsed:
    """What one export holds, in thresy's terms."""

    days: dict[date, dict[str, float]] = field(default_factory=dict)
    """Local day -> column of ``apple_health_daily`` -> value."""
    nights: dict[date, dict[str, Any]] = field(default_factory=dict)
    """Wake date -> sleep payload in Garmin's shape."""
    workouts: list[dict[str, Any]] = field(default_factory=list)
    """Activity summaries in Garmin's shape."""
    ignored_metrics: int = 0
    """How many metrics thresy does not read."""
    unusable: int = 0
    """Points, nights and workouts left out: no date, an unknown unit, an impossible value."""


def _objects(value: Any) -> list[Mapping[str, Any]]:
    return [x for x in value if isinstance(x, Mapping)] if isinstance(value, list) else []


def parse(payload: Any, zone: ZoneInfo) -> Parsed:
    """Read one export. ``zone`` is for times sent without an offset. Raises
    :class:`PayloadError` when ``payload`` is something else."""
    out = Parsed()
    if isinstance(payload, Mapping) and isinstance(payload.get("samples"), str):
        payload = {"metrics": _metrics_of_lines(payload["samples"], out)}
    data = payload.get("data", payload) if isinstance(payload, Mapping) else None
    if not isinstance(data, Mapping) or not any(
        isinstance(data.get(part), list) for part in ("metrics", "workouts")
    ):
        raise PayloadError(
            'not an export of Health Auto Export: expected {"data": {"metrics": [...],'
            ' "workouts": [...]}}, or {"samples": "..."} from a shortcut'
        )
    for metric in _objects(data.get("metrics")):
        name = str(metric.get("name") or "").strip().lower()
        known = METRICS.get(ALIASES.get(name, name))
        if name == "sleep_analysis":
            _parse_sleep(out, metric, zone)
        elif known is not None:
            _parse_metric(out, known, metric, zone)
        else:
            out.ignored_metrics += 1
    for workout in _objects(data.get("workouts")):
        summary = _activity(workout, zone)
        if summary is None:
            out.unusable += 1
        else:
            out.workouts.append(summary)
    return out


LINE = ("type", "start", "end", "value", "unit", "source")
"""What a line of a shortcut holds, separated by ``|``. The source is last: its name is free."""


def _metrics_of_lines(samples: str, out: Parsed) -> list[dict[str, Any]]:
    """The metrics in a shortcut's lines, one line a sample, as Health Auto Export has them."""
    metrics: dict[tuple[str, str], dict[str, Any]] = {}
    for text in samples.splitlines():
        parts = tuple(part.strip() for part in text.split("|", len(LINE) - 1))
        if parts == LINE or not text.strip():
            continue
        if len(parts) != len(LINE):
            out.unusable += 1
            continue
        line = dict(zip(LINE, parts, strict=True))
        name = "sleep_analysis" if line["type"] == "sleep" else line["type"]
        metric = metrics.setdefault(
            (name, line["unit"]), {"name": name, "units": line["unit"], "data": []}
        )
        point = {"date": line["start"], "qty": line["value"]}
        metric["data"].append(line if name == "sleep_analysis" else point)
    return list(metrics.values())


def _parse_metric(out: Parsed, metric: Metric, sent: Mapping[str, Any], zone: ZoneInfo) -> None:
    points: dict[date, list[tuple[datetime, float]]] = defaultdict(list)
    for point in _objects(sent.get("data")):
        at = _time(point.get("date"), zone)
        value = _convert(point.get("qty", point.get("Avg")), sent.get("units"), metric.units)
        if at is None or value is None or value < 0:
            out.unusable += 1
        else:
            points[at.date()].append((at, value))
    for day, found in points.items():
        numbers = [value for _, value in found]
        if metric.combine == "sum":
            value = math.fsum(numbers)
        elif metric.combine == "mean":
            value = math.fsum(numbers) / len(numbers)
        else:
            value = max(found)[1]
        if _within(value, metric.low, metric.high) is None:
            out.unusable += 1
        else:
            out.days.setdefault(day, {})[metric.column] = value


# Sleep ----------------------------------------------------------------------------------------

# Apple's stages -> Garmin's activityLevel (store.SLEEP_STAGES); core sleep is light sleep.
# "asleep" and "unspecified" (a phone or an older watch) are sleep without a known stage.
_LEVELS = {"deep": 0, "core": 1, "rem": 2, "awake": 3, "asleep": None}

# A shortcut sends the stage in the language of the phone. The first match wins: "Kernschlaf" is
# core sleep, and "Schlaf" alone is sleep.
_STAGES = (
    ("deep", ("deep", "tief")),
    ("core", ("core", "kern")),
    ("rem", ("rem",)),
    ("awake", ("awake", "wach")),
    ("in bed", ("bed", "bett")),
    ("asleep", ("asleep", "unspecified", "schlaf")),
)


def _stage(value: Any) -> str | None:
    said = str(value).casefold()
    return next((s for s, words in _STAGES if any(word in said for word in words)), None)


def _parse_sleep(out: Parsed, sent: Mapping[str, Any], zone: ZoneInfo) -> None:
    points = _objects(sent.get("data"))
    segments = [p for p in points if "value" in p]
    nights = [_summed_night(p, sent.get("units"), zone) for p in points if "value" not in p]
    nights += _nights_of_segments(segments, zone)
    for night in nights:
        if night is None:
            out.unusable += 1
            continue
        day = date.fromisoformat(night["dailySleepDTO"]["calendarDate"])
        if day not in out.nights or _sleep_s(night) > _sleep_s(out.nights[day]):
            out.nights[day] = night


def _sleep_s(night: Mapping[str, Any]) -> int:
    return night["dailySleepDTO"]["sleepTimeSeconds"]


def _night(
    wake_date: date,
    start: datetime | None,
    end: datetime | None,
    asleep_s: float,
    stages_s: Mapping[str, float],
) -> dict[str, Any] | None:
    if _within(asleep_s, 60, 24 * 3600) is None:
        return None
    dto: dict[str, Any] = {
        "calendarDate": wake_date.isoformat(),
        "sleepTimeSeconds": round(asleep_s),
    }
    # Without any stage the zeros mean "not measured".
    if any(stages_s.get(stage) for stage in ("deep", "core", "rem")):
        dto["deepSleepSeconds"] = round(stages_s.get("deep", 0))
        dto["lightSleepSeconds"] = round(stages_s.get("core", 0))
        dto["remSleepSeconds"] = round(stages_s.get("rem", 0))
    if stages_s.get("awake") is not None:
        dto["awakeSleepSeconds"] = round(stages_s["awake"])
    for name, at in (("sleepStart", start), ("sleepEnd", end)):
        if at is not None:
            dto[f"{name}TimestampGMT"] = _epoch_ms(at, local=False)
            dto[f"{name}TimestampLocal"] = _epoch_ms(at, local=True)
    return {"source": SOURCE, "dailySleepDTO": dto}


def _summed_night(point: Mapping[str, Any], unit: Any, zone: ZoneInfo) -> dict[str, Any] | None:
    """A night the app has already added up (its setting "Summarize Data", the default)."""
    seconds = {k: v * 60 for k, v in MINUTES.items()}
    stages = {
        stage: value
        for stage in ("deep", "core", "rem", "awake")
        if (value := _convert(point.get(stage), unit or "hr", seconds)) is not None
    }
    staged = math.fsum(stages.get(s, 0) for s in ("deep", "core", "rem"))
    total = _convert(point.get("totalSleep"), unit or "hr", seconds)
    asleep = _convert(point.get("asleep"), unit or "hr", seconds)
    start = _time(point.get("sleepStart"), zone)
    end = _time(point.get("sleepEnd"), zone)
    woke = end or _time(point.get("inBedEnd"), zone) or _time(point.get("date"), zone)
    if woke is None:
        return None
    return _night(woke.date(), start, end, total or staged or asleep or 0, stages)


def _nights_of_segments(
    points: Iterable[Mapping[str, Any]], zone: ZoneInfo
) -> list[dict[str, Any] | None]:
    """Nights from single sleep segments ("Summarize Data" off). A phone and a watch may both
    have recorded the night: every source is added up on its own, and for each morning the one
    with stages, then the longest sleep, is taken. Shorter sleeps of the day are naps."""
    by_source: dict[str, list[tuple[datetime, datetime, str]]] = defaultdict(list)
    unusable: list[dict[str, Any] | None] = []
    for point in points:
        stage = _stage(point["value"])
        start = _time(point.get("startDate") or point.get("start"), zone)
        end = _time(point.get("endDate") or point.get("end"), zone)
        if stage == "in bed":
            continue
        if stage is None or start is None or end is None or end <= start:
            unusable.append(None)
            continue
        by_source[str(point.get("source"))].append((start, end, stage))

    best: dict[date, dict[str, Any]] = {}
    for segments in by_source.values():
        sleeps: list[list[tuple[datetime, datetime, str]]] = []
        for segment in sorted(segments):
            if sleeps and segment[0] - max(s[1] for s in sleeps[-1]) <= SLEEP_GAP:
                sleeps[-1].append(segment)
            else:
                sleeps.append([segment])
        for sleep in sleeps:
            asleep = [s for s in sleep if s[2] != "awake"]
            if not asleep:
                continue
            start, end = asleep[0][0], max(s[1] for s in asleep)
            seconds: dict[str, float] = defaultdict(float)
            levels = []
            for a, b, stage in sleep:
                if a < start or b > end:
                    continue  # awake before falling asleep or after waking up
                seconds[stage] += (b - a).total_seconds()
                if _LEVELS[stage] is not None:
                    levels.append(
                        {
                            "startGMT": _epoch_ms(a, local=False),
                            "endGMT": _epoch_ms(b, local=False),
                            "activityLevel": _LEVELS[stage],
                        }
                    )
            total = math.fsum(v for stage, v in seconds.items() if stage != "awake")
            night = _night(end.date(), start, end, total, seconds)
            if night is None:
                continue
            staged = "deepSleepSeconds" in night["dailySleepDTO"]
            if staged:
                night["sleepLevels"] = levels
            other = best.get(end.date())
            if other is None or (staged, total) > ("sleepLevels" in other, _sleep_s(other)):
                best[end.date()] = night
    return [*best.values(), *unusable]


# Workouts -------------------------------------------------------------------------------------

# Workout name -> Garmin type key (thresy.sports). A rule matches when a word of the name begins
# with one of its parts; the first match wins ("cross country skiing" before "skiing"). The app
# names Apple's workout types in English; the German parts are for phones where it does not.
_TYPES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("multi_sport", ("swim bike run", "triathlon")),
    ("transition_v2", ("transition",)),
    ("wheelchair_push_run", ("wheelchair run",)),
    ("wheelchair_push_walk", ("wheelchair walk",)),
    ("skating", ("skating", "schlittschuh", "eislauf")),
    ("cross_country_skiing_ws", ("cross country ski", "langlauf")),
    ("resort_snowboarding", ("snowboard",)),
    ("resort_skiing", ("ski",)),
    ("hiit", ("high intensity", "hiit", "intervall")),
    ("strength_training", ("strength", "kraft", "core training", "rumpf")),
    ("elliptical", ("elliptical", "ellipsentrainer", "crosstrainer")),
    ("stair_climbing", ("stair", "step training", "treppe")),
    ("rowing", ("row", "ruder")),
    ("paddling", ("paddl", "paddel")),
    ("rock_climbing", ("climb", "kletter")),
    ("hiking", ("hik", "wander")),
    ("open_water_swimming", ("open water", "freiwasser")),
    ("lap_swimming", ("pool swim", "beckenschwimmen")),
    ("swimming", ("swim", "schwimm")),
    ("hand_cycling", ("hand cycling",)),
    ("cycling", ("cycl", "bike", "biking", "radfahren", "radeln")),
    ("running", ("run", "treadmill", "lauf")),
    ("walking", ("walk", "gehen", "spazier")),
    ("yoga", ("yoga",)),
    ("pilates", ("pilates",)),
    ("stretching", ("flexibility", "stretching", "cooldown", "mind and body", "tai chi", "dehn")),
    ("indoor_cardio", ("cardio", "jump rope", "seilspringen")),
)
_INDOOR = {"running": "indoor_running", "cycling": "indoor_cycling", "rowing": "indoor_rowing"}


def type_key(name: str, *, indoor: bool = False) -> str:
    """The Garmin type key for an Apple workout name; a name no rule knows ("Tennis") becomes
    its own key, which :func:`thresy.sports.sport_of` files under ``other``."""
    plain = unicodedata.normalize("NFKD", name.casefold().replace("&", " and "))
    words = " ".join(re.findall(r"[a-z0-9]+", plain.encode("ascii", "ignore").decode()))
    for key, parts in _TYPES:
        if any(f" {part}" in f" {words}" for part in parts):
            inside = indoor or any(w in words for w in ("indoor", "treadmill", "laufband"))
            return _INDOOR.get(key, key) if inside else key
    return words.replace(" ", "_") or "other"


def _quantity(value: Any, units: Mapping[str, float] | None = None) -> float | None:
    """A number, ``{"qty": 5.2, "units": "km"}``, or a series of those added up."""
    if isinstance(value, list):
        parts = [q for x in _objects(value) if (q := _quantity(x, units)) is not None]
        return math.fsum(parts) if parts else None
    if isinstance(value, Mapping):
        return _convert(value.get("qty"), value.get("units"), units)
    return _number(value) if units is None else None


def _first(*values: float | None) -> float | None:
    return next((v for v in values if v is not None), None)


def _activity(workout: Mapping[str, Any], zone: ZoneInfo) -> dict[str, Any] | None:
    """A workout as a Garmin activity summary (export versions 1 and 2), or None."""
    start, end = _time(workout.get("start"), zone), _time(workout.get("end"), zone)
    if start is None or start.timestamp() < 0:
        return None
    elapsed = (end - start).total_seconds() if end is not None else None
    duration = _within(_number(workout.get("duration")), 1, 14 * 86400) or elapsed
    if _within(duration, 1, 14 * 86400) is None:
        return None

    def part(key: str) -> Mapping[str, Any]:
        value = workout.get(key)
        return value if isinstance(value, Mapping) else {}

    beats = [
        (low, avg, high)
        for x in _objects(workout.get("heartRateData"))
        if (avg := _number(x.get("Avg", x.get("qty")))) is not None
        for low, high in [(_number(x.get("Min")), _number(x.get("Max")))]
    ]
    avg_hr = _first(
        _quantity(part("heartRate").get("avg")),
        _quantity(workout.get("avgHeartRate")),
        math.fsum(b[1] for b in beats) / len(beats) if beats else None,
    )
    max_hr = _first(
        _quantity(part("heartRate").get("max")),
        _quantity(workout.get("maxHeartRate")),
        max((b[2] or b[1] for b in beats), default=None),
    )
    distance = _first(
        _quantity(workout.get("distance"), METRES),
        _quantity(workout.get("walkingAndRunningDistance"), METRES),
    )
    distance = _within(distance, 1, 2_000_000)
    climb = part("elevation")  # version 1: {"ascent": 12, "descent": 9, "units": "m"}
    name = str(workout.get("name") or "").strip()[:100]
    summary = {
        "source": SOURCE,
        "activityId": ID_BASE + int(start.timestamp()),
        "activityName": name or None,
        "activityType": {"typeKey": type_key(name, indoor=workout.get("isIndoor") is True)},
        "startTimeGMT": start.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"),
        "startTimeLocal": start.strftime("%Y-%m-%d %H:%M:%S"),
        "duration": duration,
        "elapsedDuration": elapsed if elapsed is not None and elapsed >= duration else duration,
        "distance": distance,
        "averageSpeed": distance / duration if distance else None,
        "averageHR": _within(avg_hr, 20, 260),
        "maxHR": _within(max_hr, 20, 260),
        "elevationGain": _within(
            _first(
                _quantity(workout.get("elevationUp"), METRES),
                _convert(climb.get("ascent"), climb.get("units"), METRES),
            ),
            0,
            20_000,
        ),
        "elevationLoss": _within(
            _first(
                _quantity(workout.get("elevationDown"), METRES),
                _convert(climb.get("descent"), climb.get("units"), METRES),
            ),
            0,
            20_000,
        ),
        "calories": _within(
            _first(
                _quantity(workout.get("totalEnergy"), KILOCALORIES),
                _quantity(workout.get("activeEnergyBurned"), KILOCALORIES),
                _quantity(workout.get("activeEnergy"), KILOCALORIES),
            ),
            0,
            50_000,
        ),
        "steps": _within(_quantity(workout.get("stepCount")), 0, 300_000),
        "averageRunningCadenceInStepsPerMinute": _within(
            _quantity(workout.get("stepCadence")), 1, 400
        ),
        "strokes": _within(_quantity(workout.get("totalSwimmingStrokeCount")), 0, 100_000),
    }
    return {k: v for k, v in summary.items() if v is not None}


# Storing --------------------------------------------------------------------------------------


@dataclass
class Result:
    """What :func:`store` did, over all exports of a call."""

    days: list[date] = field(default_factory=list)
    """Days with daily numbers in the exports."""
    nights: list[date] = field(default_factory=list)
    """Wake dates of the nights stored (not those where Garmin or a longer version stays)."""
    new_activities: list[int] = field(default_factory=list)
    updated_activities: list[int] = field(default_factory=list)
    overlapping_workouts: int = 0
    """Workouts left out because another stored activity covers the same time."""
    ignored_metrics: int = 0
    unusable: int = 0
    events: list[str] = field(default_factory=list)

    def text(self) -> str:
        parts = [
            f"{len(self.days)} days, {len(self.nights)} nights,"
            f" {len(self.new_activities)} new and {len(self.updated_activities)} known workouts"
        ]
        if self.overlapping_workouts:
            parts.append(f"{self.overlapping_workouts} workouts already recorded elsewhere")
        if self.ignored_metrics:
            parts.append(f"{self.ignored_metrics} other metrics ignored")
        if self.unusable:
            parts.append(f"{self.unusable} values left out (no date, unit or range)")
        return "; ".join(parts)


def _merge(column: str) -> str:
    if column in TOTALS:
        return f"{column} = greatest(d.{column}, EXCLUDED.{column})"
    return f"{column} = coalesce(EXCLUDED.{column}, d.{column})"


_DAILY_UPSERT = f"""
INSERT INTO apple_health_daily AS d (day, {", ".join(COLUMNS)})
VALUES (%(day)s, {", ".join(f"%({c})s" for c in COLUMNS)})
ON CONFLICT (day) DO UPDATE SET {", ".join(_merge(c) for c in COLUMNS)}
RETURNING *
"""

# The other activity covers more than half of the shorter of the two.
_OVERLAP = """
SELECT 1 FROM activities a
CROSS JOIN LATERAL (
  SELECT a.start_utc + make_interval(secs => coalesce(a.elapsed_s, a.duration_s, a.moving_s))
         AS end_utc
) e
WHERE a.id <> %(id)s
  AND a.start_utc BETWEEN %(start)s - interval '2 days' AND %(end)s
  AND 2 * (least(e.end_utc, %(end)s) - greatest(a.start_utc, %(start)s))
      > least(e.end_utc - a.start_utc, %(end)s - %(start)s)
LIMIT 1
"""


def _stats(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """The day's numbers that Garmin's daily summary has too, in its shape."""
    values = {
        "totalSteps": row["steps"],
        "restingHeartRate": row["resting_hr"],
        "activeKilocalories": row["active_kcal"],
        "floorsAscended": row["floors_up"],
    }
    found = {k: v for k, v in values.items() if v is not None}
    if not found:
        return None
    return {"source": SOURCE, "calendarDate": row["day"].isoformat(), **found}


def store(
    conn: Conn, exports: Iterable[Parsed], *, zone: ZoneInfo, now: datetime | None = None
) -> Result:
    """Write exports, each in one transaction, and raise the events of the sync for what is
    current: ``sleep_arrived`` for the night to today, ``new_activity`` for a workout of the
    last two days. An export of older days therefore raises none."""
    now = now or datetime.now(UTC)
    today = now.astimezone(zone).date()
    result = Result()
    days: set[date] = set()
    nights: set[date] = set()
    for parsed in exports:
        with conn.transaction():
            days.update(parsed.days)
            for day in sorted(parsed.days.keys() | parsed.nights.keys()):
                if _store_day(conn, day, parsed, result, today=today, now=now):
                    nights.add(day)
            for summary in sorted(parsed.workouts, key=lambda s: s["activityId"]):
                _store_workout(conn, summary, result, now=now)
        result.ignored_metrics += parsed.ignored_metrics
        result.unusable += parsed.unusable
    result.days, result.nights = sorted(days), sorted(nights)
    return result


def _store_day(
    conn: Conn, day: date, parsed: Parsed, result: Result, *, today: date, now: datetime
) -> bool:
    """Store a day's numbers and the night to it; whether the night was written."""
    stats = None
    if day in parsed.days:
        values = parsed.days[day]
        params: dict[str, Any] = {c: values.get(c) for c in COLUMNS}
        if params["steps"] is not None:
            params["steps"] = round(params["steps"])
        row = conn.execute(_DAILY_UPSERT, {"day": day, **params}).fetchone()
        assert row is not None
        stats = _stats(row)
    night = parsed.nights.get(day)
    known = conn.execute(
        "SELECT raw_stats IS NULL OR raw_stats->>'source' = %(s)s AS stats_free,"
        " raw_sleep IS NULL OR raw_sleep->>'source' = %(s)s AS sleep_free, sleep_s"
        " FROM wellness_daily WHERE wake_date = %(day)s",
        {"s": SOURCE, "day": day},
    ).fetchone()
    if known is not None:
        if not known["stats_free"]:
            stats = None
        if not known["sleep_free"] or (night and _sleep_s(night) < (known["sleep_s"] or 0)):
            night = None
    if stats is None and night is None:
        return False
    stored = db_store.upsert_wellness(conn, day, sleep=night, stats=stats, synced_at=now)
    if stored.sleep_arrived and day == today and db_store.insert_sleep_arrived(conn, day):
        result.events.append(f"sleep:{day.isoformat()}")
    return night is not None


def _store_workout(
    conn: Conn, summary: Mapping[str, Any], result: Result, *, now: datetime
) -> None:
    row = db_store.activity_row(summary)
    end = row["start_utc"] + timedelta(seconds=row["elapsed_s"])
    if conn.execute(_OVERLAP, {"id": row["id"], "start": row["start_utc"], "end": end}).fetchone():
        result.overlapping_workouts += 1
        return
    if not db_store.upsert_activity(conn, summary, source=SOURCE):
        if row["id"] not in result.new_activities + result.updated_activities:
            result.updated_activities.append(row["id"])
        return
    result.new_activities.append(row["id"])
    if row["start_utc"] >= now - NEW_ACTIVITY_MAX_AGE and db_store.insert_new_activity(
        conn, row["id"], row["type"], row["is_run"]
    ):
        result.events.append(f"activity:{row['id']}")
