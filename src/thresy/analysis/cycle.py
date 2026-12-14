"""The menstrual cycle: period starts from Garmin and the athlete's own log, the cycle day and
its estimated phase, cycle lengths against FIGO's normal limits, the athlete's own HRV, resting
heart rate, breathing rate and skin temperature by phase, and flags worth raising with a doctor.

Read only when the athlete has opted in (``COACH_CYCLE_TRACKING``); the commands check that.
Definitions and sources: docs/analysis/recovery.md (``cycle``).

* **Period starts** (:func:`merge_starts`): Garmin's confirmed starts (the ``menstrual`` day
  views and the ``menstrual_history`` calendar chunks, :func:`parse_garmin`) merged with the
  ``period_start`` entries of ``cycle_log``. A manual start replaces a Garmin start within
  ± :data:`MANUAL_WINS_DAYS` days; each start says its ``source``.
* **Cycles**: from one start to the next. A gap longer than :data:`LONG_GAP_DAYS`, a cycle with
  a ``none`` entry of the log (no bleed) and one with a pregnancy are listed but not counted in
  the lengths.
* **Phase** (:func:`phase_of`): ovulation is estimated :data:`LUTEAL_DAYS` days before the next
  start (the actual one for a finished cycle, the expected one, start + the median of the
  athlete's own counted cycles, for the current cycle). ``menstrual`` is the period (its logged
  length, else :data:`MENSES_DAYS`), ``around_ovulation`` the estimated ovulation day and the
  :data:`OVULATION_WINDOW_DAYS` days before it, ``follicular`` the days between, and
  ``luteal`` the :data:`LUTEAL_DAYS` days from the day after the estimated ovulation to the
  next start.
* **Own pattern** (:meth:`CycleModel.pattern`): per phase, the mean shift of each night's value
  from its own 60-night baseline (:mod:`thresy.analysis.recovery_common`) over the last
  :data:`PATTERN_CYCLES` counted cycles; HRV as ln(rMSSD), shown in percent. Shown, and used to
  adjust the recovery evaluations, from :data:`MIN_PATTERN_CYCLES` cycles with data.

Standard library only.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from thresy.analysis import hrv as hv
from thresy.analysis import recovery_common as rc
from thresy.analysis import rhr as rh
from thresy.analysis.shared import json_number

# Constants --------------------------------------------------------------------------------------

LUTEAL_DAYS = 14
"""Ovulation is estimated this many days before the next start: the luteal phase is about two
weeks and varies far less than the follicular phase (Lenton et al. 1984: 14.1 ± 1.4 days;
Bull et al. 2019: 12.4 ± 2.4 days, from basal body temperature)."""
OVULATION_WINDOW_DAYS = 2
"""``around_ovulation`` is the estimated ovulation day and the 2 days before it: the end of the
6-day fertile window, which ends on the day of ovulation (Wilcox et al. 2000). The estimate is
no better than the spread of the luteal phase (about 2 days, Bull et al. 2019)."""
MENSES_DAYS = 5
"""The menstrual phase when no period length is known: days 1 to 5 (Bull et al. 2019: bleeding
lasted 4.0 ± 1.5 days)."""
MANUAL_WINS_DAYS = 3
"""A start in the athlete's own log replaces a Garmin start within ± 3 days (and a later log
entry an earlier one)."""
FIGO_FREQUENT_BELOW_DAYS = 24
FIGO_INFREQUENT_ABOVE_DAYS = 38
"""FIGO 2018 (Munro et al.): normal frequency 24 to 38 days; shorter is frequent, longer
infrequent."""
FIGO_REGULAR_MAX_DAYS = 9
"""FIGO 2018: regular while the shortest and longest cycle differ by at most 7 to 9 days,
depending on age (18-25 years ≤ 9, 26-41 ≤ 7, 42-45 ≤ 9). The age is not known here, so the
larger limit is used; the variation is shown so that it can be read against 7."""
FIGO_REGULAR_MAX_DAYS_26_41 = 7
MISSING_PERIOD_DAYS = 90
"""No period start for this many days: amenorrhea of 3 months or more, for which the Endocrine
Society suggests an evaluation (Gordon et al. 2017)."""
LONG_GAP_DAYS = 90
"""A gap between two starts longer than this is not counted as a cycle length (a missing period,
or starts that were not logged)."""
CYCLES = 6
"""Counted cycles shown, and used for the median and the spread, by default."""
FREQUENCY_CYCLES = 3
FREQUENCY_FLAG = 2
"""Flag when 2 of the last 3 counted cycles lie outside FIGO's normal frequency."""
MIN_REGULARITY_CYCLES = 3
"""The variation is judged from 3 counted cycles."""
PATTERN_CYCLES = 12
"""The own pattern by phase uses the last 12 counted cycles."""
MIN_PATTERN_CYCLES = 3
"""The own pattern is shown, and the recovery evaluations adjust for it, from 3 counted cycles
with data."""
MIN_CYCLE_NIGHTS = 7
"""A cycle counts as one with data from 7 nights with a value against its baseline."""
GARMIN_DAYS = 14
"""Garmin's day view (phase, prediction, pregnancy) counts for a day when it is at most this
many days older."""
SNAPSHOT_FRESH_DAYS = 3
"""Garmin's pregnancy snapshot counts as current when fetched within 3 days of the day (the feed
is fetched daily; an empty answer, which ends a pregnancy, never overwrites a stored one)."""
POSTPARTUM_DAYS = 42
"""A pregnancy snapshot counts until 6 weeks after its due date."""

