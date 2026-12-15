"""The rules of the athlete's side of hangboard training, as named constants.

Every number the commands ``coach hangboard test | log | plan`` and ``coach analysis
finger-strength`` use is defined once, here, through :func:`_constant`, which records its
value, unit, basis and source in :data:`CONSTANTS` (the same :class:`~thresy.hangboard.model.
Constant` the model uses). docs/hangboard.md lists them in "The athlete's side", and a test holds
the two together. The bases are those of the model: ``evidence`` (a published value),
``fit``, ``assumption`` (no published value; chosen and explained) or ``definition``.

Protocols from the literature are described in thresy's own words; where thresy chose a number
the papers do not give (how sets progress over a block, the deload), it is marked
``assumption``.

Standard library only; no database.
"""

from __future__ import annotations

from thresy.hangboard.model import BASES, Constant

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


# Tests and calibration ------------------------------------------------------------------------

S20_MAX_AGE_DAYS = _constant(
    "s20_max_age_days",
    42.0,
    "days",
    "assumption",
    "How long a test stays current: the plan refuses an older S20, finger-strength calls a"
    " retest due after it, and an effort is calibrated against a test at most this far away."
    " Six weeks: a block of four weeks and its retest, with two weeks to spare (the usual"
    " advice is to retest every four to six weeks).",
)
PRIOR_WEIGHT = _constant(
    "calibration_prior_weight",
    2.0,
    "efforts",
    "assumption",
    "How much the model's load factor of a grip counts against the athlete's own efforts on it:"
    " as this many efforts. The personal factor is (2 x prior + the sum of the observed"
    " factors) / (2 + n), so one effort moves it a third of the way and it follows the athlete"
    " once several agree.",
)

# Safety ----------------------------------------------------------------------------------------

MIN_AGE_YEARS = _constant(
    "min_age_years",
    16.0,
    "years",
    "evidence",
    "No hangboard plan below this age. Finger growth-plate (epiphyseal) injuries occur in"
    " adolescent climbers, and maximal finger training is advised against before growth ends"
    " (Morrison & Schöffl 2007; UIAA Medical Commission).",
)
MIN_YEARS_CLIMBING = _constant(
    "min_years_climbing",
    1.0,
    "years",
    "assumption",
    "No hangboard plan for climbers with less climbing behind them: climbing itself trains the"
    " fingers, and tendons and pulleys adapt more slowly than muscles. Common coaching advice;"
    " no study sets the number.",
)
MAX_HANGS_MIN_YEARS = _constant(
    "max_hangs_min_years",
    3.0,
    "years",
    "assumption",
    "Climbers with less than this (1-2 years) get repeaters only, no maximal hangs: limit"
    " high-intensity hangs for beginners and intermediates (PMC10798940).",
)
MIN_REST_H = _constant(
    "min_rest_h",
    48.0,
    "h",
    "assumption",
    "Hours between two hangboard sessions at least: never two hangboard days in a row."
    " Tendons and pulleys adapt and recover more slowly than muscle; common coaching advice,"
    " no study sets the number.",
)

# Grip choice -----------------------------------------------------------------------------------

GRIP_WINDOW_PCT = _constant(
    "grip_window_pct",
    (90.0, 150.0),
    "% body weight",
    "assumption",
    "The athlete's 13 s capacity on a grip the plan prescribes: from 90 to 150 % of body"
    " weight, so that the load needs little added weight or assistance.",
)
GRIP_TARGET_PCT = _constant(
    "grip_target_pct",
    120.0,
    "% body weight",
    "assumption",
    "Within the window, the grip whose 13 s capacity lies closest to this is chosen (the middle"
    " of the window).",
)
REPEATER_TARGET_PCT = _constant(
    "repeater_target_pct",
    100.0,
    "% body weight",
    "assumption",
    "For repeaters, the grip on which the repeater load lies closest to body weight is chosen.",
)

# Max hangs -------------------------------------------------------------------------------------

MAX_HANG_S = _constant(
    "max_hang_s",
    10.0,
    "s",
    "evidence",
    "Hang time of a max hang: 10 s at the load that could be held for 13 s, so about 3 s in"
    " reserve (the MaxHangs protocol, López-Rivera & González-Badillo 2019).",
)
MAX_HANG_REST_S = _constant(
    "max_hang_rest_s",
    180.0,
    "s",
    "evidence",
    "Rest between max hangs: 3 min, as in the MaxHangs protocol (López-Rivera &"
    " González-Badillo 2019).",
)
MAX_HANG_SETS = _constant(
    "max_hang_sets",
    (4.0, 5.0, 6.0),
    "hangs per session",
    "assumption",
    "Max hangs of a session in the first, second and third week of a block (later build weeks"
    " repeat the third), in all: with two grips they are split, the first grip taking the odd"
    " one (2 + 2, 3 + 2, 3 + 3). thresy's progression, not a published one; it stays near the"
    " volume of the MaxHangs protocol, a handful of maximal hangs a session.",
)
MAX_HANG_LOAD = _constant(
    "max_hang_load",
    (0.95, 1.0, 1.025),
    "x 13 s max",
    "assumption",
    "Load of the max hangs in weeks one to three, as a share of the 13 s maximum: in at 95 %,"
    " then the full load, then 2.5 % above it. thresy's progression.",
)
DELOAD_SETS = _constant(
    "deload_sets",
    3.0,
    "hangs per session",
    "assumption",
    "Max hangs of a session in the last week of a block, the deload, in all (2 + 1 on two grips).",
)
DELOAD_LOAD = _constant(
    "deload_load",
    0.85,
    "x",
    "assumption",
    "Load in the deload week, as a share of the full load (max hangs and repeaters alike).",
)

