"""The hangboard plan generator (thresy.hangboard.planner), on a synthetic athlete: 70 kg,
S20 140 % from the two-arm little-edge test on the Beastmaker 2000."""

from __future__ import annotations

from datetime import date, timedelta
from itertools import pairwise

import pytest

from thresy.hangboard import catalogue, model, planner, rules
from thresy.hangboard.planner import Athlete, PlanInputError, Refusal

BOARD = catalogue.board("beastmaker-2000")
MONDAY = date(2030, 3, 4)
BODY = 70.0
S20 = 140.0


def make(**kw) -> planner.Plan:
    args = {
        "board": BOARD,
        "s20": S20,
        "test_id": "two-arm-little-edges",
        "test_seconds": 10.0,
        "body_kg": BODY,
        "athlete": Athlete(30, 5),
        "start": MONDAY,
    }
    args.update(kw)
    return planner.make_plan(**args)


def test_strength_block_is_max_hangs_with_progression_deload_and_retest() -> None:
    plan = make()
    kinds = [s.kind for s in plan.sessions]
    assert kinds == ["max-hang"] * 7 + ["test"]
    assert [s.date.weekday() for s in plan.sessions] == [0, 3] * 4
    grips = [c.key for c in plan.grips["max-hang"]]
    assert grips == ["little-edge:4F:half-crimp", "little-edge:4F:open"]
    sets_by_week = {s.week: [g.sets for g in s.groups] for s in plan.sessions if s.groups}
    assert sets_by_week == {1: [2, 2], 2: [3, 2], 3: [3, 3], 4: [2, 1]}
    load_by_week = {s.week: s.groups[0].intensity for s in plan.sessions if s.groups}
    assert load_by_week == {1: 0.95, 2: 1.0, 3: 1.025, 4: 0.85}
    assert all(s.deload == (s.week == 4) for s in plan.sessions)


def test_max_hangs_are_a_session_total_split_over_the_grips() -> None:
    assert planner.split_hangs(5, 2) == [3, 2]
    assert planner.split_hangs(3, 2) == [2, 1]
    assert planner.split_hangs(6, 1) == [6]
    grips = make().grips["max-hang"]
    assert len(grips) == 2
    for week, deload, two, one in [
        (1, False, [2, 2], [4]),
        (3, False, [3, 3], [6]),
        (4, True, [2, 1], [3]),
    ]:
        kw = {"week": week, "deload": deload, "body_kg": BODY}
        assert [g.sets for g in planner.max_hang_groups(grips, **kw)] == two
        assert [g.sets for g in planner.max_hang_groups(grips[:1], **kw)] == one


def test_session_time_counts_the_split_hangs() -> None:
    week3 = next(s for s in make().sessions if s.week == 3)
    hang, rest = rules.MAX_HANG_S, rules.MAX_HANG_REST_S
    # 3 + 3 hangs: per grip three hangs and two rests, and the rest between the grips.
    groups = 2 * (3 * hang + 2 * rest) + planner.GROUP_REST_S
    assert week3.seconds == pytest.approx(sum(w.seconds for w in week3.warmup) + groups)
    assert "3 × 10 s at" in week3.description()


def test_loads_come_from_s20_factor_and_rohmert_rounded_to_half_a_kilo() -> None:
    plan = make()
    factor = model.load_factor(
        next(g for g in catalogue.grips(BOARD) if g.key == "little-edge:4F:half-crimp")
    )
    capacity13 = S20 * factor / model.MARGIN
    for s in plan.sessions:
        for g in s.groups:
            expected = BODY * capacity13 * g.intensity / 100 - BODY
            assert g.added_kg == pytest.approx(expected, abs=0.25)
            assert (g.added_kg / rules.LOAD_STEP_KG).is_integer()
    week1 = plan.sessions[0].groups[0]
    assert (week1.hang_s, week1.set_rest_s, week1.added_kg) == (10.0, 180.0, 12.0)


def test_mixed_goal_puts_repeaters_second_in_the_week() -> None:
    plan = make(goal="mixed")
    assert [s.kind for s in plan.sessions] == ["max-hang", "repeater"] * 3 + ["max-hang", "test"]
    rep = plan.sessions[1].groups[0]
    assert (rep.reps, rep.hang_s, rep.rest_s, rep.set_rest_s) == (6, 7.0, 3.0, 180.0)
    assert rep.grip.endswith(":open")
    choice = plan.grips["repeater"][0]
    assert rep.load_pct == pytest.approx(choice.capacity10_pct * rules.REPEATER_INTENSITY)
    assert [s.groups[0].sets for s in plan.sessions if s.kind == "repeater"] == [3, 4, 4]


