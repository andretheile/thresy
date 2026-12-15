"""The grip difficulty model: monotone, smooth, anchored at the reference, every constant
sourced. Holds and grips are stand-ins with the attributes the model reads."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

import pytest

from thresy.hangboard import model


@dataclass(frozen=True)
class H:
    type: str = "edge"
    depth_mm: float | None = 20.0
    angle_deg: float | None = None


@dataclass(frozen=True)
class G:
    holds: tuple[H, ...] = (H(),)
    fingers: str = "4F"
    grip: str = "half-crimp"
    hands: int = 2
    key: str = "edge:4F:half-crimp"


def test_the_reference_is_one() -> None:
    assert model.depth_factor(20) == pytest.approx(1.0)
    assert model.angle_factor(0, 20) == 1.0
    assert model.load_factor(G()) == pytest.approx(1.0)


def test_deeper_is_easier_and_the_curve_is_smooth() -> None:
    depths = [8 + 0.5 * i for i in range(145)]  # 8 to 80 mm
    values = [model.depth_factor(d) for d in depths]
    assert all(b > a for a, b in itertools.pairwise(values))
    steps = [b - a for a, b in itertools.pairwise(values)]
    assert all(b <= a for a, b in itertools.pairwise(steps))  # concave: flattens
    assert max(steps) < 0.03  # no jumps


def test_depth_curve_magnitudes_follow_the_studies() -> None:
    # 10 mm against 40 mm: 0.61 (Amca et al. 2012) and 0.81 (Amca & Aritan 2015); mean 0.71
    assert model.depth_factor(10) / model.depth_factor(40) == pytest.approx(0.71, abs=0.01)
    assert model.depth_factor(30) / model.depth_factor(40) > 0.95  # 3 vs 4 cm: small
    assert model.depth_factor(15) == pytest.approx(0.918, abs=0.002)


def test_no_extrapolation_below_8_mm() -> None:
    assert model.depth_factor(8) > 0
    with pytest.raises(model.ModelError):
        model.depth_factor(7.9)
    with pytest.raises(model.ModelError):
        model.depth_factor(math.nan)


def test_a_steeper_sloper_is_harder_mainly_on_shallow_holds() -> None:
    for depth in (10, 15, 20, 30, 40):
        values = [model.angle_factor(a, depth) for a in range(46)]
        assert all(b < a for a, b in itertools.pairwise(values))
    for angle in (10, 20, 30):
        shallow = model.angle_factor(angle, 10)
        deep = model.angle_factor(angle, 40)
        assert shallow < deep - 0.03
    assert model.angle_factor(20, 40) > 0.98  # deep holds: little change to 30°
    assert model.angle_factor(40, 40) < 0.75  # then a large drop


AMCA_2015 = {  # Fig. 1, kg, read off the figure (0, 10, 20, 30, 40 degrees)
    10: (39.7, 37.3, 34.2, 33.5, 25.2),
    20: (45.6, 42.8, 41.7, 39.5, 30.5),
    30: (46.9, 45.7, 45.4, 44.0, 32.6),
    40: (49.2, 46.7, 47.1, 44.9, 34.1),
}


def test_the_angle_curve_reproduces_the_data() -> None:
    errors = [
        model.angle_factor(angle, depth) - values[i] / values[0]
        for depth, values in AMCA_2015.items()
        for i, angle in enumerate((0, 10, 20, 30, 40))
    ]
    assert max(abs(e) for e in errors) < 0.06
    assert math.sqrt(sum(e * e for e in errors) / len(errors)) < 0.025


def test_angles_beyond_the_model_are_refused() -> None:
    assert model.angle_factor(45, 40) > 0
    with pytest.raises(model.ModelError):
        model.angle_factor(46, 40)
    with pytest.raises(model.ModelError):
        model.angle_factor(-1, 40)


def test_fewer_fingers_is_harder() -> None:
    order = ["4F", "3F", "2F-IM", "mono"]
    values = [model.load_factor(G(fingers=f)) for f in order]
    assert all(b < a for a, b in itertools.pairwise(values))
    assert model.load_factor(G(fingers="2F-MR")) < model.load_factor(G(fingers="3F"))


def test_grip_type_and_hands() -> None:
    assert model.load_factor(G(grip="open")) == model.load_factor(G())
    one_arm = model.load_factor(G(hands=1))
    assert one_arm == pytest.approx(model.ONE_ARM_SHARE)
    assert 0.5 <= model.ONE_ARM_SHARE < 0.6


def test_a_pair_counts_the_harder_hold() -> None:
    grip = G(holds=(H(depth_mm=40), H(depth_mm=20)))
    load = model.load(grip)
    assert load.factor == pytest.approx(1.0)
    assert load.holds[0] > load.holds[1]


def test_slopers_and_jugs() -> None:
    sloper = G(holds=(H(type="sloper", depth_mm=None, angle_deg=20),), grip="open")
    assert model.load_factor(sloper) == pytest.approx(
        model.depth_factor(model.SLOPER_DEPTH_MM) * model.angle_factor(20, 40)
    )
    steep = model.load(G(holds=(H(type="sloper", depth_mm=None, angle_deg=45),)))
    assert steep.flags == ("extrapolated",)
    jug = G(holds=(H(type="jug", depth_mm=51),), grip="open")
    assert model.load_factor(jug) == model.JUG_FACTOR


def test_overrides_replace_factors_by_name_or_grip() -> None:
    grip = G(fingers="3F", hands=1)
    base = model.load(grip)
    assert not base.overridden
    changed = model.load(grip, {"3F": 0.95, "one-arm": 0.6})
    assert changed.overridden
    assert changed.factor == pytest.approx(0.95 * 0.6)
    assert model.load(grip, {"2F-IM": 0.5}).factor == base.factor  # unused: no change
    assert not model.load(grip, {"2F-IM": 0.5}).overridden
    whole = model.load(grip, {grip.key: 0.42})
    assert whole.factor == 0.42 and whole.overridden
    jug = G(holds=(H(type="jug", depth_mm=51),), grip="open")
    assert model.load_factor(jug, {"jug": 1.2}) == pytest.approx(1.2)
    for bad in ({"pinch": 1.0}, {"3F": 0.0}, {"3F": math.inf}):
        with pytest.raises(model.ModelError):
            model.load(grip, bad)


def test_hang_time() -> None:
    assert model.relative_load(3) == model.relative_load(6) == 1.0  # the maximum holds 6 s
    assert model.relative_load(10) == pytest.approx(0.947, abs=0.002)
    assert model.holding_time_s(model.relative_load(13)) == pytest.approx(13, abs=0.01)
    assert model.duration_factor(5) == pytest.approx(0.947, abs=0.002)
    assert model.duration_factor(10) == 1.0
    assert pytest.approx(1.041, abs=0.002) == model.MARGIN
    values = [model.relative_load(t) for t in range(6, 60)]
    assert all(b < a for a, b in itertools.pairwise(values))
    with pytest.raises(model.ModelError):
        model.relative_load(0.5)


def test_every_constant_is_defined_once_with_its_basis_and_source() -> None:
    assert set(model.CONSTANTS) >= {
        "depth_lambda_mm",
        "depth_min_mm",
        "jug",
        "one-arm",
        "3F",
        "2F-IM",
        "2F-MR",
        "mono",
        "open",
        "full-crimp",
        "rohmert",
    }
    for c in model.CONSTANTS.values():
        assert c.basis in model.BASES
        assert len(c.source) > 20, c.name
    assumptions = {c.name for c in model.CONSTANTS.values() if c.basis == "assumption"}
    assert {"3F", "2F-IM", "2F-MR", "mono", "one-arm", "jug"} <= assumptions
    assert set(model.OVERRIDE_KEYS) <= set(model.CONSTANTS)
