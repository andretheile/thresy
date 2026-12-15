"""The board catalogue: hangboards as TOML package data, validated and expanded into grips.

Each board is one file ``thresy/hangboard/boards/<key>.toml`` (the format is in
docs/hangboard.md). :func:`keys` lists them, :func:`board` loads one, :func:`boards` all;
:func:`load_board` and :func:`parse_board` read a file or text from elsewhere (tests, a board
not yet shipped). Loading validates: a file that breaks a rule is refused with every problem
listed (:class:`BoardError`), so the model never sees an implausible hold.

A **grip** is a hold (or a mirrored pair of holds, one per hand) x a finger set x a grip type.
:func:`grips` expands only what a hold allows (:func:`finger_sets`, :func:`grip_types`); monos
and full crimp are expanded but flagged ``not-prescribed``. A pair's grips are named after the
pair (``big-edge`` for ``big-edge-l`` and ``big-edge-r``), so a grip key reads
``big-edge:4F:half-crimp``.

Standard library only; no database.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

from thresy.hangboard.model import ANGLE_MAX_DEG, DEPTH_MIN_MM

FORMAT = 1
HOLD_TYPES = ("edge", "sloper", "pocket", "jug")
SIDES = ("left", "right", "centre")
HANDS = ("pair", "both", "one")
"""``pair``: one hand on each hold of a mirrored pair; ``both``: both hands on this one hold;
``one``: one hand only (a one-arm hang)."""
FINGER_SETS = ("4F", "3F", "2F-IM", "2F-MR", "mono")
FINGER_COUNT = {"4F": 4, "3F": 3, "2F-IM": 2, "2F-MR": 2, "mono": 1}
FINGER_WORDS = {
    "4F": "four fingers",
    "3F": "index, middle and ring finger",
    "2F-IM": "index and middle finger",
    "2F-MR": "middle and ring finger",
    "mono": "one finger",
}
GRIP_TYPES = ("open", "half-crimp", "full-crimp")
TEST_STYLES = ("lopez", "torr")
FLAGS = ("not-prescribed", "unsafe", "one-arm", "uneven", "open-question", "extrapolated")
"""Grip flags: monos and full crimp are ``not-prescribed``, full crimp also ``unsafe``; a
one-hand hold is ``one-arm``; a pair of holds of different depth ``uneven``; a hold named in an
open question ``open-question``; a slope steeper than the data ``extrapolated`` (set by the
model)."""

# Expansion rules (a hold may list its own finger_sets / grip_types instead)
FINGER_SETS_BY_COUNT = {
    4: ("4F", "3F"),
    3: ("3F", "2F-IM", "2F-MR"),
    2: ("2F-IM", "2F-MR"),
    1: ("mono",),
}
"""Edges and pockets take their full finger count and the usual smaller sets: a four-finger
edge also 3F, a 3-finger pocket also both 2F pairs. Two fingers and monos on an edge are left
to the pockets."""
FULL_HAND_TYPES = ("sloper", "jug")
"""Slopers and jugs are held with every finger they take, no fewer."""
POCKET_HALF_CRIMP_MAX_MM = 25.0
"""A half crimp needs an edge the fingertips can stand on: pockets up to this depth take it,
deeper ones (the fingers go in past the first joint) only the open hand."""
GRIP_TYPES_BY_TYPE = {
    "edge": ("open", "half-crimp", "full-crimp"),
    "pocket": ("open", "half-crimp"),
    "sloper": ("open",),
    "jug": ("open",),
}

# Plausibility (validation)
DEPTH_MAX_MM = 80.0
WIDTH_MM = (10.0, 300.0)
WIDTH_PER_FINGER_MM = 10.0
BOTH_HANDS_MIN_WIDTH_MM = 150.0
PAIR_WIDTH_TOLERANCE_MM = 6.0
"""Widths are traced to about +-3 mm, so mirrored holds may differ by up to 6 mm."""

_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
BOARDS_PACKAGE = "thresy.hangboard"
BOARDS_DIR = "boards"


class BoardError(ValueError):
    """A board file that cannot be used; the message lists every problem."""


@dataclass(frozen=True)
class Source:
    key: str
    title: str
    url: str


@dataclass(frozen=True)
class Hold:
    id: str
    label: str
    row: int
    position: int
    side: str
    type: str
    fingers: int
    """The most fingers the hold takes."""
    hands: str
    width_mm: float | None = None
    depth_mm: float | None = None
    """The depth the model uses (none for a sloper: it uses its angle)."""
    depth_range_mm: tuple[float, float] | None = None
    measured_mm: tuple[tuple[str, float], ...] = ()
    """What each source measured: (source key, mm)."""
    back_depth_mm: float | None = None
    back_depth_range_mm: tuple[float, float] | None = None
    angle_deg: float | None = None
    angle_range_deg: tuple[float, float] | None = None
    pair: str | None = None
    asymmetric: bool = False
    finger_sets: tuple[str, ...] | None = None
    grip_types: tuple[str, ...] | None = None
    notes: str = ""
    sources: tuple[str, ...] = ()

    @property
    def stem(self) -> str:
        """The pair's name (``big-edge`` for ``big-edge-l``), else the id."""
        return self.id[:-2] if self.pair is not None else self.id