PHASES = ("menstrual", "follicular", "around_ovulation", "luteal")
KINDS = ("period_start", "period_end", "none")
"""``cycle_log.kind``: a period started, a period ended, or no bleed this cycle (e.g. on
hormonal contraception)."""
GARMIN_PHASES = {1: "menstrual", 2: "follicular", 3: "ovulation", 4: "luteal", 5: "pregnancy"}
"""Garmin's ``currentPhase`` numbers. 1, 3 and 5 are seen in real day views; 2 and 4 follow the
open-source clients that read them (not seen)."""
MEASURES = ("hrv_pct", "resting_hr_bpm", "resp_rate_per_min", "skin_temp_c")
OFF_NOTE = "cycle tracking is off (COACH_CYCLE_TRACKING): nothing is read or stored"
NOT_A_DIAGNOSIS = "a signal, not a diagnosis: worth raising with a doctor"


class CycleError(ValueError):
    """A request that cannot be carried out; the message says what to do instead."""


# Garmin payloads --------------------------------------------------------------------------------


@dataclass(frozen=True)
class GarminCycle:
    """What one Garmin cycle payload says (:func:`parse_garmin`). Fields the payload does not
    carry stay empty."""

    starts: dict[date, int | None] = field(default_factory=dict)
    """Confirmed period starts with the period length in days, where given."""
    predicted_starts: tuple[date, ...] = ()
    cycle_start: date | None = None
    """Day view: the start of the day's cycle (confirmed or predicted)."""
    day_in_cycle: int | None = None
    predicted_cycle_days: int | None = None
    period_days: int | None = None
    phase_code: int | None = None
    phase: str | None = None
    pregnant: bool | None = None
    """True or False when the payload says; None when it does not."""
    pregnancy_start: date | None = None
    due_date: date | None = None
    pregnancy_week: int | None = None
    pregnancy_ended: bool = False


def _date(value: Any) -> date | None:
    """``"2030-01-31"``, ``"2030-01-31T00:00:00"`` or ``{"date": ...}`` / ``{"localDate": ...}``
    (Garmin's Personal API spells dates as objects)."""
    if isinstance(value, Mapping):
        value = value.get("localDate") or value.get("date")
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return int(value)


def parse_garmin(feed: str, raw: Any) -> GarminCycle:
    """Everything this package reads from a stored Garmin cycle payload; the only place that
    knows their shapes. Missing keys, nulls and unexpected types give empty fields, never an
    error.

    ``menstrual`` (``get_menstrual_data_for_date``, the day view)::

        {"daySummary": {"startDate": "YYYY-MM-DD", "dayInCycle": int, "periodLength": int,
                        "currentPhase": int, "predictedCycleLength": int,
                        "predictedCycle": bool, "cycleType": "REGULAR" | "PREGNANT" | ...,
                        "pregnancyCycle": bool, "dueDate": "YYYY-MM-DD", "numberOfWeek": int,
                        ...},
         "dayLog": {...} | null}

    ``daySummary`` is null without cycle tracking; keys whose value is null are left out. A
    ``startDate`` with ``predictedCycle`` true is Garmin's prediction, not a start.

    ``menstrual_history`` (``get_menstrual_calendar_data``, the calendar of a chunk)::

        {"cycleSummaries": [{"startDate": ..., "periodLength": int, "predictedCycle": bool,
                             "pregnancyCycle": bool, "dueDate": ...}, ...],
         "loggedSymptomDays": [...], ...}

    ``pregnancy_summary`` (``get_pregnancy_summary``): Garmin answers 204 (nothing stored)
    without a pregnancy. No stored example of an active one was found; the keys read here
    (``dueDate``, ``pregnancyCycleStartDate``, ``deliveryDate``, ``endDate``, ``stopTracking``)
    are those of Garmin's Health API pregnancy snapshot, an assumption.
    """
    if feed == "menstrual":
        summary = raw.get("daySummary") if isinstance(raw, Mapping) else None
        if not isinstance(summary, Mapping):
            return GarminCycle()
        start = _date(summary.get("startDate"))
        pregnant = summary.get("pregnancyCycle") is True or summary.get("cycleType") == "PREGNANT"
        predicted = summary.get("predictedCycle") is True
        code = _int(summary.get("currentPhase"))
        period = _int(summary.get("periodLength"))
        return GarminCycle(
            starts={start: period} if start and not predicted and not pregnant else {},
            predicted_starts=(start,) if start and predicted and not pregnant else (),
            cycle_start=None if pregnant else start,
            day_in_cycle=_int(summary.get("dayInCycle")),
            predicted_cycle_days=None if pregnant else _int(summary.get("predictedCycleLength")),
            period_days=period,
            phase_code=code,
            phase=GARMIN_PHASES.get(code) if code is not None else None,
            pregnant=pregnant,
            pregnancy_start=start if pregnant else None,
            due_date=_date(summary.get("dueDate")) if pregnant else None,
            pregnancy_week=_int(summary.get("numberOfWeek")) if pregnant else None,
        )
    if feed == "menstrual_history":
        items = raw.get("cycleSummaries") if isinstance(raw, Mapping) else raw
        starts: dict[date, int | None] = {}
        predicted: list[date] = []
        pregnancy_start = due = None
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, Mapping):
                continue
            start = _date(item.get("startDate"))
            if start is None:
                continue
            if item.get("pregnancyCycle") is True:
                pregnancy_start, due = start, _date(item.get("dueDate"))
            elif item.get("predictedCycle") is True:
                predicted.append(start)
            else:
                starts[start] = _int(item.get("periodLength"))
        return GarminCycle(
            starts=starts,
            predicted_starts=tuple(sorted(predicted)),
            pregnant=True if pregnancy_start else None,
            pregnancy_start=pregnancy_start,
            due_date=due,
        )
    if feed == "pregnancy_summary":
        if not isinstance(raw, Mapping) or not raw:
            return GarminCycle()
        ended = bool(
            _date(raw.get("deliveryDate")) or _date(raw.get("endDate")) or raw.get("stopTracking")
        )
        return GarminCycle(
            pregnant=not ended,
            pregnancy_start=_date(raw.get("pregnancyCycleStartDate")),
            due_date=_date(raw.get("dueDate")),
            pregnancy_ended=ended,
        )
    raise ValueError(f"not a cycle feed: {feed!r}")


