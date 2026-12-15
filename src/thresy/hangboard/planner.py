"""The hangboard plan generator behind ``coach hangboard plan``: a block of sessions on the
athlete's board, with loads from their last test.

Inputs: the board, the athlete's S20 (from a test at most
:data:`~thresy.hangboard.rules.S20_MAX_AGE_DAYS` old: loads always come from a test, never
from a grade), their body weight, the calibrated load factors (:func:`thresy.hangboard.history.
overrides`), the goal (``strength``, ``mixed``, ``endurance``), the focus (``edges``,
``pockets``, ``mixed``), the block's weeks, sessions per week and weekdays, and the athlete's
age, years of climbing and whether a finger is injured.

**Safety first** (:func:`check_athlete`, :func:`check_days`), each refusal a
:class:`Refusal` with a message the coach can pass on: no plan under
:data:`~thresy.hangboard.rules.MIN_AGE_YEARS`, with less than
:data:`~thresy.hangboard.rules.MIN_YEARS_CLIMBING` of climbing, or with an injured finger;
repeaters only below :data:`~thresy.hangboard.rules.MAX_HANGS_MIN_YEARS`; never two hangboard
days in a row (:data:`~thresy.hangboard.rules.MIN_REST_H`). Monos, full crimp and one-arm grips
are never prescribed.

**Grips** (:func:`candidates`, :func:`choose`): the prescribed two-hand grips of the focus
(edges: half crimp and open hand; pockets: three and two fingers), each with the athlete's 13 s
capacity ``S20 x f / MARGIN`` (``f`` the calibrated factor where there is one, else the model's).
A grip qualifies when that lies within :data:`~thresy.hangboard.rules.GRIP_WINDOW_PCT`; the one
closest to :data:`~thresy.hangboard.rules.GRIP_TARGET_PCT` is chosen, four fingers before three
on edges. Max-hang sessions use two grips: on edges the closest half-crimp grip and the same
edge open-handed (another open-hand edge if that is outside the window), on pockets two finger
sets, with mixed focus a half-crimp edge and a pocket. Repeaters use one open-hand grip, the one
on which the repeater load lies closest to body weight. When no grip of a kind lies in the
window, the nearest one is taken and the plan says so.

**Sessions** (:func:`make_plan`): the block's weeks run from ``start`` in spans of seven days;
in each, the sessions fall on the chosen weekdays. Goal ``strength``: max hangs only;
``endurance``: repeaters only; ``mixed``: the second session of each week is repeaters (with one
session a week, every second week). The last week is a deload; the last session of the block
is a retest on the test the last S20 came from. Every session begins with a progressive warm-up
written out (:func:`warmup`).

* Max hangs: :data:`~thresy.hangboard.rules.MAX_HANG_S` s at the load the athlete could hold
  for 13 s, :data:`~thresy.hangboard.rules.MAX_HANG_REST_S` s rest; hangs per session and
  load from :data:`~thresy.hangboard.rules.MAX_HANG_SETS` and
  :data:`~thresy.hangboard.rules.MAX_HANG_LOAD`, the deload from
  :data:`~thresy.hangboard.rules.DELOAD_SETS` and :data:`~thresy.hangboard.rules.DELOAD_LOAD`.
  The hangs are the session's total, split over its grips, the first grip taking the odd one
  (:func:`split_hangs`: 5 hangs on two grips are 3 + 2).
* Repeaters: 7 s on, 3 s off, six hangs a set, at
  :data:`~thresy.hangboard.rules.REPEATER_INTENSITY` of the 10 s maximum on the grip.
* Loads: ``S20 x f x Rohmert's relative load x body weight``, printed as added weight or
  assistance in steps of :data:`~thresy.hangboard.rules.LOAD_STEP_KG`.

Each session becomes a planned workout (sport ``climb``, kind ``hangboard``): a title, a
description in words, and a ``target`` whose ``hangboard`` object is the prescription
``coach hangboard log --planned`` copies (:func:`Session.target`).

Standard library only; no database.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from thresy.hangboard import catalogue, grades, history, model, rules

GOALS = ("strength", "mixed", "endurance")
FOCI = ("edges", "pockets", "mixed")
WEEKS_RANGE = (2, 6)
PER_WEEK_RANGE = (1, 3)
DEFAULT_DAYS: dict[int, tuple[int, ...]] = {1: (1,), 2: (0, 3), 3: (0, 2, 4)}
"""Weekdays (0 = Monday) by sessions per week: Tue; Mon and Thu; Mon, Wed and Fri."""
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
FULL_DAY_NAMES = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
TARGET_VERSION = 1
GROUP_REST_S = 180.0
"""Rest between the groups (grips) of a session, for the time estimate."""
WARMUP_HANGS = 2
WARMUP_HANG_S = 10.0
WARMUP_REST_S = 30.0
PRIMER_HANG_S = 5.0
PRIMER_REST_S = 60.0
WARMUP_FINAL_REST_S = 120.0
TEST_REST_S = 180.0
TEST_ATTEMPTS = 3
"""Attempts after the work-up, for the time estimate of a retest."""
GRIP_WORDS = {"half-crimp": "half crimp", "open": "open hand", "full-crimp": "full crimp"}
SESSION_WORDS = {"max-hang": "max hangs", "repeater": "repeaters", "test": "retest"}


class Refusal(Exception):
    """The plan is refused; ``message`` says why and what to do instead."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


