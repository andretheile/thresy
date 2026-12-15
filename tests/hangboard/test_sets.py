"""The --set line of coach hangboard log (thresy.hangboard.sets)."""

from __future__ import annotations

import pytest

from thresy.hangboard import sets
from thresy.hangboard.sets import SetError, parse_set, resolve

GRIP = "little-edge:4F:half-crimp"


def test_max_hangs_with_added_weight_and_a_failed_last_hang() -> None:
    spec = parse_set(f"{GRIP} 5x1 10s/180s +12kg fail=5")
    assert (spec.sets, spec.reps, spec.hang_s) == (5, 1, 10.0)
    assert spec.rest_s is None and spec.set_rest_s == 180.0
    assert spec.added_kg == 12.0
    assert spec.effort == "max" and spec.failed_rep == 5
    done = resolve(spec)
    assert done.protocol == "max-hang" and done.effort == "max"


def test_repeaters_with_assistance_and_all_three_times() -> None:
    spec = parse_set("big-edge:4F:open 4x6 7s/3s/3min -3.5kg")
    assert (spec.hang_s, spec.rest_s, spec.set_rest_s) == (7.0, 3.0, 180.0)
    assert spec.added_kg == -3.5
    done = resolve(spec)
    assert done.protocol == "repeater" and done.effort == "reserve"


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("10s", 10), ("10", 10), ("3min", 180), ("3m", 180), ("1:30", 90), ("2.5s", 2.5)],
)
def test_times(text: str, seconds: float) -> None:
    assert sets.parse_seconds(text) == seconds


@pytest.mark.parametrize(("text", "kg"), [("+12kg", 12), ("12kg", 12), ("-5kg", -5), ("bw", 0)])
def test_loads(text: str, kg: float) -> None:
    assert sets.parse_load(text) == kg


def test_words_in_any_order_and_options_fill_the_gaps() -> None:
    spec = parse_set(f"{GRIP} +5kg easy 3x1 10")
    assert spec.effort == "easy" and spec.added_kg == 5.0
    assert resolve(spec).protocol == "other"
    plain = parse_set(f"{GRIP} 3x1 10s")
    assert resolve(plain, effort="max").effort == "max"
    assert resolve(plain, protocol="other").protocol == "other"
    failed = resolve(plain, failed_rep=3)
    assert failed.failed_rep == 3 and failed.effort == "max"


def test_one_arm_and_explicit_protocol() -> None:
    spec = parse_set(f"{GRIP} 2x1 7s one-arm other bw")
    assert spec.hands == 1 and spec.protocol == "other"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "empty"),
        ("5x1 10s", "grip key"),
        (f"{GRIP} 10s", "SETSxREPS"),
        (f"{GRIP} 5x1", "hang time"),
        (f"{GRIP} 5x1 10s 4x1", "twice"),
        (f"{GRIP} 0x1 10s", "sets must be"),
        (f"{GRIP} 5x31 10s", "hangs per set must be"),
        (f"{GRIP} 5x1 0s", "the hang must be"),
        (f"{GRIP} 5x1 10s/3s/3min", "no rest between hangs"),
        (f"{GRIP} 5x1 10s fail=6", "hangs 1 to 5"),
        (f"{GRIP} 5x1 10s fail=2 easy", "effort max"),
        (f"{GRIP} 5x1 10s test", "coach hangboard test"),
        (f"{GRIP} 5x1 10s +200kg", "the load must be"),
        (f"{GRIP} 5x1 10s heavy", "cannot read"),
        (f"{GRIP} 5x1 ten", "cannot read"),
    ],
)
def test_errors_say_what_is_wrong(text: str, message: str) -> None:
    with pytest.raises(SetError, match=message):
        parse_set(text)


def test_resolve_refuses_a_failed_rep_outside_the_group() -> None:
    with pytest.raises(SetError, match="hangs 1 to 3"):
        resolve(parse_set(f"{GRIP} 3x1 10s"), failed_rep=4)
    with pytest.raises(SetError, match="effort max"):
        resolve(parse_set(f"{GRIP} 3x1 10s reserve"), failed_rep=1)


@pytest.mark.parametrize(
    ("text", "protocol"),
    [
        (f"{GRIP} 6x1 10s/3min", "max-hang"),
        (f"{GRIP} 3x6 7s/3s", "repeater"),
        (f"{GRIP} 3x6 7s", "other"),
        (f"{GRIP} 1x1 30s", "other"),
        (f"{GRIP} 3x1 10s easy", "other"),
    ],
)
def test_inferred_protocol(text: str, protocol: str) -> None:
    assert resolve(parse_set(text)).protocol == protocol


def test_text_round_trips() -> None:
    spec = resolve(parse_set(f"{GRIP} 5x1 10s/3min +12kg fail=5"))
    assert sets.text(spec) == f"{GRIP} 5x1 10s/180s +12kg max max-hang fail=5"
    assert parse_set(sets.text(spec)) == spec