# Starts -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LogEntry:
    """One row of ``cycle_log``."""

    id: int
    day: date
    kind: str
    note: str | None
    created_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "date": self.day,
            "kind": self.kind,
            "note": self.note,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class Start:
    """A period start and where it comes from (``garmin`` or ``manual``)."""

    day: date
    source: str
    period_days: int | None = None
    log_id: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "date": self.day,
            "source": self.source,
            "period_days": self.period_days,
            "log_id": self.log_id,
        }


def _near(day: date, others: Iterable[date], days: int = MANUAL_WINS_DAYS) -> bool:
    return any(abs((day - other).days) <= days for other in others)


def merge_starts(
    garmin: Iterable[tuple[date, int | None, date]], log: Iterable[LogEntry]
) -> list[Start]:
    """The period starts, oldest first.

    ``garmin`` holds ``(start, period_days, reported_on)``: a later report wins over an earlier
    one within ± :data:`MANUAL_WINS_DAYS` days (Garmin rewrites a start that was moved, and the
    stored day views keep the old one). Manual ``period_start`` entries replace Garmin starts
    within the same window, and a later entry an earlier one; their period length comes from a
    ``period_end`` entry before the next start."""
    entries = sorted(log, key=lambda e: (e.day, e.id))
    manual: list[LogEntry] = []
    for entry in sorted((e for e in entries if e.kind == "period_start"), key=lambda e: -e.id):
        if not _near(entry.day, (m.day for m in manual)):
            manual.append(entry)
    manual_days = [m.day for m in manual]
    kept: dict[date, int | None] = {}
    for start, period, _reported in sorted(garmin, key=lambda g: (g[2], g[0]), reverse=True):
        if _near(start, manual_days) or _near(start, kept):
            continue
        kept[start] = period
    starts = [Start(day=d, source="garmin", period_days=p) for d, p in kept.items()]
    starts += [Start(day=m.day, source="manual", log_id=m.id) for m in manual]
    starts.sort(key=lambda s: s.day)
    ends = [e.day for e in entries if e.kind == "period_end"]
    out = []
    for k, s in enumerate(starts):
        if s.source == "manual":
            until = starts[k + 1].day if k + 1 < len(starts) else None
            end = next((e for e in ends if e >= s.day and (until is None or e < until)), None)
            if end is not None:
                s = replace(s, period_days=(end - s.day).days + 1)
        out.append(s)
    return out


# Phase ------------------------------------------------------------------------------------------


def phase_of(cycle_day: int, cycle_days: int, period_days: int | None = None) -> str:
    """The phase of ``cycle_day`` (1 = the start) in a cycle of ``cycle_days`` days: see the
    module docstring. A late period (a day past ``cycle_days``) stays ``luteal``."""
    menses = period_days or MENSES_DAYS
    ovulation = cycle_days - LUTEAL_DAYS
    if cycle_day <= menses:
        return "menstrual"
    if cycle_day < ovulation - OVULATION_WINDOW_DAYS:
        return "follicular"
    if cycle_day <= ovulation:
        return "around_ovulation"
    return "luteal"


def figo_frequency(days: int) -> str:
    if days < FIGO_FREQUENT_BELOW_DAYS:
        return "frequent"
    if days > FIGO_INFREQUENT_ABOVE_DAYS:
        return "infrequent"
    return "normal"


@dataclass(frozen=True)
class Cycle:
    start: Start
    end: date
    """The next start (the first day of the next cycle)."""
    counted: bool
    why_not: str | None = None

    @property
    def days(self) -> int:
        return (self.end - self.start.day).days

    def as_dict(self) -> dict[str, Any]:
        return {
            "start": self.start.day,
            "next_start": self.end,
            "length_days": self.days,
            "source": self.start.source,
            "period_days": self.start.period_days,
            "counted": self.counted,
            "not_counted": self.why_not,
            "figo_frequency": figo_frequency(self.days) if self.counted else None,
        }


# Loading ----------------------------------------------------------------------------------------

LOG_SQL = "SELECT id, date, kind, note, created_at FROM cycle_log ORDER BY date, id"
GARMIN_SQL = """
SELECT feed, key, day, raw, fetched_at FROM garmin_payloads
WHERE feed IN ('menstrual', 'menstrual_history', 'pregnancy_summary')
  AND (day IS NULL OR day <= %(day)s)
ORDER BY day NULLS LAST, key
"""
SKIN_SQL = f"""
SELECT wake_date, CASE WHEN raw_sleep->>'skinTempDataExists' = 'true'
                       THEN {json_number("raw_sleep", "avgSkinTempDeviationC")} END AS skin
FROM wellness_daily WHERE wake_date BETWEEN %s AND %s
"""


