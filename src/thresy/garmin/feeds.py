"""The registry of Garmin feeds: everything Garmin offers beyond activities, sleep, HRV, daily
stats, personal records and gear that can matter for training and health.

A :class:`Feed` names one ``garminconnect`` method, says what its payload is keyed by
(:attr:`Feed.scope`), how its arguments are built, how often it is fetched again, and how its
history can be imported. The sync (:mod:`thresy.sync.feeds`) stores every payload unchanged as
``jsonb`` in ``garmin_payloads`` (raw first, typed later), except for the identity fields
:func:`strip_identity` removes. Nothing here depends on a payload's inner structure.

Scopes:

``day``
    One payload per calendar day (key: the ISO date). Today's is fetched every
    :attr:`Feed.refresh_h`; with :attr:`Feed.final_after_day`, yesterday's once more after the
    day has ended (when the watch has uploaded everything).
``activity``
    One payload per activity (key: the activity id), fetched once for activities a sync pass
    stores for the first time. :attr:`Feed.sports` (the stored sport family,
    ``activities.sport``), :attr:`Feed.extra_types` and :attr:`Feed.requires` limit a feed to
    the activities it applies to.
``profile``
    One current payload (key: ``current``), fetched every :attr:`Feed.refresh_h`.

A feed with :attr:`Feed.opt_in` holds data that is fetched only when the athlete has switched
it on: the setting it names (e.g. ``COACH_CYCLE_TRACKING``) is off by default, and
:func:`select` leaves the feed out of ``all`` until it is on. Keys of :data:`OPT_IN_KEYS` are
removed from every payload while their setting is off (:meth:`Feed.drop_keys_for`).

A day feed with :attr:`Feed.history` has a range method that ``coach sync backfill`` uses to
import the past in chunks; those payloads are stored under the history's own name
(``<feed>_history``, key ``<start>/<end>``), because a range payload is shaped differently from
a day payload.

Standard library only: the CLI reads this registry without importing ``garminconnect``.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

Scope = Literal["day", "activity", "profile"]
CURRENT = "current"
"""The key of a profile feed's payload."""
HISTORY_SUFFIX = "_history"


# Arguments ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Ref:
    """A placeholder in a feed's arguments, filled in when the call is built.

    ``day`` (the day of a day feed), ``today`` (the athlete's local today, shifted by
    ``offset_days``), ``activity`` (the activity id), ``start`` and ``end`` (a history chunk).
    Dates become ISO strings: the library validates them as ``YYYY-MM-DD`` strings.
    """

    kind: Literal["day", "today", "activity", "start", "end"]
    offset_days: int = 0


DAY = Ref("day")
TODAY = Ref("today")
ACTIVITY = Ref("activity")
START = Ref("start")
END = Ref("end")


def today_plus(days: int) -> Ref:
    return Ref("today", days)


@dataclass(frozen=True)
class CallContext:
    """What a call's placeholders are filled from."""

    day: date | None = None
    today: date | None = None
    activity_id: int | None = None
    start: date | None = None
    end: date | None = None


def _resolve(value: Any, ctx: CallContext) -> Any:
    if not isinstance(value, Ref):
        return value
    if value.kind == "activity":
        if ctx.activity_id is None:
            raise ValueError("this call needs an activity id")
        return int(ctx.activity_id)
    base = {"day": ctx.day, "today": ctx.today, "start": ctx.start, "end": ctx.end}[value.kind]
    if base is None:
        raise ValueError(f"this call needs a value for {value.kind!r}")
    return (base + timedelta(days=value.offset_days)).isoformat()


def build_call(
    args: tuple[Any, ...], kwargs: tuple[tuple[str, Any], ...], ctx: CallContext
) -> tuple[tuple[Any, ...], dict[str, Any]]:
    """The positional and keyword arguments of one call, placeholders filled in."""
    return (
        tuple(_resolve(a, ctx) for a in args),
        {name: _resolve(value, ctx) for name, value in kwargs},
    )


