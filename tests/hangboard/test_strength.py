"""S20 and the conversion of López- and Torr-style tests to it (synthetic athletes)."""

from __future__ import annotations

import pytest

from thresy.hangboard import catalogue, model, strength
from thresy.hangboard.strength import StrengthError


def test_total_load() -> None:
    assert strength.total_load_pct(70) == 100
    assert strength.total_load_pct(70, added_kg=14) == pytest.approx(120)
    assert strength.total_load_pct(70, assist_kg=21) == pytest.approx(70)
    for bad in ({"body_kg": 10}, {"body_kg": 70, "added_kg": -1}, {"body_kg": 70, "assist_kg": 70}):
        with pytest.raises(StrengthError):
            strength.total_load_pct(**bad)


def test_the_reference_test_is_s20_itself() -> None:
    result = strength.lopez(depth_mm=20, seconds=10, body_kg=70, added_kg=21)
    assert result.s20 == pytest.approx(130)
    assert result.depth == pytest.approx(1) and result.duration == 1 and result.hands == 1


def test_lopez_on_15_mm_for_5_s() -> None:
    """López style: the shallower edge raises S20, the shorter hang lowers it."""
    result = strength.lopez(depth_mm=15, seconds=5, body_kg=70, added_kg=14)
    expected = 120 * model.duration_factor(5) / model.depth_factor(15)
    assert result.s20 == pytest.approx(expected)
    assert result.s20 == pytest.approx(123.7, abs=0.2)
    assisted = strength.lopez(depth_mm=15, seconds=10, body_kg=70, assist_kg=7)
    assert assisted.s20 == pytest.approx(90 / model.depth_factor(15))


def test_torr_one_arm() -> None:
    """Torr style: one arm, 22 mm, 5 s; the hand's load over the one-arm share."""
    result = strength.torr(depth_mm=22, body_kg=70, assist_kg=21)
    expected = 70 * model.duration_factor(5) / (model.depth_factor(22) * model.ONE_ARM_SHARE)
    assert result.arms == 1
    assert result.s20 == pytest.approx(expected)
    assert result.s20 == pytest.approx(118, abs=1)
    calibrated = strength.torr(depth_mm=22, body_kg=70, assist_kg=21, overrides={"one-arm": 0.6})
    assert calibrated.s20 < result.s20


def test_a_harder_test_means_more_strength() -> None:
    same_load = {"body_kg": 70, "added_kg": 10, "seconds": 5}
    assert (
        strength.lopez(depth_mm=12, **same_load).s20
        > strength.lopez(depth_mm=15, **same_load).s20
        > strength.lopez(depth_mm=33, **same_load).s20
    )
    assert (
        strength.lopez(depth_mm=20, body_kg=70, added_kg=10, seconds=10).s20
        > strength.lopez(depth_mm=20, body_kg=70, added_kg=10, seconds=7).s20
    )


def test_board_tests() -> None:
    bm = catalogue.board("beastmaker-2000")
    little = strength.board_test(bm, "two-arm-little-edges", seconds=5, body_kg=70, added_kg=14)
    assert little.depth_mm == 15 and little.arms == 2
    middle = strength.board_test(bm, "one-arm-middle-edge", seconds=5, body_kg=70, assist_kg=21)
    assert middle.depth_mm == 22 and middle.arms == 1
    big = strength.board_test(bm, "two-arm-big-edges", seconds=10, body_kg=70)
    assert big.s20 == pytest.approx(100 / model.depth_factor(33))
    with pytest.raises(StrengthError, match="no test"):
        strength.board_test(bm, "campus", seconds=5, body_kg=70)


def test_refusals() -> None:
    with pytest.raises(StrengthError):
        strength.lopez(depth_mm=6, seconds=5, body_kg=70)
    with pytest.raises(StrengthError):
        strength.lopez(depth_mm=20, seconds=60, body_kg=70)
    with pytest.raises(StrengthError):
        strength.s20_from_load(120, depth_mm=20, seconds=5, arms=3)
    with pytest.raises(StrengthError):
        strength.s20_from_load(0, depth_mm=20, seconds=5)


def test_capacity_inverts_the_conversion() -> None:
    s20 = strength.lopez(depth_mm=15, seconds=10, body_kg=70, added_kg=14).s20
    assert strength.capacity_pct(model.depth_factor(15), s20) == pytest.approx(120)
    assert strength.capacity_pct(1.0, 130, seconds=5) > 130


def test_as_dict() -> None:
    data = strength.torr(depth_mm=20, body_kg=70, assist_kg=21).as_dict()
    assert set(data) == {"s20_pct", "load_pct", "arms", "depth_mm", "seconds", "factors"}
    assert set(data["factors"]) == {"depth", "angle", "fingers", "grip", "hands", "duration"}
