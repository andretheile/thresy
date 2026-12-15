"""The ``--set`` option of ``coach hangboard log``: one group of identical hangs, in a line.

::

    GRIP SETSxREPS HANG[/REST[/SET_REST]] [LOAD] [EFFORT] [PROTOCOL] [fail=N] [one-arm]

* ``GRIP``: a grip key of the board, ``little-edge:4F:half-crimp`` (``coach hangboard board
  KEY`` lists them). It comes first; the other words may come in any order.
* ``SETSxREPS``: sets, and hangs per set: ``5x1`` is five single hangs, ``4x6`` four sets of six.
* Times: ``10s``, ``10`` (seconds), ``3min``, ``3m`` or ``1:30`` (minutes and seconds).
  ``HANG/REST/SET_REST``: the hang, the rest between the hangs of a set, the rest between sets.
  With one hang per set there is no rest between hangs, so ``10s/3min`` is the hang and the rest
  between sets; with several, ``7s/3s`` is the hang and the rest between hangs (add
  ``/3min`` for the rest between sets).
* ``LOAD``: ``+12kg`` added, ``-5kg`` assistance (a pulley, feet on a chair), ``bw`` body
  weight (the default).
* ``EFFORT``: ``max`` (a hang failed, or nothing was left), ``reserve`` (done with reserve, as
  planned) or ``easy``. ``fail=N``: hang N of the group failed (counted over all sets, 1 = the
  first), which makes the effort ``max``.
* ``PROTOCOL``: ``max-hang``, ``repeater`` or ``other``; without it, it follows from the shape
  (:func:`infer_protocol`).
* ``one-arm``: hung with one hand on a grip for two.

Example: ``little-edge:4F:half-crimp 5x1 10s/3min +12kg fail=5``.

Standard library only; no database. Raises :class:`SetError` with a message that says what is
wrong and what the line should look like.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

SETS_RANGE = (1, 30)
REPS_RANGE = (1, 30)
HANG_RANGE_S = (1.0, 300.0)
REST_RANGE_S = (0.0, 600.0)
SET_REST_RANGE_S = (0.0, 1800.0)
ADDED_RANGE_KG = (-150.0, 150.0)
LOG_EFFORTS = ("max", "reserve", "easy")
"""Efforts of a logged set; ``test`` is for ``coach hangboard test``."""
LOG_PROTOCOLS = ("max-hang", "repeater", "other")
SYNTAX = "GRIP SETSxREPS HANG[/REST[/SET_REST]] [+KGkg|-KGkg|bw] [max|reserve|easy] [fail=N]"

_SETS = re.compile(r"^(\d+)\s*[x×]\s*(\d+)$")
_LOAD = re.compile(r"^([+-]?)(\d+(?:[.,]\d+)?)\s*kg$")
_TIME = re.compile(r"^(?:(\d+):([0-5]\d)|(\d+(?:[.,]\d+)?)\s*(s|sec|secs|m|min|mins)?)$")
_FAIL = re.compile(r"^fail(?:ed)?=(\d+)$")


class SetError(ValueError):
    """A ``--set`` line that cannot be read."""


@dataclass(frozen=True)
class SetSpec:
    """One group of identical hangs as the athlete reported it."""

    grip: str
    sets: int
    reps: int
    hang_s: float
    rest_s: float | None = None
    set_rest_s: float | None = None
    added_kg: float = 0.0
    effort: str | None = None
    """None: the command's ``--effort`` (default ``reserve``)."""
    failed_rep: int | None = None
    protocol: str | None = None
    """None: the command's ``--protocol``, else :func:`infer_protocol`."""
    hands: int | None = None
    """None: the grip's own hands."""

    @property
    def hangs(self) -> int:
        return self.sets * self.reps