def read_log(conn: Any) -> list[LogEntry]:
    return [_entry(r) for r in conn.execute(LOG_SQL).fetchall()]


@dataclass(frozen=True)
class Pregnancy:
    active: bool
    source: str | None = None
    start: date | None = None
    due_date: date | None = None
    week: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "active": self.active,
            "source": self.source,
            "start": self.start,
            "due_date": self.due_date,
            "week": self.week,
        }


class CycleModel:
    """The cycle data up to a day: starts, cycles, the phase of any day, the own pattern."""

    def __init__(
        self,
        day: date,
        log: list[LogEntry],
        payloads: list[Mapping[str, Any]],
        wellness: Mapping[date, Mapping[str, Any]] | None = None,
        pending: set[date] | None = None,
        skin: Mapping[date, float] | None = None,
    ) -> None:
        self.day = day
        self.log = [e for e in log if e.day <= day]
        garmin: list[tuple[date, int | None, date]] = []
        self.day_views: dict[date, GarminCycle] = {}
        self.predicted: list[date] = []
        self.pregnancies: list[tuple[date | None, date | None]] = []
        reports: dict[date, dict[str, Any]] = {}  # pregnancy start -> what Garmin last said
        self.snapshot: tuple[GarminCycle, datetime | None] | None = None
        for p in payloads:
            feed = p["feed"]
            if feed == "pregnancy_summary":
                self.snapshot = (parse_garmin(feed, p["raw"]), p.get("fetched_at"))
                continue
            g = parse_garmin(feed, p["raw"])
            reported = p.get("day") or day
            if feed == "menstrual_history" and isinstance(p.get("key"), str) and "/" in p["key"]:
                reported = _date(p["key"].split("/", 1)[1]) or reported
            garmin += [(s, n, reported) for s, n in g.starts.items() if s <= day]
            self.predicted += list(g.predicted_starts)
            if g.pregnant and g.pregnancy_start:
                self.pregnancies.append((g.pregnancy_start, g.due_date))
                seen = reports.get(g.pregnancy_start)
                if seen is None or reported >= seen["seen"]:
                    source = "garmin_day_view" if feed == "menstrual" else "garmin_calendar"
                    reports[g.pregnancy_start] = {
                        "seen": reported, "due": g.due_date, "week": g.pregnancy_week,
                        "source": source,
                    }  # fmt: skip
            if feed == "menstrual" and p.get("day") is not None:
                self.day_views[p["day"]] = g
        self.starts = merge_starts(garmin, self.log)
        self.cycles = self._cycles()
        self.pregnancy_spans = [self._span(start, r) for start, r in sorted(reports.items())]
        self.wellness = wellness or {}
        self.pending = pending or set()
        self.skin = dict(skin or {})
        self._pattern: dict[str, Any] | None = None

    # -- cycles ---------------------------------------------------------------------------------

    def _in(self, first: date, last: date) -> bool:
        """Whether a ``none`` entry of the log lies in ``first`` .. ``last``."""
        return any(first <= e.day <= last for e in self.log if e.kind == "none")

    def _span(self, start: date, report: Mapping[str, Any]) -> dict[str, Any]:
        """The days a pregnancy Garmin reported covers: from its start until Garmin last said
        so (plus :data:`GARMIN_DAYS`, as for a day view), and not past the next period start
        or a later day view without the pregnancy."""
        until = report["seen"] + timedelta(days=GARMIN_DAYS)
        after = [s.day for s in self.starts if s.day > start]
        seen = report["seen"]
        after += [d for d, v in self.day_views.items() if d > seen and v.pregnant is False]
        if after:
            until = min(until, min(after) - timedelta(days=1))
        return {"start": start, "until": until, **report}

    def _pregnancy_in(self, first: date, last: date) -> bool:
        return any(s is not None and first <= s <= last for s, _ in self.pregnancies)

    def _cycles(self) -> list[Cycle]:
        out = []
        for a, b in zip(self.starts, self.starts[1:], strict=False):
            last = b.day - timedelta(days=1)
            why = None
            if (b.day - a.day).days > LONG_GAP_DAYS:
                why = f"longer than {LONG_GAP_DAYS} days"
            elif self._in(a.day, last):
                why = "no bleed logged in it"
            elif self._pregnancy_in(a.day, last):
                why = "a pregnancy"
            out.append(Cycle(start=a, end=b.day, counted=why is None, why_not=why))
        return out

    def counted(self, n: int | None = None, before: date | None = None) -> list[Cycle]:
        """The counted cycles (ending on or before ``before``), the last ``n``."""
        found = [c for c in self.cycles if c.counted and (before is None or c.end <= before)]
        return found[-n:] if n else found

    def lengths(self, n: int = CYCLES) -> list[int]:
        return [c.days for c in self.counted(n)]

    # -- now ------------------------------------------------------------------------------------

    def garmin_view(self, day: date) -> GarminCycle | None:
        """The newest Garmin day view on or before ``day``, at most :data:`GARMIN_DAYS` old."""
        seen = [d for d in self.day_views if day - timedelta(days=GARMIN_DAYS) <= d <= day]
        return self.day_views[max(seen)] if seen else None

    def pregnancy(self, day: date) -> Pregnancy:
        """Whether a pregnancy is tracked on ``day``: a pregnancy that Garmin's day views or
        calendar report covers it (:meth:`_span`; seen in real payloads), else the pregnancy
        snapshot (an assumed shape, see :func:`parse_garmin`) unless a day view of the last
        :data:`GARMIN_DAYS` days shows a cycle without one."""
        for span in self.pregnancy_spans:
            if span["start"] <= day <= span["until"]:
                return Pregnancy(True, span["source"], span["start"], span["due"], span["week"])
        view = self.garmin_view(day)
        if view is not None and view.pregnant is False and view.cycle_start is not None:
            return Pregnancy(False)
        if self.snapshot is not None:
            snap, fetched = self.snapshot
            fresh = fetched is None or fetched.date() >= day - timedelta(days=SNAPSHOT_FRESH_DAYS)
            due_ok = snap.due_date is None or day <= snap.due_date + timedelta(days=POSTPARTUM_DAYS)
            if snap.pregnant and fresh and due_ok:
                return Pregnancy(
                    True, "garmin_pregnancy_summary", snap.pregnancy_start, snap.due_date
                )
        return Pregnancy(False)

    def last_start(self, day: date) -> Start | None:
        return next((s for s in reversed(self.starts) if s.day <= day), None)

    def expected_days(self) -> tuple[float | None, str | None]:
        """The expected cycle length: the median of the counted cycles, else Garmin's
        prediction for the current cycle."""
        lengths = self.lengths()
        if lengths:
            return float(statistics.median(lengths)), "own_median"
        view = self.garmin_view(self.day)
        if view is not None and view.predicted_cycle_days:
            return float(view.predicted_cycle_days), "garmin_predicted_cycle_length"
        return None, None

    def phase_on(self, day: date) -> dict[str, Any] | None:
        """The cycle day and phase of ``day``: in a finished cycle from its actual length, in the
        current one from the expected length. None when no start is known before the day, the
        cycle is not counted, or the day lies past the longest of the athlete's cycles."""
        start = self.last_start(day)
        if start is None:
            return None
        cycle_day = (day - start.day).days + 1
        finished = next((c for c in self.cycles if c.start.day == start.day), None)
        if finished is not None and finished.end <= self.day:
            if not finished.counted:
                return None
            length, basis = float(finished.days), "actual"
        else:
            length, basis = self.expected_days()
            if length is None:
                if cycle_day <= (start.period_days or MENSES_DAYS):
                    return {
                        "cycle_day": cycle_day,
                        "phase": "menstrual",
                        "basis": "period",
                        "start": start,
                        "cycle_days": None,
                    }
                return None
            longest = max(self.lengths(), default=int(length))
            if cycle_day > max(longest, round(length)):
                return None
        period = start.period_days
        view = self.day_views.get(start.day)  # Garmin's period length of this cycle
        if period is None and view is not None and view.cycle_start == start.day:
            period = view.period_days
        return {
            "cycle_day": cycle_day,
            "phase": phase_of(cycle_day, round(length), period),
            "basis": basis,
            "start": start,
            "cycle_days": length,
        }

    # -- pattern --------------------------------------------------------------------------------

    def shifts(self) -> dict[date, dict[str, float]]:
        """Each night's shift from its own 60-night baseline: ``hrv_ln`` (ln rMSSD),
        ``resting_hr_bpm`` (final values), ``resp_rate_per_min``, ``skin_temp_c``."""
        nights = hv.Nights(dict(self.wellness))
        rhr = rh.Days(dict(self.wellness), self.pending)
        resp = rc.series(self.wellness, "resp_rate")
        series = {
            "hrv_ln": nights.ln,
            "resting_hr_bpm": rhr.final,
            "resp_rate_per_min": resp,
            "skin_temp_c": self.skin,
        }
        out: dict[date, dict[str, float]] = {}
        for key, values in series.items():
            for day, value in values.items():
                base = rc.baseline(values, day)
                if base is not None:
                    out.setdefault(day, {})[key] = value - base.mean
        return out

    def pattern(self) -> dict[str, Any]:
        """The athlete's own shift per phase over the last :data:`PATTERN_CYCLES` counted
        cycles (see the module docstring)."""
        if self._pattern is not None:
            return self._pattern
        shifts = self.shifts()
        sums: dict[str, dict[str, list[tuple[float, date]]]] = {p: {} for p in PHASES}
        with_data = []
        complete = self.counted(PATTERN_CYCLES, before=self.day)
        for cycle in complete:
            nights = 0
            for k in range(cycle.days):
                day = cycle.start.day + timedelta(days=k)
                values = shifts.get(day)
                if not values:
                    continue
                nights += 1
                phase = phase_of(k + 1, cycle.days, cycle.start.period_days)
                for key, value in values.items():
                    sums[phase].setdefault(key, []).append((value, cycle.start.day))
            if nights >= MIN_CYCLE_NIGHTS:
                with_data.append(cycle.start.day)
        phases: dict[str, dict[str, Any]] = {}
        for phase in PHASES:
            entry: dict[str, Any] = {}
            for key, unit in (
                ("hrv_ln", "hrv_pct"),
                ("resting_hr_bpm", "resting_hr_bpm"),
                ("resp_rate_per_min", "resp_rate_per_min"),
                ("skin_temp_c", "skin_temp_c"),
            ):
                found = [(v, c) for v, c in sums[phase].get(key, []) if c in with_data]
                if not found:
                    entry[unit] = None
                    continue
                mean = statistics.fmean(v for v, _ in found)
                shown = (math.exp(mean) - 1) * 100 if key == "hrv_ln" else mean
                entry[unit] = {
                    "mean": rc.rounded(shown, 1 if key != "skin_temp_c" else 2),
                    "n": len(found),
                    "n_cycles": len({c for _, c in found}),
                    "_raw": mean,
                }
            phases[phase] = entry
        n = len(with_data)
        self._pattern = {
            "available": n >= MIN_PATTERN_CYCLES,
            "min_cycles": MIN_PATTERN_CYCLES,
            "complete_cycles": len(complete),
            "n_cycles": n,
            "needed": max(0, MIN_PATTERN_CYCLES - n),
            "cycles_from": min(with_data) if with_data else None,
            "phases": phases,
            "skin_temp_available": bool(self.skin),
        }
        return self._pattern

    def usual_shift(self, phase: str) -> dict[str, Any]:
        """The pattern's shifts of ``phase`` (JSON numbers, None where missing)."""
        entry = self.pattern()["phases"].get(phase, {})
        return {key: (entry.get(key) or {}).get("mean") for key in MEASURES}

    def adjustment(self, day: date) -> Adjustment | None:
        """What the recovery evaluations subtract on ``day``: None without a phase, without
        the pattern (fewer than :data:`MIN_PATTERN_CYCLES` cycles) or in a pregnancy."""
        pattern = self.pattern()
        if not pattern["available"] or self.pregnancy(day).active:
            return None
        on = self.phase_on(day)
        if on is None:
            return None
        entry = pattern["phases"][on["phase"]]

        def raw(key: str) -> float:
            item = entry.get(key)
            return float(item["_raw"]) if item else 0.0

        return Adjustment(
            day=day,
            cycle_day=on["cycle_day"],
            phase=on["phase"],
            hrv_ln=raw("hrv_pct"),
            resting_hr_bpm=raw("resting_hr_bpm"),
            resp_rate=raw("resp_rate_per_min"),
            usual_shift=self.usual_shift(on["phase"]),
            n_cycles=pattern["n_cycles"],
        )