class PlanInputError(ValueError):
    """A bad option (exit code 2)."""


# Safety ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Athlete:
    age: float
    years_climbing: float
    finger_injury: bool = False


def check_options(*, goal: str, focus: str, weeks: int, per_week: int) -> None:
    """Raise :class:`PlanInputError` for an unknown goal or focus, or a block out of range."""
    if goal not in GOALS:
        raise PlanInputError(f"--goal is one of {', '.join(GOALS)}, not {goal!r}")
    if focus not in FOCI:
        raise PlanInputError(f"--focus is one of {', '.join(FOCI)}, not {focus!r}")
    if not WEEKS_RANGE[0] <= weeks <= WEEKS_RANGE[1]:
        raise PlanInputError(f"--weeks is {WEEKS_RANGE[0]} to {WEEKS_RANGE[1]} (a block)")
    if not PER_WEEK_RANGE[0] <= per_week <= PER_WEEK_RANGE[1]:
        raise PlanInputError(f"--per-week is {PER_WEEK_RANGE[0]} to {PER_WEEK_RANGE[1]}")


def check_athlete(athlete: Athlete) -> list[str]:
    """Refuse a plan the athlete should not get; returns notes on what was restricted."""
    if athlete.finger_injury:
        raise Refusal(
            "finger-injury",
            "no hangboard plan with an injured finger. Let a physiotherapist or sports doctor"
            " see it first and follow their return-to-climbing plan; hangboarding comes back"
            " last, with their go-ahead.",
        )
    if athlete.age < rules.MIN_AGE_YEARS:
        raise Refusal(
            "under-16",
            f"no hangboard plan under {rules.MIN_AGE_YEARS:g}: the finger growth plates are"
            " still open, and maximal hangs can injure them. Climbing itself, varied and for"
            " fun, trains the fingers safely until then.",
        )
    if athlete.years_climbing < rules.MIN_YEARS_CLIMBING:
        raise Refusal(
            "beginner",
            f"no hangboard plan with less than {rules.MIN_YEARS_CLIMBING:g} year of climbing:"
            " just climb. Climbing builds finger strength fastest at this stage, and tendons"
            " and pulleys need time to catch up with the muscles.",
        )
    notes = []
    if athlete.years_climbing < rules.MAX_HANGS_MIN_YEARS:
        notes.append(
            f"repeaters only, no max hangs: {athlete.years_climbing:g} years of climbing (max"
            f" hangs from {rules.MAX_HANGS_MIN_YEARS:g} years)."
        )
    return notes


def check_days(days: Sequence[int]) -> None:
    """Refuse weekdays (0 = Monday) that put two hangboard days in a row, also across the
    week's end (Sunday then Monday)."""
    if len(set(days)) != len(days):
        raise PlanInputError("--days names a day twice")
    ordered = sorted(days)
    min_gap = math.ceil(rules.MIN_REST_H / 24)
    for a, b in zip(ordered, [*ordered[1:], ordered[0] + 7], strict=True):
        if len(ordered) > 1 and b - a < min_gap:
            raise Refusal(
                "days-in-a-row",
                f"{DAY_NAMES[a]} and {DAY_NAMES[b % 7]} are hangboard days in a row: fingers"
                f" need at least {rules.MIN_REST_H:g} h between hangboard sessions. Choose"
                " days with a day off between them, e.g. mon,thu.",
            )


def parse_days(text: str | None, per_week: int | None) -> tuple[tuple[int, ...], int]:
    """Weekdays from ``mon,thu`` (default by sessions per week) and the sessions per week."""
    if not text:
        n = per_week or 2
        if n not in DEFAULT_DAYS:
            raise PlanInputError(f"--per-week is {PER_WEEK_RANGE[0]} to {PER_WEEK_RANGE[1]}")
        return DEFAULT_DAYS[n], n
    days = []
    for word in text.replace(" ", "").lower().split(","):
        found = [
            i for i, name in enumerate(FULL_DAY_NAMES) if len(word) >= 3 and name.startswith(word)
        ]
        if len(found) != 1:
            raise PlanInputError(f"--days takes weekdays such as mon,thu; not {word!r}")
        days.append(found[0])
    if per_week is not None and per_week != len(days):
        raise PlanInputError(f"--per-week {per_week} but --days names {len(days)} days")
    if not PER_WEEK_RANGE[0] <= len(days) <= PER_WEEK_RANGE[1]:
        raise PlanInputError(f"one to three hangboard days a week, not {len(days)}")
    return tuple(sorted(days)), len(days)


