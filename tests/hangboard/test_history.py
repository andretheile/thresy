"""S20 history and calibration from logged hangs (thresy.hangboard.history), on synthetic rows."""

from __future__ import annotations

from datetime import date, timedelta
from itertools import count

import pytest

from thresy.hangboard import catalogue, history, model, rules

BOARD = "beastmaker-2000"
BODY = 70.0
_ids = count(1)


def hang(day: date, grip: str, **kw) -> history.Hang:
    values = {
        "id": next(_ids),
        "date": day,
        "board": BOARD,
        "grip": grip,
        "hands": 2,
        "protocol": "max-hang",
        "sets": 1,
        "reps": 1,
        "hang_s": 10.0,
        "added_kg": 0.0,
        "body_weight_kg": BODY,
        "effort": "max",
        "manual_id": 1,
    }
    values.update(kw)
    return history.Hang(**values)


def a_test(day: date, added: float, grip: str = "little-edge:4F:half-crimp", **kw) -> history.Hang:
    kw.setdefault("hands", 2)
    return hang(day, grip, protocol="test", effort="test", added_kg=added, **kw)


D0 = date(2030, 1, 7)


def test_a_two_arm_little_edge_test_converts_like_the_board_command() -> None:
    result = history.test_result(a_test(D0, 20.0))
    assert result is not None
    assert result.test_id == "two-arm-little-edges"
    # (70 + 20) / 70 = 128.6 % on 15 mm: S20 = 128.6 / depth(15) = 140
    assert result.s20 == pytest.approx(140.0, abs=0.1)


def test_open_hand_on_a_test_edge_is_a_test_too_and_assistance_counts() -> None:
    result = history.test_result(a_test(D0, -7.0, grip="big-edge:4F:open"))
    assert result is not None
    assert result.test_id == "two-arm-big-edges"
    assert result.conversion.load_pct == pytest.approx(90.0)


def test_one_arm_test_needs_one_hand() -> None:
    one = history.test_result(a_test(D0, -20.0, grip="middle-edge:4F:half-crimp", hands=1))
    assert one is not None and one.test_id == "one-arm-middle-edge"
    # a test row on a grip no board test uses is not a reference test (it calibrates)
    assert history.test_result(a_test(D0, 0.0, grip="big-edge:3F:half-crimp")) is None
    assert history.test_result(hang(D0, "little-edge:4F:half-crimp")) is None


def test_best_test_of_a_day_counts_and_s20_on_respects_the_age_limit() -> None:
    rows = [a_test(D0, 14.0), a_test(D0, 20.0), a_test(D0 + timedelta(days=28), 24.0)]
    results = history.tests(rows)
    assert len(results) == 3
    days = history.best_by_day(results)
    assert [r.hang.added_kg for r in days] == [20.0, 24.0]
    assert history.s20_on(D0 - timedelta(days=1), results) is None
    assert history.s20_on(D0 + timedelta(days=10), results).hang.added_kg == 20.0
    late = D0 + timedelta(days=28 + int(rules.S20_MAX_AGE_DAYS))
    assert history.s20_on(late, results).hang.added_kg == 24.0
    assert history.s20_on(late + timedelta(days=1), results) is None


def test_s20_near_takes_the_nearest_test_and_the_earlier_on_a_tie() -> None:
    results = history.tests([a_test(D0, 20.0), a_test(D0 + timedelta(days=10), 24.0)])
    assert history.s20_near(D0 + timedelta(days=4), results).hang.added_kg == 20.0
    assert history.s20_near(D0 + timedelta(days=5), results).hang.added_kg == 20.0
    assert history.s20_near(D0 + timedelta(days=6), results).hang.added_kg == 24.0
    assert history.s20_near(D0 - timedelta(days=43), results) is None


def test_personal_factor_shrinks_towards_the_prior() -> None:
    assert history.personal_factor(1.0, []) == 1.0
    assert history.personal_factor(0.9, [1.2]) == pytest.approx((1.8 + 1.2) / 3)
    many = history.personal_factor(0.9, [1.2] * 30)
    assert 1.15 < many < 1.2