@dataclass(frozen=True)
class Adjustment:
    """A day's phase and the athlete's usual shift in it: subtracted before the thresholds."""

    day: date
    cycle_day: int
    phase: str
    hrv_ln: float
    """Usual shift of ln(rMSSD) from the 60-night baseline."""
    resting_hr_bpm: float
    resp_rate: float
    usual_shift: dict[str, Any]
    n_cycles: int

    def as_dict(self) -> dict[str, Any]:
        """The ``cycle`` object of the recovery evaluations."""
        return {
            "day": self.cycle_day,
            "phase": self.phase,
            "usual_shift": self.usual_shift,
            "n_cycles": self.n_cycles,
        }

    def label(self) -> str:
        return f"{self.phase.replace('_', ' ')} day {self.cycle_day}"


# In the recovery evaluations ---------------------------------------------------------------


def _today(z: float | None, z_adjusted: float | None, verdict: Any, day: date) -> dict[str, Any]:
    return {
        "wake_date": day,
        "z": rc.rounded(z, 2),
        "verdict": verdict(z),
        "adjusted_z": rc.rounded(z_adjusted, 2),
        "adjusted_verdict": verdict(z_adjusted),
    }


def hrv_context(adj: Adjustment, ln: Mapping[date, float], day: date) -> dict[str, Any]:
    """The ``cycle`` object of ``hrv``: the phase, the usual shift, and the night's z against
    the 60-night baseline before and after the usual shift is taken out (``today``; None
    without HRV or baseline)."""
    out = adj.as_dict()
    value, base = ln.get(day), rc.baseline(ln, day)
    out["today"] = None
    if value is not None and base is not None and base.sd:
        z = base.z(value)
        adjusted = (value - base.mean - adj.hrv_ln) / base.sd
        out["today"] = _today(z, adjusted, lambda x: rc.verdict(x, hv.NIGHT_Z_LIMIT), day)
    return out