# Loads -----------------------------------------------------------------------------------------


def round_load(kg: float) -> float:
    """Round to :data:`~thresy.hangboard.rules.LOAD_STEP_KG` (no -0.0)."""
    step = rules.LOAD_STEP_KG
    value = math.floor(kg / step + 0.5) * step
    return 0.0 if value == 0 else value


def added_kg(load_pct: float, body_kg: float) -> float:
    """Total load (% of body weight) as rounded added weight (negative: assistance)."""
    return round_load(body_kg * load_pct / 100.0 - body_kg)


def load_text(kg: float) -> str:
    """``+12 kg``, ``-3.5 kg assistance``, ``body weight``."""
    if kg == 0:
        return "body weight"
    if kg > 0:
        return f"+{kg:g} kg"
    return f"{kg:g} kg assistance".replace("-", "−", 1)


def capacity13(s20: float, factor: float) -> float:
    """The total load (% of body weight) held for 13 s on a grip: ``S20 x f / MARGIN``."""
    return s20 * factor / model.MARGIN


# Grips -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Choice:
    """A grip the plan may prescribe, with the athlete's capacity on it."""

    grip: catalogue.Grip
    factor: float
    calibrated: bool
    s20: float

    @property
    def key(self) -> str:
        return self.grip.key

    @property
    def capacity13_pct(self) -> float:
        return capacity13(self.s20, self.factor)

    @property
    def capacity10_pct(self) -> float:
        return self.s20 * self.factor

    @property
    def in_window(self) -> bool:
        low, high = rules.GRIP_WINDOW_PCT
        return low <= self.capacity13_pct <= high

    def distance(self, target: float) -> float:
        return abs(self.capacity13_pct - target)

    def window_distance(self) -> float:
        low, high = rules.GRIP_WINDOW_PCT
        return max(low - self.capacity13_pct, self.capacity13_pct - high, 0.0)

    def as_dict(self) -> dict[str, Any]:
        return {
            "grip": self.key,
            "label": grip_label(self.grip),
            "factor": round(self.factor, 3),
            "calibrated": self.calibrated,
            "capacity13_pct": round(self.capacity13_pct, 1),
            "capacity10_pct": round(self.capacity10_pct, 1),
            "in_window": self.in_window,
        }


def grip_label(grip: catalogue.Grip) -> str:
    """``Little edge, 4F, half crimp``."""
    return f"{grip.label}, {grip.fingers}, {GRIP_WORDS.get(grip.grip, grip.grip)}"


EXCLUDED_FLAGS = ("one-arm", "uneven", "open-question")
"""Grips the generator leaves out besides those not prescribed: one-arm grips, pairs of holds of
different depth (one hand carries more), and grips whose load factor is an open question."""


def plannable(grip: catalogue.Grip) -> bool:
    """Whether the generator may prescribe a grip: prescribed (no monos, no full crimp), two
    hands, and none of :data:`EXCLUDED_FLAGS`."""
    return (
        grip.prescribed
        and grip.hands == 2
        and not any(flag in grip.flags for flag in EXCLUDED_FLAGS)
    )


def candidates(
    board: catalogue.Board, s20: float, overrides: Mapping[str, float] | None = None
) -> list[Choice]:
    """Every grip the generator may prescribe on ``board``, with the athlete's capacity."""
    overrides = overrides or {}
    found = []
    for grip in catalogue.grips(board):
        if not plannable(grip):
            continue
        kind = grip.holds[0].type
        if kind not in ("edge", "pocket"):
            continue
        factor = model.load_factor(grip, overrides)
        found.append(Choice(grip, factor, grip.key in overrides, s20))
    return found


def _kind(choice: Choice) -> str:
    return choice.grip.holds[0].type


def _closest(options: Sequence[Choice], target: float) -> Choice | None:
    """The option in the window closest to ``target``; else the one nearest the window."""
    if not options:
        return None
    inside = [c for c in options if c.in_window]
    if inside:
        return min(inside, key=lambda c: (c.distance(target), -c.factor, c.key))
    return min(options, key=lambda c: (c.window_distance(), c.key))


def _four_fingers(options: Sequence[Choice]) -> list[Choice]:
    """Four-finger grips when one of them lies in the window, else all."""
    four = [c for c in options if c.grip.fingers == "4F"]
    return four if any(c.in_window for c in four) else list(options)