# Feeds ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class History:
    """A range method for ``coach sync backfill``: called with ``args`` for every chunk of at
    most ``chunk_days`` days (``START`` and ``END`` are the chunk's first and last day)."""

    method: str
    chunk_days: int = 28
    args: tuple[Any, ...] = (START, END)
    kwargs: tuple[tuple[str, Any], ...] = ()


# Identity fields: removed recursively before a payload is stored. Keys are compared
# case-insensitively, exactly (IDENTITY_KEYS) or by pattern (IDENTITY_PATTERN).
ACCOUNT_ID_KEYS = frozenset(
    {
        "userprofilepk",  # training readiness, endurance and hill score, thresholds, FTP
        "userprofileid",  # the activity detail
        "userprofilenumber",
        "userid",  # training status, load balance, max metrics, race predictions
        "userpk",
        "userguid",
        "useruuid",
        "ownerid",  # the activity detail, workouts, courses
        "ownerprofilepk",
        "ownerprofileid",
        "creatorid",
        "authorid",
        "updaterid",
        "customerid",
        "profileid",
        "profilepk",
        "garminguid",
    }
)
"""Keys (lower case) holding the number of the athlete's Garmin account: removed from every
payload since 0.3.0. They say nothing about training, and they link a payload to one person."""
DEVICE_ID_KEYS = frozenset({"deviceid", "deviceids"})
"""Keys (lower case) holding Garmin device ids, removed since 0.3.0 (also as the end of a longer
key: ``primaryDeviceId``; :data:`IDENTITY_PATTERN`). Readers choose a device by
``primaryTrainingDevice``, which is kept. Device ids used as map keys are replaced by
:data:`DEVICE_PLACEHOLDER` (:func:`strip_identity`)."""
IDENTITY_KEYS = (
    frozenset(
        {
            "displayname",
            "fullname",
            "username",
            "firstname",
            "lastname",
            "nickname",
            "birthdate",
            "dateofbirth",
            "location",
            "locationname",
            "address",
            "postalcode",
            "zipcode",
            "phone",
            "phonenumber",
            "email",
            "emailaddress",
        }
    )
    | ACCOUNT_ID_KEYS
    | DEVICE_ID_KEYS
)
IDENTITY_PATTERN = re.compile(
    r"email"  # emailAddress, userEmail, ...
    r"|phone"  # phoneNumber, mobilePhone, ...
    r"|address$"  # streetAddress, ipAddress, macAddress, ...
    r"|location(name)?$"  # weatherLocation (home), originLocation (travel), ...
    r"|serial"  # serialNumber, deviceSerialNumber
    r"|profileimage"  # profileImageUrlLarge, ownerProfileImageUrlSmall, profileImageUuid
    r"|^(owner|user|creator|author|updater|updatedby|createdby)"
    r"(display|full|first|last|nick|user)?name$"  # ownerDisplayName, userFullName, ...
    r"|deviceids?$"  # deviceId, primaryDeviceId, wearableDeviceIds
    # Credentials never belong in a payload; drop anything that looks like one.
    r"|password|passwd|secret|token|cookie|credential|apikey|api_key|authorization",
    re.IGNORECASE,
)
DEVICE_PLACEHOLDER = "device"
"""What a device id used as a map key becomes: ``device`` for the primary training device (or,
without that flag, the lowest id), ``device_2``, ``device_3`` ... for the others by id."""
DEVICE_MAPS = frozenset(
    {"latesttrainingstatusdata", "metricstrainingloadbalancedtomap", "reportdata"}
)
"""Keys (lower case) of maps keyed by device id in the payloads seen so far (training status,
its history and the load balance). A map under another name counts as keyed by device id when
every key is a number and every entry carries that number as its ``deviceId``."""
_DIGITS = re.compile(r"^\d+$")
_EMAIL_VALUE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")

# Opt-in settings ------------------------------------------------------------------------------