# Repeaters -------------------------------------------------------------------------------------

REPEATER_HANG_S = _constant(
    "repeater_hang_s",
    7.0,
    "s",
    "assumption",
    "Repeaters: 7 s on, 3 s off, the work-to-rest pattern of the intermittent finger-endurance"
    " hangs in climbing training; no study tested this exact prescription.",
)
REPEATER_REST_S = _constant(
    "repeater_rest_s",
    3.0,
    "s",
    "assumption",
    "Rest between the hangs of a repeater set.",
)
REPEATER_REPS = _constant(
    "repeater_reps",
    6.0,
    "hangs per set",
    "assumption",
    "Hangs in a repeater set (one minute of work and rest).",
)
REPEATER_SETS = _constant(
    "repeater_sets",
    (3.0, 4.0, 4.0),
    "sets",
    "assumption",
    "Repeater sets in weeks one to three (later build weeks repeat the third).",
)
REPEATER_DELOAD_SETS = _constant(
    "repeater_deload_sets",
    2.0,
    "sets",
    "assumption",
    "Repeater sets in the deload week.",
)
REPEATER_SET_REST_S = _constant(
    "repeater_set_rest_s",
    180.0,
    "s",
    "assumption",
    "Rest between repeater sets.",
)
REPEATER_INTENSITY = _constant(
    "repeater_intensity",
    0.65,
    "x 10 s max",
    "assumption",
    "Load of the repeaters as a share of the athlete's 10 s maximum on the grip.",
)

# Warm-up and retest ----------------------------------------------------------------------------

WARMUP_GENERAL_S = _constant(
    "warmup_general_s",
    180.0,
    "s",
    "assumption",
    "General warm-up before the first hang: pulse up, shoulders, open and close the hands.",
)
WARMUP_STEPS = _constant(
    "warmup_steps",
    (0.5, 0.65, 0.8),
    "x 10 s max",
    "assumption",
    "Progressive warm-up hangs on the easiest grip, as shares of the 10 s maximum on it, never"
    " above body weight; two hangs of 10 s with 30 s rest at each step.",
)
WARMUP_MIN_STEP_PCT = _constant(
    "warmup_min_step_pct",
    5.0,
    "% body weight",
    "assumption",
    "Smallest rise between two warm-up steps on the easiest grip: a step whose load lies within"
    " this much of the next one is left out, so every step is a real increase (once the cap at"
    " body weight brings two steps together, the lower one goes).",
)
WARMUP_PRIMERS = _constant(
    "warmup_primers",
    (0.8, 0.9),
    "x first set",
    "assumption",
    "Two short hangs (5 s) on the session's first grip before a max-hang session, as shares of"
    " the first set's load.",
)
RETEST_STEPS = _constant(
    "retest_steps",
    (0.8, 0.9, 0.975),
    "x expected max",
    "assumption",
    "Work-up hangs of a retest, as shares of the maximum the last test predicts; then attempts"
    " in steps of retest_step_kg until a hang fails.",
)
RETEST_STEP_KG = _constant(
    "retest_step_kg",
    2.0,
    "kg",
    "assumption",
    "Load step between the attempts of a retest.",
)
LOAD_STEP_KG = _constant(
    "load_step_kg",
    0.5,
    "kg",
    "definition",
    "Prescribed loads are rounded to this (the smallest common plate).",
)


__all__ = [
    "CONSTANTS",
    "DELOAD_LOAD",
    "DELOAD_SETS",
    "GRIP_TARGET_PCT",
    "GRIP_WINDOW_PCT",
    "LOAD_STEP_KG",
    "MAX_HANGS_MIN_YEARS",
    "MAX_HANG_LOAD",
    "MAX_HANG_REST_S",
    "MAX_HANG_S",
    "MAX_HANG_SETS",
    "MIN_AGE_YEARS",
    "MIN_REST_H",
    "MIN_YEARS_CLIMBING",
    "PRIOR_WEIGHT",
    "REPEATER_DELOAD_SETS",
    "REPEATER_HANG_S",
    "REPEATER_INTENSITY",
    "REPEATER_REPS",
    "REPEATER_REST_S",
    "REPEATER_SETS",
    "REPEATER_SET_REST_S",
    "REPEATER_TARGET_PCT",
    "RETEST_STEPS",
    "RETEST_STEP_KG",
    "S20_MAX_AGE_DAYS",
    "WARMUP_GENERAL_S",
    "WARMUP_MIN_STEP_PCT",
    "WARMUP_PRIMERS",
    "WARMUP_STEPS",
]