def choose(choices: Sequence[Choice], focus: str, protocol: str) -> list[Choice]:
    """The grips of a session (module docstring)."""
    target = rules.GRIP_TARGET_PCT
    edges = [c for c in choices if _kind(c) == "edge"]
    pockets = [c for c in choices if _kind(c) == "pocket" and c.grip.fingers != "4F"]
    if protocol == "repeater":
        # the repeater load (10 s max x intensity) closest to body weight
        pool = pockets if focus == "pockets" else edges
        pool = _four_fingers([c for c in pool if c.grip.grip == "open"] or pool)
        aim = rules.REPEATER_TARGET_PCT / rules.REPEATER_INTENSITY / model.MARGIN
        found = _closest(pool, aim)
        return [found] if found else []
    if focus == "pockets":
        first = _closest(pockets, target)
        if first is None:
            return []
        others = [c for c in pockets if c.grip.fingers != first.grip.fingers]
        second = _closest(others, target)
        return [first] if second is None else [first, second]
    crimps = _four_fingers([c for c in edges if c.grip.grip == "half-crimp"])
    first = _closest(crimps or edges, target)
    if first is None:
        return []
    if focus == "mixed":
        second = _closest(pockets, target)
        return [first] if second is None else [first, second]
    opens = [c for c in edges if c.grip.grip == "open" and c.key != first.key]
    same_hold = [c for c in opens if c.grip.holds == first.grip.holds and c.in_window]
    second = same_hold[0] if same_hold else _closest(_four_fingers(opens), target)
    return [first] if second is None else [first, second]


def warmup_grip(
    board: catalogue.Board, s20: float, overrides: Mapping[str, float] | None = None
) -> Choice | None:
    """The easiest plannable edge or jug grip in open hand (the big edges, a jug)."""
    options = []
    for grip in catalogue.grips(board):
        if not plannable(grip) or grip.grip != "open":
            continue
        if grip.holds[0].type not in ("edge", "jug"):
            continue
        options.append(
            Choice(grip, model.load_factor(grip, overrides), grip.key in (overrides or {}), s20)
        )
    if not options:
        return None
    return max(options, key=lambda c: (c.factor, c.grip.holds[0].type == "jug", c.key))


# Sessions --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Group:
    """One group of identical hangs a session prescribes."""

    grip: str
    label: str
    hands: int
    protocol: str
    sets: int
    reps: int
    hang_s: float
    rest_s: float | None
    set_rest_s: float | None
    load_pct: float
    """Total load, % of body weight, before rounding."""
    added_kg: float
    intensity: float
    """Share of the 13 s maximum (max hangs) or of the 10 s maximum (repeaters)."""
    effort: str = "reserve"

    @property
    def seconds(self) -> float:
        """Time the group takes, rests between its sets included."""
        per_set = self.reps * self.hang_s + (self.reps - 1) * (self.rest_s or 0)
        return self.sets * per_set + (self.sets - 1) * (self.set_rest_s or 0)

    def as_dict(self) -> dict[str, Any]:
        return {
            "grip": self.grip,
            "label": self.label,
            "hands": self.hands,
            "protocol": self.protocol,
            "sets": self.sets,
            "reps": self.reps,
            "hang_s": self.hang_s,
            "rest_s": self.rest_s,
            "set_rest_s": self.set_rest_s,
            "added_kg": self.added_kg,
            "load_pct": round(self.load_pct, 1),
            "intensity": self.intensity,
            "effort": self.effort,
        }

    def line(self) -> str:
        shape = f"{self.sets} × {self.hang_s:g} s"
        if self.reps > 1:
            shape = f"{self.sets} sets of {self.reps} × {self.hang_s:g} s on, {self.rest_s:g} s off"
        return f"{self.label}: {shape} at {load_text(self.added_kg)}"

    def short(self) -> str:
        """``little-edge 4F half crimp +12 kg``."""
        grip = self.grip.split(":")
        words = GRIP_WORDS.get(grip[2], grip[2])
        load = "bw" if self.added_kg == 0 else f"{self.added_kg:+g} kg"
        return f"{grip[0]} {grip[1]} {words} {load}"


@dataclass(frozen=True)
class WarmupStep:
    text: str
    seconds: float
    """The time the step takes, rests included."""
    grip: str | None = None
    hangs: int = 0
    hang_s: float = 0.0
    rest_s: float = 0.0
    added_kg: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "seconds": self.seconds,
            "grip": self.grip,
            "hangs": self.hangs,
            "hang_s": self.hang_s,
            "rest_s": self.rest_s,
            "added_kg": self.added_kg,
        }


@dataclass(frozen=True)
class Retest:
    """The test of the block's last session."""

    test_id: str
    grip: str
    label: str
    hands: int
    seconds: float
    expected_pct: float
    """The maximum the last S20 predicts for the test, % of body weight."""
    expected_added_kg: float
    steps_added_kg: tuple[float, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "test": self.test_id,
            "grip": self.grip,
            "hands": self.hands,
            "seconds": self.seconds,
            "expected_pct": round(self.expected_pct, 1),
            "expected_added_kg": self.expected_added_kg,
            "steps_added_kg": list(self.steps_added_kg),
            "step_kg": rules.RETEST_STEP_KG,
        }


