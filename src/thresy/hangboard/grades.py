"""Climbing grades: IRCRA numbers, five grade scales, and grades from finger strength.

**Scales.** Grades are kept as numbers on the IRCRA reporting scale (1-32; Draper et al. 2015,
"Comparative grading scales, statistical analyses, climber descriptors and ability grouping:
International Rock Climbing Research Association position statement", Sports Technology
8:88-94, doi:10.1080/19346182.2015.1107081; the table is published at
https://ircra.rocks/reporting-grades-in-climbing-research/). :data:`POSITIONS` places every
label of the Font, V, French, UIAA and YDS scales on that axis: French and YDS sit on IRCRA's
rows 1-32; IRCRA prints Font, V and UIAA labels between its rows, and thresy takes each label's
position in that table, read to 0.1 row. IRCRA gives no Font or V grade below row 9 (V: VB;
Font: "<2"), so those scales start there. :func:`parse` reads ``"7a"``, ``"6C+"``, ``"V5"``,
``"VIII+"``, ``"5.12a"``; :func:`label` prints the label nearest to an IRCRA value.

**Strength to grade.** :data:`ANCHORS` are published group means of maximal finger strength
by grade from open-access studies, each converted to S20 with
:func:`thresy.hangboard.strength.s20_from_load`. :func:`line` fits S20 = a + b x IRCRA to them
(least squares, each group mean counted once): the anchors are groups defined by grade, so
strength is modelled from grade and the line is inverted for :func:`grade_for_s20`. The fit is
approximate: its residuals are about +-3 grades (docs/hangboard.md lists them).

**Grip grade** (:func:`grip_grade`): the grade at which a typical climber hangs the grip at body
weight for 10 s with about 3 s in reserve, i.e. needs ``S20 >= MARGIN x 100 % / f``. Grips
easier than the lowest anchor read ``< <lowest grade>``, grips beyond the highest
``> <top grade>``: outside the grades the data can place.

Standard library only; no database.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import cache

from thresy.hangboard import model, strength

SCALES = ("font", "v", "french", "uiaa", "yds")
SCALE_NAMES = {"font": "Font", "v": "V", "french": "French", "uiaa": "UIAA", "yds": "YDS"}
_FRENCH = [
    "1",
    "2",
    "2+",
    "3-",
    "3",
    "3+",
    "4",
    "4+",
    "5",
    "5+",
    "6a",
    "6a+",
    "6b",
    "6b+",
    "6c",
    "6c+",
    "7a",
    "7a+",
    "7b",
    "7b+",
    "7c",
    "7c+",
    "8a",
    "8a+",
    "8b",
    "8b+",
    "8c",
    "8c+",
    "9a",
    "9a+",
    "9b",
    "9b+",
]
_YDS = (
    [f"5.{i}" for i in range(1, 10)]
    + [f"5.{i}{x}" for i in range(10, 15) for x in "abcd"]
    + ["5.15a", "5.15b", "5.15c"]
)
POSITIONS: dict[str, tuple[tuple[str, float], ...]] = {
    "french": tuple((g, float(i)) for i, g in enumerate(_FRENCH, 1)),
    "yds": tuple((g, float(i)) for i, g in enumerate(_YDS, 1)),
    "font": (
        ("3", 10.9),
        ("4", 12.1),
        ("4+", 13.3),
        ("5", 14.2),
        ("5+", 14.9),
        ("6A", 15.7),
        ("6A+", 16.4),
        ("6B", 17.2),
        ("6B+", 17.9),
        ("6C", 18.7),
        ("6C+", 19.4),
        ("7A", 20.4),
        ("7A+", 21.3),
        ("7B", 22.3),
        ("7B+", 23.3),
        ("7C", 24.3),
        ("7C+", 25.3),
        ("8A", 26.3),
        ("8A+", 27.3),
        ("8B", 28.4),
        ("8B+", 29.6),
        ("8C", 30.8),
        ("8C+", 31.9),
    ),
    "v": (
        ("VB", 8.9),
        ("V0-", 10.9),
        ("V0", 12.1),
        ("V0+", 13.3),
        ("V1", 14.4),
        ("V2", 15.6),
        ("V3", 16.8),
        ("V4", 17.9),
        ("V5", 19.1),
        ("V6", 20.3),
        ("V7", 21.4),
        ("V8", 22.6),
        ("V9", 23.7),
        ("V10", 24.9),
        ("V11", 26.1),
        ("V12", 27.2),
        ("V13", 28.4),
        ("V14", 29.6),
        ("V15", 30.8),
        ("V16", 31.9),
    ),
    "uiaa": (
        ("I", 0.9),
        ("II", 1.8),
        ("III", 2.8),
        ("III+", 3.7),
        ("IV", 4.6),
        ("IV+", 5.5),
        ("V-", 6.4),
        ("V", 7.3),
        ("V+", 8.2),
        ("VI-", 9.2),
        ("VI", 10.1),
        ("VI+", 11.0),
        ("VII-", 12.1),
        ("VII", 13.3),
        ("VII+", 14.6),
        ("VIII-", 15.8),
        ("VIII", 17.1),
        ("VIII+", 18.3),
        ("IX-", 19.6),
        ("IX", 20.8),
        ("IX+", 22.1),
        ("X-", 23.3),
        ("X", 24.6),
        ("X+", 25.8),
        ("XI-", 27.1),
        ("XI", 28.4),
        ("XI+", 29.6),
        ("XII-", 30.8),
        ("XII", 32.1),
    ),
}
LABEL_REACH = 0.5
"""A value further than this (IRCRA units) beyond a scale's first or last label prints as
``< first`` or ``> last``."""

_DETECT = (
    ("v", re.compile(r"^V(B|\d{1,2}[+-]?)$")),
    ("yds", re.compile(r"^5\.\d{1,2}[abcd]?$")),
    ("uiaa", re.compile(r"^[IVX]+[+-]?$")),
    ("font", re.compile(r"^\d[ABC]\+?$")),
    ("french", re.compile(r"^\d[abc]\+?$")),
)


class GradeError(ValueError):
    """A grade that cannot be read."""


def check_scale(scale: str) -> str:
    key = scale.strip().lower()
    if key not in SCALES:
        raise GradeError(f"unknown scale {scale!r}: one of {', '.join(SCALES)}")
    return key


def _normal(text: str) -> str:
    return re.sub(r"\s+", "", text).replace("−", "-").replace("–", "-")


def _in_scale(text: str, scale: str) -> str:
    """``text`` written the way the scale writes it (Font upper case, French lower case)."""
    return text.lower() if scale in ("french", "yds") else text.upper()


def detect_scale(text: str) -> str:
    """The scale ``text`` is written in. Case tells Font (6C) from French (6c); a bare number
    such as 5+ that several scales use is refused: name the scale."""
    grade = _normal(text)
    for scale, pattern in _DETECT:
        if pattern.match(grade):
            return scale
    found = [s for s in SCALES if any(g == grade for g, _ in POSITIONS[s])]
    if len(found) == 1:
        return found[0]
    if found:
        names = " or ".join(SCALE_NAMES[s] for s in found)
        raise GradeError(f"{text!r} could be {names}: give the scale")
    raise GradeError(f"cannot read the grade {text!r}")


@dataclass(frozen=True)
class Grade:
    """A grade read from text."""

    ircra: float
    scale: str
    label: str


def parse(text: str, scale: str | None = None) -> Grade:
    """Read a grade (``"7a"``, ``"6C+"``, ``"V5"``, ``"VIII+"``, ``"5.12a"``). With ``scale``
    the case does not matter (``6c+`` as Font is 6C+); without, it is detected."""
    scale = check_scale(scale) if scale else detect_scale(text)
    grade = _in_scale(_normal(text), scale)
    for label_, position in POSITIONS[scale]:
        if label_ == grade:
            return Grade(position, scale, label_)
    raise GradeError(f"{text!r} is not a {SCALE_NAMES[scale]} grade")


def label(ircra: float, scale: str) -> str:
    """The label nearest to ``ircra`` in ``scale`` (ties go to the lower grade)."""
    labels = POSITIONS[check_scale(scale)]
    if ircra < labels[0][1] - LABEL_REACH:
        return f"< {labels[0][0]}"
    if ircra > labels[-1][1] + LABEL_REACH:
        return f"> {labels[-1][0]}"
    return min(labels, key=lambda lp: (round(abs(lp[1] - ircra), 9), lp[1]))[0]


def ircra_rows() -> list[dict[str, str | int]]:
    """IRCRA rows 1-32 with the nearest label of each scale, for the docs: ``-`` outside a
    scale's labels (IRCRA gives no Font or V grade below row 9)."""
    rows: list[dict[str, str | int]] = []
    for n in range(1, 33):
        row: dict[str, str | int] = {"ircra": n}
        for scale in SCALES:
            text = label(n, scale)
            row[scale] = "-" if text[0] in "<>" else text
        rows.append(row)
    return rows


