"""Finger strength: the reference strength S20 and the conversion of tests to it.

**S20** is the athlete's two-arm, four-finger, half-crimp maximum on a 20 mm edge for 10 s,
as total load in % of body weight: body weight + added weight - assistance. 100 % is a hang
at body weight; 140 % a hang with 40 % of body weight added.

A test on another edge, for another time or with one arm converts through the model
(:mod:`thresy.hangboard.model`)::

    S20 = load % x duration_factor(seconds) / (depth x angle x fingers x grip type x hands)

* **López style** (:func:`lopez`): two arms on any edge, 5 or 10 s, added weight or
  assistance (López-Rivera & González-Badillo 2019 tested on 15 mm, 5 s).
* **Torr style** (:func:`torr`): one arm on a 20-22 mm edge, 5 s (Torr et al. 2022); the
  total on the hand over :data:`~thresy.hangboard.model.ONE_ARM_SHARE`.
* :func:`board_test` takes a board's named test holds (``[[tests]]`` in its file).

Assumptions, each stated where it is defined in the model: the depth curve, the endurance curve
(a 5 s and a 10 s maximum differ by about 5 %), the one-arm share (0.55). The result is an
estimate of the 20 mm, 10 s value, not a measurement of it.

Standard library only; no database.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from thresy.hangboard import model
from thresy.hangboard.catalogue import Board

BODY_KG = (25.0, 200.0)
"""Plausible body masses for a test."""
TEST_SECONDS = (3.0, 30.0)
"""Hang times a test may have (López: 5 or 10 s; Torr: 5 s)."""


class StrengthError(ValueError):
    """A test result that cannot be converted."""


@dataclass(frozen=True)
class Conversion:
    """A test converted to S20, with every factor used."""

    s20: float
    """% of body weight."""
    load_pct: float
    """The test's total load on the hand(s) in % of body weight."""
    arms: int
    depth_mm: float
    seconds: float
    depth: float
    angle: float
    fingers: float
    grip: float
    hands: float
    duration: float
    """Load for 10 s over load for the test's time."""

    def as_dict(self) -> dict[str, float | int]:
        return {
            "s20_pct": round(self.s20, 1),
            "load_pct": round(self.load_pct, 1),
            "arms": self.arms,
            "depth_mm": self.depth_mm,
            "seconds": self.seconds,
            "factors": {
                "depth": round(self.depth, 3),
                "angle": round(self.angle, 3),
                "fingers": round(self.fingers, 3),
                "grip": round(self.grip, 3),
                "hands": round(self.hands, 3),
                "duration": round(self.duration, 3),
            },
        }


def total_load_pct(body_kg: float, added_kg: float = 0.0, assist_kg: float = 0.0) -> float:
    """Body weight + added - assistance, in % of body weight."""
    for value in (body_kg, added_kg, assist_kg):
        if not math.isfinite(value):
            raise StrengthError("weights must be numbers")
    if not BODY_KG[0] <= body_kg <= BODY_KG[1]:
        raise StrengthError(f"body mass from {BODY_KG[0]:g} to {BODY_KG[1]:g} kg")
    if added_kg < 0 or assist_kg < 0:
        raise StrengthError("added weight and assistance are not negative")
    total = body_kg + added_kg - assist_kg
    if total <= 0:
        raise StrengthError("the assistance must be less than body weight plus added weight")
    return 100.0 * total / body_kg