@dataclass
class Session:
    date: date
    week: int
    """1-based week of the block."""
    index: int
    """1-based session within the week."""
    number: int
    """1-based session within the block."""
    total: int
    weeks: int
    kind: str
    """``max-hang``, ``repeater`` or ``test``."""
    deload: bool
    board: catalogue.Board
    groups: list[Group] = field(default_factory=list)
    warmup: list[WarmupStep] = field(default_factory=list)
    retest: Retest | None = None
    context: dict[str, Any] = field(default_factory=dict)

    @property
    def title(self) -> str:
        """``Max hangs, week 1/4``; the plan shows the kind (hangboard) next to it."""
        if self.kind == "test":
            return f"Retest {self.retest.test_id if self.retest else ''}".strip()
        what = SESSION_WORDS[self.kind]
        if self.deload:
            what = f"deload {what}"
        return f"{what[0].upper()}{what[1:]}, week {self.week}/{self.weeks}"

    @property
    def seconds(self) -> float:
        total = sum(step.seconds for step in self.warmup)
        total += sum(g.seconds for g in self.groups) + GROUP_REST_S * max(len(self.groups) - 1, 0)
        if self.retest is not None:
            hangs = len(self.retest.steps_added_kg) + TEST_ATTEMPTS
            total += hangs * (self.retest.seconds + TEST_REST_S)
        return total

    @property
    def duration_min(self) -> int:
        """The session's time, rounded up to 5 min."""
        return int(5 * math.ceil(self.seconds / 300))

    def summary(self) -> str:
        """One line for ``coach plan show``."""
        if self.kind == "test" and self.retest is not None:
            return (
                f"retest {self.retest.test_id}, {self.retest.seconds:g} s: work up to about"
                f" {load_text(self.retest.expected_added_kg)}"
            )
        what = SESSION_WORDS[self.kind]
        if self.deload:
            what = f"deload {what}"
        g = self.groups[0]
        if g.reps == 1:  # max hangs: the hangs of each grip, "3+2x10 s"
            shape = "+".join(str(x.sets) for x in self.groups) + f"×{g.hang_s:g} s"
        else:
            shape = f"{g.sets}×{g.reps}×{g.hang_s:g} s"
        return f"{what} {shape}: " + ", ".join(x.short() for x in self.groups)

    def description(self) -> str:
        lines = [self._headline()]
        lines.append(f"Warm-up, about {round(sum(s.seconds for s in self.warmup) / 60)} min:")
        lines += [f"- {step.text}" for step in self.warmup]
        if self.kind == "max-hang":
            lines.append(
                f"Max hangs: {rules.MAX_HANG_S:g} s each with about {model.RESERVE_S:g} s in"
                f" reserve, {fmt_rest(rules.MAX_HANG_REST_S)} rest between hangs:"
            )
            lines += [f"- {g.line()}" for g in self.groups]
            if len(self.groups) > 1:
                lines.append(f"{fmt_rest(GROUP_REST_S)} rest between the grips.")
        elif self.kind == "repeater":
            lines.append(
                f"Repeaters: {fmt_rest(rules.REPEATER_SET_REST_S)} rest between sets; stop the"
                " set when the form breaks:"
            )
            lines += [f"- {g.line()}" for g in self.groups]
        elif self.retest is not None:
            r = self.retest
            steps = ", ".join(load_text(kg) for kg in r.steps_added_kg)
            lines.append(
                f"Test {r.test_id} ({r.label}, {r.hands} {'hands' if r.hands == 2 else 'hand'}):"
                f" {r.seconds:g} s hangs, {fmt_rest(TEST_REST_S)} rest. Work up: {steps}; then"
                f" add {rules.RETEST_STEP_KG:g} kg a hang until one fails (the last test"
                f" predicts about {load_text(r.expected_added_kg)})."
            )
            lines.append(
                f"Record the best full {r.seconds:g} s hang: coach hangboard test {r.test_id}"
                f" --seconds {r.seconds:g} --added KG --planned (this workout's id)."
            )
        lines.append(f"Stop at once on finger pain. About {self.duration_min} min.")
        return "\n".join(lines)

    def _headline(self) -> str:
        where = f"on the {self.board.name}"
        if self.kind == "test":
            return f"Retest {where}, the last session of the block."
        what = SESSION_WORDS[self.kind].capitalize()
        load = ""
        if self.kind == "max-hang" and self.groups:
            load = f" ({self.groups[0].intensity * 100:g} % of the 13 s maximum)"
        deload = " (deload)" if self.deload else ""
        return f"{what} {where}, week {self.week} of {self.weeks}{deload}{load}."

    def target(self) -> dict[str, Any]:
        """The planned workout's ``target``: ``duration_min`` and the prescription."""
        hb: dict[str, Any] = {
            "version": TARGET_VERSION,
            "board": self.board.key,
            "session": self.kind,
            "deload": self.deload,
            "week": self.week,
            "weeks": self.weeks,
            "number": self.number,
            "of": self.total,
            **self.context,
            "warmup": [s.as_dict() for s in self.warmup],
            "groups": [g.as_dict() for g in self.groups],
            "test": self.retest.as_dict() if self.retest else None,
            "summary": self.summary(),
        }
        return {"duration_min": self.duration_min, "hangboard": hb}

    def as_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "week": self.week,
            "index": self.index,
            "number": self.number,
            "kind": self.kind,
            "deload": self.deload,
            "title": self.title,
            "description": self.description(),
            "duration_min": self.duration_min,
            "target": self.target(),
        }