@dataclass(frozen=True)
class OpenQuestion:
    id: str
    holds: tuple[str, ...]
    text: str


@dataclass(frozen=True)
class BoardTest:
    """Where a finger-strength test is done on the board."""

    id: str
    holds: tuple[str, ...]
    hands: int
    style: str
    """``lopez`` (two arms, added weight or assistance, 5 or 10 s) or ``torr`` (one arm, 5 s)."""
    use: str


@dataclass(frozen=True)
class Grip:
    key: str
    """``<name>:<finger set>:<grip type>``, e.g. ``big-edge:4F:half-crimp``."""
    name: str
    """The pair's stem or the hold's id."""
    label: str
    holds: tuple[Hold, ...]
    hands: int
    """2 (a pair, or both hands on one wide hold) or 1 (a one-arm hang)."""
    fingers: str
    grip: str
    flags: tuple[str, ...]

    @property
    def prescribed(self) -> bool:
        return "not-prescribed" not in self.flags

    @property
    def use(self) -> str:
        """How the hands go on: ``pair``, ``both`` (one wide hold) or ``one``."""
        return self.holds[0].hands


@dataclass(frozen=True)
class Board:
    key: str
    name: str
    maker: str
    size_mm: tuple[float, float, float]
    level: str
    level_grade: str | None
    level_scale: str | None
    sources: tuple[Source, ...]
    sources_board: tuple[str, ...]
    holds: tuple[Hold, ...]
    open_questions: tuple[OpenQuestion, ...]
    tests: tuple[BoardTest, ...]

    def hold(self, hold_id: str) -> Hold:
        for h in self.holds:
            if h.id == hold_id:
                return h
        raise KeyError(hold_id)

    def source(self, key: str) -> Source:
        for s in self.sources:
            if s.key == key:
                return s
        raise KeyError(key)

    def test(self, test_id: str) -> BoardTest:
        for t in self.tests:
            if t.id == test_id:
                return t
        raise KeyError(test_id)


# Reading --------------------------------------------------------------------------------------

_BOARD_FIELDS = {
    "format",
    "key",
    "name",
    "maker",
    "size_mm",
    "level",
    "level_grade",
    "level_scale",
    "sources_board",
    "sources",
    "open_questions",
    "holds",
    "tests",
}
_HOLD_FIELDS = {
    "id",
    "label",
    "row",
    "position",
    "side",
    "type",
    "fingers",
    "hands",
    "width_mm",
    "depth_mm",
    "depth_range_mm",
    "measured_mm",
    "back_depth_mm",
    "back_depth_range_mm",
    "angle_deg",
    "angle_range_deg",
    "pair",
    "asymmetric",
    "finger_sets",
    "grip_types",
    "notes",
    "sources",
}
_REQUIRED_HOLD = ("id", "label", "row", "position", "side", "type", "fingers", "hands")