CYCLE_TRACKING = "COACH_CYCLE_TRACKING"
"""Menstrual cycle and pregnancy data (special-category health data under the GDPR)."""
LIFESTYLE_TRACKING = "COACH_LIFESTYLE_TRACKING"
"""What the athlete logs about intake: alcohol, caffeine and other lifestyle entries, food,
water, and blood glucose."""
OPT_IN_KEYS: dict[str, frozenset[str]] = {
    # The user settings (``user_profile``) carry the cycle-tracking settings; the library reads
    # them there (garminconnect 0.3.20, ``update_menstrual_settings``).
    CYCLE_TRACKING: frozenset({"usermenstrualcyclesettings"}),
}
"""Keys (lower case) that belong to an opt-in setting: removed recursively from the payload of
every feed while the setting is off."""
# What the cycle feed needs is the cycle and its phase; a day's log of sexual activity and sex
# drive is never stored, whatever the settings say.
CYCLE_DROP_KEYS = IDENTITY_KEYS | {"sexualactivity", "sexdrive"}


@dataclass(frozen=True)
class Feed:
    """One Garmin feed (see the module docstring)."""

    name: str
    method: str
    """The ``garminconnect.Garmin`` method (pinned library version 0.3.20)."""
    scope: Scope
    refresh_h: float
    """How often today's payload (day feeds) or the current one (profile feeds) is fetched
    again. Activity feeds are fetched once."""
    args: tuple[Any, ...] = ()
    kwargs: tuple[tuple[str, Any], ...] = ()
    final_after_day: bool = False
    """Day feeds: fetch yesterday once more after the day has ended."""
    sports: frozenset[str] | None = None
    """Activity feeds: the sport families (``activities.sport``, :data:`thresy.sports.SPORTS`)
    it applies to; ``None`` for all."""
    extra_types: frozenset[str] = frozenset()
    """Activity feeds: Garmin ``activityType.typeKey`` values it also applies to, for types
    whose family is too broad to list (boxing is ``other``)."""
    requires: frozenset[str] = frozenset()
    """Activity feeds: ``activities`` columns that must not be null (e.g. ``avg_power_w``)."""
    history: History | None = None
    drop_keys: frozenset[str] = IDENTITY_KEYS
    """Keys (lower case) removed recursively before storing, in addition to
    :data:`IDENTITY_PATTERN`."""
    requests: int = 1
    """HTTP requests one call makes (some library methods combine several endpoints)."""
    note: str = ""
    opt_in: str | None = None
    """The setting (an environment variable, e.g. :data:`CYCLE_TRACKING`) that must be on for
    the feed to be fetched; None: fetched unless excluded."""

    @property
    def history_name(self) -> str | None:
        return f"{self.name}{HISTORY_SUFFIX}" if self.history else None

    def drop_keys_for(self, opted_in: Iterable[str] = ()) -> frozenset[str]:
        """:attr:`drop_keys` plus the :data:`OPT_IN_KEYS` of every opt-in setting that is not
        in ``opted_in`` (the settings that are on)."""
        on = set(opted_in)
        extra = [keys for setting, keys in OPT_IN_KEYS.items() if setting not in on]
        return self.drop_keys.union(*extra)

    def call(self, ctx: CallContext) -> tuple[tuple[Any, ...], dict[str, Any]]:
        """The arguments of the feed's call for ``ctx``."""
        return build_call(self.args, self.kwargs, ctx)

    def history_call(self, start: date, end: date) -> tuple[tuple[Any, ...], dict[str, Any]]:
        if self.history is None:
            raise ValueError(f"feed {self.name!r} has no history")
        return build_call(self.history.args, self.history.kwargs, CallContext(start=start, end=end))

    def applies_to(self, activity: Mapping[str, Any]) -> bool:
        """Whether this activity feed applies to an ``activities`` row (``sport``, ``type`` and
        the :attr:`requires` columns are read)."""
        if self.scope != "activity":
            return False
        if any(activity.get(c) is None for c in self.requires):
            return False
        if self.sports is None:
            return True
        return activity.get("sport") in self.sports or activity.get("type") in self.extra_types


def _day(name: str, method: str, refresh_h: float, **kw: Any) -> Feed:
    kw.setdefault("args", (DAY,))
    kw.setdefault("final_after_day", True)
    return Feed(name=name, method=method, scope="day", refresh_h=refresh_h, **kw)


