"""Finger strength over time, from the logged hangs: the S20 of every test and the athlete's own
load factor of each grip.

Nothing derived is stored (migration 0013): this module computes it from the raw rows of
``hangboard_sets`` (:class:`Hang`) and the model, every time, so that a change of the model
applies to the whole history.

**Tests.** A row with protocol ``test`` on one of its board's test grips (the holds of a
``[[tests]]`` entry of the board file, four fingers, half crimp or open hand, with the test's
hands) is a **reference test**: :func:`test_result` converts it to S20 with
:func:`thresy.hangboard.strength.board_test`, the same conversion as ``coach hangboard board``.
:func:`tests` lists them by date. On a day with several, the highest counts for the day
(:func:`best_by_day`): a maximal test can fall short of the athlete's strength, hardly exceed
it. :func:`s20_on` is the S20 in force on a day: that of the newest test day on or before it, at
most :data:`~thresy.hangboard.rules.S20_MAX_AGE_DAYS` old.

**Calibration** (:func:`calibrate`). The model's load factors are priors. A test on any other
grip (``coach hangboard test --grip KEY``) and every ``max`` effort (a hang that failed or left
nothing in reserve) that is not a repeater is an **observation** of the grip: the load held for
``hang_s`` converts to the 10 s load with Rohmert's curve
(:func:`thresy.hangboard.model.duration_factor`), and divided by the S20 of the nearest
reference test within :data:`~thresy.hangboard.rules.S20_MAX_AGE_DAYS` it is the athlete's
factor on that grip. Repeaters measure endurance, not the 10 s maximum, and ``reserve`` and
``easy`` sets say only that the load was below the maximum, so none of them calibrates. The
personal factor shrinks the observations towards the prior, which counts as
:data:`~thresy.hangboard.rules.PRIOR_WEIGHT` observations::

    personal = (PRIOR_WEIGHT x prior + sum of observed factors) / (PRIOR_WEIGHT + n)

:func:`overrides` turns the calibration of one board into the ``overrides`` that
:func:`thresy.hangboard.model.load` takes (by grip key), so the plan and ``coach analysis
finger-strength`` use the athlete's own factor where there is one.

Standard library only; no database (the readers are in :mod:`thresy.hangboard.store`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from thresy.hangboard import catalogue, model, rules, strength

TEST_GRIP_TYPES = ("half-crimp", "open")
"""Grip types of a reference test: S20 is a half-crimp value, and open hand hangs the same."""
PROTOCOLS = ("test", "max-hang", "repeater", "other")
EFFORTS = ("test", "max", "reserve", "easy")
CALIBRATING_EFFORTS = ("test", "max")


@dataclass(frozen=True)
class Hang:
    """One row of ``hangboard_sets``: a group of identical hangs (a test: one hang)."""

    id: int
    date: date
    board: str
    grip: str
    hands: int
    protocol: str
    sets: int
    reps: int
    hang_s: float
    added_kg: float
    body_weight_kg: float
    effort: str
    rest_s: float | None = None
    set_rest_s: float | None = None
    failed_rep: int | None = None
    manual_id: int | None = None
    activity_id: int | None = None
    planned_id: int | None = None
    note: str | None = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> Hang:
        def num(name: str) -> float | None:
            value = row.get(name)
            return None if value is None else float(value)

        return cls(
            id=int(row["id"]),
            date=row["date"],
            board=row["board"],
            grip=row["grip"],
            hands=int(row["hands"]),
            protocol=row["protocol"],
            sets=int(row["sets"]),
            reps=int(row["reps"]),
            hang_s=float(row["hang_s"]),
            added_kg=float(row["added_kg"]),
            body_weight_kg=float(row["body_weight_kg"]),
            effort=row["effort"],
            rest_s=num("rest_s"),
            set_rest_s=num("set_rest_s"),
            failed_rep=row.get("failed_rep"),
            manual_id=row.get("manual_id"),
            activity_id=row.get("activity_id"),
            planned_id=row.get("planned_id"),
            note=row.get("note"),
        )

    @property
    def load_pct(self) -> float:
        """Total load on the hand(s) as % of body weight: body weight + added."""
        return 100.0 * (self.body_weight_kg + self.added_kg) / self.body_weight_kg

    @property
    def hangs(self) -> int:
        return self.sets * self.reps

    @property
    def tut_s(self) -> float:
        """Time under tension: every hang's seconds."""
        return self.sets * self.reps * self.hang_s

    @property
    def session(self) -> tuple[str, int]:
        """The session the row belongs to: ``("manual", id)`` or ``("activity", id)``."""
        if self.manual_id is not None:
            return ("manual", self.manual_id)
        return ("activity", int(self.activity_id or 0))


# Boards and grips ----------------------------------------------------------------------------