def rhr_context(
    adj: Adjustment, final: Mapping[date, float], value: float | None, day: date
) -> dict[str, Any]:
    """The ``cycle`` object of ``rhr``: as :func:`hrv_context`, for the resting heart rate."""
    out = adj.as_dict()
    base = rc.baseline(final, day)
    out["today"] = None
    if value is not None and base is not None and base.sd:
        z = base.z(value)
        adjusted = (value - base.mean - adj.resting_hr_bpm) / base.sd
        out["today"] = _today(z, adjusted, rh.verdict, day)
    return out


def adjust_readiness(
    components: dict[str, dict[str, Any]],
    rows: Mapping[date, Mapping[str, Any]],
    pending: set[date],
    adj: Adjustment,
    day: date,
) -> list[str]:
    """Take the usual shift of the phase out of the HRV and resting-HR components of
    ``readiness`` before their thresholds: ``z`` stays the raw value, ``z_adjusted`` and the
    ``verdict`` are after the shift, ``verdict_unadjusted`` before it. Returns the components
    whose verdict changed."""
    nights = hv.Nights(dict(rows))
    rhr = rh.Days(dict(rows), pending)
    checks = (
        ("hrv", nights.ln.get(day), rc.baseline(nights.ln, day), adj.hrv_ln,
         lambda x: rc.verdict(x, hv.NIGHT_Z_LIMIT)),
        ("resting_hr", rhr.values.get(day), rc.baseline(rhr.final, day), adj.resting_hr_bpm,
         rh.verdict),
    )  # fmt: skip
    changed = []
    for name, value, base, shift, verdict in checks:
        comp = components[name]
        if value is None or base is None or not base.sd:
            continue
        z = (value - base.mean - shift) / base.sd
        comp["z_adjusted"] = rc.rounded(z, 2)
        comp["verdict_unadjusted"] = comp["verdict"]
        comp["verdict"] = verdict(z)
        if comp["verdict"] != comp["verdict_unadjusted"]:
            changed.append(name)
    return changed


