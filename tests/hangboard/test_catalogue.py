"""The board catalogue: the shipped boards validate, grips expand only what a hold allows, and
the validator refuses implausible files (synthetic boards)."""

from __future__ import annotations

import re
from collections import Counter

import pytest

from thresy.hangboard import catalogue, model
from thresy.hangboard.catalogue import BoardError, parse_board

BM = "beastmaker-2000"


@pytest.fixture(scope="module")
def bm() -> catalogue.Board:
    return catalogue.board(BM)


def test_the_shipped_boards_load() -> None:
    assert BM in set(catalogue.keys())
    assert [b.key for b in catalogue.boards()] == catalogue.keys()
    with pytest.raises(KeyError, match="beastmaker-2000"):
        catalogue.board("no-such-board")


def test_ids_are_unique_and_pairs_mirror_each_other(bm) -> None:
    ids = [h.id for h in bm.holds]
    assert len(ids) == len(set(ids)) == 25
    for h in bm.holds:
        if h.pair is None:
            assert h.side == "centre"
            continue
        other = bm.hold(h.pair)
        assert other.pair == h.id
        assert {h.side, other.side} == {"left", "right"}
        assert (h.row, h.position, h.type, h.fingers, h.angle_deg) == (
            other.row,
            other.position,
            other.type,
            other.fingers,
            other.angle_deg,
        )
        assert h.depth_mm == other.depth_mm or (h.asymmetric and other.asymmetric)


def test_depths_and_angles_are_plausible(bm) -> None:
    for h in bm.holds:
        if h.type == "sloper":
            assert 0 < h.angle_deg <= model.ANGLE_MAX_DEG
            assert h.angle_range_deg[0] <= h.angle_deg <= h.angle_range_deg[1]
            continue
        assert model.DEPTH_MIN_MM <= h.depth_mm <= catalogue.DEPTH_MAX_MM
        values = [v for _, v in h.measured_mm]
        assert values, h.id
        if len(set(values)) > 1:
            assert h.depth_range_mm == (min(values), max(values))
            assert h.depth_range_mm[0] <= h.depth_mm <= h.depth_range_mm[1]
    edges = {h.id: h.depth_mm for h in bm.holds if h.type == "edge"}
    assert edges == {
        "big-edge-l": 33,
        "big-edge-r": 33,
        "little-edge-l": 15,
        "little-edge-r": 15,
        "middle-edge": 22,
    }


def test_the_board_file_names_its_open_questions(bm) -> None:
    questions = {q.id: q for q in bm.open_questions}
    assert {"monos", "three-finger-pockets", "one-hand-holds"} <= set(questions)
    assert {bm.hold("pocket-3f-l").depth_mm, bm.hold("pocket-3f-r").depth_mm} == {40, 20}
    assert bm.hold("pocket-3f-l").side == "left" and bm.hold("pocket-3f-l").depth_mm == 40
    one_hand = {h.id for h in bm.holds if h.hands == "one"}
    assert one_hand == {"pocket-4f", "middle-edge"}
    assert set(questions["one-hand-holds"].holds) >= one_hand


def test_test_holds(bm) -> None:
    tests = {t.id: t for t in bm.tests}
    little = tests["two-arm-little-edges"]
    assert (little.holds, little.hands, little.style) == (
        ("little-edge-l", "little-edge-r"),
        2,
        "lopez",
    )
    middle = tests["one-arm-middle-edge"]
    assert (middle.holds, middle.hands, middle.style) == (("middle-edge",), 1, "torr")
    big = tests["two-arm-big-edges"]
    assert (big.holds, big.hands) == (("big-edge-l", "big-edge-r"), 2)


def test_every_source_is_cited_and_known(bm) -> None:
    keys = {s.key for s in bm.sources}
    assert {"maker", "diagram", "mp", "ogl"} <= keys
    for s in bm.sources:
        assert s.url.startswith("https://")
    for h in bm.holds:
        assert h.sources and set(h.sources) <= keys