def test_mixed_with_one_session_alternates_weeks() -> None:
    plan = make(goal="mixed", per_week=1)
    assert [s.kind for s in plan.sessions] == ["max-hang", "repeater", "max-hang", "test"]
    assert all(s.date.weekday() == 1 for s in plan.sessions)


def test_endurance_and_young_climbers_get_repeaters_only() -> None:
    assert {s.kind for s in make(goal="endurance").sessions} == {"repeater", "test"}
    plan = make(athlete=Athlete(25, 2))
    assert {s.kind for s in plan.sessions} == {"repeater", "test"}
    assert "max-hang" not in plan.grips
    assert any("repeaters only" in n for n in plan.notes)


@pytest.mark.parametrize(
    ("athlete", "reason"),
    [
        (Athlete(15, 5), "under-16"),
        (Athlete(30, 0.5), "beginner"),
        (Athlete(30, 5, finger_injury=True), "finger-injury"),
    ],
)
def test_safety_refusals(athlete: Athlete, reason: str) -> None:
    with pytest.raises(Refusal) as exc:
        make(athlete=athlete)
    assert exc.value.reason == reason


@pytest.mark.parametrize("days", [(0, 1), (5, 6), (0, 6), (0, 2, 3)])
def test_never_two_hangboard_days_in_a_row(days: tuple[int, ...]) -> None:
    with pytest.raises(Refusal) as exc:
        make(per_week=len(days), days=days)
    assert exc.value.reason == "days-in-a-row"


def test_three_days_a_week_with_rest_days_between() -> None:
    plan = make(per_week=3)
    assert [s.date.weekday() for s in plan.sessions[:3]] == [0, 2, 4]
    gaps = [(b.date - a.date).days for a, b in zip(plan.sessions, plan.sessions[1:], strict=False)]
    assert min(gaps) * 24 >= rules.MIN_REST_H


def test_a_start_mid_week_keeps_seven_day_weeks() -> None:
    plan = make(start=MONDAY + timedelta(days=2))  # a Wednesday
    assert plan.sessions[0].date == MONDAY + timedelta(days=3)  # Thursday
    assert plan.sessions[1].date == MONDAY + timedelta(days=7)  # Monday, still week 1
    assert plan.sessions[1].week == 1


def test_monos_full_crimp_one_arm_and_uneven_grips_are_never_prescribed() -> None:
    for focus in planner.FOCI:
        for s20 in (90.0, 140.0, 200.0):
            plan = make(focus=focus, s20=s20, goal="mixed")
            used = {g.grip for s in plan.sessions for g in s.groups}
            used |= {w.grip for s in plan.sessions for w in s.warmup if w.grip}
            grips = {g.key: g for g in catalogue.grips(BOARD)}
            for key in used:
                grip = grips[key]
                assert grip.prescribed and grip.hands == 2, key
                assert grip.grip != "full-crimp" and grip.fingers != "1F", key
                assert not set(grip.flags) & {"one-arm", "uneven", "open-question"}, key


def test_grip_choice_follows_strength() -> None:
    weak = make(s20=100.0)
    assert weak.grips["max-hang"][0].key == "big-edge:4F:half-crimp"
    strong = make(s20=180.0)
    assert strong.grips["max-hang"][0].key == "little-edge:3F:half-crimp"
    for plan in (weak, strong):
        assert all(c.in_window for c in plan.grips["max-hang"])


def test_pocket_focus_uses_two_finger_sets_and_mixed_an_edge_and_a_pocket() -> None:
    pockets = make(focus="pockets")
    a, b = pockets.grips["max-hang"]
    assert a.grip.holds[0].type == b.grip.holds[0].type == "pocket"
    assert a.grip.fingers != b.grip.fingers
    mixed = make(focus="mixed")
    assert [c.grip.holds[0].type for c in mixed.grips["max-hang"]] == ["edge", "pocket"]


def test_a_grip_outside_the_window_is_noted() -> None:
    plan = make(focus="pockets", s20=100.0)
    assert any("outside" in n for n in plan.notes)


def test_calibrated_factor_changes_the_load() -> None:
    plain = make().sessions[0].groups[0]
    stronger = make(overrides={"little-edge:4F:half-crimp": 1.0}).sessions[0]
    assert stronger.groups[0].added_kg > plain.added_kg


