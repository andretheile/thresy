"""Sport families: which kind of sport a Garmin activity type belongs to.

Every activity gets one family (``activities.sport``) from its Garmin ``activityType.typeKey``
and ``parentTypeId``. :func:`sport_of` decides in this order:

1. the explicit table :data:`TYPE_SPORTS` of known type keys;
2. keyword rules (:data:`KEYWORD_RULES`, first match wins) for keys the table does not know;
3. the Garmin parent type (:data:`PARENT_SPORTS`: running, cycling, swimming);
4. otherwise ``"other"``.

Type keys are compared in lower case. Garmin's keys are ASCII.

The database has the same mapping as the SQL function ``thresy_sport(type_key, parent_type_id)``
(migration ``0006_sports.sql``), which filled ``activities.sport`` for stored history; a test
holds the two to the same answer for every key of the table and every rule. A change to the
mapping therefore needs both: a change here and a new migration that replaces the function and
recomputes ``activities.sport`` (and ``is_run``).

Standard library only and cheap to import.
"""

from __future__ import annotations

import math

RUN = "run"
RIDE = "ride"
SWIM = "swim"
WALK = "walk"  # walking, hiking, mountaineering, snowshoeing
SKI = "ski"  # resort, backcountry, cross-country, snowboard
ROW = "row"
PADDLE = "paddle"  # kayak, canoe, SUP
CLIMB = "climb"  # bouldering, indoor and rock climbing
STRENGTH = "strength"
CARDIO = "cardio"  # indoor cardio, elliptical, stair stepper, HIIT
MOBILITY = "mobility"  # yoga, pilates, breathwork, meditation, stretching
MULTISPORT = "multisport"  # multi_sport, triathlon, duathlon, transitions
OTHER = "other"

SPORTS: tuple[str, ...] = (
    RUN,
    RIDE,
    SWIM,
    WALK,
    SKI,
    ROW,
    PADDLE,
    CLIMB,
    STRENGTH,
    CARDIO,
    MOBILITY,
    MULTISPORT,
    OTHER,
)

_TYPES_BY_SPORT: dict[str, tuple[str, ...]] = {
    RUN: (
        "running",
        "street_running",
        "track_running",
        "trail_running",
        "treadmill_running",
        "indoor_running",
        "virtual_run",
        "ultra_run",
        "obstacle_run",
        "wheelchair_push_run",
    ),
    RIDE: (
        "cycling",
        "road_biking",
        "gravel_cycling",
        "mountain_biking",
        "indoor_cycling",
        "virtual_ride",
        "cyclocross",
        "track_cycling",
        "recumbent_cycling",
        "downhill_biking",
        "bmx",
        "hand_cycling",
        "indoor_hand_cycling",
        "e_bike_fitness",
        "e_bike_mountain",
    ),
    SWIM: ("swimming", "lap_swimming", "open_water_swimming"),
    WALK: (
        "walking",
        "casual_walking",
        "speed_walking",
        "hiking",
        "rucking",
        "mountaineering",
        "snow_shoe_ws",
        "wheelchair_push_walk",
    ),
    SKI: (
        "resort_skiing",
        "resort_snowboarding",
        "resort_skiing_snowboarding_ws",
        "backcountry_skiing",
        "backcountry_snowboarding",
        "backcountry_skiing_snowboarding_ws",
        "cross_country_skiing_ws",
        "skate_skiing_ws",
    ),
    ROW: ("rowing", "indoor_rowing"),
    PADDLE: ("paddling", "kayaking", "stand_up_paddleboarding", "whitewater_rafting_kayaking"),
    CLIMB: ("bouldering", "indoor_climbing", "rock_climbing"),
    STRENGTH: ("strength_training",),
    CARDIO: ("indoor_cardio", "elliptical", "stair_climbing", "floor_climbing", "hiit"),
    MOBILITY: ("yoga", "pilates", "breathwork", "meditation"),
    MULTISPORT: ("multi_sport", "transition_v2", "swimrun"),
    OTHER: ("other", "uncategorized", "fitness_equipment", "motorcycling", "motocross"),
}

TYPE_SPORTS: dict[str, str] = {
    key: sport for sport, keys in _TYPES_BY_SPORT.items() for key in keys
}
"""Known Garmin ``activityType.typeKey`` values (lower case) and their family."""