# Anchors: finger strength by grade --------------------------------------------------------------


def _ircra(grade: str, scale: str = "french") -> float:
    return parse(grade, scale).ircra


def _mid(low: str, high: str, scale: str = "french") -> float:
    return (_ircra(low, scale) + _ircra(high, scale)) / 2


G = 9.80665
"""m/s², to turn newtons per kilogram into % of body weight."""


@dataclass(frozen=True)
class Anchor:
    """One published group mean of maximal finger strength, and how it converts to S20."""

    study: str
    ref: str
    group: str
    n: int
    discipline: str
    """``sport`` (lead), ``boulder`` or ``mixed`` (not stated or both)."""
    grade: str
    """The grade as reported."""
    ircra: float
    protocol: str
    value: str
    """The strength as reported."""
    load_pct: float
    """That value as total load on the hand(s) in % of body weight."""
    arms: int
    depth_mm: float
    seconds: float
    """Hang or pull time; a peak force with no stated time counts as a maximum (up to 6 s)."""
    angle_deg: float = 0.0
    grip: str = "half-crimp"
    note: str = ""

    @property
    def conversion(self) -> strength.Conversion:
        return strength.s20_from_load(
            self.load_pct,
            depth_mm=self.depth_mm,
            seconds=self.seconds,
            arms=self.arms,
            angle_deg=self.angle_deg,
            grip=self.grip,
        )

    @property
    def s20(self) -> float:
        return self.conversion.s20