def fmt_rest(seconds: float) -> str:
    """``3 min``, ``30 s``, ``1:30 min``."""
    if seconds >= 60 and seconds % 60 == 0:
        return f"{seconds / 60:g} min"
    if seconds >= 60:
        return f"{int(seconds // 60)}:{int(seconds % 60):02d} min"
    return f"{seconds:g} s"


def warmup_loads(capacity10_pct: float, body_kg: float) -> list[float]:
    """The added kg of the warm-up steps on the easiest grip, whose 10 s maximum is
    ``capacity10_pct``: :data:`~thresy.hangboard.rules.WARMUP_STEPS` of it, never above body
    weight, leaving out a step within :data:`~thresy.hangboard.rules.WARMUP_MIN_STEP_PCT` of
    body weight of the next one, so every step is a real increase."""
    loads = [min(added_kg(capacity10_pct * share, body_kg), 0.0) for share in rules.WARMUP_STEPS]
    gap = body_kg * rules.WARMUP_MIN_STEP_PCT / 100
    kept: list[float] = []
    for kg in reversed(loads):  # from the top: the highest step always stays
        if not kept or kept[-1] - kg > gap:
            kept.append(kg)
    return kept[::-1]


def warmup(
    first: Group | None,
    easy: Choice | None,
    *,
    s20: float,
    body_kg: float,
    kind: str,
) -> list[WarmupStep]:
    """The progressive warm-up of a session (module docstring): general, then the easiest
    grip at rising shares of its 10 s maximum (never above body weight, :func:`warmup_loads`),
    then primers on the session's first grip."""
    steps = [
        WarmupStep(
            f"{fmt_rest(rules.WARMUP_GENERAL_S)}: pulse up (skipping, jumping jacks), arm and"
            " shoulder circles, open and close the hands.",
            rules.WARMUP_GENERAL_S,
        )
    ]
    if easy is not None:
        for kg in warmup_loads(s20 * easy.factor, body_kg):
            hangs = WARMUP_HANGS
            assist = " (feet on a chair or a pulley)" if kg < 0 else ""
            steps.append(
                WarmupStep(
                    f"{grip_label(easy.grip)}: {hangs} × {WARMUP_HANG_S:g} s at"
                    f" {load_text(kg)}{assist}, {fmt_rest(WARMUP_REST_S)} rest.",
                    hangs * (WARMUP_HANG_S + WARMUP_REST_S),
                    easy.key,
                    hangs,
                    WARMUP_HANG_S,
                    WARMUP_REST_S,
                    kg,
                )
            )
    if first is not None and kind == "max-hang":
        for share in rules.WARMUP_PRIMERS:
            kg = added_kg(first.load_pct * share, body_kg)
            steps.append(
                WarmupStep(
                    f"{first.label}: 1 × {PRIMER_HANG_S:g} s at {load_text(kg)},"
                    f" {fmt_rest(PRIMER_REST_S)} rest.",
                    PRIMER_HANG_S + PRIMER_REST_S,
                    first.grip,
                    1,
                    PRIMER_HANG_S,
                    PRIMER_REST_S,
                    kg,
                )
            )
    elif first is not None and kind == "repeater":
        steps.append(
            WarmupStep(
                f"{first.label}: 1 × {first.hang_s:g} s at {load_text(first.added_kg)},"
                f" {fmt_rest(PRIMER_REST_S)} rest.",
                first.hang_s + PRIMER_REST_S,
                first.grip,
                1,
                first.hang_s,
                PRIMER_REST_S,
                first.added_kg,
            )
        )
    steps.append(
        WarmupStep(
            f"{fmt_rest(WARMUP_FINAL_REST_S)} rest, then the first set.",
            WARMUP_FINAL_REST_S,
            rest_s=WARMUP_FINAL_REST_S,
        )
    )
    return steps


def _week_value(values: tuple[float, ...], week: int) -> float:
    return values[min(week, len(values)) - 1]


def max_hang_groups(
    grips: Sequence[Choice], *, week: int, deload: bool, body_kg: float
) -> list[Group]:
    total = int(rules.DELOAD_SETS if deload else _week_value(rules.MAX_HANG_SETS, week))
    share = rules.DELOAD_LOAD if deload else _week_value(rules.MAX_HANG_LOAD, week)
    return [
        Group(
            grip=c.key,
            label=grip_label(c.grip),
            hands=2,
            protocol="max-hang",
            sets=sets,
            reps=1,
            hang_s=rules.MAX_HANG_S,
            rest_s=None,
            set_rest_s=rules.MAX_HANG_REST_S,
            load_pct=c.capacity13_pct * share,
            added_kg=added_kg(c.capacity13_pct * share, body_kg),
            intensity=share,
        )
        for c, sets in zip(grips, split_hangs(total, len(grips)), strict=True)
    ]