def s20_from_load(
    load_pct: float,
    *,
    depth_mm: float,
    seconds: float,
    arms: int = 2,
    angle_deg: float = 0.0,
    fingers: str = "4F",
    grip: str = "half-crimp",
    overrides: Mapping[str, float] | None = None,
) -> Conversion:
    """Convert a maximal load (% of body weight, on one hand for ``arms=1``) held for
    ``seconds`` on an edge of ``depth_mm`` to S20."""
    if not math.isfinite(load_pct) or not 0 < load_pct <= 400:
        raise StrengthError("the load is a share of body weight above 0 and at most 400 %")
    if arms not in (1, 2):
        raise StrengthError("arms is 1 or 2")
    if fingers not in model.FINGER_FACTORS or grip not in model.GRIP_FACTORS:
        raise StrengthError("unknown finger set or grip type")
    overrides = overrides or {}
    try:
        depth = model.depth_factor(depth_mm)
        angle = model.angle_factor(angle_deg, depth_mm)
        duration = model.duration_factor(seconds)
    except model.ModelError as exc:
        raise StrengthError(str(exc)) from exc
    finger_f = overrides.get(fingers, model.FINGER_FACTORS[fingers])
    grip_f = overrides.get(grip, model.GRIP_FACTORS[grip])
    hands = overrides.get("one-arm", model.ONE_ARM_SHARE) if arms == 1 else 1.0
    s20 = load_pct * duration / (depth * angle * finger_f * grip_f * hands)
    return Conversion(
        s20, load_pct, arms, depth_mm, seconds, depth, angle, finger_f, grip_f, hands, duration
    )


def _seconds(seconds: float) -> float:
    if not TEST_SECONDS[0] <= seconds <= TEST_SECONDS[1]:
        raise StrengthError(f"test hangs last {TEST_SECONDS[0]:g} to {TEST_SECONDS[1]:g} s")
    return seconds


def lopez(
    *,
    depth_mm: float,
    seconds: float,
    body_kg: float,
    added_kg: float = 0.0,
    assist_kg: float = 0.0,
    overrides: Mapping[str, float] | None = None,
) -> Conversion:
    """Two arms, four fingers, half crimp on an edge of ``depth_mm``: the largest total held
    for ``seconds`` (López style: 5 s; 10 s works too)."""
    return s20_from_load(
        total_load_pct(body_kg, added_kg, assist_kg),
        depth_mm=depth_mm,
        seconds=_seconds(seconds),
        arms=2,
        overrides=overrides,
    )


def torr(
    *,
    depth_mm: float,
    body_kg: float,
    seconds: float = 5.0,
    added_kg: float = 0.0,
    assist_kg: float = 0.0,
    overrides: Mapping[str, float] | None = None,
) -> Conversion:
    """One arm, four fingers, half crimp (Torr style: 20-22 mm, 5 s): the largest total on
    the hand, body weight + added - assistance (a pulley or the feet)."""
    return s20_from_load(
        total_load_pct(body_kg, added_kg, assist_kg),
        depth_mm=depth_mm,
        seconds=_seconds(seconds),
        arms=1,
        overrides=overrides,
    )


def board_test(
    board: Board,
    test_id: str,
    *,
    seconds: float,
    body_kg: float,
    added_kg: float = 0.0,
    assist_kg: float = 0.0,
    overrides: Mapping[str, float] | None = None,
) -> Conversion:
    """A test on one of the board's named test holds (its ``[[tests]]``)."""
    try:
        test = board.test(test_id)
    except KeyError as exc:
        known = ", ".join(t.id for t in board.tests) or "none"
        raise StrengthError(f"{board.name} has no test {test_id!r} (known: {known})") from exc
    depth = min(board.hold(h).depth_mm or 0.0 for h in test.holds)
    convert = torr if test.style == "torr" else lopez
    return convert(
        depth_mm=depth,
        seconds=seconds,
        body_kg=body_kg,
        added_kg=added_kg,
        assist_kg=assist_kg,
        overrides=overrides,
    )


def capacity_pct(load_factor: float, s20: float, seconds: float = 10.0) -> float:
    """The total load (% of body weight) an athlete with ``s20`` can hang for ``seconds`` on a
    grip with ``load_factor``, without reserve."""
    if load_factor <= 0 or s20 <= 0:
        raise StrengthError("load factor and S20 must be above 0")
    return s20 * load_factor / model.duration_factor(seconds)


__all__ = [
    "Conversion",
    "StrengthError",
    "board_test",
    "capacity_pct",
    "lopez",
    "s20_from_load",
    "torr",
    "total_load_pct",
]