ANCHORS: tuple[Anchor, ...] = (
    Anchor(
        study="Augste et al. 2022",
        ref="Front Sports Act Living 4:902521 (CC BY)",
        group="27 women",
        n=27,
        discipline="sport",
        grade="IRCRA 14.2 ± 2.3 (lead)",
        ircra=14.2,
        protocol="one hand on a 23 mm rung, half crimp, standing on a force plate, 5 s",
        value="dominant hand 70.8 ± 12.7 % of body weight",
        load_pct=70.8,
        arms=1,
        depth_mm=23,
        seconds=5,
        note="Table 3. The other hand: 68.3 %.",
    ),
    Anchor(
        study="Augste et al. 2022",
        ref="Front Sports Act Living 4:902521 (CC BY)",
        group="25 men",
        n=25,
        discipline="sport",
        grade="IRCRA 16.1 ± 2.8 (lead)",
        ircra=16.1,
        protocol="one hand on a 23 mm rung, half crimp, standing on a force plate, 5 s",
        value="dominant hand 85.5 ± 11.2 % of body weight",
        load_pct=85.5,
        arms=1,
        depth_mm=23,
        seconds=5,
        note="Table 3. The other hand: 82.3 %.",
    ),
    Anchor(
        study="Labott et al. 2022",
        ref="Front Sports Act Living 4:838358 (CC BY)",
        group="25 climbers (16 men, 9 women)",
        n=25,
        discipline="mixed",
        grade="IRCRA 17.5 ± 3.9",
        ircra=17.5,
        protocol="one hand (dominant) on a 20 mm bar overhead, crimp, standing on a force"
        " plate, arm extended; time not stated",
        value="464 ± 94 N at 69.7 kg body mass",
        load_pct=100 * 464 / (69.7 * G),
        arms=1,
        depth_mm=20,
        seconds=5,
        note="Tables 1-2; Tindeq peak (the force plate gave 465 N). Counted as a maximum.",
    ),
    Anchor(
        study="Baláš et al. 2024",
        ref="Eur J Appl Physiol, doi:10.1007/s00421-024-05490-7 (CC BY)",
        group="12 climbers (10 men, 2 women)",
        n=12,
        discipline="sport",
        grade="IRCRA 19 ± 4 (lead)",
        ircra=19.0,
        protocol="one hand (dominant) on a 23 mm rung, half crimp, standing, arm overhead, 5 s",
        value="53.8 ± 17.0 kg at 68.8 kg body mass",
        load_pct=100 * 53.8 / 68.8,
        arms=1,
        depth_mm=23,
        seconds=5,
        note="Table 1.",
    ),
    Anchor(
        study="Buraas et al. 2025",
        ref="Eur J Appl Physiol 125:2823, doi:10.1007/s00421-025-05802-5 (CC BY)",
        group="19 men",
        n=19,
        discipline="sport",
        grade="French 7b+ (mean redpoint; range 6b+ to 8c)",
        ircra=_ircra("7b+"),
        protocol="two arms on a 22 mm edge sloping 30°, grip self-selected, at least 5 s",
        value="added 31 ± 13 kg at 75.2 kg body mass",
        load_pct=100 * (75.2 + 31) / 75.2,
        arms=2,
        depth_mm=22,
        angle_deg=30,
        seconds=5,
        note="Tables 1-2. The slope converts through the model's angle curve.",
    ),
    Anchor(
        study="Ferrer-Uris et al. 2023",
        ref="PeerJ 11:e15464, doi:10.7717/peerj.15464 (CC BY)",
        group="25 climbers (22 men, 3 women)",
        n=25,
        discipline="mixed",
        grade="IRCRA 20.1 ± 3.2",
        ircra=20.1,
        protocol="two-arm dead hang, 21 mm edge, crimp, 5 s, load raised in steps of 1 kg",
        value="total load 133.3 ± 14.3 % of body mass",
        load_pct=133.3,
        arms=2,
        depth_mm=21,
        seconds=5,
        note="Tables 1-2. Open hand on the same edge: 132.6 %.",
    ),
    Anchor(
        study="Devise et al. 2023",
        ref="Front Sports Act Living 5:1243354 (CC BY)",
        group="78 climbers (56 men, 22 women)",
        n=78,
        discipline="mixed",
        grade="IRCRA 20.3 ± 4.3 (redpoint)",
        ircra=20.3,
        protocol="one hand at a time, feet on the ground, 12 mm edge, half crimp or open"
        " (self-selected), 6 s, force over 4 s around the peak",
        value="1.25 ± 0.24 x body weight, both hands summed",
        load_pct=125.0 / 2,
        arms=1,
        depth_mm=12,
        seconds=6,
        note="Table 1. Per hand: half the sum.",
    ),
    Anchor(
        study="McKellar et al. 2026",
        ref="Eur J Sport Sci 26, doi:10.1002/ejsc.70146 (CC BY-NC)",
        group="12 climbers (5 women), mostly boulderers",
        n=12,
        discipline="boulder",
        grade="IRCRA 21 ± 1.6 (boulder; lead 17)",
        ircra=21.0,
        protocol="one hand (dominant) on a 20 mm edge, crimp self-selected, elbow 90-120°,"
        " pulled on a force gauge; time not stated",
        value="0.750 ± 0.138 x body mass",
        load_pct=75.0,
        arms=1,
        depth_mm=20,
        seconds=5,
        note="Tables 1 and 3. Bent elbow; counted as a maximum.",
    ),
    Anchor(
        study="McKellar et al. 2026",
        ref="Eur J Sport Sci 26, doi:10.1002/ejsc.70146 (CC BY-NC)",
        group="13 climbers (6 women), mostly boulderers",
        n=13,
        discipline="boulder",
        grade="IRCRA 21 ± 1.1 (boulder; lead 19)",
        ircra=21.0,
        protocol="one hand (dominant) on a 20 mm edge, crimp self-selected, elbow 90-120°,"
        " pulled on a force gauge; time not stated",
        value="0.804 ± 0.101 x body mass",
        load_pct=80.4,
        arms=1,
        depth_mm=20,
        seconds=5,
        note="Tables 1 and 3. Bent elbow; counted as a maximum.",
    ),
    Anchor(
        study="Ozimek et al. 2017",
        ref="PLoS One 12:e0182026 (CC BY)",
        group="14 men, advanced",
        n=14,
        discipline="sport",
        grade="French 7c+ to 8a (redpoint range)",
        ircra=_mid("7c+", "8a"),
        protocol="two arms on a 25 mm ledge, four fingers, straight arms, 3 s, weight on a"
        " hip belt",
        value="1.58 ± 0.26 kg per kg body mass (total load)",
        load_pct=158.0,
        arms=2,
        depth_mm=25,
        seconds=3,
        note="Tables 1-2. Grade: the middle of the range.",
    ),
    Anchor(
        study="Maciejczyk et al. 2022",
        ref="Front Physiol 12:787902 (CC BY)",
        group="13 men",
        n=13,
        discipline="sport",
        grade="IRCRA 23.7 ± 3.9 (redpoint; boulder 23.6)",
        ircra=23.69,
        protocol="one hand (preferred) on a 23 mm hold, open hand, standing, arm overhead;"
        " time not stated",
        value="8.57 ± 1.24 N per kg body mass",
        load_pct=100 * 8.57 / G,
        arms=1,
        depth_mm=23,
        seconds=5,
        grip="open",
        note="Tables 1-2. Counted as a maximum.",
    ),
    Anchor(
        study="Ozimek et al. 2017",
        ref="PLoS One 12:e0182026 (CC BY)",
        group="6 men, elite",
        n=6,
        discipline="sport",
        grade="French 8b to 8c (redpoint range)",
        ircra=_mid("8b", "8c"),
        protocol="two arms on a 25 mm ledge, four fingers, straight arms, 3 s, weight on a"
        " hip belt",
        value="1.93 ± 0.20 kg per kg body mass (total load)",
        load_pct=193.0,
        arms=2,
        depth_mm=25,
        seconds=3,
        note="Tables 1-2. Grade: the middle of the range.",
    ),
)