def load(
    conn: Any,
    day: date,
    *,
    zone: ZoneInfo,
    now: datetime | None = None,
    wellness: bool = True,
) -> CycleModel:
    """The cycle data up to ``day``; with ``wellness`` also the nights the pattern needs."""
    log = read_log(conn)
    payloads = conn.execute(GARMIN_SQL, {"day": day}).fetchall()
    model = CycleModel(day, log, payloads)
    if not wellness:
        return model
    cycles = model.counted(PATTERN_CYCLES, before=day)
    current = model.last_start(day)
    first = cycles[0].start.day if cycles else (current.day if current else day)
    first = min(first, day - timedelta(days=rc.ROLLING_DAYS))
    load_from = first - timedelta(days=rc.BASELINE_DAYS)
    rows, pending = rh.days_with_pending(conn, load_from, day, zone, now)
    skin = {
        r["wake_date"]: float(r["skin"])
        for r in conn.execute(SKIN_SQL, (load_from, day)).fetchall()
        if r["skin"] is not None
    }
    model.wellness, model.pending, model.skin = rows, pending, skin
    return model


def recovery_context(
    conn: Any, day: date, *, zone: ZoneInfo, now: datetime | None = None
) -> CycleModel | None:
    """The model the recovery evaluations adjust with, or None when they must not: fewer than
    :data:`MIN_PATTERN_CYCLES` cycles with data. (Whether tracking is on is the caller's
    question.)"""
    model = load(conn, day, zone=zone, now=now)
    return model if model.pattern()["available"] else None


# Analysis ---------------------------------------------------------------------------------------


def _range_days(lengths: list[int]) -> int | None:
    return max(lengths) - min(lengths) if len(lengths) >= 2 else None


def flags(model: CycleModel, day: date, pregnancy: Pregnancy) -> list[dict[str, Any]]:
    """The signals worth raising with a doctor (none in a pregnancy); docs/analysis/recovery.md
    (cycle)."""
    if pregnancy.active:
        return []
    out = []
    last = model.last_start(day)
    if last is not None:
        since = (day - last.day).days
        explained = any(e.day >= last.day for e in model.log if e.kind == "none")
        explained |= any(s is not None and s >= last.day for s, _ in model.pregnancies)
        if since >= MISSING_PERIOD_DAYS and not explained:
            out.append(
                {
                    "kind": "no_period",
                    "days": since,
                    "last_start": last.day,
                    "text": f"no period start for {since} days (last {last.day})",
                }
            )
    recent = model.counted(FREQUENCY_CYCLES)
    outside = [c for c in recent if figo_frequency(c.days) != "normal"]
    if len(recent) == FREQUENCY_CYCLES and len(outside) >= FREQUENCY_FLAG:
        lengths = ", ".join(str(c.days) for c in recent)
        out.append(
            {
                "kind": "frequency",
                "cycles": [c.days for c in recent],
                "outside": len(outside),
                "text": (
                    f"{len(outside)} of the last {FREQUENCY_CYCLES} cycles ({lengths} days) lie"
                    f" outside FIGO's normal {FIGO_FREQUENT_BELOW_DAYS}-"
                    f"{FIGO_INFREQUENT_ABOVE_DAYS} days"
                ),
            }
        )
    lengths = model.lengths()
    variation = _range_days(lengths)
    if (
        len(lengths) >= MIN_REGULARITY_CYCLES
        and variation is not None
        and variation > FIGO_REGULAR_MAX_DAYS
    ):
        out.append(
            {
                "kind": "regularity",
                "variation_days": variation,
                "cycles": len(lengths),
                "text": (
                    f"cycle length varied by {variation} days over the last {len(lengths)}"
                    f" cycles (FIGO: regular up to {FIGO_REGULAR_MAX_DAYS_26_41}-"
                    f"{FIGO_REGULAR_MAX_DAYS} days, depending on age)"
                ),
            }
        )
    for f in out:
        f["note"] = NOT_A_DIAGNOSIS
    return out


def now_part(model: CycleModel, day: date) -> dict[str, Any]:
    """Cycle day, estimated phase, how it was estimated, the expected next start with its
    range, and Garmin's own phase and prediction where present."""
    last = model.last_start(day)
    on = model.phase_on(day)
    length, basis = model.expected_days()
    lengths = model.lengths()
    view = model.garmin_view(day)
    garmin_predicted = None  # Garmin's next start: its cycle start + its predicted length
    if view and view.cycle_start and view.predicted_cycle_days:
        garmin_predicted = view.cycle_start + timedelta(days=view.predicted_cycle_days)
    elif last is not None:  # else a predicted cycle of the calendar after the last start
        garmin_predicted = next((d for d in sorted(model.predicted) if d > last.day), None)
    expected = low = high = None
    if last is not None and length is not None:
        expected = last.day + timedelta(days=round(length))
        if lengths:
            low = last.day + timedelta(days=min(lengths))
            high = last.day + timedelta(days=max(lengths))
    ovulation = late = None
    if on is not None and on.get("cycle_days"):
        ovulation = on["start"].day + timedelta(days=round(on["cycle_days"]) - LUTEAL_DAYS - 1)
    elif on is None and last is not None and length is not None:
        late = True  # later than her longest cycle: the phase is not estimated
    return {
        "last_start": last.as_dict() if last else None,
        "cycle_day": (day - last.day).days + 1 if last else None,
        "phase": on["phase"] if on else None,
        "estimate": {
            "cycle_days": rc.rounded(length, 1),
            "basis": basis,
            "cycles": len(lengths),
            "ovulation_estimate": ovulation,
            "luteal_days": LUTEAL_DAYS,
            "ovulation_window_days": OVULATION_WINDOW_DAYS,
        }
        if last
        else None,
        "later_than_longest": bool(late),
        "expected_next_start": expected,
        "expected_range": {"from": low, "to": high} if low else None,
        "garmin_phase": view.phase if view else None,
        "garmin_phase_code": view.phase_code if view else None,
        "garmin_predicted_start": garmin_predicted,
    }