def test_every_grip_refers_to_existing_holds(bm) -> None:
    ids = {h.id for h in bm.holds}
    grips = catalogue.grips(bm)
    assert len(grips) == 39
    keys = [g.key for g in grips]
    assert len(keys) == len(set(keys))
    for g in grips:
        assert {h.id for h in g.holds} <= ids
        assert re.fullmatch(
            r"[a-z0-9-]+:(4F|3F|2F-IM|2F-MR|mono):(open|half-crimp|full-crimp)", g.key
        )
        assert set(g.flags) <= set(catalogue.FLAGS)
        assert g.hands == (1 if g.use == "one" else 2)


def test_grips_expand_only_what_a_hold_allows(bm) -> None:
    grips = {g.key: g for g in catalogue.grips(bm)}
    # edges: 4F and 3F, open / half crimp / full crimp
    assert {k for k in grips if k.startswith("little-edge:")} == {
        f"little-edge:{f}:{t}" for f in ("4F", "3F") for t in ("open", "half-crimp", "full-crimp")
    }
    # slopers and jugs: all fingers, open hand only
    assert {k for k in grips if k.startswith("sloper-45:")} == {"sloper-45:4F:open"}
    assert {k for k in grips if k.startswith("pocket-4f:")} == {"pocket-4f:4F:open"}
    # pockets: half crimp only up to 25 mm
    assert {k for k in grips if k.startswith("pocket-2f-30:")} == {
        "pocket-2f-30:2F-IM:open",
        "pocket-2f-30:2F-MR:open",
    }
    assert "pocket-2f-20:2F-MR:half-crimp" in grips
    # the uneven pair allows what both pockets allow: the 40 mm one takes no half crimp
    assert {k for k in grips if k.startswith("pocket-3f:")} == {
        "pocket-3f:3F:open",
        "pocket-3f:2F-IM:open",
        "pocket-3f:2F-MR:open",
    }
    assert grips["pocket-3f:3F:open"].label == "3-finger pocket, medium / small"
    assert "uneven" in grips["pocket-3f:3F:open"].flags
    # monos and full crimp are listed but not prescribed
    for g in grips.values():
        assert g.prescribed == (g.fingers != "mono" and g.grip != "full-crimp")
        assert ("unsafe" in g.flags) == (g.grip == "full-crimp")
    assert grips["middle-edge:4F:half-crimp"].hands == 1
    assert "one-arm" in grips["middle-edge:4F:half-crimp"].flags
    assert grips["sloper-20:4F:open"].hands == 2


def test_the_model_grades_every_grip(bm) -> None:
    grips = {g.key: g for g in catalogue.grips(bm)}
    factors = {k: model.load_factor(g) for k, g in grips.items()}
    assert all(0 < f < 2 for f in factors.values())
    # deeper is easier, fewer fingers harder, one arm harder, on the board itself
    assert factors["big-edge:4F:half-crimp"] > factors["little-edge:4F:half-crimp"]
    assert factors["little-edge:4F:half-crimp"] > factors["little-edge:3F:half-crimp"]
    assert factors["pocket-2f-30:2F-IM:open"] > factors["pocket-2f-20:2F-IM:open"]
    assert (
        factors["sloper-20:4F:open"] > factors["sloper-35:4F:open"] > factors["sloper-45:4F:open"]
    )
    assert "extrapolated" in model.load(grips["sloper-45:4F:open"]).flags
    assert factors["middle-edge:4F:half-crimp"] < factors["little-edge:4F:half-crimp"]


# Validation on synthetic boards ----------------------------------------------------------------