def test_warm_up_is_progressive_and_never_above_body_weight_on_the_easy_grip() -> None:
    session = make().sessions[0]
    easy = [w for w in session.warmup if w.grip == "big-edge:4F:open"]
    loads = [w.added_kg for w in easy]
    assert loads == sorted(loads) and max(loads) <= 0
    primers = [w for w in session.warmup if w.grip == session.groups[0].grip]
    assert [w.hang_s for w in primers] == [5.0, 5.0]
    assert primers[-1].added_kg < session.groups[0].added_kg
    minutes = sum(w.seconds for w in session.warmup) / 60
    assert 8 <= minutes <= 14


def test_every_warm_up_step_is_a_real_increase() -> None:
    # S20 140 on the big edge in open hand: 50 % is -17 kg, 65 % -1.5 kg and 80 % lies above
    # body weight (capped to it); -1.5 kg is within 5 % of body weight (3.5 kg) of it and goes.
    session = make().sessions[0]
    easy = [w.added_kg for w in session.warmup if w.grip == "big-edge:4F:open"]
    assert easy == [-17.0, 0.0]
    primers = [w.added_kg for w in session.warmup if w.grip == session.groups[0].grip]
    assert primers == [-4.5, 4.0]  # 0.8 and 0.9 of the first set's load, unchanged
    gap = BODY * rules.WARMUP_MIN_STEP_PCT / 100
    for capacity in (80.0, 108.0, 151.0, 200.0, 260.0):
        loads = planner.warmup_loads(capacity, BODY)
        top = min(planner.added_kg(capacity * rules.WARMUP_STEPS[-1], BODY), 0.0)
        assert loads[-1] == top and max(loads) <= 0
        assert all(high - low > gap for low, high in pairwise(loads))
    assert planner.warmup_loads(108.0, BODY) == [-32.0, -21.0, -9.5]  # all three stay
    assert planner.warmup_loads(260.0, BODY) == [0.0]  # all capped: one step at body weight


def test_retest_works_up_to_what_the_last_test_predicts() -> None:
    last = make().sessions[-1]
    assert last.kind == "test" and last.groups == []
    r = last.retest
    assert r.test_id == "two-arm-little-edges" and r.hands == 2
    assert r.expected_added_kg == pytest.approx(20.0, abs=0.5)  # S20 140 came from +20 kg
    assert list(r.steps_added_kg) == sorted(r.steps_added_kg)
    assert "coach hangboard test two-arm-little-edges" in last.description()


def test_target_is_the_prescription_log_planned_reads() -> None:
    session = make(context={"s20_pct": 140.0, "s20_date": "2030-03-01"}).sessions[0]
    target = session.target()
    hb = target["hangboard"]
    assert target["duration_min"] == session.duration_min
    assert hb["version"] == planner.TARGET_VERSION
    assert hb["board"] == "beastmaker-2000" and hb["session"] == "max-hang"
    assert hb["s20_pct"] == 140.0
    group = hb["groups"][0]
    assert set(group) >= {"grip", "hands", "protocol", "sets", "reps", "hang_s", "added_kg"}
    assert group["effort"] == "reserve"
    assert hb["summary"].startswith("max hangs 2+2×10 s")
    assert session.title == "Max hangs, week 1/4"


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"goal": "power"}, "--goal"),
        ({"focus": "slopers"}, "--focus"),
        ({"weeks": 1}, "--weeks"),
        ({"weeks": 7}, "--weeks"),
        ({"per_week": 4}, "--per-week"),
        ({"per_week": 2, "days": (0,)}, "needs 2 days"),
    ],
)
def test_bad_inputs(kw: dict, message: str) -> None:
    with pytest.raises(PlanInputError, match=message):
        make(**kw)


def test_parse_days() -> None:
    assert planner.parse_days("mon,thu", None) == ((0, 3), 2)
    assert planner.parse_days("Tuesday, fri", 2) == ((1, 4), 2)
    assert planner.parse_days(None, 3) == ((0, 2, 4), 3)
    assert planner.parse_days(None, None) == ((0, 3), 2)
    for bad in ("mo,thu", "mon,xyz"):
        with pytest.raises(PlanInputError):
            planner.parse_days(bad, None)
    with pytest.raises(PlanInputError, match="names 2 days"):
        planner.parse_days("mon,thu", 3)


def test_round_load_and_text() -> None:
    assert planner.round_load(12.24) == 12.0
    assert planner.round_load(12.26) == 12.5
    assert planner.round_load(-0.2) == 0.0
    assert planner.load_text(0) == "body weight"
    assert planner.load_text(12.0) == "+12 kg"
    assert planner.load_text(-3.5) == "−3.5 kg assistance"


def test_grade_range_is_approximate() -> None:
    grade = planner.grade_range(140.0, "font")
    assert grade["band"] == "within" and grade["low"] and grade["high"]
    assert "approximate" in planner.grade_text(grade, "font")