def board_or_none(key: str) -> catalogue.Board | None:
    """A catalogue board, or None for a key the catalogue no longer has."""
    try:
        return catalogue.board(key)
    except (KeyError, catalogue.BoardError):
        return None


def grip_map(board: catalogue.Board) -> dict[str, catalogue.Grip]:
    return {g.key: g for g in catalogue.grips(board)}


def test_grips(board: catalogue.Board) -> dict[tuple[str, int], catalogue.BoardTest]:
    """``(grip key, hands)`` -> the board test whose holds, fingers and hands it is."""
    found: dict[tuple[str, int], catalogue.BoardTest] = {}
    for t in board.tests:
        stem = board.hold(t.holds[0]).stem
        for grip in TEST_GRIP_TYPES:
            found[(f"{stem}:4F:{grip}", t.hands)] = t
    return found


def test_grip(board: catalogue.Board, test_id: str) -> catalogue.Grip:
    """The half-crimp grip of a board test (``two-arm-little-edges`` ->
    ``little-edge:4F:half-crimp``)."""
    t = board.test(test_id)
    key = f"{board.hold(t.holds[0]).stem}:4F:half-crimp"
    return grip_map(board)[key]


def prior_factor(board: catalogue.Board, grip: catalogue.Grip, hands: int) -> float:
    """The model's load factor of ``grip`` hung with ``hands`` (a one-arm hang on a two-hand
    grip takes the one-arm share)."""
    factor = model.load_factor(grip)
    if hands == 1 and grip.hands == 2:
        factor *= model.ONE_ARM_SHARE
    return factor


# Tests ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class TestResult:
    """A reference test converted to S20."""

    __test__ = False  # not a pytest test class

    hang: Hang
    test_id: str
    conversion: strength.Conversion

    @property
    def s20(self) -> float:
        return self.conversion.s20

    @property
    def date(self) -> date:
        return self.hang.date


def test_result(hang: Hang) -> TestResult | None:
    """The S20 of a reference test, or None (not a test, not on a test grip of its board, or
    outside what the conversion covers)."""
    if hang.protocol != "test":
        return None
    board = board_or_none(hang.board)
    if board is None:
        return None
    found = test_grips(board).get((hang.grip, hang.hands))
    if found is None:
        return None
    try:
        conversion = strength.board_test(
            board,
            found.id,
            seconds=hang.hang_s,
            body_kg=hang.body_weight_kg,
            added_kg=max(hang.added_kg, 0.0),
            assist_kg=max(-hang.added_kg, 0.0),
        )
    except strength.StrengthError:
        return None
    return TestResult(hang, found.id, conversion)


def tests(hangs: Iterable[Hang]) -> list[TestResult]:
    """Every reference test, oldest first (same day: by id)."""
    found = [r for h in hangs if (r := test_result(h)) is not None]
    return sorted(found, key=lambda r: (r.date, r.hang.id))


def best_by_day(results: Sequence[TestResult]) -> list[TestResult]:
    """One test per day, the highest S20, oldest day first."""
    best: dict[date, TestResult] = {}
    for r in results:
        if r.date not in best or r.s20 > best[r.date].s20:
            best[r.date] = r
    return [best[d] for d in sorted(best)]


def s20_on(
    day: date, results: Sequence[TestResult], max_age_days: float = rules.S20_MAX_AGE_DAYS
) -> TestResult | None:
    """The test in force on ``day``: the best of the newest test day on or before it, at most
    ``max_age_days`` old; None without one."""
    earlier = [r for r in best_by_day(results) if r.date <= day]
    if not earlier or (day - earlier[-1].date).days > max_age_days:
        return None
    return earlier[-1]


def s20_near(
    day: date, results: Sequence[TestResult], max_days: float = rules.S20_MAX_AGE_DAYS
) -> TestResult | None:
    """The test day nearest to ``day`` within ``max_days`` (the earlier of two equally far),
    for calibrating an effort of that day."""
    days = best_by_day(results)
    near = [r for r in days if abs((r.date - day).days) <= max_days]
    if not near:
        return None
    return min(near, key=lambda r: (abs((r.date - day).days), r.date > day))


# Calibration ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Observation:
    """One effort that says how much of S20 the athlete holds on a grip."""

    hang: Hang
    test: TestResult
    """The reference test it is measured against."""
    capacity10_pct: float
    """The effort's load converted to a 10 s hang, % of body weight."""

    @property
    def factor(self) -> float:
        return self.capacity10_pct / self.test.s20