def test_a_max_effort_calibrates_its_grip_against_the_nearest_test() -> None:
    board = catalogue.board(BOARD)
    rows = [
        a_test(D0, 20.0),  # S20 140
        # 3F big edge: 10 s at +18 kg, nothing left -> 125.7 % for 10 s
        hang(D0 + timedelta(days=3), "big-edge:3F:half-crimp", added_kg=18.0, failed_rep=1),
        # reserve and easy sets and repeaters do not calibrate
        hang(D0 + timedelta(days=3), "big-edge:3F:open", added_kg=10.0, effort="reserve"),
        hang(D0 + timedelta(days=3), "big-edge:3F:open", effort="easy"),
        hang(
            D0 + timedelta(days=3),
            "big-edge:4F:open",
            protocol="repeater",
            reps=6,
            hang_s=7.0,
            rest_s=3.0,
            added_kg=-5.0,
        ),
    ]
    found = history.calibrate(rows)
    assert set(found) == {(BOARD, "big-edge:3F:half-crimp", 2)}
    c = found[(BOARD, "big-edge:3F:half-crimp", 2)]
    grip = history.grip_map(board)["big-edge:3F:half-crimp"]
    assert c.prior == pytest.approx(model.load_factor(grip))
    observed = (BODY + 18.0) / BODY * 100 / 140.0
    assert c.n == 1
    assert c.observed == pytest.approx(observed, abs=1e-3)
    assert c.personal == pytest.approx((2 * c.prior + observed) / 3, abs=1e-3)
    assert history.overrides(found, BOARD) == {"big-edge:3F:half-crimp": c.personal}


def test_a_longer_hang_converts_to_ten_seconds_with_rohmert() -> None:
    rows = [
        a_test(D0, 20.0),
        hang(D0, "big-edge:3F:half-crimp", hang_s=20.0, added_kg=5.0, protocol="other"),
    ]
    c = history.calibrate(rows)[(BOARD, "big-edge:3F:half-crimp", 2)]
    expected = (BODY + 5.0) / BODY * 100 * model.duration_factor(20.0) / 140.0
    assert c.observations[0].factor == pytest.approx(expected, abs=1e-3)


def test_a_test_on_another_grip_calibrates_and_one_arm_keeps_its_own_key() -> None:
    rows = [
        a_test(D0, 20.0),
        a_test(D0, 6.0, grip="pocket-2f-30:2F-IM:open"),
        hang(D0, "big-edge:4F:half-crimp", hands=1, added_kg=-25.0),
    ]
    found = history.calibrate(rows)
    assert (BOARD, "pocket-2f-30:2F-IM:open", 2) in found
    one_arm = found[(BOARD, "big-edge:4F:half-crimp", 1)]
    board = catalogue.board(BOARD)
    grip = history.grip_map(board)["big-edge:4F:half-crimp"]
    assert one_arm.prior == pytest.approx(model.load_factor(grip) * model.ONE_ARM_SHARE)
    # a one-arm effort on a two-hand grip is not an override of that grip
    assert set(history.overrides(found, BOARD)) == {"pocket-2f-30:2F-IM:open"}


def test_without_a_test_nearby_an_effort_is_counted_but_does_not_calibrate() -> None:
    rows = [hang(D0, "big-edge:3F:half-crimp", added_kg=10.0)]
    c = history.calibrate(rows)[(BOARD, "big-edge:3F:half-crimp", 2)]
    assert c.n == 0 and c.without_test == 1
    assert c.personal == pytest.approx(c.prior)
    assert history.overrides({(BOARD, c.grip, 2): c}, BOARD) == {}


def test_unknown_boards_and_grips_are_skipped() -> None:
    rows = [
        a_test(D0, 20.0),
        hang(D0, "nowhere:4F:open", board="no-such-board"),
        hang(D0, "nowhere:4F:open"),
    ]
    assert history.calibrate(rows) == {}
    assert history.tests([a_test(D0, 20.0, board="no-such-board")]) == []


def test_change_and_due() -> None:
    results = history.tests(
        [
            a_test(D0, 10.0),
            a_test(D0 + timedelta(days=30), 16.0),
            a_test(D0 + timedelta(days=60), 20.0),
        ]
    )
    first = history.change(results, 0)
    assert first == {"previous": None, "first": None}
    last = history.change(results, 2)
    assert last["previous"]["change_pct"] == pytest.approx(
        round(results[2].s20 - results[1].s20, 1)
    )
    assert last["first"]["date"] == D0
    status = history.due(results, D0 + timedelta(days=60 + 43))
    assert status["days_since"] == 43 and status["due"] is True
    assert history.due(results, D0 + timedelta(days=61))["due"] is False
    assert history.due([], D0)["due"] is True


def test_hang_from_row_and_derived_values() -> None:
    row = {
        "id": 5,
        "date": D0,
        "board": BOARD,
        "grip": "little-edge:4F:half-crimp",
        "hands": 2,
        "protocol": "repeater",
        "sets": 3,
        "reps": 6,
        "hang_s": 7.0,
        "rest_s": 3.0,
        "set_rest_s": 180.0,
        "added_kg": -3.5,
        "body_weight_kg": 70.0,
        "effort": "reserve",
        "failed_rep": None,
        "manual_id": None,
        "activity_id": 9,
        "planned_id": None,
        "note": None,
    }
    h = history.Hang.from_row(row)
    assert h.hangs == 18 and h.tut_s == 126.0
    assert h.load_pct == pytest.approx(95.0)
    assert h.session == ("activity", 9)
