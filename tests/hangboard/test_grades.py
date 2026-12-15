"""Grade scales on the IRCRA axis, the anchors, the strength-to-grade fit and grip grades."""

from __future__ import annotations

import itertools

import pytest

from thresy.hangboard import grades, model
from thresy.hangboard.grades import GradeError


@pytest.mark.parametrize(
    ("text", "scale", "ircra"),
    [
        ("7a", "french", 17),
        ("6C+", "font", 19.4),
        ("V5", "v", 19.1),
        ("VIII+", "uiaa", 18.3),
        ("5.12a", "yds", 18),
        ("8b+", "french", 26),
        ("5.9", "yds", 9),
        ("VB", "v", 8.9),
        ("2+", "french", 3),
    ],
)
def test_parse_detects_the_scale(text: str, scale: str, ircra: float) -> None:
    grade = grades.parse(text)
    assert (grade.scale, grade.ircra, grade.label) == (scale, ircra, text)


def test_parse_with_a_scale_ignores_case() -> None:
    assert grades.parse("6c+", "font").label == "6C+"
    assert grades.parse("7A", "french").label == "7a"
    assert grades.parse("v5", "v").ircra == 19.1
    assert grades.parse("viii-", "uiaa").label == "VIII-"
    assert grades.parse(" 5.12A ", "yds").label == "5.12a"
    assert grades.parse("5+", "font").ircra == 14.9
    assert grades.parse("5+", "french").ircra == 10


@pytest.mark.parametrize("text", ["5+", "4"])
def test_a_grade_several_scales_share_needs_the_scale(text: str) -> None:
    with pytest.raises(GradeError, match="give the scale"):
        grades.parse(text)


@pytest.mark.parametrize(
    ("text", "scale"), [("7d", None), ("V20", None), ("6D", "font"), ("x", None)]
)
def test_unknown_grades(text: str, scale: str | None) -> None:
    with pytest.raises(GradeError):
        grades.parse(text, scale)
    with pytest.raises(GradeError):
        grades.check_scale("ewbank")


def test_every_label_round_trips_and_scales_rise() -> None:
    for scale, labels in grades.POSITIONS.items():
        positions = [p for _, p in labels]
        assert positions == sorted(positions) and len(set(positions)) == len(positions)
        for label, position in labels:
            assert grades.label(position, scale) == label
            assert grades.parse(label, scale).ircra == position


def test_label_edges_and_ties() -> None:
    assert grades.label(5, "font") == "< 3"
    assert grades.label(33, "v") == "> V16"
    assert grades.label(22.0, "v") == "V7"  # V7 21.4 and V8 22.6 tie: the lower grade
    assert grades.label(20, "font") == "7A"


IRCRA_ROWS = {  # rows of IRCRA's table as read into the research notes
    12: ("6a+", "VII-", "5.10c", "4", "V0"),
    14: ("6b+", "VII+", "5.11a", "5", "V1"),
    17: ("7a", "VIII", "5.11d", "6B", "V3"),
    18: ("7a+", "VIII+", "5.12a", "6B+", "V4"),
    20: ("7b+", "IX-", "5.12c", "7A", "V6"),
    21: ("7c", "IX", "5.12d", "7A+", "V7"),
    23: ("8a", "X-", "5.13b", "7B+", "V8"),
    25: ("8b", "X", "5.13d", "7C+", "V10"),
    26: ("8b+", "X+", "5.14a", "8A", "V11"),
    27: ("8c", "XI-", "5.14b", "8A+", "V12"),
    28: ("8c+", "XI", "5.14c", "8B", "V13"),
    30: ("9a+", "XI+", "5.15a", "8B+", "V14"),
    32: ("9b+", "XII", "5.15c", "8C+", "V16"),
}


def test_the_conversion_matches_ircras_table() -> None:
    for row, expected in IRCRA_ROWS.items():
        got = tuple(grades.label(row, s) for s in ("french", "uiaa", "yds", "font", "v"))
        assert got == expected, row


def test_ircra_rows_leave_gaps_where_ircra_has_no_grade() -> None:
    rows = grades.ircra_rows()
    assert [r["ircra"] for r in rows] == list(range(1, 33))
    assert rows[0]["font"] == "-" and rows[0]["v"] == "-"
    assert rows[18] == {
        "ircra": 19,
        "font": "6C",
        "v": "V5",
        "french": "7b",
        "uiaa": "IX-",  # IRCRA prints VIII+/IX- here
        "yds": "5.12b",
    }


def test_anchors_are_documented_and_convert() -> None:
    assert len(grades.ANCHORS) >= 10
    for a in grades.ANCHORS:
        assert a.study and a.ref and a.protocol and a.value and a.n > 0
        assert a.discipline in ("sport", "boulder", "mixed")
        assert 10 <= a.ircra <= 28
        assert 100 < a.s20 < 200, a.study
    assert {a.discipline for a in grades.ANCHORS} == {"sport", "boulder", "mixed"}
    two_arm = next(a for a in grades.ANCHORS if a.study.startswith("Ferrer-Uris"))
    assert two_arm.s20 == pytest.approx(133.3 * model.duration_factor(5) / model.depth_factor(21))


def test_the_fit() -> None:
    line = grades.line()
    assert line.n == len(grades.ANCHORS)
    assert line.slope > 0
    assert line.intercept == pytest.approx(64.85, abs=0.05)
    assert line.slope == pytest.approx(3.582, abs=0.005)
    assert line.residual_sd == pytest.approx(11.7, abs=0.1)
    assert (line.low, line.high) == (14.2, 26.0)
    assert line.ircra(line.s20(20)) == pytest.approx(20)


def test_grade_from_strength_is_monotone_with_bands() -> None:
    values = [grades.grade_for_s20(s) for s in range(90, 200, 5)]
    assert all(b.ircra > a.ircra for a, b in itertools.pairwise(values))
    assert grades.grade_for_s20(100).band == "below"
    assert grades.grade_for_s20(140).band == "within"
    assert grades.grade_for_s20(190).band == "above"
    assert grades.grade_for_s20(100).label("font") == "< 5"
    assert grades.grade_for_s20(100).label("french") == "< 6b+"
    assert grades.grade_for_s20(100).as_dict("font")["band"] == "below"
    assert grades.grade_for_s20(190).label("font") == "> 8A"
    assert grades.grade_for_s20(190).label("french") == "> 8b+"


def test_grip_grades() -> None:
    reference = grades.grip_grade(1.0)
    assert reference.s20 == pytest.approx(100 * model.MARGIN)
    assert reference.band == "below"  # body weight on 20 mm: below the anchors' grades
    harder = grades.grip_grade(0.7)
    assert harder.ircra > grades.grip_grade(0.8).ircra > reference.ircra
    assert grades.grip_grade(0.7).label("font") == "7B+"
    with pytest.raises(GradeError):
        grades.grip_grade(0)
    assert grades.s20_for_grade(20) == pytest.approx(grades.line().s20(20))