@dataclass(frozen=True)
class Line:
    """S20 = intercept + slope x IRCRA, fitted to the anchors."""

    intercept: float
    slope: float
    n: int
    residual_sd: float
    """Of S20, % of body weight (n - 2 degrees of freedom)."""
    low: float
    """The lowest anchor's IRCRA grade."""
    high: float
    """The highest anchor's IRCRA grade."""

    def s20(self, ircra: float) -> float:
        return self.intercept + self.slope * ircra

    def ircra(self, s20: float) -> float:
        return (s20 - self.intercept) / self.slope


def fit(anchors: tuple[Anchor, ...] = ANCHORS) -> Line:
    """Least squares of S20 on IRCRA, each anchor counted once."""
    xs = [a.ircra for a in anchors]
    ys = [a.s20 for a in anchors]
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx
    intercept = my - slope * mx
    residuals = [y - (intercept + slope * x) for x, y in zip(xs, ys, strict=True)]
    sd = math.sqrt(sum(r * r for r in residuals) / (n - 2))
    return Line(intercept, slope, n, sd, min(xs), max(xs))


@cache
def line() -> Line:
    """The fit thresy uses (all :data:`ANCHORS`)."""
    return fit()


@dataclass(frozen=True)
class Estimate:
    """A grade estimated from strength."""

    ircra: float
    """On the fitted line (extrapolated outside the anchors)."""
    band: str
    """``below`` the lowest anchor, ``within`` or ``above`` the highest."""
    s20: float
    """The S20 it was estimated from, % of body weight."""

    def label(self, scale: str) -> str:
        """The grade in ``scale``; ``< lowest`` below the anchors, ``> top`` above them."""
        if self.band == "below":
            return f"< {label(line().low, scale)}"
        if self.band == "above":
            return f"> {label(line().high, scale)}"
        return label(self.ircra, scale)

    def as_dict(self, scale: str) -> dict[str, float | str]:
        return {
            "ircra": round(self.ircra, 1),
            "label": self.label(scale),
            "band": self.band,
            "s20_pct": round(self.s20, 1),
        }