def cycles_part(model: CycleModel, n: int) -> dict[str, Any]:
    """The last ``n`` counted cycles against FIGO's normal frequency and regularity."""
    shown = model.counted(n)
    lengths = [c.days for c in shown]
    variation = _range_days(lengths)
    frequency = {
        f: sum(1 for c in shown if figo_frequency(c.days) == f)
        for f in ("frequent", "normal", "infrequent")
    }
    not_counted = [c for c in model.cycles if not c.counted][-n:]
    return {
        "n": len(shown),
        "lengths_days": lengths,
        "median_days": rc.rounded(statistics.median(lengths), 1) if lengths else None,
        "shortest_days": min(lengths) if lengths else None,
        "longest_days": max(lengths) if lengths else None,
        "variation_days": variation,
        "figo": {
            "frequency_counts": frequency,
            "regular": None
            if variation is None or len(lengths) < MIN_REGULARITY_CYCLES
            else variation <= FIGO_REGULAR_MAX_DAYS,
            "normal_frequency_days": [FIGO_FREQUENT_BELOW_DAYS, FIGO_INFREQUENT_ABOVE_DAYS],
            "regular_max_days": [FIGO_REGULAR_MAX_DAYS_26_41, FIGO_REGULAR_MAX_DAYS],
        },
        "cycles": [c.as_dict() for c in shown],
        "not_counted": [c.as_dict() for c in not_counted],
    }


def analyze(
    conn: Any,
    day: date,
    *,
    zone: ZoneInfo,
    cycles: int = CYCLES,
    now: datetime | None = None,
) -> dict[str, Any]:
    """``coach analysis cycle`` (see the module docstring)."""
    model = load(conn, day, zone=zone, now=now)
    pregnancy = model.pregnancy(day)
    pattern = model.pattern()
    now_info = now_part(model, day)
    if pregnancy.active:
        now_info["phase"] = None
    if not pattern["available"]:  # shown from MIN_PATTERN_CYCLES cycles only
        pattern = {**pattern, "phases": None}
    return {
        "enabled": True,
        "date": day,
        "pregnancy": pregnancy.as_dict(),
        "now": now_info,
        "starts": [s.as_dict() for s in model.starts[-(cycles + 1) :]],
        "cycles": cycles_part(model, cycles),
        "pattern": pattern,
        "flags": flags(model, day, pregnancy),
        "adjusts_recovery": pattern["available"] and not pregnancy.active,
        "constants": {
            "luteal_days": LUTEAL_DAYS,
            "ovulation_window_days": OVULATION_WINDOW_DAYS,
            "menses_days": MENSES_DAYS,
            "manual_wins_days": MANUAL_WINS_DAYS,
            "figo_normal_frequency_days": [FIGO_FREQUENT_BELOW_DAYS, FIGO_INFREQUENT_ABOVE_DAYS],
            "figo_regular_max_days": [FIGO_REGULAR_MAX_DAYS_26_41, FIGO_REGULAR_MAX_DAYS],
            "missing_period_days": MISSING_PERIOD_DAYS,
            "long_gap_days": LONG_GAP_DAYS,
            "pattern_cycles": PATTERN_CYCLES,
            "min_pattern_cycles": MIN_PATTERN_CYCLES,
            "baseline_days": rc.BASELINE_DAYS,
        },
    }


# The log ----------------------------------------------------------------------------------------


def check_kind(kind: str) -> str:
    value = kind.strip().lower().replace("-", "_")
    if value not in KINDS:
        raise CycleError(f"unknown kind {kind!r}; use one of {', '.join(KINDS)}")
    return value


def add(conn: Any, day: date, kind: str, note: str | None = None) -> tuple[LogEntry, bool]:
    """Log an entry; the same day and kind again returns the stored one (``False``: nothing
    new)."""
    kind = check_kind(kind)
    found = conn.execute(
        "SELECT id, date, kind, note, created_at FROM cycle_log WHERE date = %s AND kind = %s"
        " ORDER BY id LIMIT 1",
        (day, kind),
    ).fetchone()
    if found is not None:
        return _entry(found), False
    row = conn.execute(
        "INSERT INTO cycle_log (date, kind, note) VALUES (%s, %s, %s)"
        " RETURNING id, date, kind, note, created_at",
        (day, kind, note),
    ).fetchone()
    return _entry(row), True


def delete(conn: Any, entry_id: int) -> LogEntry:
    row = conn.execute(
        "DELETE FROM cycle_log WHERE id = %s RETURNING id, date, kind, note, created_at",
        (entry_id,),
    ).fetchone()
    if row is None:
        raise CycleError(f"no cycle log entry #{entry_id}; coach athlete cycle show lists them")
    return _entry(row)


def _entry(row: Mapping[str, Any]) -> LogEntry:
    return LogEntry(
        id=row["id"],
        day=row["date"],
        kind=row["kind"],
        note=row["note"],
        created_at=row["created_at"],
    )