def parse_seconds(text: str) -> float:
    """Seconds from ``10s``, ``10``, ``3min``, ``3m``, ``1:30`` (minutes:seconds)."""
    value = text.strip().lower()
    match = _TIME.match(value)
    if not match:
        raise SetError(f"not a time: {text!r} (use 10s, 3min or 1:30)")
    minutes, seconds, number, unit = match.groups()
    if minutes is not None:
        return float(int(minutes) * 60 + int(seconds))
    amount = float(number.replace(",", "."))
    return amount * 60 if unit in ("m", "min", "mins") else amount


def parse_load(text: str) -> float:
    """Added kilograms from ``+12kg``, ``-5kg``, ``12kg`` or ``bw`` (0)."""
    value = text.strip().lower().replace(" ", "")
    if value in ("bw", "bodyweight", "0", "+0", "-0"):
        return 0.0
    match = _LOAD.match(value)
    if not match:
        raise SetError(f"not a load: {text!r} (use +12kg, -5kg or bw)")
    sign, amount = match.groups()
    kg = float(amount.replace(",", "."))
    return -kg if sign == "-" else kg


def _check(name: str, value: float, bounds: tuple[float, float], unit: str = "") -> None:
    low, high = bounds
    if not low <= value <= high:
        raise SetError(f"{name} must be from {low:g} to {high:g}{unit}, not {value:g}{unit}")


def parse_set(text: str) -> SetSpec:
    """Read one ``--set`` line (module docstring)."""
    words = text.split()
    if not words:
        raise SetError(f"--set is empty; give {SYNTAX}")
    grip = words[0]
    if grip.count(":") != 2:
        raise SetError(
            f"--set starts with a grip key such as little-edge:4F:half-crimp, not {grip!r}"
            f" ({SYNTAX})"
        )
    seen: dict[str, str] = {}
    shape: tuple[int, int] | None = None
    times: list[float] | None = None
    added = 0.0
    effort: str | None = None
    protocol: str | None = None
    failed: int | None = None
    hands: int | None = None

    def once(kind: str, word: str) -> None:
        if kind in seen:
            raise SetError(f"--set {text!r} gives the {kind} twice ({seen[kind]!r}, {word!r})")
        seen[kind] = word

    for word in words[1:]:
        lower = word.lower()
        if match := _SETS.match(lower):
            once("sets", word)
            shape = (int(match[1]), int(match[2]))
        elif lower in LOG_EFFORTS:
            once("effort", word)
            effort = lower
        elif lower == "test":
            raise SetError("record a test with coach hangboard test, not with log")
        elif lower in LOG_PROTOCOLS:
            once("protocol", word)
            protocol = lower
        elif match := _FAIL.match(lower):
            once("failed hang", word)
            failed = int(match[1])
        elif lower in ("one-arm", "1-arm", "one-hand"):
            once("hands", word)
            hands = 1
        elif lower in ("two-arm", "2-arm"):
            once("hands", word)
            hands = 2
        elif lower in ("bw", "bodyweight") or lower.endswith("kg"):
            once("load", word)
            added = parse_load(lower)
        elif lower[:1].isdigit():
            once("times", word)
            times = [parse_seconds(part) for part in lower.split("/")]
            if not 1 <= len(times) <= 3:
                raise SetError(f"times are HANG/REST/SET_REST at most, not {word!r}")
        else:
            raise SetError(f"cannot read {word!r} in --set {text!r} ({SYNTAX})")
    if shape is None:
        raise SetError(f"--set {text!r} needs SETSxREPS, e.g. 5x1 ({SYNTAX})")
    if times is None:
        raise SetError(f"--set {text!r} needs the hang time, e.g. 10s ({SYNTAX})")
    sets, reps = shape
    _check("sets", sets, SETS_RANGE)
    _check("hangs per set", reps, REPS_RANGE)
    hang = times[0]
    rest: float | None = None
    set_rest: float | None = None
    if len(times) == 2:
        if reps == 1:
            set_rest = times[1]
        else:
            rest = times[1]
    elif len(times) == 3:
        if reps == 1:
            raise SetError(
                f"{shape[0]}x1 has no rest between hangs: give HANG/SET_REST, e.g. 10s/3min"
            )
        rest, set_rest = times[1], times[2]
    _check("the hang", hang, HANG_RANGE_S, " s")
    if rest is not None:
        _check("the rest between hangs", rest, REST_RANGE_S, " s")
    if set_rest is not None:
        _check("the rest between sets", set_rest, SET_REST_RANGE_S, " s")
    _check("the load", added, ADDED_RANGE_KG, " kg")
    if failed is not None:
        if not 1 <= failed <= sets * reps:
            raise SetError(f"fail={failed}: the group has hangs 1 to {sets * reps}")
        if effort not in (None, "max"):
            raise SetError(f"a failed hang means effort max, not {effort}")
        effort = "max"
    return SetSpec(
        grip=grip,
        sets=sets,
        reps=reps,
        hang_s=hang,
        rest_s=rest,
        set_rest_s=set_rest,
        added_kg=added,
        effort=effort,
        failed_rep=failed,
        protocol=protocol,
        hands=hands,
    )