def _activity(name: str, method: str, **kw: Any) -> Feed:
    return Feed(name=name, method=method, scope="activity", refresh_h=0, args=(ACTIVITY,), **kw)


def _profile(name: str, method: str, refresh_h: float = 24, **kw: Any) -> Feed:
    return Feed(name=name, method=method, scope="profile", refresh_h=refresh_h, **kw)


def _range(method: str, *extra: Any, chunk_days: int = 28) -> History:
    return History(method=method, chunk_days=chunk_days, args=(START, END, *extra))


# Exercise sets come with strength and cardio workouts (and generic gym sessions, whose
# fitness_equipment type is family "other"); rounds with HIIT, boxing and martial arts.
SET_SPORTS = frozenset({"strength", "cardio"})
SET_EXTRA_TYPES = frozenset({"fitness_equipment"})
ROUND_SPORTS = frozenset({"cardio"})
ROUND_EXTRA_TYPES = frozenset({"boxing", "mixed_martial_arts"})

FEEDS: tuple[Feed, ...] = (
    # Day feeds, in priority order --------------------------------------------------------
    _day("training_readiness", "get_training_readiness", 3,
         history=_range("get_training_readiness_range"),
         note="every recalculation of the day, the morning one included"),
    _day("training_status", "get_training_status", 6,
         history=_range("get_weekly_training_status"),
         note="training status, acute and chronic load, load focus, VO2max"),
    _day("max_metrics", "get_max_metrics", 12, history=_range("get_max_metrics_range")),
    _day("body_battery", "get_body_battery", 6, history=_range("get_body_battery")),
    _day("body_battery_events", "get_body_battery_events", 6),
    _day("stress", "get_stress_data", 6),
    _day("respiration", "get_respiration_data", 12),
    _day("spo2", "get_spo2_data", 12),
    _day("heart_rates", "get_heart_rates", 12),
    _day("intensity_minutes", "get_intensity_minutes_data", 12),
    _day("floors", "get_floors", 24),
    _day("hydration", "get_hydration_data", 6, opt_in=LIFESTYLE_TRACKING,
         note="logged water intake"),
    _day("weigh_ins", "get_daily_weigh_ins", 6, history=_range("get_weigh_ins")),
    _day("blood_pressure", "get_blood_pressure", 12, history=_range("get_blood_pressure")),
    _day("race_predictions", "get_race_predictions", 24, args=(DAY, DAY, "daily"),
         history=_range("get_race_predictions", "daily")),
    _day("fitness_age", "get_fitnessage_data", 24, history=_range("get_fitness_age_daily")),
    _day("heat_altitude_acclimation", "get_heat_altitude_acclimation", 24,
         history=_range("get_heat_altitude_acclimation_range")),
    _day("training_load_balance", "get_training_four_week_load_balance", 12),
    _day("endurance_score", "get_endurance_score", 24,
         history=_range("get_endurance_score", "daily")),
    _day("hill_score", "get_hill_score", 24, history=_range("get_hill_score")),
    _day("cycling_ability", "get_cycling_ability", 24,
         history=_range("get_cycling_ability_range")),
    _day("running_economy", "get_running_economy", 24,
         history=_range("get_running_economy_range")),
    _day("critical_swim_speed", "get_critical_swim_speed", 24,
         history=_range("get_critical_swim_speed_range")),
    _day("naps", "get_naps", 12),
    _day("all_day_events", "get_all_day_events", 12,
         note="auto-detected activities, also those not recorded on the watch"),
    _day("lifestyle_logging", "get_lifestyle_logging_data", 6, opt_in=LIFESTYLE_TRACKING,
         note="logged alcohol, caffeine and other lifestyle entries"),
    _day("menstrual", "get_menstrual_data_for_date", 24, kwargs=(("today_date", TODAY),),
         history=_range("get_menstrual_calendar_data"), opt_in=CYCLE_TRACKING,
         drop_keys=CYCLE_DROP_KEYS,
         note="the cycle day view; history: the cycles of each chunk"),
    _day("nutrition_food_log", "get_nutrition_daily_food_log", 6, opt_in=LIFESTYLE_TRACKING),
    _day("health_snapshots", "get_health_snapshots", 12,
         history=_range("get_health_snapshots_range")),
    _day("jetlag_status", "get_jetlag_status", 24, final_after_day=False),
    _day("glucose", "get_glucose_data", 12, history=_range("get_glucose_data_range"),
         opt_in=LIFESTYLE_TRACKING),
    _day("resting_hr", "get_rhr_day", 12),
    # Activity feeds ----------------------------------------------------------------------
    _activity("activity", "get_activity",
              note="the detail DTO; can carry the athlete's own rating of effort and feel"),
    _activity("typed_splits", "get_activity_typed_splits"),
    _activity("hr_time_in_zones", "get_activity_hr_in_timezones",
              requires=frozenset({"avg_hr"})),
    _activity("power_time_in_zones", "get_activity_power_in_timezones",
              requires=frozenset({"avg_power_w"})),
    _activity("weather", "get_activity_weather"),
    _activity("exercise_sets", "get_activity_exercise_sets", sports=SET_SPORTS,
              extra_types=SET_EXTRA_TYPES),
    _activity("rounds", "get_activity_rounds", sports=ROUND_SPORTS,
              extra_types=ROUND_EXTRA_TYPES,
              note="rounds with their exercise sets (HIIT, boxing)"),
    _activity("activity_personal_records", "get_personal_records_for_activity"),
    _activity("activity_segments", "get_activity_segments",
              note="Garmin Connect segments matched in the activity"),
    # Profile feeds -----------------------------------------------------------------------
    _profile("scheduled_workouts", "get_scheduled_workouts_by_period", 4,
             args=(today_plus(-7), today_plus(60)),
             note="today - 7 to today + 60 days, Garmin Coach and adaptive plans included"),
    _profile("user_profile", "get_user_profile",
             note="user settings: weight, VO2max, lactate threshold, sleep times"),
    _profile("heart_rate_zones", "get_heart_rate_zones_v2"),
    _profile("power_zones", "get_power_zones"),
    _profile("cycling_ftp", "get_cycling_ftp"),
    _profile("lactate_threshold", "get_lactate_threshold", requests=2,
             note="the library combines two endpoints into one object; the first call of a "
                  "client also looks up the athlete's time zone (one more request)"),
    _profile("active_training_plans", "get_active_training_plans", args=(TODAY,)),
    _profile("training_plans", "get_training_plans"),
    _profile("upcoming_events", "get_upcoming_events"),
    _profile("primary_event", "get_primary_event"),
    _profile("goals", "get_goals", note="active goals"),
    _profile("workouts", "get_workouts", note="the first 100 workouts of the library"),
    _profile("courses", "get_courses"),
    _profile("pace_bands", "get_pace_bands"),
    _profile("one_rep_max", "get_one_rep_max", args=(TODAY,)),
    _profile("strength_benchmarks", "get_strength_benchmarks"),
    _profile("devices", "get_devices"),
    _profile("primary_training_device", "get_primary_training_device"),
    _profile("sensors", "get_sensors"),
    _profile("lifetime_totals", "get_lifetime_totals"),
    _profile("pregnancy_summary", "get_pregnancy_summary", opt_in=CYCLE_TRACKING),
)  # fmt: skip