def _num(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _range(value: Any) -> tuple[float, float] | None:
    if value is None:
        return None
    if (
        isinstance(value, list)
        and len(value) == 2
        and all(_num(v) for v in value)
        and value[0] < value[1]
    ):
        return (float(value[0]), float(value[1]))
    raise TypeError("a range is two numbers, the smaller first")


def _hold(raw: Mapping[str, Any], where: str, problems: list[str]) -> Hold | None:
    unknown = set(raw) - _HOLD_FIELDS
    if unknown:
        problems.append(f"{where}: unknown fields {sorted(unknown)}")
    missing = [k for k in _REQUIRED_HOLD if k not in raw]
    if missing:
        problems.append(f"{where}: missing {missing}")
        return None
    try:
        measured = raw.get("measured_mm", {})
        if not isinstance(measured, dict) or not all(_num(v) for v in measured.values()):
            raise TypeError("measured_mm maps source keys to millimetres")

        def opt(name: str) -> float | None:
            value = raw.get(name)
            if value is not None and not _num(value):
                raise TypeError(f"{name} must be a number")
            return None if value is None else float(value)

        def words(name: str) -> tuple[str, ...] | None:
            value = raw.get(name)
            if value is None:
                return None
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise TypeError(f"{name} must be a list of words")
            return tuple(value)

        for name in ("id", "label", "side", "type", "hands"):
            if not isinstance(raw[name], str):
                raise TypeError(f"{name} must be text")
        for name in ("row", "position", "fingers"):
            if not isinstance(raw[name], int) or isinstance(raw[name], bool):
                raise TypeError(f"{name} must be a whole number")
        return Hold(
            id=raw["id"],
            label=raw["label"],
            row=raw["row"],
            position=raw["position"],
            side=raw["side"],
            type=raw["type"],
            fingers=raw["fingers"],
            hands=raw["hands"],
            width_mm=opt("width_mm"),
            depth_mm=opt("depth_mm"),
            depth_range_mm=_range(raw.get("depth_range_mm")),
            measured_mm=tuple((k, float(v)) for k, v in measured.items()),
            back_depth_mm=opt("back_depth_mm"),
            back_depth_range_mm=_range(raw.get("back_depth_range_mm")),
            angle_deg=opt("angle_deg"),
            angle_range_deg=_range(raw.get("angle_range_deg")),
            pair=raw.get("pair"),
            asymmetric=bool(raw.get("asymmetric", False)),
            finger_sets=words("finger_sets"),
            grip_types=words("grip_types"),
            notes=str(raw.get("notes", "")),
            sources=tuple(raw.get("sources", ())),
        )
    except (TypeError, ValueError) as exc:
        problems.append(f"{where}: {exc}")
        return None


def _check_hold(h: Hold, sources: set[str], problems: list[str]) -> None:
    where = f"hold {h.id}"
    if not _ID.match(h.id):
        problems.append(f"{where}: ids are lower-case words joined by hyphens")
    if h.type not in HOLD_TYPES:
        problems.append(f"{where}: type must be one of {', '.join(HOLD_TYPES)}")
    if h.side not in SIDES:
        problems.append(f"{where}: side must be one of {', '.join(SIDES)}")
    if h.hands not in HANDS:
        problems.append(f"{where}: hands must be one of {', '.join(HANDS)}")
    if h.row < 1 or h.position < 1:
        problems.append(f"{where}: row and position count from 1")
    if h.fingers not in FINGER_SETS_BY_COUNT:
        problems.append(f"{where}: fingers must be 1 to 4")
    # depth
    if h.type == "sloper":
        if h.angle_deg is None or h.angle_deg <= 0:
            problems.append(f"{where}: a sloper needs angle_deg above 0")
    elif h.depth_mm is None:
        problems.append(f"{where}: a {h.type} needs depth_mm")
    if h.depth_mm is not None and not DEPTH_MIN_MM <= h.depth_mm <= DEPTH_MAX_MM:
        problems.append(
            f"{where}: depth {h.depth_mm:g} mm is implausible"
            f" ({DEPTH_MIN_MM:g}-{DEPTH_MAX_MM:g} mm)"
        )
    if h.angle_deg is not None and not 0 <= h.angle_deg <= ANGLE_MAX_DEG:
        problems.append(f"{where}: angle {h.angle_deg:g}° is outside 0-{ANGLE_MAX_DEG:g}°")
    if h.type == "jug" and h.angle_deg:
        problems.append(f"{where}: a jug has no angle")
    values = [v for _, v in h.measured_mm]
    if values and h.depth_mm is None:
        problems.append(f"{where}: measured_mm without depth_mm")
    if values and len(set(values)) > 1:
        if h.depth_range_mm != (min(values), max(values)):
            problems.append(
                f"{where}: depth_range_mm must be [{min(values):g}, {max(values):g}]"
                " (the spread of measured_mm)"
            )
    elif values and h.depth_range_mm is not None:
        problems.append(f"{where}: depth_range_mm given but the sources agree")
    for name, value, rng in (
        ("depth", h.depth_mm, h.depth_range_mm),
        ("back depth", h.back_depth_mm, h.back_depth_range_mm),
        ("angle", h.angle_deg, h.angle_range_deg),
    ):
        if rng is not None and (value is None or not rng[0] <= value <= rng[1]):
            problems.append(f"{where}: the {name} used lies outside its range")
    if h.back_depth_mm is not None and (h.depth_mm is None or h.back_depth_mm < h.depth_mm):
        problems.append(f"{where}: back_depth_mm must be at least depth_mm")
    for key, _ in h.measured_mm:
        if key not in sources:
            problems.append(f"{where}: measured_mm names unknown source {key!r}")
    # width
    if h.width_mm is not None:
        if not WIDTH_MM[0] <= h.width_mm <= WIDTH_MM[1]:
            problems.append(f"{where}: width {h.width_mm:g} mm is implausible")
        elif h.width_mm < h.fingers * WIDTH_PER_FINGER_MM:
            problems.append(f"{where}: {h.width_mm:g} mm is too narrow for {h.fingers} fingers")
    if h.hands == "both" and (h.width_mm is None or h.width_mm < BOTH_HANDS_MIN_WIDTH_MM):
        problems.append(f"{where}: both hands need at least {BOTH_HANDS_MIN_WIDTH_MM:g} mm")
    # sides and pairs
    if (h.hands == "pair") != (h.pair is not None):
        problems.append(f"{where}: hands = 'pair' and a pair go together")
    if h.side == "centre" and h.pair is not None:
        problems.append(f"{where}: a centre hold has no pair")
    if h.asymmetric and h.pair is None:
        problems.append(f"{where}: only a pair can be asymmetric")
    # expansion overrides
    if h.finger_sets is not None:
        bad = [f for f in h.finger_sets if f not in FINGER_SETS]
        if bad or not h.finger_sets:
            problems.append(f"{where}: finger_sets must be among {', '.join(FINGER_SETS)}")
        elif any(FINGER_COUNT[f] > h.fingers for f in h.finger_sets):
            problems.append(f"{where}: a finger set needs more fingers than the hold takes")
    if h.grip_types is not None:
        allowed = GRIP_TYPES_BY_TYPE.get(h.type, ())
        if not h.grip_types or any(g not in allowed for g in h.grip_types):
            problems.append(f"{where}: grip_types for a {h.type} must be among {allowed}")
    # sources
    if not h.sources:
        problems.append(f"{where}: no sources")
    for key in h.sources:
        if key not in sources:
            problems.append(f"{where}: unknown source {key!r}")


def _check_pairs(holds: Mapping[str, Hold], problems: list[str]) -> None:
    for h in holds.values():
        if h.pair is None:
            continue
        where = f"hold {h.id}"
        other = holds.get(h.pair)
        if other is None:
            problems.append(f"{where}: its pair {h.pair!r} does not exist")
            continue
        if other.pair != h.id or other.id == h.id:
            problems.append(f"{where}: {other.id} does not name it back as its pair")
            continue
        if {h.side, other.side} != {"left", "right"}:
            problems.append(f"{where}: a pair is one left and one right hold")
            continue
        left, right = (h, other) if h.side == "left" else (other, h)
        if not (left.id.endswith("-l") and right.id.endswith("-r") and left.stem == right.stem):
            problems.append(f"{where}: a pair is named STEM-l (left) and STEM-r (right)")
        for name in ("row", "position", "type", "fingers", "angle_deg", "asymmetric"):
            if getattr(h, name) != getattr(other, name):
                problems.append(f"{where}: its pair differs in {name}")
        if (h.width_mm is None) != (other.width_mm is None) or (
            h.width_mm is not None
            and other.width_mm is not None
            and abs(h.width_mm - other.width_mm) > PAIR_WIDTH_TOLERANCE_MM
        ):
            problems.append(f"{where}: its pair differs in width")
        if h.depth_mm != other.depth_mm and not h.asymmetric:
            problems.append(f"{where}: its pair differs in depth (mark both asymmetric if so)")
        if h.asymmetric and h.depth_mm == other.depth_mm:
            problems.append(f"{where}: marked asymmetric but its pair has the same depth")


def parse_board(text: str, key: str) -> Board:
    """Read and validate a board's TOML text; ``key`` is the file's name without ``.toml``."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise BoardError(f"board {key}: not valid TOML: {exc}") from exc
    problems: list[str] = []
    unknown = set(raw) - _BOARD_FIELDS
    if unknown:
        problems.append(f"unknown fields {sorted(unknown)}")
    if raw.get("format") != FORMAT:
        problems.append(f"format must be {FORMAT}")
    if raw.get("key") != key:
        problems.append(f"key must be {key!r}, the file's name")
    for name in ("name", "maker", "level"):
        if not isinstance(raw.get(name), str) or not raw[name]:
            problems.append(f"{name} is required text")
    size = raw.get("size_mm")
    if not (isinstance(size, list) and len(size) == 3 and all(_num(v) and v > 0 for v in size)):
        problems.append("size_mm is [width, height, depth] in mm")
        size = [0, 0, 0]
    sources: list[Source] = []
    for skey, value in (raw.get("sources") or {}).items():
        if not isinstance(value, dict) or not {"title", "url"} <= set(value):
            problems.append(f"source {skey}: needs title and url")
            continue
        sources.append(Source(skey, str(value["title"]), str(value["url"])))
    source_keys = {s.key for s in sources}
    for skey in raw.get("sources_board", []):
        if skey not in source_keys:
            problems.append(f"sources_board: unknown source {skey!r}")

    holds: dict[str, Hold] = {}
    for i, entry in enumerate(raw.get("holds") or []):
        where = f"hold {entry.get('id', f'#{i + 1}')}" if isinstance(entry, dict) else f"#{i}"
        hold = _hold(entry, where, problems) if isinstance(entry, dict) else None
        if hold is None:
            continue
        if hold.id in holds:
            problems.append(f"hold {hold.id}: id used twice")
            continue
        holds[hold.id] = hold
        _check_hold(hold, source_keys, problems)
    if not holds:
        problems.append("a board needs holds")
    _check_pairs(holds, problems)
    places = {}
    for h in holds.values():
        place = (h.row, h.position, h.side)
        if place in places:
            problems.append(f"hold {h.id}: same row, position and side as {places[place]}")
        places[place] = h.id

    questions = []
    for q in raw.get("open_questions") or []:
        ids = tuple(q.get("holds", ()))
        for hid in ids:
            if hid not in holds:
                problems.append(f"open question {q.get('id')}: unknown hold {hid!r}")
        questions.append(OpenQuestion(str(q.get("id")), ids, " ".join(str(q["text"]).split())))

    tests = []
    for t in raw.get("tests") or []:
        tid = str(t.get("id"))
        ids = tuple(t.get("holds", ()))
        hands = t.get("hands")
        style = t.get("style")
        if style not in TEST_STYLES:
            problems.append(f"test {tid}: style must be one of {', '.join(TEST_STYLES)}")
        found = [holds[i] for i in ids if i in holds]
        if len(found) != len(ids) or not ids:
            problems.append(f"test {tid}: unknown holds {list(ids)}")
        elif any(h.type != "edge" or h.fingers != 4 for h in found):
            problems.append(f"test {tid}: tests are done on four-finger edges")
        elif hands == 2 and not (
            (len(found) == 2 and found[0].pair == found[1].id)
            or (len(found) == 1 and found[0].hands == "both")
        ):
            problems.append(f"test {tid}: two hands need a pair or a hold for both hands")
        elif hands == 1 and len(found) != 1:
            problems.append(f"test {tid}: one hand, one hold")
        elif hands not in (1, 2):
            problems.append(f"test {tid}: hands is 1 or 2")
        elif (style == "torr") != (hands == 1):
            problems.append(f"test {tid}: torr is the one-arm style, lopez the two-arm one")
        tests.append(
            BoardTest(
                tid, ids, hands if isinstance(hands, int) else 0, str(style), str(t.get("use", ""))
            )
        )

    if problems:
        raise BoardError(f"board {key}: " + "; ".join(problems))
    return Board(
        key=key,
        name=raw["name"],
        maker=raw["maker"],
        size_mm=(float(size[0]), float(size[1]), float(size[2])),
        level=raw["level"],
        level_grade=raw.get("level_grade"),
        level_scale=raw.get("level_scale"),
        sources=tuple(sources),
        sources_board=tuple(raw.get("sources_board", ())),
        holds=tuple(holds.values()),
        open_questions=tuple(questions),
        tests=tuple(tests),
    )


def load_board(path: Path) -> Board:
    """Read and validate a board file."""
    return parse_board(path.read_text("utf-8"), path.stem)


def _board_files() -> dict[str, Any]:
    folder = resources.files(BOARDS_PACKAGE).joinpath(BOARDS_DIR)
    return {
        entry.name.removesuffix(".toml"): entry
        for entry in folder.iterdir()
        if entry.name.endswith(".toml")
    }


def keys() -> list[str]:
    """The keys of the shipped boards, sorted."""
    return sorted(_board_files())


@cache
def board(key: str) -> Board:
    """A shipped board by key (``beastmaker-2000``); KeyError names the known ones."""
    files = _board_files()
    if key not in files:
        known = ", ".join(sorted(files)) or "none"
        raise KeyError(f"no board {key!r} (known: {known})")
    return parse_board(files[key].read_text("utf-8"), key)


def boards() -> list[Board]:
    """Every shipped board, by key."""
    return [board(k) for k in keys()]


# Grips ----------------------------------------------------------------------------------------


def finger_sets(hold: Hold) -> tuple[str, ...]:
    """The finger sets a hold allows."""
    if hold.finger_sets is not None:
        return hold.finger_sets
    full = FINGER_SETS_BY_COUNT[hold.fingers]
    return full[:1] if hold.type in FULL_HAND_TYPES else full


def grip_types(hold: Hold, fingers: str) -> tuple[str, ...]:
    """The grip types a hold allows with ``fingers``."""
    if hold.grip_types is not None:
        return hold.grip_types
    if fingers == "mono":
        return ("open",)
    types = GRIP_TYPES_BY_TYPE[hold.type]
    if hold.type == "pocket" and (hold.depth_mm or 0) > POCKET_HALF_CRIMP_MAX_MM:
        return ("open",)
    return types


def _label(holds: tuple[Hold, ...]) -> str:
    """The grip's label: the holds' label, or for an uneven pair both, sharing what they have
    in common (``3-finger pocket, medium / small``)."""
    labels = list(dict.fromkeys(h.label for h in holds))
    if len(labels) == 1:
        return labels[0]
    heads = {label.rpartition(", ")[0] for label in labels}
    if len(heads) == 1 and "" not in heads:
        return f"{heads.pop()}, " + " / ".join(label.rpartition(", ")[2] for label in labels)
    return " / ".join(labels)


def grips(b: Board) -> list[Grip]:
    """Every grip of a board: each hold or pair x its finger sets x its grip types, in the
    order of the file."""
    questioned = {hid for q in b.open_questions for hid in q.holds}
    out: list[Grip] = []
    seen: set[str] = set()
    for h in b.holds:
        if h.pair is not None:
            if h.stem in seen:
                continue
            seen.add(h.stem)
            other = b.hold(h.pair)
            holds = (h, other) if h.side == "left" else (other, h)
            hands = 2
        else:
            holds = (h,)
            hands = 1 if h.hands == "one" else 2
        base: list[str] = []
        if hands == 1:
            base.append("one-arm")
        if h.asymmetric:
            base.append("uneven")
        if any(x.id in questioned for x in holds):
            base.append("open-question")
        # a pair allows what both of its holds allow (the uneven pockets differ in depth)
        sets = [f for f in finger_sets(holds[0]) if all(f in finger_sets(x) for x in holds)]
        for fingers in sets:
            types = grip_types(holds[0], fingers)
            for grip in [g for g in types if all(g in grip_types(x, fingers) for x in holds)]:
                flags = list(base)
                if fingers == "mono" or grip == "full-crimp":
                    flags.insert(0, "not-prescribed")
                if grip == "full-crimp":
                    flags.insert(1, "unsafe")
                out.append(
                    Grip(
                        key=f"{h.stem}:{fingers}:{grip}",
                        name=h.stem,
                        label=_label(holds),
                        holds=holds,
                        hands=hands,
                        fingers=fingers,
                        grip=grip,
                        flags=tuple(flags),
                    )
                )
    return out


__all__ = [
    "FINGER_SETS",
    "FINGER_WORDS",
    "FLAGS",
    "GRIP_TYPES",
    "HOLD_TYPES",
    "Board",
    "BoardError",
    "BoardTest",
    "Grip",
    "Hold",
    "OpenQuestion",
    "Source",
    "board",
    "boards",
    "finger_sets",
    "grip_types",
    "grips",
    "keys",
    "load_board",
    "parse_board",
]
