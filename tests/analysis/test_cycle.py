"""thresy.analysis.cycle: Garmin's cycle payloads, the period starts from Garmin and the log,
the phase of a day. Synthetic payloads in Garmin's shapes (tests.analysis.cycle_synth)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.analysis import cycle_synth as cs
from thresy.analysis import cycle as cy

UTC = cs.UTC_NOON.tzinfo
D = cs.D


def entry(id_: int, day: date, kind: str = "period_start") -> cy.LogEntry:
    return cy.LogEntry(id=id_, day=day, kind=kind, note=None)


# Garmin payloads --------------------------------------------------------------------------------


def test_a_day_view_gives_the_start_the_phase_and_the_prediction() -> None:
    start = date(2030, 1, 10)
    g = cy.parse_garmin("menstrual", cs.day_view(start, date(2030, 1, 30), phase=4))
    assert g.starts == {start: 5} and g.predicted_starts == ()
    assert g.cycle_start == start and g.day_in_cycle == 21 and g.period_days == 5
    assert g.phase_code == 4 and g.phase == "luteal"
    assert g.predicted_cycle_days == 28 and g.pregnant is False
    # A predicted cycle start is not a start.
    guess = cy.parse_garmin("menstrual", cs.day_view(start, start, predicted=True, phase=1))
    assert guess.starts == {} and guess.predicted_starts == (start,)


def test_a_pregnancy_in_the_day_view() -> None:
    start, due = date(2030, 1, 1), date(2030, 10, 8)
    g = cy.parse_garmin("menstrual", cs.pregnancy_view(start, date(2030, 3, 1), due, 9))
    assert g.pregnant is True and g.pregnancy_start == start and g.due_date == due
    assert g.pregnancy_week == 9 and g.starts == {} and g.phase == "pregnancy"
    assert g.predicted_cycle_days is None and g.cycle_start is None


def test_the_calendar_lists_starts_predictions_and_pregnancies() -> None:
    raw = cs.calendar([(date(2030, 1, 1), 5), (date(2030, 1, 29), None)], [date(2030, 2, 26)])
    raw["cycleSummaries"].append(
        {"startDate": "2029-06-01", "pregnancyCycle": True, "dueDate": "2030-03-08"}
    )
    g = cy.parse_garmin("menstrual_history", raw)
    assert g.starts == {date(2030, 1, 1): 5, date(2030, 1, 29): None}
    assert g.predicted_starts == (date(2030, 2, 26),)
    assert g.pregnancy_start == date(2029, 6, 1) and g.due_date == date(2030, 3, 8)


@pytest.mark.parametrize(
    ("feed", "raw"),
    [
        ("menstrual", None),
        ("menstrual", {}),
        ("menstrual", {"daySummary": None, "dayLog": None}),  # "No Period" mode
        ("menstrual", {"daySummary": "?"}),
        ("menstrual", {"daySummary": {"startDate": "soon", "currentPhase": "two"}}),
        ("menstrual", []),
        ("menstrual_history", {"cycleSummaries": None}),
        ("menstrual_history", {"cycleSummaries": [None, 3, {"startDate": None}]}),
        ("menstrual_history", "x"),
        ("pregnancy_summary", {}),
        ("pregnancy_summary", None),
    ],
)
def test_unexpected_shapes_give_empty_fields(feed: str, raw: object) -> None:
    g = cy.parse_garmin(feed, raw)
    assert g.starts == {} and g.cycle_start is None and g.phase is None and not g.pregnant


def test_dates_as_objects_and_timestamps_are_read() -> None:
    raw = {
        "daySummary": {
            "startDate": {"date": "2030-01-10", "localDate": "2030-01-10"},
            "dayInCycle": 3.0,
            "currentPhase": 1,
            "periodLength": True,  # not a number
        }
    }
    g = cy.parse_garmin("menstrual", raw)
    assert g.starts == {date(2030, 1, 10): None} and g.day_in_cycle == 3
    history = {"cycleSummaries": [{"startDate": "2030-01-10T00:00:00.0", "periodLength": 4}]}
    assert cy.parse_garmin("menstrual_history", history).starts == {date(2030, 1, 10): 4}
    with pytest.raises(ValueError, match="not a cycle feed"):
        cy.parse_garmin("stress", {})


def test_the_pregnancy_snapshot() -> None:
    active = cy.parse_garmin(
        "pregnancy_summary",
        {"dueDate": "2030-10-08", "pregnancyCycleStartDate": "2030-01-01"},
    )
    assert active.pregnant is True and active.due_date == date(2030, 10, 8)
    ended = cy.parse_garmin(
        "pregnancy_summary", {"dueDate": "2030-10-08", "deliveryDate": "2030-10-01"}
    )
    assert ended.pregnant is False and ended.pregnancy_ended is True


# Starts -----------------------------------------------------------------------------------------


def test_a_logged_start_wins_over_garmin_within_three_days() -> None:
    garmin = [
        (date(2030, 1, 1), 5, date(2030, 1, 1)),
        (date(2030, 1, 30), 4, date(2030, 1, 30)),
        (date(2030, 2, 27), 5, date(2030, 2, 27)),
    ]
    log = [entry(1, date(2030, 2, 1)), entry(2, date(2030, 2, 20))]
    starts = cy.merge_starts(garmin, log)
    assert [(s.day, s.source) for s in starts] == [
        (date(2030, 1, 1), "garmin"),
        (date(2030, 2, 1), "manual"),  # replaces Garmin's 2030-01-30 (2 days apart)
        (date(2030, 2, 20), "manual"),  # 7 days from Garmin's: both kept
        (date(2030, 2, 27), "garmin"),
    ]
    assert starts[1].log_id == 1 and starts[0].period_days == 5


def test_the_newer_report_wins_and_a_period_end_gives_the_length() -> None:
    # Garmin moved a start: the old day views keep the old date.
    garmin = [(date(2030, 1, 3), 5, date(2030, 1, 5)), (date(2030, 1, 1), 6, date(2030, 1, 20))]
    assert [(s.day, s.period_days) for s in cy.merge_starts(garmin, [])] == [(date(2030, 1, 1), 6)]
    # A later log entry replaces an earlier one nearby; a period end sets the length.
    log = [
        entry(1, date(2030, 1, 2)),
        entry(2, date(2030, 1, 1)),
        entry(3, date(2030, 1, 5), "period_end"),
    ]
    starts = cy.merge_starts([], log)
    assert [(s.day, s.log_id, s.period_days) for s in starts] == [(date(2030, 1, 1), 2, 5)]


def test_the_phase_boundaries() -> None:
    phases = [cy.phase_of(day, 28) for day in range(1, 31)]
    assert phases[:5] == ["menstrual"] * 5
    assert phases[5:11] == ["follicular"] * 6  # days 6-11
    assert phases[11:14] == ["around_ovulation"] * 3  # days 12-14: ovulation on day 14
    assert phases[14:28] == ["luteal"] * 14  # the 14 days before the next start
    assert phases[28:] == ["luteal", "luteal"]  # late: stays luteal
    assert cy.phase_of(6, 28, period_days=7) == "menstrual"
    assert cy.phase_of(8, 21) == "luteal" and cy.phase_of(7, 21) == "around_ovulation"
    assert [cy.figo_frequency(n) for n in (23, 24, 38, 39)] == [
        "frequent",
        "normal",
        "normal",
        "infrequent",
    ]


def test_cycles_with_a_long_gap_no_bleed_or_a_pregnancy_are_not_counted() -> None:
    log = [
        entry(1, date(2030, 1, 1)),
        entry(2, date(2030, 1, 29)),
        entry(3, date(2030, 2, 10), "none"),
        entry(4, date(2030, 3, 1)),
        entry(5, date(2030, 7, 1)),
        entry(6, date(2030, 7, 29)),
    ]
    model = cy.CycleModel(date(2030, 8, 1), log, [])
    assert [(c.days, c.counted, c.why_not) for c in model.cycles] == [
        (28, True, None),
        (31, False, "no bleed logged in it"),
        (122, False, "longer than 90 days"),
        (28, True, None),
    ]
    assert model.lengths() == [28, 28]


def test_the_phase_of_a_day() -> None:
    starts = [date(2030, 1, 1) + timedelta(days=30 * k) for k in range(4)]
    model = cy.CycleModel(date(2030, 4, 20), [entry(k, s) for k, s in enumerate(starts)], [])
    assert model.lengths() == [30, 30, 30]
    # In a finished cycle from its actual length, in the current one from the median.
    assert model.phase_on(date(2030, 1, 16))["phase"] == "around_ovulation"  # day 16 of 30
    assert model.phase_on(date(2030, 1, 17))["phase"] == "luteal"
    now = model.phase_on(date(2030, 4, 20))  # day 20 of an expected 30
    assert now["phase"] == "luteal" and now["basis"] == "own_median" and now["cycle_day"] == 20
    # Later than the longest cycle: no phase.
    late = cy.CycleModel(date(2030, 5, 5), model.log, [])
    assert late.phase_on(date(2030, 5, 5)) is None
    # No start known: none.
    assert cy.CycleModel(D, [], []).phase_on(D) is None


def test_garmins_prediction_until_the_athlete_has_own_cycles() -> None:
    start = D - timedelta(days=20)
    payloads = [
        {"feed": "menstrual", "key": d.isoformat(), "day": d, "raw": cs.day_view(start, d,
                                                                                 phase=4)}
        for d in (start, D)
    ]  # fmt: skip
    model = cy.CycleModel(D, [], payloads)
    assert model.starts == [cy.Start(day=start, source="garmin", period_days=5)]
    on = model.phase_on(D)
    assert on["basis"] == "garmin_predicted_cycle_length" and on["phase"] == "luteal"
    now = cy.now_part(model, D)
    assert now["garmin_phase"] == "luteal" and now["garmin_predicted_start"] == start + timedelta(
        days=28
    )
    assert now["expected_range"] is None and now["estimate"]["cycles"] == 0