BY_NAME: dict[str, Feed] = {f.name: f for f in FEEDS}
HISTORY_FEEDS: dict[str, Feed] = {f.history_name: f for f in FEEDS if f.history_name}


def _check_registry() -> None:
    names = [f.name for f in FEEDS]
    if len(names) != len(set(names)) or set(names) & set(HISTORY_FEEDS):
        raise RuntimeError("duplicate Garmin feed names")


_check_registry()


def get(name: str) -> Feed:
    """The feed called ``name``; ``ValueError`` for an unknown name."""
    try:
        return BY_NAME[name]
    except KeyError:
        raise ValueError(f"unknown Garmin feed {name!r}") from None


def method_for(name: str) -> str:
    """The library method behind a stored feed name: a feed or a feed's history."""
    if name in BY_NAME:
        return BY_NAME[name].method
    if name in HISTORY_FEEDS:
        history = HISTORY_FEEDS[name].history
        assert history is not None
        return history.method
    raise ValueError(f"unknown Garmin feed {name!r}")


def is_known(name: str) -> bool:
    return name in BY_NAME or name in HISTORY_FEEDS


def parse_names(value: str | Iterable[str] | None) -> tuple[str, ...] | None:
    """``None`` for ``all`` (or nothing), else the names in a comma-separated string or a
    list, each checked against the registry."""
    if value is None:
        return None
    items = value.split(",") if isinstance(value, str) else list(value)
    names = tuple(dict.fromkeys(item.strip() for item in items if item and item.strip()))
    if not names or names == ("all",):
        return None
    unknown = [n for n in names if n not in BY_NAME]
    if unknown:
        raise ValueError(
            f"unknown Garmin feed(s): {', '.join(unknown)} (known: {', '.join(BY_NAME)})"
        )
    return names