@dataclass
class Calibration:
    """The athlete's own load factor of one grip on one board."""

    board: str
    grip: str
    hands: int
    prior: float
    observations: list[Observation] = field(default_factory=list)
    without_test: int = 0
    """Efforts that could not be calibrated: no reference test within the window."""

    @property
    def n(self) -> int:
        return len(self.observations)

    @property
    def observed(self) -> float | None:
        """The mean observed factor, or None."""
        if not self.observations:
            return None
        return sum(o.factor for o in self.observations) / self.n

    @property
    def personal(self) -> float:
        """The prior shrunk towards the observations (module docstring)."""
        total = rules.PRIOR_WEIGHT * self.prior + sum(o.factor for o in self.observations)
        return total / (rules.PRIOR_WEIGHT + self.n)

    def as_dict(self) -> dict[str, Any]:
        observed = self.observed
        return {
            "board": self.board,
            "grip": self.grip,
            "hands": self.hands,
            "prior": round(self.prior, 3),
            "personal": round(self.personal, 3),
            "efforts": self.n,
            "observed": None if observed is None else round(observed, 3),
            "without_test": self.without_test,
            "last": max((o.hang.date for o in self.observations), default=None),
        }


def personal_factor(prior: float, observed: Sequence[float]) -> float:
    """The shrunk factor from a prior and observed factors (module docstring)."""
    return (rules.PRIOR_WEIGHT * prior + sum(observed)) / (rules.PRIOR_WEIGHT + len(observed))


def calibrating(hang: Hang) -> bool:
    """Whether a row is an effort that calibrates its grip (module docstring)."""
    return (
        hang.effort in CALIBRATING_EFFORTS
        and hang.protocol != "repeater"
        and test_result(hang) is None
        and 1 <= hang.hang_s <= 120
    )


def calibrate(
    hangs: Iterable[Hang], results: Sequence[TestResult] | None = None
) -> dict[tuple[str, str, int], Calibration]:
    """``(board, grip, hands)`` -> :class:`Calibration` for every grip with a calibrating
    effort. ``results`` are the reference tests (default: those among ``hangs``)."""
    hangs = list(hangs)
    if results is None:
        results = tests(hangs)
    found: dict[tuple[str, str, int], Calibration] = {}
    for h in sorted(hangs, key=lambda h: (h.date, h.id)):
        if not calibrating(h):
            continue
        board = board_or_none(h.board)
        grip = grip_map(board).get(h.grip) if board else None
        if board is None or grip is None:
            continue
        key = (h.board, h.grip, h.hands)
        if key not in found:
            found[key] = Calibration(h.board, h.grip, h.hands, prior_factor(board, grip, h.hands))
        reference = s20_near(h.date, results)
        if reference is None:
            found[key].without_test += 1
            continue
        capacity10 = h.load_pct * model.duration_factor(h.hang_s)
        found[key].observations.append(Observation(h, reference, capacity10))
    return found


def overrides(
    calibrations: Mapping[tuple[str, str, int], Calibration], board: str
) -> dict[str, float]:
    """The personal factors of ``board``'s grips as :func:`thresy.hangboard.model.load`
    overrides (by grip key), for grips hung with their own hands and calibrated by at least one
    effort."""
    b = board_or_none(board)
    if b is None:
        return {}
    grips = grip_map(b)
    out: dict[str, float] = {}
    for (key_board, key, hands), c in calibrations.items():
        if key_board != board or key not in grips or grips[key].hands != hands or not c.n:
            continue
        if 0 < c.personal <= 3:
            out[key] = c.personal
    return out


def change(results: Sequence[TestResult], index: int) -> dict[str, Any]:
    """The change of test ``index`` against the previous test and the first, in points of
    S20 (% of body weight)."""
    current = results[index]
    out: dict[str, Any] = {"previous": None, "first": None}
    if index > 0:
        prev = results[index - 1]
        out["previous"] = {
            "date": prev.date,
            "s20_pct": round(prev.s20, 1),
            "change_pct": round(current.s20 - prev.s20, 1),
        }
        first = results[0]
        out["first"] = {
            "date": first.date,
            "s20_pct": round(first.s20, 1),
            "change_pct": round(current.s20 - first.s20, 1),
        }
    return out


def due(results: Sequence[TestResult], today: date) -> dict[str, Any]:
    """Days since the last test, and whether a retest is due."""
    if not results:
        return {"last_test": None, "days_since": None, "due": True, "due_on": None}
    last = max(r.date for r in results)
    due_on = last + timedelta(days=int(rules.S20_MAX_AGE_DAYS))
    return {
        "last_test": last,
        "days_since": (today - last).days,
        "due": today > due_on,
        "due_on": due_on,
    }


__all__ = [
    "Calibration",
    "Hang",
    "Observation",
    "TestResult",
    "best_by_day",
    "calibrate",
    "calibrating",
    "change",
    "due",
    "overrides",
    "personal_factor",
    "prior_factor",
    "s20_near",
    "s20_on",
    "test_grip",
    "test_grips",
    "test_result",
    "tests",
]
