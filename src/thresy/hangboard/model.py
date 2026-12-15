"""The grip difficulty model: how much of the athlete's reference strength a grip allows.

The reference is a 20 mm edge held with four fingers in a half crimp, both hands (``S20``,
:mod:`thresy.hangboard.strength`). A grip's **load factor** ``f`` is the share of that strength
the athlete can hang on the grip, as total load: ``f = 1`` is the reference, a deeper hold has
``f > 1`` (easier), two fingers ``f < 1`` (harder). It is a product of independent parts::

    f = hold x fingers x grip type x hands

* **hold**: the depth curve (:func:`depth_factor`) times the sloper-angle curve
  (:func:`angle_factor`); a jug has its own factor (:data:`JUG_FACTOR`). A pair of holds of
  different depth counts the harder one (the load is shared about evenly in a dead hang).
* **fingers**: :data:`FINGER_FACTORS`, **grip type**: :data:`GRIP_FACTORS`, **hands**: one hand
  takes :data:`ONE_ARM_SHARE` of a two-hand hang.

The evidence gives an ordering and rough magnitudes, not a universal scale, so the parts are
priors: a per-athlete calibration from logged hangs (to come) passes its result as
``overrides`` (:func:`load_factor`). The durations of hangs are converted with an endurance
curve (:func:`relative_load`), which also gives the safety margin of a hang with seconds in
reserve (:data:`MARGIN`).

Every constant is defined once, below, through :func:`_constant`, which records its value,
unit, basis (``evidence``, ``fit``, ``assumption`` or ``definition``) and source in
:data:`CONSTANTS`; docs/hangboard.md lists them and a test holds the two together.

Standard library only; no database.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from thresy.hangboard.catalogue import Grip, Hold


class ModelError(ValueError):
    """An input outside the range the model covers."""


@dataclass(frozen=True)
class Constant:
    """One constant of the model, with where it comes from."""

    name: str
    value: float | tuple[float, ...]
    unit: str
    basis: str
    """``evidence`` (from cited data), ``fit`` (fitted to cited data), ``assumption`` (no data;
    reasoned and labelled) or ``definition`` (a choice that defines a quantity)."""
    source: str


BASES = ("evidence", "fit", "assumption", "definition")
CONSTANTS: dict[str, Constant] = {}


def _constant[T: (float, tuple[float, ...])](
    name: str, value: T, unit: str, basis: str, source: str
) -> T:
    if basis not in BASES:
        raise ValueError(f"unknown basis {basis!r}")
    if name in CONSTANTS:
        raise ValueError(f"constant {name!r} defined twice")
    CONSTANTS[name] = Constant(name, value, unit, basis, source)
    return value


# Constants ------------------------------------------------------------------------------------

# Reference
REFERENCE_DEPTH_MM = _constant(
    "reference_depth_mm",
    20.0,
    "mm",
    "definition",
    "The reference edge (S20). 20-23 mm half crimp is the most reliable test edge (systematic"
    " review 2025, PMC12521219).",
)
REFERENCE_DURATION_S = _constant(
    "reference_duration_s",
    10.0,
    "s",
    "definition",
    "The reference hang time (S20), as in López-Rivera & González-Badillo 2019 (MaxHangs).",
)
RESERVE_S = _constant(
    "reserve_s",
    3.0,
    "s",
    "definition",
    "Seconds in reserve on a graded hang: 10 s at a load that could be held for 13 s"
    " (López-Rivera & González-Badillo 2019).",
)

# Depth
DEPTH_MIN_MM = _constant(
    "depth_min_mm",
    8.0,
    "mm",
    "evidence",
    "The shallowest depth the model accepts. The depth studies start at 10 mm (Amca et al."
    " 2012; Amca & Arıtan 2015), and strength on deeper edges does not extrapolate to very"
    " shallow ones (Bourne et al. 2011).",
)
DEPTH_LAMBDA_MM = _constant(
    "depth_lambda_mm",
    8.3,
    "mm",
    "evidence",
    "Length scale of the depth curve (1 - exp(-d/L), normalised at 20 mm). Chosen so that a"
    " 10 mm edge allows 0.71 of a 40 mm edge: the mean of 0.61 (Amca et al. 2012, 1 vs 4 cm,"
    " n=10) and 0.81 (Amca & Arıtan 2015, flat holds, n=8). The curve flattens towards 4 cm"
    " as both studies found (3 vs 4 cm: small and not significant).",
)
SLOPER_DEPTH_MM = _constant(
    "sloper_depth_mm",
    40.0,
    "mm",
    "assumption",
    "Depth used for a sloper without a measured depth: its surface is deeper than the fingers,"
    " so the depth curve is flat there and only the angle counts.",
)
JUG_FACTOR = _constant(
    "jug",
    1.4,
    "x S20",
    "assumption",
    "A jug (the hand wraps the hold) against the reference edge. Informed by Ferrer-Uris et"
    " al. 2023: a large rounded hold (60 mm radius) allowed 189.5 % of body mass against"
    " 133.3 % on a 21 mm edge (ratio 1.42), two-arm dead hangs.",
)

# Sloper angle: f_angle = exp(-(a/A0)^P) x (1 - S(d) (1 - exp(-a/AS))),
# S(d) = LOSS / (1 + exp((d - MID) / WIDTH)). Fitted to Figure 1 of the 2015 study named in
# the sources below (read off the figure; force at 10-40 degrees relative to 0 degrees, four
# depths): rms 0.021, max 0.05.
ANGLE_CLIFF_DEG = _constant(
    "angle_cliff_deg",
    48.75,
    "deg",
    "fit",
    "Angle scale of the steep fall of force on sloping holds (all depths: small change to"
    " 30°, a large drop at 40°). Amca & Arıtan 2015, Fig. 1.",
)
ANGLE_CLIFF_POWER = _constant(
    "angle_cliff_power",
    5.4,
    "",
    "fit",
    "Steepness of that fall. Amca & Arıtan 2015, Fig. 1.",
)
SHALLOW_ANGLE_LOSS = _constant(
    "shallow_angle_loss",
    0.125,
    "",
    "fit",
    "Extra loss from 10-20° on shallow holds (1-2 cm: a significant drop after 20°; 3-4 cm:"
    " none to 30°). Amca & Arıtan 2015, Fig. 1.",
)
SHALLOW_MID_MM = _constant(
    "shallow_mid_mm",
    22.0,
    "mm",
    "assumption",
    "Depth where the extra loss on shallow holds is half gone: between the 2 cm and 3 cm holds,"
    " where the study saw it fade.",
)
SHALLOW_WIDTH_MM = _constant(
    "shallow_width_mm",
    4.0,
    "mm",
    "assumption",
    "How quickly that extra loss fades with depth (logistic width).",
)
SHALLOW_ANGLE_SCALE_DEG = _constant(
    "shallow_angle_scale_deg",
    10.0,
    "deg",
    "assumption",
    "Angle over which the extra loss on shallow holds sets in (it is nearly complete by 20°).",
)
ANGLE_DATA_MAX_DEG = _constant(
    "angle_data_max_deg",
    40.0,
    "deg",
    "evidence",
    "The steepest angle measured (Amca & Arıtan 2015). Steeper holds are extrapolated and flagged.",
)
ANGLE_MAX_DEG = _constant(
    "angle_max_deg",
    45.0,
    "deg",
    "assumption",
    "The steepest angle the model accepts (5° beyond the data, for the 45° slopers).",
)

# Fingers, grip type, hands
FINGER_FACTORS: dict[str, float] = {
    "4F": _constant("4F", 1.0, "x", "definition", "Four fingers: the reference finger set."),
    "3F": _constant(
        "3F",
        0.85,
        "x",
        "assumption",
        "Index, middle and ring finger. No peer-reviewed factor exists. The little finger"
        " carries the smallest share in four-finger grips (Vigouroux et al. 2008); 0.85 sits"
        " on the hard side of what dropping it costs.",
    ),
    "2F-IM": _constant(
        "2F-IM",
        0.65,
        "x",
        "assumption",
        "Index and middle finger. No peer-reviewed factor exists (Baláš et al. 2014 measured"
        " two-finger hangs; their means are not open). Middle and ring exert about 60 % of the"
        " four-finger force (Vigouroux et al. 2008, as summarised in PMC9483560), and fingers"
        " pulling without the others exceed their share in a four-finger grip (the force"
        " deficit, Li, Latash & Zatsiorsky 1998): 0.65 is a little above that share, on the"
        " hard side.",
    ),
    "2F-MR": _constant(
        "2F-MR",
        0.65,
        "x",
        "assumption",
        "Middle and ring finger. As 2F-IM: no study compares the two pairs' capacity, so the"
        " same value; a per-athlete calibration is to refine both.",
    ),
    "mono": _constant(
        "mono",
        0.3,
        "x",
        "assumption",
        "One finger. About the share of the strongest finger; listed, never prescribed.",
    ),
}
GRIP_FACTORS: dict[str, float] = {
    "half-crimp": _constant(
        "half-crimp", 1.0, "x", "definition", "Half crimp: the reference grip type."
    ),
    "open": _constant(
        "open",
        1.0,
        "x",
        "evidence",
        "Open hand against half crimp. Ferrer-Uris et al. 2023 (21 mm, two-arm dead hang):"
        " 132.6 % vs 133.3 % of body mass; no difference in Amca et al. 2012 and Quaine &"
        " Vigouroux 2004 either. Grip type changes the load on the pulleys more than capacity.",
    ),
    "full-crimp": _constant(
        "full-crimp",
        1.0,
        "x",
        "assumption",
        "Full crimp: listed only as unsafe (it loads the A2 pulley most) and never prescribed.",
    ),
}
ONE_ARM_SHARE = _constant(
    "one-arm",
    0.55,
    "x",
    "assumption",
    "One-arm maximum as a share of the two-arm maximum on the same hold. No study compares"
    " them directly. 0.5 would mean no bilateral deficit; two one-arm maxima together exceed"
    " the two-arm maximum. Cross-check: one-hand data (Devise et al. 2023, 12 mm) and a"
    " two-arm hang (Ferrer-Uris et al. 2023, 21 mm) of climbers at the same grade agree at"
    " about 0.57.",
)

# Hang time
ROHMERT = _constant(
    "rohmert",
    (-1.5, 2.1, -0.6, 0.1),
    "min",
    "evidence",
    "Rohmert's endurance curve (Rohmert 1960): holding time T (min) at a load f (share of the"
    " maximum) is T = -1.5 + 2.1/f - 0.6/f^2 + 0.1/f^3, so the maximum holds 6 s. Using it"
    " for finger flexors is an assumption.",
)

OVERRIDE_KEYS = (*FINGER_FACTORS, *GRIP_FACTORS, "one-arm", "jug")
"""Factor names an override may replace (besides whole grips, by grip key)."""


# Hang time ------------------------------------------------------------------------------------


def holding_time_s(load: float) -> float:
    """How long a load (share of the maximum, ``0 < load <= 1``) can be held, in seconds."""
    if not 0 < load <= 1:
        raise ModelError("the load must be a share of the maximum, above 0 and at most 1")
    a, b, c, d = ROHMERT
    return 60 * (a + b / load + c / load**2 + d / load**3)


MAX_HOLD_S = holding_time_s(1.0)
"""How long the maximum can be held (6 s by Rohmert's curve)."""


def relative_load(seconds: float) -> float:
    """The largest load that can be held for ``seconds``, as a share of the maximum.

    Rohmert's curve, inverted. Up to :data:`MAX_HOLD_S` (6 s) that is the maximum itself, so a
    3 s and a 5 s test both measure it."""
    if not 1 <= seconds <= 120:
        raise ModelError("hang times from 1 to 120 s only")
    if seconds <= MAX_HOLD_S:
        return 1.0
    low, high = 0.15, 1.0
    for _ in range(60):
        mid = (low + high) / 2
        if holding_time_s(mid) > seconds:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def duration_factor(seconds: float, to_seconds: float = REFERENCE_DURATION_S) -> float:
    """Multiply a load held for ``seconds`` by this to get the load for ``to_seconds``."""
    return relative_load(to_seconds) / relative_load(seconds)


MARGIN = relative_load(REFERENCE_DURATION_S) / relative_load(REFERENCE_DURATION_S + RESERVE_S)
"""The load that can be held for 10 s over the load for 13 s: a graded hang (body weight for
10 s with about 3 s in reserve) needs ``S20 x f >= MARGIN x 100 %``. About 1.04."""


# Factors --------------------------------------------------------------------------------------


def _check_overrides(overrides: Mapping[str, float] | None) -> Mapping[str, float]:
    if not overrides:
        return {}
    for key, value in overrides.items():
        if key not in OVERRIDE_KEYS and key.count(":") != 2:
            raise ModelError(f"unknown override {key!r}: a factor name or a grip key")
        if not (isinstance(value, int | float) and math.isfinite(value) and 0 < value <= 3):
            raise ModelError(f"override {key!r} must be a number above 0 and at most 3")
    return overrides


def depth_factor(depth_mm: float) -> float:
    """Capacity on a flat hold of ``depth_mm`` relative to the 20 mm reference.

    ``(1 - exp(-d/L)) / (1 - exp(-20/L))``: smooth, rising with depth and flattening towards
    4 cm (about 1.10 at 40 mm, 0.77 at 10 mm). Below :data:`DEPTH_MIN_MM` it refuses rather
    than extrapolate."""
    if not math.isfinite(depth_mm) or depth_mm < DEPTH_MIN_MM:
        raise ModelError(f"depths below {DEPTH_MIN_MM:g} mm are outside the model")
    reference = 1 - math.exp(-REFERENCE_DEPTH_MM / DEPTH_LAMBDA_MM)
    return (1 - math.exp(-depth_mm / DEPTH_LAMBDA_MM)) / reference


def angle_factor(angle_deg: float, depth_mm: float) -> float:
    """Capacity on a hold sloping at ``angle_deg`` relative to a flat one of the same depth.

    A steep fall common to all depths (little change to 30°, a large drop at 40°) times an
    extra loss on shallow holds that sets in early (10-20°) and fades between 2 and 3 cm.
    Above :data:`ANGLE_DATA_MAX_DEG` the curve is extrapolated; above :data:`ANGLE_MAX_DEG`
    it refuses."""
    if not math.isfinite(angle_deg) or not 0 <= angle_deg <= ANGLE_MAX_DEG:
        raise ModelError(f"angles from 0 to {ANGLE_MAX_DEG:g}° only")
    if angle_deg == 0:
        return 1.0
    cliff = math.exp(-((angle_deg / ANGLE_CLIFF_DEG) ** ANGLE_CLIFF_POWER))
    shallow = SHALLOW_ANGLE_LOSS / (1 + math.exp((depth_mm - SHALLOW_MID_MM) / SHALLOW_WIDTH_MM))
    return cliff * (1 - shallow * (1 - math.exp(-angle_deg / SHALLOW_ANGLE_SCALE_DEG)))


def hold_depth_mm(hold: Hold) -> float:
    """The depth the model uses for a hold (a sloper without one: :data:`SLOPER_DEPTH_MM`)."""
    return hold.depth_mm if hold.depth_mm is not None else SLOPER_DEPTH_MM


def hold_factor(hold: Hold, overrides: Mapping[str, float] | None = None) -> float:
    """Depth times angle for one hold (a jug: :data:`JUG_FACTOR`)."""
    overrides = _check_overrides(overrides)
    if hold.type == "jug":
        return overrides.get("jug", JUG_FACTOR)
    depth = hold_depth_mm(hold)
    return depth_factor(depth) * angle_factor(hold.angle_deg or 0.0, depth)


@dataclass(frozen=True)
class Load:
    """A grip's load factor and its parts."""

    factor: float
    hold: float
    """The harder hold's depth x angle factor (the jug factor for a jug)."""
    holds: tuple[float, ...]
    """Each hold's factor (two for a pair)."""
    fingers: float
    grip: float
    hands: float
    """1 for two hands, :data:`ONE_ARM_SHARE` for one."""
    flags: tuple[str, ...] = field(default=())
    """``extrapolated`` when a hold is steeper than the data."""
    overridden: bool = False
    """True when an override changed the factor."""


def load(grip: Grip, overrides: Mapping[str, float] | None = None) -> Load:
    """The load factor of ``grip`` with its parts. ``overrides`` (a per-athlete calibration)
    replaces factors by name (:data:`OVERRIDE_KEYS`) or a whole grip by its key."""
    overrides = _check_overrides(overrides)
    holds = tuple(hold_factor(h, overrides) for h in grip.holds)
    hold = min(holds)
    fingers = overrides.get(grip.fingers, FINGER_FACTORS[grip.fingers])
    grip_type = overrides.get(grip.grip, GRIP_FACTORS[grip.grip])
    hands = overrides.get("one-arm", ONE_ARM_SHARE) if grip.hands == 1 else 1.0
    factor = hold * fingers * grip_type * hands
    used = {grip.fingers, grip.grip} | ({"one-arm"} if grip.hands == 1 else set())
    used |= {"jug"} if any(h.type == "jug" for h in grip.holds) else set()
    overridden = bool(used & set(overrides))
    if grip.key in overrides:
        factor = overrides[grip.key]
        overridden = True
    steep = any((h.angle_deg or 0) > ANGLE_DATA_MAX_DEG for h in grip.holds)
    flags = ("extrapolated",) if steep else ()
    return Load(factor, hold, holds, fingers, grip_type, hands, flags, overridden)


def load_factor(grip: Grip, overrides: Mapping[str, float] | None = None) -> float:
    """The share of the athlete's S20 they can hang on ``grip`` (1 = the reference)."""
    return load(grip, overrides).factor


__all__ = [
    "ANGLE_DATA_MAX_DEG",
    "ANGLE_MAX_DEG",
    "CONSTANTS",
    "DEPTH_MIN_MM",
    "FINGER_FACTORS",
    "GRIP_FACTORS",
    "JUG_FACTOR",
    "MARGIN",
    "ONE_ARM_SHARE",
    "OVERRIDE_KEYS",
    "REFERENCE_DEPTH_MM",
    "REFERENCE_DURATION_S",
    "RESERVE_S",
    "Constant",
    "Load",
    "ModelError",
    "angle_factor",
    "depth_factor",
    "duration_factor",
    "hold_factor",
    "load",
    "load_factor",
    "relative_load",
]