class OptInError(ValueError):
    """Feeds named explicitly whose opt-in setting is off."""


def opt_in_settings() -> tuple[str, ...]:
    """Every opt-in setting a feed or :data:`OPT_IN_KEYS` names, in registry order."""
    names = [f.opt_in for f in FEEDS if f.opt_in] + list(OPT_IN_KEYS)
    return tuple(dict.fromkeys(names))


def opt_in_feeds(setting: str) -> tuple[Feed, ...]:
    """The feeds that ``setting`` switches on."""
    return tuple(f for f in FEEDS if f.opt_in == setting)


def check_opt_in(names: Iterable[str], opted_in: Iterable[str] = ()) -> None:
    """Raise :class:`OptInError` when ``names`` holds a feed whose opt-in setting is not in
    ``opted_in``: naming it explicitly does not switch it on."""
    on = set(opted_in)
    blocked: dict[str, list[str]] = {}
    for name in names:
        setting = get(name).opt_in
        if setting is not None and setting not in on:
            blocked.setdefault(setting, []).append(name)
    if blocked:
        parts = [
            f"{', '.join(found)} {'is' if len(found) == 1 else 'are'} fetched only with"
            f" {setting}=true"
            for setting, found in blocked.items()
        ]
        raise OptInError(
            "COACH_SYNC_FEEDS names opt-in feeds: " + "; ".join(parts) + " (off by default:"
            " docs/deploy.md, Privacy). Switch the setting on, or take the names out."
        )


def select(
    include: Iterable[str] | None = None,
    exclude: Iterable[str] = (),
    opted_in: Iterable[str] = (),
) -> tuple[Feed, ...]:
    """The enabled feeds, in registry (priority) order.

    ``opted_in`` are the opt-in settings that are on (:attr:`Feed.opt_in`). A feed whose setting
    is off is left out of ``all``; naming it in ``include`` raises :class:`OptInError`."""
    wanted = None if include is None else set(include)
    skip = set(exclude)
    for name in (wanted or set()) | skip:
        get(name)
    on = set(opted_in)
    check_opt_in(wanted or (), on)
    return tuple(
        f
        for f in FEEDS
        if (wanted is None or f.name in wanted)
        and f.name not in skip
        and (f.opt_in is None or f.opt_in in on)
    )


# Identity -------------------------------------------------------------------------------------


def is_identity_key(key: str, drop_keys: frozenset[str] = IDENTITY_KEYS) -> bool:
    lowered = key.lower()
    return lowered in drop_keys or IDENTITY_PATTERN.search(key) is not None


def _is_email(value: Any) -> bool:
    return isinstance(value, str) and _EMAIL_VALUE.match(value.strip()) is not None


def _carries_device(value: Any, key: str) -> bool:
    """Whether a map entry (an object, or a list of objects) carries ``key`` as its
    ``deviceId``."""
    items = value if isinstance(value, list | tuple) else [value]
    found = [i for i in items if isinstance(i, Mapping)]
    return bool(found) and all(str(i.get("deviceId")) == key for i in found)