def split_hangs(total: int, grips: int) -> list[int]:
    """The session's ``total`` max hangs spread over ``grips`` grips, the first grips taking
    the odd ones: 5 over two grips is 3 + 2."""
    if grips < 1:
        return []
    return [total // grips + (1 if i < total % grips else 0) for i in range(grips)]


def repeater_groups(
    grips: Sequence[Choice], *, week: int, deload: bool, body_kg: float
) -> list[Group]:
    sets = int(rules.REPEATER_DELOAD_SETS if deload else _week_value(rules.REPEATER_SETS, week))
    share = rules.REPEATER_INTENSITY * (rules.DELOAD_LOAD if deload else 1.0)
    return [
        Group(
            grip=c.key,
            label=grip_label(c.grip),
            hands=2,
            protocol="repeater",
            sets=sets,
            reps=int(rules.REPEATER_REPS),
            hang_s=rules.REPEATER_HANG_S,
            rest_s=rules.REPEATER_REST_S,
            set_rest_s=rules.REPEATER_SET_REST_S,
            load_pct=c.capacity10_pct * share,
            added_kg=added_kg(c.capacity10_pct * share, body_kg),
            intensity=round(share, 4),
        )
        for c in grips
    ]


def retest(
    board: catalogue.Board, test_id: str, *, seconds: float, s20: float, body_kg: float
) -> Retest:
    """The block's retest on ``test_id``: work-up loads from the maximum the S20 predicts."""
    grip = history.test_grip(board, test_id)
    hands = board.test(test_id).hands
    factor = history.prior_factor(board, grip, hands)
    expected = s20 * factor / model.duration_factor(seconds)
    return Retest(
        test_id=test_id,
        grip=grip.key,
        label=grip_label(grip),
        hands=hands,
        seconds=seconds,
        expected_pct=expected,
        expected_added_kg=added_kg(expected, body_kg),
        steps_added_kg=tuple(added_kg(expected * s, body_kg) for s in rules.RETEST_STEPS),
    )


def session_dates(start: date, weeks: int, days: Sequence[int]) -> list[tuple[int, int, date]]:
    """``(week, index, date)`` of every session: week k spans ``start + 7(k-1)`` to six days
    later, and holds the chosen weekdays in date order."""
    out = []
    for week in range(1, weeks + 1):
        first = start + timedelta(days=7 * (week - 1))
        span = [first + timedelta(days=i) for i in range(7)]
        chosen = [d for d in span if d.weekday() in days]
        out += [(week, i, d) for i, d in enumerate(chosen, 1)]
    return out


def session_kind(goal: str, week: int, index: int, per_week: int, repeaters_only: bool) -> str:
    if repeaters_only or goal == "endurance":
        return "repeater"
    if goal == "strength":
        return "max-hang"
    if per_week == 1:
        return "repeater" if week % 2 == 0 else "max-hang"
    return "repeater" if index == 2 else "max-hang"


@dataclass
class Plan:
    board: catalogue.Board
    s20: float
    body_kg: float
    goal: str
    focus: str
    weeks: int
    per_week: int
    days: tuple[int, ...]
    start: date
    sessions: list[Session]
    grips: dict[str, list[Choice]]
    """``max-hang`` and ``repeater`` -> the chosen grips."""
    candidates: list[Choice]
    notes: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "board": self.board.key,
            "board_name": self.board.name,
            "s20_pct": round(self.s20, 1),
            "body_weight_kg": self.body_kg,
            "goal": self.goal,
            "focus": self.focus,
            "weeks": self.weeks,
            "per_week": self.per_week,
            "days": [DAY_NAMES[d] for d in self.days],
            "start": self.start,
            "end": self.sessions[-1].date if self.sessions else self.start,
            "grips": {k: [c.as_dict() for c in v] for k, v in self.grips.items()},
            "candidates": [c.as_dict() for c in self.candidates],
            "sessions": [s.as_dict() for s in self.sessions],
            "notes": self.notes,
        }


