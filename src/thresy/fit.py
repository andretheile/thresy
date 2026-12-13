"""FIT file parsing: a file in, per-second records and laps out. No database access.

Field names and units follow the ``activity_records``, ``activity_laps`` and
``activity_lengths`` tables of the database contract, so a :class:`Record`, :class:`Lap` or
:class:`Length` can be written as is (see :func:`thresy.store.replace_activity_records`).

Behaviour matches the old bot's parser:

* positions are converted from semicircles to degrees;
* ``enhanced_speed`` / ``enhanced_altitude`` are preferred over ``speed`` / ``altitude``;
* cadence of steps (running, walking and every sport not listed below) is converted to steps
  per minute: ``(cadence + fractional_cadence) * 2``;
* respiration rate comes from record field number 108, which fitparse 1.2 does not know
  (``unknown_108``), scaled by 1/100;
* ``elapsed_s`` counts from the first record's timestamp;
* lap cadence is ``(avg_running_cadence + avg_fractional_cadence) * 2``.

Differences from the old parser (all deliberate):

* Sports whose cadence is revolutions or strokes per minute, not steps
  (:func:`cadence_is_rpm`: session sport ``cycling``, ``e_biking``, ``swimming``, ``rowing``,
  ``paddling``, ``stand_up_paddleboarding``, ``kayaking`` or ``rafting``, or sub-sport
  ``indoor_rowing``, ``indoor_cycling`` or ``spin``): record cadence goes to ``cadence_rpm`` as
  the file has it (``cadence + fractional_cadence``, not doubled) and ``cadence_spm`` is left
  empty; the old parser doubled it into its step cadence. Their laps get ``avg_cadence_rpm``
  from ``avg_cadence`` (0 counts as no cadence, as for steps).
* A record's sport is the sport of the session it falls in, so the legs of a multi-sport file
  each get their own kind of cadence. The old parser knew one sport per file.
* Pool swim lengths (``length`` messages) are parsed into :class:`Length`; the old parser
  ignored them.
* Records with a timestamp that already occurred are dropped (first one wins), because
  ``(activity_id, ts)`` is the primary key. Garmin files rarely contain such duplicates.
* Missing lap ``intensity`` / ``trigger`` values are ``None`` rather than the string
  ``"None"``, and intensity codes newer than fitparse's profile (4, 5, 6) are translated to
  their FIT SDK names (``recovery``, ``interval``, ``other``).
"""

from __future__ import annotations

import io
import zipfile
from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

SEMICIRCLE_TO_DEG = 180 / 2**31

# FIT SDK "intensity" enum. fitparse 1.2 only knows 0-3 and returns the raw int for the rest.
FIT_INTENSITY = {
    0: "active",
    1: "rest",
    2: "warmup",
    3: "cooldown",
    4: "recovery",
    5: "interval",
    6: "other",
}

# FIT session sports (and sub-sports) whose "cadence" is revolutions or strokes per minute,
# not steps. Names as in the FIT profile (fitdecode).
RPM_CADENCE_SPORTS = frozenset(
    {
        "cycling",
        "e_biking",
        "swimming",
        "rowing",
        "paddling",
        "stand_up_paddleboarding",
        "kayaking",
        "rafting",
    }
)
RPM_CADENCE_SUB_SPORTS = frozenset({"indoor_rowing", "indoor_cycling", "spin"})

RESP_RATE_FIELD_NUM = 108  # enhanced_respiration_rate, breaths/min * 100


class FitError(ValueError):
    """The file could not be read as a FIT activity file."""


@dataclass(frozen=True, slots=True)
class Record:
    """One sample, matching a row of ``activity_records`` (without ``activity_id``)."""

    ts: datetime  # UTC, timezone-aware
    elapsed_s: float  # seconds since the first record
    lat: float | None  # degrees
    lon: float | None  # degrees
    alt_m: float | None
    dist_m: float | None  # cumulative distance
    speed_mps: float | None
    hr: int | None  # bpm
    cadence_spm: float | None  # steps per minute, both feet
    power_w: float | None
    resp_rate: float | None  # breaths per minute
    temp_c: float | None
    cadence_rpm: float | None = None  # revolutions or strokes per minute (see cadence_is_rpm)