MINIMAL = """
format = 1
key = "test-board"
name = "Test board"
maker = "Nobody"
size_mm = [500, 150, 40]
level = "any"

[sources.m]
title = "Synthetic"
url = "https://example.invalid/board"

[[holds]]
id = "edge-l"
label = "Edge"
row = 1
position = 1
side = "left"
type = "edge"
fingers = 4
width_mm = 80
depth_mm = 20
pair = "edge-r"
hands = "pair"
sources = ["m"]

[[holds]]
id = "edge-r"
label = "Edge"
row = 1
position = 1
side = "right"
type = "edge"
fingers = 4
width_mm = 80
depth_mm = 20
pair = "edge-l"
hands = "pair"
sources = ["m"]

[[holds]]
id = "jug"
label = "Jug"
row = 2
position = 1
side = "centre"
type = "jug"
fingers = 4
width_mm = 200
depth_mm = 45
hands = "both"
sources = ["m"]

[[tests]]
id = "two-arm"
holds = ["edge-l", "edge-r"]
hands = 2
style = "lopez"
use = "test"
"""


def test_a_minimal_board_is_accepted() -> None:
    board = parse_board(MINIMAL, "test-board")
    grips = catalogue.grips(board)
    assert Counter(g.name for g in grips) == {"edge": 6, "jug": 1}
    assert board.test("two-arm").holds == ("edge-l", "edge-r")


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('key = "test-board"', 'key = "other"', "file's name"),
        ("format = 1", "format = 2", "format must be 1"),
        ('level = "any"', 'level = "any"\ncolour = "red"', "unknown fields"),
        ('id = "jug"', 'id = "edge-l"', "id used twice"),
        ('pair = "edge-l"', 'pair = "jug"', "does not name it back"),
        ("depth_mm = 45", "depth_mm = 5", "implausible"),
        ("depth_mm = 45", "depth_mm = 120", "implausible"),
        ('type = "jug"', 'type = "crimper"', "type must be one of"),
        ('sources = ["m"]\n\n[[tests]]', 'sources = ["x"]\n\n[[tests]]', "unknown source"),
        ("width_mm = 200", "width_mm = 100", "both hands need"),
        ('side = "right"', 'side = "left"', "one left and one right"),
        ('holds = ["edge-l", "edge-r"]', 'holds = ["jug"]', "four-finger edges"),
        ('style = "lopez"', 'style = "torr"', "one-arm style"),
    ],
)
def test_the_validator_refuses(old: str, new: str, message: str) -> None:
    assert old in MINIMAL
    text = MINIMAL.replace(old, new, 1)
    with pytest.raises(BoardError, match=message):
        parse_board(text, "test-board")


def test_a_pair_of_different_depths_must_be_marked() -> None:
    text = MINIMAL.replace('depth_mm = 20\npair = "edge-l"', 'depth_mm = 25\npair = "edge-l"')
    with pytest.raises(BoardError, match="differs in depth"):
        parse_board(text, "test-board")


def test_a_sloper_needs_an_angle_and_a_range_must_hold_the_value() -> None:
    sloper = MINIMAL.replace('type = "jug"', 'type = "sloper"').replace("depth_mm = 45", "")
    with pytest.raises(BoardError, match="needs angle_deg"):
        parse_board(sloper, "test-board")
    with pytest.raises(BoardError, match="outside 0-45"):
        parse_board(
            sloper.replace('hands = "both"', 'hands = "both"\nangle_deg = 60'), "test-board"
        )
    measured = MINIMAL.replace(
        "depth_mm = 45", "depth_mm = 45\ndepth_range_mm = [40, 44]\nmeasured_mm = { m = 40 }"
    )
    with pytest.raises(BoardError, match="sources agree"):
        parse_board(measured, "test-board")


def test_every_problem_is_listed_at_once() -> None:
    text = MINIMAL.replace("depth_mm = 45", "depth_mm = 5").replace("format = 1", "format = 9")
    with pytest.raises(BoardError) as info:
        parse_board(text, "test-board")
    assert "format" in str(info.value) and "implausible" in str(info.value)