def grade_for_s20(s20: float) -> Estimate:
    """The grade a typical climber with ``s20`` (% of body weight) climbs, by the fit."""
    fitted = line()
    ircra = fitted.ircra(s20)
    if ircra < fitted.low:
        band = "below"
    elif ircra > fitted.high:
        band = "above"
    else:
        band = "within"
    return Estimate(ircra, band, s20)


def s20_for_grade(ircra: float) -> float:
    """The S20 of a typical climber at ``ircra`` (% of body weight), by the fit."""
    return line().s20(ircra)


def required_s20(load_factor: float) -> float:
    """The S20 needed to hang a grip at body weight for 10 s with about 3 s in reserve."""
    if load_factor <= 0:
        raise GradeError("the load factor must be above 0")
    return 100.0 * model.MARGIN / load_factor


def grip_grade(load_factor: float) -> Estimate:
    """The grade of a grip with ``load_factor`` (see the module docstring)."""
    return grade_for_s20(required_s20(load_factor))


__all__ = [
    "ANCHORS",
    "POSITIONS",
    "SCALES",
    "SCALE_NAMES",
    "Anchor",
    "Estimate",
    "Grade",
    "GradeError",
    "Line",
    "check_scale",
    "detect_scale",
    "fit",
    "grade_for_s20",
    "grip_grade",
    "ircra_rows",
    "label",
    "line",
    "parse",
    "required_s20",
    "s20_for_grade",
]