@dataclass(frozen=True, slots=True)
class Lap:
    """One lap, matching a row of ``activity_laps`` (without ``activity_id``)."""

    lap_no: int  # 1-based, in file order
    start_utc: datetime | None
    duration_s: float | None  # timer time
    elapsed_s: float | None
    dist_m: float | None
    avg_speed_mps: float | None
    max_speed_mps: float | None
    avg_hr: float | None
    max_hr: float | None
    avg_cadence_spm: float | None
    avg_power_w: float | None
    ascent_m: float | None
    descent_m: float | None
    avg_temp_c: float | None
    intensity: str | None
    trigger: str | None
    wkt_step: int | None
    avg_cadence_rpm: float | None = None  # revolutions or strokes per minute


@dataclass(frozen=True, slots=True)
class Length:
    """One pool length, matching a row of ``activity_lengths`` (without ``activity_id``)."""

    length_no: int  # 1-based, in file order
    start_utc: datetime | None
    duration_s: float | None  # timer time
    elapsed_s: float | None
    length_type: str | None  # "active" or "idle" (a rest)
    stroke: str | None  # FIT swim_stroke: "freestyle", "backstroke", ...
    strokes: int | None
    avg_speed_mps: float | None
    avg_stroke_rate: float | None  # strokes per minute


RECORD_COLUMNS: tuple[str, ...] = tuple(f.name for f in fields(Record))
LAP_COLUMNS: tuple[str, ...] = tuple(f.name for f in fields(Lap))
LENGTH_COLUMNS: tuple[str, ...] = tuple(f.name for f in fields(Length))


@dataclass(frozen=True)
class FitData:
    """Everything :func:`parse_fit` extracts from one file."""

    sport: str | None  # FIT session sport, e.g. "running" (the first session's)
    sub_sport: str | None  # e.g. "trail", "treadmill", "generic"
    records: list[Record]
    laps: list[Lap]
    lengths: list[Length] = field(default_factory=list)  # pool swims only


# Small pure helpers (unit-testable without a file) -------------------------------------------


def semicircles_to_deg(value: float | None) -> float | None:
    """Convert a FIT semicircle position to degrees."""
    return None if value is None else value * SEMICIRCLE_TO_DEG


def as_utc(value: datetime | None) -> datetime | None:
    """fitparse returns naive datetimes that are UTC; make them timezone-aware."""
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def steps_per_minute(cadence: float | None, fractional: float | None = None) -> float | None:
    """FIT running cadence (strides/min of one foot) plus its fraction, as steps/min."""
    if cadence is None:
        return None
    return (cadence + (fractional or 0)) * 2


def per_minute(cadence: float | None, fractional: float | None = None) -> float | None:
    """FIT cadence plus its fraction as it is: revolutions or strokes per minute."""
    if cadence is None:
        return None
    return cadence + (fractional or 0)


def cadence_is_rpm(sport: str | None, sub_sport: str | None = None) -> bool:
    """Whether a FIT sport's cadence counts revolutions or strokes rather than steps."""
    return sport in RPM_CADENCE_SPORTS or sub_sport in RPM_CADENCE_SUB_SPORTS