def infer_protocol(spec: SetSpec, effort: str) -> str:
    """The protocol of a group that names none: ``repeater`` for several short hangs with
    short rests (at most 10 s each), ``max-hang`` for single hangs of 5 to 15 s that were not
    easy, else ``other``."""
    if spec.reps >= 2 and spec.hang_s <= 10 and spec.rest_s is not None and spec.rest_s <= 10:
        return "repeater"
    if spec.reps == 1 and 5 <= spec.hang_s <= 15 and effort != "easy":
        return "max-hang"
    return "other"


def resolve(
    spec: SetSpec,
    *,
    effort: str | None = None,
    protocol: str | None = None,
    failed_rep: int | None = None,
) -> SetSpec:
    """``spec`` with the command's options filled in where the line gives none: effort
    (default ``reserve``), protocol (default :func:`infer_protocol`), the failed hang."""
    if failed_rep is not None and spec.failed_rep is None:
        if not 1 <= failed_rep <= spec.hangs:
            raise SetError(f"--failed-rep {failed_rep}: the group has hangs 1 to {spec.hangs}")
        if spec.effort not in (None, "max"):
            raise SetError(f"a failed hang means effort max, not {spec.effort}")
        spec = replace(spec, failed_rep=failed_rep, effort="max")
    chosen = spec.effort or effort or ("max" if spec.failed_rep else "reserve")
    if chosen not in LOG_EFFORTS:
        raise SetError(f"effort is one of {', '.join(LOG_EFFORTS)}, not {chosen!r}")
    if spec.failed_rep is not None and chosen != "max":
        raise SetError(f"a failed hang means effort max, not {chosen}")
    how = spec.protocol or protocol or infer_protocol(spec, chosen)
    if how not in LOG_PROTOCOLS:
        raise SetError(f"protocol is one of {', '.join(LOG_PROTOCOLS)}, not {how!r}")
    return replace(spec, effort=chosen, protocol=how)


def text(spec: SetSpec) -> str:
    """The line back, normalised: ``little-edge:4F:half-crimp 5x1 10s/180s +12kg max fail=5``."""
    times = [spec.hang_s]
    if spec.rest_s is not None:
        times.append(spec.rest_s)
    if spec.set_rest_s is not None:
        times.append(spec.set_rest_s)
    parts = [spec.grip, f"{spec.sets}x{spec.reps}", "/".join(f"{t:g}s" for t in times)]
    parts.append("bw" if spec.added_kg == 0 else f"{spec.added_kg:+g}kg")
    if spec.effort:
        parts.append(spec.effort)
    if spec.protocol:
        parts.append(spec.protocol)
    if spec.failed_rep:
        parts.append(f"fail={spec.failed_rep}")
    if spec.hands == 1:
        parts.append("one-arm")
    return " ".join(parts)


__all__ = [
    "LOG_EFFORTS",
    "LOG_PROTOCOLS",
    "SYNTAX",
    "SetError",
    "SetSpec",
    "infer_protocol",
    "parse_load",
    "parse_seconds",
    "parse_set",
    "resolve",
    "text",
]