def make_plan(
    *,
    board: catalogue.Board,
    s20: float,
    test_id: str,
    test_seconds: float,
    body_kg: float,
    athlete: Athlete,
    goal: str = "strength",
    focus: str = "edges",
    weeks: int = 4,
    per_week: int = 2,
    days: Sequence[int] | None = None,
    start: date,
    overrides: Mapping[str, float] | None = None,
    context: Mapping[str, Any] | None = None,
) -> Plan:
    """A block of hangboard sessions (module docstring). Raises :class:`Refusal` or
    :class:`PlanInputError`."""
    check_options(goal=goal, focus=focus, weeks=weeks, per_week=per_week)
    notes = check_athlete(athlete)
    repeaters_only = athlete.years_climbing < rules.MAX_HANGS_MIN_YEARS
    days = tuple(sorted(days)) if days else DEFAULT_DAYS[per_week]
    if len(days) != per_week:
        raise PlanInputError(f"--per-week {per_week} needs {per_week} days, not {len(days)}")
    check_days(days)
    try:
        board.test(test_id)
    except KeyError:
        test_id = board.tests[0].id if board.tests else ""
    if not test_id:
        raise PlanInputError(f"{board.name} names no strength test: it cannot be planned yet")

    pool = candidates(board, s20, overrides)
    kinds = []
    if not repeaters_only and goal != "endurance":
        kinds.append("max-hang")
    if repeaters_only or goal != "strength":
        kinds.append("repeater")
    chosen: dict[str, list[Choice]] = {}
    for kind in kinds:
        chosen[kind] = choose(pool, focus, kind)
        if not chosen[kind]:
            raise Refusal(
                "no-grip",
                f"no grip on the {board.name} suits {SESSION_WORDS[kind]} with the focus"
                f" {focus}: try --focus edges",
            )
        low, high = rules.GRIP_WINDOW_PCT
        for c in chosen[kind]:
            if not c.in_window and all(grip_label(c.grip) not in note for note in notes):
                notes.append(
                    f"{grip_label(c.grip)}: the 13 s capacity, {c.capacity13_pct:.0f} % of body"
                    f" weight, lies outside {low:g}-{high:g} %; no grip of the focus does, so"
                    " the nearest is used and the load needs more added weight or assistance."
                )
    easy = warmup_grip(board, s20, overrides)
    dates = session_dates(start, weeks, days)
    total = len(dates)
    sessions = []
    for number, (week, index, day) in enumerate(dates, 1):
        deload = week == weeks
        last = number == total
        kind = "test" if last else session_kind(goal, week, index, per_week, repeaters_only)
        session = Session(
            date=day,
            week=week,
            index=index,
            number=number,
            total=total,
            weeks=weeks,
            kind=kind,
            deload=deload,
            board=board,
            context=dict(context or {}),
        )
        if kind == "max-hang":
            session.groups = max_hang_groups(
                chosen["max-hang"], week=week, deload=deload, body_kg=body_kg
            )
        elif kind == "repeater":
            session.groups = repeater_groups(
                chosen["repeater"], week=week, deload=deload, body_kg=body_kg
            )
        else:
            session.retest = retest(board, test_id, seconds=test_seconds, s20=s20, body_kg=body_kg)
        session.warmup = warmup(
            session.groups[0] if session.groups else None,
            easy,
            s20=s20,
            body_kg=body_kg,
            kind=kind,
        )
        sessions.append(session)
    return Plan(
        board=board,
        s20=s20,
        body_kg=body_kg,
        goal=goal,
        focus=focus,
        weeks=weeks,
        per_week=per_week,
        days=days,
        start=start,
        sessions=sessions,
        grips=chosen,
        candidates=sorted(pool, key=lambda c: -c.capacity13_pct),
        notes=notes,
    )


def grade_range(s20: float, scale: str) -> dict[str, Any]:
    """The grade a typical climber with ``s20`` climbs, with the fit's uncertainty: one
    residual SD either side (about +-3 grades)."""
    fitted = grades.line()
    estimate = grades.grade_for_s20(s20)
    sd = fitted.residual_sd / fitted.slope
    out = estimate.as_dict(scale)
    out["sd_ircra"] = round(sd, 1)
    out["low"] = out["high"] = None
    if estimate.band == "within":
        low, high = estimate.ircra - sd, estimate.ircra + sd
        out["low"] = (
            grades.label(low, scale)
            if low >= fitted.low
            else f"< {grades.label(fitted.low, scale)}"
        )
        out["high"] = (
            grades.label(high, scale)
            if high <= fitted.high
            else f"> {grades.label(fitted.high, scale)}"
        )
    return out


def grade_text(grade: Mapping[str, Any], scale: str) -> str:
    name = grades.SCALE_NAMES[scale]
    if grade["band"] == "below":
        return f"{name} {grade['label']}: below the grades the data cover"
    if grade["band"] == "above":
        return f"{name} {grade['label']}: above the grades the data cover"
    return (
        f"{name} {grade['label']} (likely {grade['low']} to {grade['high']}, ±"
        f"{grade['sd_ircra']:g} IRCRA steps; approximate)"
    )


__all__ = [
    "FOCI",
    "GOALS",
    "Athlete",
    "Choice",
    "Group",
    "Plan",
    "PlanInputError",
    "Refusal",
    "Retest",
    "Session",
    "WarmupStep",
    "added_kg",
    "candidates",
    "capacity13",
    "check_athlete",
    "check_days",
    "check_options",
    "choose",
    "grade_range",
    "grade_text",
    "load_text",
    "make_plan",
    "parse_days",
    "round_load",
    "session_dates",
    "warmup",
]