def _first(values: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        value = values.get(key)
        if value is not None:
            return value
    return None


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    return None


def intensity_name(value: Any) -> str | None:
    """Lap intensity as text; integers outside fitparse's profile get their FIT SDK name."""
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return FIT_INTENSITY.get(value, str(value))
    return str(value)


def record_from_values(
    values: Mapping[str, Any], first_ts: datetime, *, cadence_is_steps: bool = True
) -> Record:
    """Build a :class:`Record` from one record message's field values.

    ``values`` maps fitparse field names to values; the key ``"_resp"`` carries the already
    scaled respiration rate from field 108 when present. ``first_ts`` is the (aware) timestamp
    of the activity's first record. With ``cadence_is_steps=False`` (see :func:`cadence_is_rpm`)
    the cadence goes to ``cadence_rpm`` as it is, and ``cadence_spm`` stays empty.
    """
    ts = as_utc(values["timestamp"])
    assert ts is not None
    raw_cadence = _num(values.get("cadence"))
    fractional = _num(values.get("fractional_cadence"))
    cadence = steps_per_minute(raw_cadence, fractional) if cadence_is_steps else None
    cadence_rpm = None if cadence_is_steps else per_minute(raw_cadence, fractional)
    if "_resp" in values:
        resp = values["_resp"]
    else:
        resp = _first(values, "enhanced_respiration_rate", "respiration_rate")
    hr = values.get("heart_rate")
    return Record(
        ts=ts,
        elapsed_s=(ts - first_ts).total_seconds(),
        lat=semicircles_to_deg(_num(values.get("position_lat"))),
        lon=semicircles_to_deg(_num(values.get("position_long"))),
        alt_m=_num(_first(values, "enhanced_altitude", "altitude")),
        dist_m=_num(values.get("distance")),
        speed_mps=_num(_first(values, "enhanced_speed", "speed")),
        hr=int(hr) if isinstance(hr, int | float) and not isinstance(hr, bool) else None,
        cadence_spm=cadence,
        power_w=_num(values.get("power")),
        resp_rate=_num(resp),
        temp_c=_num(values.get("temperature")),
        cadence_rpm=cadence_rpm,
    )


def lap_from_values(
    lap_no: int, values: Mapping[str, Any], *, cadence_is_steps: bool = True
) -> Lap:
    """Build a :class:`Lap` from one lap message's field values (``message.get_values()``).

    With ``cadence_is_steps=False`` the lap's ``avg_cadence`` goes to ``avg_cadence_rpm``.
    """
    running_cadence = _num(values.get("avg_running_cadence"))
    rpm_cadence = None if cadence_is_steps else _num(values.get("avg_cadence"))
    wkt_step = values.get("wkt_step_index")
    trigger = values.get("lap_trigger")
    return Lap(
        lap_no=lap_no,
        start_utc=as_utc(values.get("start_time")),
        duration_s=_num(values.get("total_timer_time")),
        elapsed_s=_num(values.get("total_elapsed_time")),
        dist_m=_num(values.get("total_distance")),
        avg_speed_mps=_num(_first(values, "enhanced_avg_speed", "avg_speed")),
        max_speed_mps=_num(_first(values, "enhanced_max_speed", "max_speed")),
        avg_hr=_num(values.get("avg_heart_rate")),
        max_hr=_num(values.get("max_heart_rate")),
        avg_cadence_spm=(
            steps_per_minute(running_cadence, _num(values.get("avg_fractional_cadence")))
            if running_cadence  # the old parser treated 0 as "no cadence"
            else None
        ),
        avg_power_w=_num(values.get("avg_power")),
        ascent_m=_num(values.get("total_ascent")),
        descent_m=_num(values.get("total_descent")),
        avg_temp_c=_num(values.get("avg_temperature")),
        intensity=intensity_name(values.get("intensity")),
        trigger=None if trigger is None else str(trigger),
        wkt_step=(
            int(wkt_step)
            if isinstance(wkt_step, int | float) and not isinstance(wkt_step, bool)
            else None
        ),
        avg_cadence_rpm=(
            per_minute(rpm_cadence, _num(values.get("avg_fractional_cadence")))
            if rpm_cadence  # 0 is no cadence, as for steps
            else None
        ),
    )


def length_from_values(length_no: int, values: Mapping[str, Any]) -> Length:
    """Build a :class:`Length` from one ``length`` message's field values."""
    strokes = _num(values.get("total_strokes"))
    return Length(
        length_no=length_no,
        start_utc=as_utc(values.get("start_time")),
        duration_s=_num(values.get("total_timer_time")),
        elapsed_s=_num(values.get("total_elapsed_time")),
        length_type=_str_or_none(values.get("length_type")),
        stroke=_str_or_none(values.get("swim_stroke")),
        strokes=None if strokes is None else round(strokes),
        avg_speed_mps=_num(values.get("avg_speed")),
        avg_stroke_rate=_num(values.get("avg_swimming_cadence")),
    )


# File parsing --------------------------------------------------------------------------------


def _message_values(message: Any, *, extract_resp_108: bool = False) -> dict[str, Any]:
    """Field values of a fitdecode data message (optionally scaling unknown field 108)."""
    values: dict[str, Any] = {}
    for fd in message.fields:
        values[fd.name] = fd.value
        if extract_resp_108 and fd.def_num == RESP_RATE_FIELD_NUM and fd.name.startswith("unknown"):
            values["_resp"] = fd.value / 100 if fd.value is not None else None
    return values


def parse_fit(source: str | Path | bytes | BinaryIO) -> FitData:
    """Parse a FIT activity file (a path, the file's bytes, or a binary file object).

    Raises :class:`FitError` when the file cannot be parsed. A valid file without records
    returns empty lists.
    """
    import fitdecode  # imported lazily: keeps `coach --help` fast

    src: Any
    if isinstance(source, bytes | bytearray):
        src = io.BytesIO(source)
    elif isinstance(source, Path):
        src = str(source)
    else:
        src = source

    sport = sub_sport = None
    sessions: list[dict[str, Any]] = []
    raw_records: list[dict[str, Any]] = []
    raw_laps: list[dict[str, Any]] = []
    raw_lengths: list[dict[str, Any]] = []
    try:
        with fitdecode.FitReader(src) as reader:
            for frame in reader:
                if not isinstance(frame, fitdecode.FitDataMessage):
                    continue
                if frame.name == "session":
                    values = _message_values(frame)
                    sessions.append(values)
                    if sport is None:
                        sport = _str_or_none(values.get("sport"))
                        sub_sport = _str_or_none(values.get("sub_sport"))
                elif frame.name == "record":
                    raw_records.append(_message_values(frame, extract_resp_108=True))
                elif frame.name == "lap":
                    raw_laps.append(_message_values(frame))
                elif frame.name == "length":
                    raw_lengths.append(_message_values(frame))
    except (fitdecode.FitError, OSError, ValueError) as exc:
        raise FitError(f"cannot parse FIT file: {exc}") from exc

    session_at = _SessionSports(sessions, sport, sub_sport)
    records: list[Record] = []
    seen: set[datetime] = set()
    first_ts: datetime | None = None
    for values in raw_records:
        if values.get("timestamp") is None:
            continue
        ts = as_utc(values["timestamp"])
        assert ts is not None
        if ts in seen:
            continue
        seen.add(ts)
        if first_ts is None:
            first_ts = ts
        steps = not cadence_is_rpm(*session_at(ts))
        records.append(record_from_values(values, first_ts, cadence_is_steps=steps))

    laps = []
    for n, values in enumerate(raw_laps, start=1):
        at_sport, at_sub = session_at(as_utc(values.get("start_time")))
        lap_sport = _str_or_none(values.get("sport")) or at_sport
        lap_sub = _str_or_none(values.get("sub_sport")) or at_sub
        steps = not cadence_is_rpm(lap_sport, lap_sub)
        laps.append(lap_from_values(n, values, cadence_is_steps=steps))

    lengths = [length_from_values(n, values) for n, values in enumerate(raw_lengths, start=1)]
    return FitData(sport=sport, sub_sport=sub_sport, records=records, laps=laps, lengths=lengths)


class _SessionSports:
    """(sport, sub_sport) at a point in time: of the last session that started at or before it.

    A multi-sport file has one session per leg. Times before the earliest session get that
    session's sport; a file whose sessions have no start time gets the file's sport for all.
    """

    def __init__(
        self, sessions: list[dict[str, Any]], sport: str | None, sub_sport: str | None
    ) -> None:
        timed = []
        for values in sessions:
            start = as_utc(values.get("start_time"))
            if start is not None:
                own = _str_or_none(values.get("sport"))
                sub = _str_or_none(values.get("sub_sport")) if own else sub_sport
                timed.append((start, own or sport, sub))
        timed.sort(key=lambda item: item[0])
        self._starts = [start for start, _, _ in timed]
        self._sports = [(own, sub) for _, own, sub in timed]
        self._default = self._sports[0] if self._sports else (sport, sub_sport)

    def __call__(self, ts: datetime | None) -> tuple[str | None, str | None]:
        if ts is None or not self._starts:
            return self._default
        index = bisect_right(self._starts, ts) - 1
        return self._sports[index] if index >= 0 else self._default


def _str_or_none(value: Any) -> str | None:
    return None if value is None else str(value)


def fit_bytes_from_zip(data: bytes) -> bytes:
    """Return the first ``.fit`` member of a zip archive (Garmin's "original" download format)."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            if name.lower().endswith(".fit"):
                return archive.read(name)
    raise FitError("zip archive contains no .fit file")