# Keyword rules for type keys the table does not know, in order: the first match wins. Each
# rule is (sport, substrings) and matches when the key contains one of the substrings; the run
# rule also matches keys ending in "_run". The order keeps a rule from taking a key that a
# better one should get: "motor" before "cycl" (motorcycling is no ride), multisport before
# the single sports (swim_to_bike_transition), "water_ski" before "ski", "stair"/"floor_climb"
# before "climb", and ski before walk (ski_mountaineering).
KEYWORD_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (OTHER, ("motor", "water_ski", "waterski", "jet_ski")),
    (MULTISPORT, ("multi", "triathlon", "duathlon", "transition", "swimrun")),
    (RUN, ("running",)),  # and keys ending in RUN_SUFFIX
    (SWIM, ("swim",)),
    (RIDE, ("cycl", "bik", "ride")),
    (SKI, ("ski", "snowboard")),
    (ROW, ("row",)),
    (PADDLE, ("paddl", "kayak", "canoe")),
    (CARDIO, ("stair", "floor_climb", "elliptical", "cardio", "hiit")),
    (CLIMB, ("climb", "boulder")),
    (WALK, ("hik", "walk", "mountaineer", "snowshoe", "snow_shoe")),
    (STRENGTH, ("strength",)),
    (MOBILITY, ("yoga", "pilates", "breath", "medit", "stretch")),
)
RUN_SUFFIX = "_run"

PARENT_SPORTS: dict[int, str] = {1: RUN, 2: RIDE, 26: SWIM}
"""Garmin ``parentTypeId`` values that name a family. Others do not: 17 is "all", 4 "other",
29 "fitness equipment" (strength and bouldering alike), 165 winter sports (skiing and skating)."""

RUN_TYPES: frozenset[str] = frozenset(k for k, s in TYPE_SPORTS.items() if s == RUN)
"""The type keys of the table that count as runs."""


def sport_of(type_key: str | None, parent_type_id: int | None = None) -> str:
    """The sport family of a Garmin activity type (one of :data:`SPORTS`)."""
    key = type_key.lower() if type_key else ""
    if key:
        known = TYPE_SPORTS.get(key)
        if known is not None:
            return known
        for sport, words in KEYWORD_RULES:
            if any(word in key for word in words) or (sport == RUN and key.endswith(RUN_SUFFIX)):
                return sport
    if parent_type_id is not None:
        return PARENT_SPORTS.get(parent_type_id, OTHER)
    return OTHER


def is_run(type_key: str | None, parent_type_id: int | None = None) -> bool:
    """Whether a Garmin activity type is a run (``activities.is_run``)."""
    return sport_of(type_key, parent_type_id) == RUN


# Display ------------------------------------------------------------------------------------

PACE_PER_KM = "pace_per_km"
SPEED_KMH = "speed_kmh"
PACE_PER_100M = "pace_per_100m"
PACE_PER_500M = "pace_per_500m"
TIME = "time"

DISPLAY_METRICS: dict[str, str] = {
    RUN: PACE_PER_KM,
    WALK: PACE_PER_KM,
    RIDE: SPEED_KMH,
    SKI: SPEED_KMH,
    PADDLE: SPEED_KMH,
    SWIM: PACE_PER_100M,
    ROW: PACE_PER_500M,
}
"""How a family's speed is usually shown; families not listed show their time only."""

_PACE_METRES = {
    PACE_PER_KM: (1000, "km"),
    PACE_PER_100M: (100, "100m"),
    PACE_PER_500M: (500, "500m"),
}


def display_metric(sport: str) -> str:
    """``pace_per_km``, ``speed_kmh``, ``pace_per_100m``, ``pace_per_500m`` or ``time``."""
    return DISPLAY_METRICS.get(sport, TIME)


def format_speed(speed_mps: float | None, sport: str) -> str | None:
    """A speed in m/s as the family shows it (``"5:00/km"``, ``"28.4 km/h"``, ``"1:45/100m"``).

    ``None`` for a missing, zero or negative speed and for families that show time only.
    Paces are cut to whole seconds, like the ``pace`` column of the ``runs`` view, after
    rounding away the floating-point error of ``metres / speed`` (1180 s over 5 km is 236 s per
    km, not ``235.99999…`` cut to 3:55).
    """
    metric = display_metric(sport)
    if speed_mps is None or not math.isfinite(speed_mps) or speed_mps <= 0 or metric == TIME:
        return None
    if metric == SPEED_KMH:
        return f"{speed_mps * 3.6:.1f} km/h"
    metres, unit = _PACE_METRES[metric]
    seconds = math.floor(round(metres / speed_mps, 6))
    return f"{seconds // 60}:{seconds % 60:02d}/{unit}"