def _device_keys(parent: str | None, payload: Mapping[str, Any]) -> list[str]:
    """The keys of ``payload`` that are device ids (see :data:`DEVICE_MAPS`), or []."""
    keys = [k for k in payload if isinstance(k, str) and _DIGITS.match(k)]
    if not keys:
        return []
    if parent is not None and parent.lower() in DEVICE_MAPS:
        return keys
    if len(keys) == len(payload) and all(_carries_device(payload[k], k) for k in keys):
        return keys
    return []


def _is_primary(value: Any) -> bool:
    items = value if isinstance(value, list | tuple) else [value]
    return any(isinstance(i, Mapping) and i.get("primaryTrainingDevice") is True for i in items)


def device_labels(payload: Any) -> dict[str, str]:
    """Device id (a map key) -> its placeholder, the same in every map of one payload: the
    primary training device first, then by id (:data:`DEVICE_PLACEHOLDER`)."""
    primary: dict[str, bool] = {}

    def walk(value: Any, parent: str | None) -> None:
        if isinstance(value, Mapping):
            for key in _device_keys(parent, value):
                primary[key] = primary.get(key, False) or _is_primary(value[key])
            for key, item in value.items():
                walk(item, key if isinstance(key, str) else None)
        elif isinstance(value, list | tuple):
            for item in value:
                walk(item, parent)

    walk(payload, None)
    order = sorted(primary, key=lambda k: (not primary[k], int(k)))
    return {
        key: DEVICE_PLACEHOLDER if n == 0 else f"{DEVICE_PLACEHOLDER}_{n + 1}"
        for n, key in enumerate(order)
    }


def strip_identity(payload: Any, drop_keys: frozenset[str] = IDENTITY_KEYS) -> Any:
    """A copy of ``payload`` without identity fields and credentials, recursively.

    Removed: every key in ``drop_keys`` (by default :data:`IDENTITY_KEYS`, which includes the
    account and device ids of :data:`ACCOUNT_ID_KEYS` and :data:`DEVICE_ID_KEYS`) or matching
    :data:`IDENTITY_PATTERN` (compared case-insensitively) with its whole value, and every
    string value that is an email address. Device ids used as map keys
    (:data:`DEVICE_MAPS`) become placeholders (:func:`device_labels`). Everything else is kept
    unchanged. Idempotent: a stripped payload comes back unchanged.
    """
    return _strip(payload, drop_keys, device_labels(payload), None)


def _strip(payload: Any, drop_keys: frozenset[str], labels: dict[str, str], parent: Any) -> Any:
    if isinstance(payload, Mapping):
        renamed = set(_device_keys(parent if isinstance(parent, str) else None, payload))
        return {
            (labels.get(key, key) if key in renamed else key): _strip(value, drop_keys, labels, key)
            for key, value in payload.items()
            if not (isinstance(key, str) and is_identity_key(key, drop_keys))
            and not _is_email(value)
        }
    if isinstance(payload, list | tuple):
        return [_strip(item, drop_keys, labels, parent) for item in payload if not _is_email(item)]
    return payload


# Cost -----------------------------------------------------------------------------------------


def requests_per_day(feeds: Iterable[Feed], activities_per_day: float = 0.0) -> float:
    """Garmin requests the poller makes for ``feeds`` per day (day and profile feeds at their
    refresh interval, plus ``activities_per_day`` times the activity feeds)."""
    total = 0.0
    for f in feeds:
        if f.scope == "activity":
            total += f.requests * activities_per_day
        else:
            fetches = math.ceil(24 / f.refresh_h) + (1 if f.final_after_day else 0)
            total += f.requests * fetches
    return total


def history_requests_per_year(feeds: Iterable[Feed]) -> int:
    """Garmin requests ``coach sync backfill`` makes for one year of feed history."""
    return sum(
        math.ceil(365 / f.history.chunk_days) * f.requests for f in feeds if f.history is not None
    )
