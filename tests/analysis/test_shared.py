"""The helpers every group of evaluations shares: sports, distances, periods, command text."""

from __future__ import annotations

from datetime import date

import pytest

from thresy.analysis import periods, shared
from thresy.analysis.commands import common
from thresy.analysis.errors import AnalysisError


def test_parse_sports() -> None:
    assert shared.parse_sports(None) is None
    assert shared.parse_sports("all") is None
    assert shared.parse_sports(" Run, ride,run ") == ["run", "ride"]
    with pytest.raises(ValueError, match="empty"):
        shared.parse_sports(",")
    with pytest.raises(ValueError, match="unknown sport cycling"):
        shared.parse_sports("run,cycling")
    assert shared.sports_label(None) == "all" and shared.sports_label(("run",)) == ["run"]
    assert shared.sport_clause(None) == ("true", [])
    assert shared.sport_clause(["run"], "a.sport") == ("a.sport = ANY(%s)", [["run"]])


def test_check_sport() -> None:
    assert shared.check_sport(None, ("run", "ride"), "bests") == "run"
    assert shared.check_sport(" Ride", ("run", "ride"), "bests") == "ride"
    with pytest.raises(AnalysisError, match="bests covers run"):
        shared.check_sport("swim", ("run",), "bests")
    with pytest.raises(AnalysisError, match="unknown sport"):
        shared.check_sport("bike", ("run",), "bests")


def test_distances_and_durations() -> None:
    assert shared.parse_distance("5k") == 5000 and shared.parse_distance("half") == 21097.5
    assert shared.parse_distance("400") == 400 and shared.parse_distance("21,1") == 21100
    assert shared.parse_distance("1mi") == pytest.approx(1609.344)
    assert shared.parse_duration("20min") == 1200 and shared.parse_duration("1h") == 3600
    assert shared.parse_duration("30s") == 30
    with pytest.raises(AnalysisError):
        shared.parse_distance("far")
    assert shared.distance_label(5000) == "5 km" and shared.duration_label(1200) == "20 min"


def test_json_numbers_are_null_unless_a_number() -> None:
    sql = shared.raw_number("minTemperature", None)
    assert "jsonb_typeof(raw->'minTemperature') = 'number'" in sql
    assert shared.raw_number("x").count("a.raw") == 2
    assert "raw_sleep->'dailySleepDTO'" in shared.json_number("raw_sleep->'dailySleepDTO'", "x")
    with pytest.raises(ValueError, match="plain key"):
        shared.raw_number("x'); DROP TABLE runs; --")
    with pytest.raises(ValueError, match="plain alias"):
        shared.raw_number("x", "a; --")


def test_statistics() -> None:
    assert shared.median([3, None, float("nan"), 1, 2]) == 2 and shared.median([]) is None
    xs = [0, 1, 2, 3, 4, 5, 6]
    assert shared.theil_sen(xs, [0, 1, 2, 3, 4, 5, 60]) == 1.0  # one wild value moves nothing
    assert shared.theil_sen([1, 1], [0, 5]) is None


def test_periods() -> None:
    assert periods.change_pct(110, 100) == 10.0 and periods.change_pct(5, 0) is None
    assert periods.same_day_last_year(date(2032, 2, 29)) == date(2031, 2, 28)
    assert periods.monday_of(date(2030, 3, 10)) == date(2030, 3, 4)
    assert periods.month_end(date(2030, 12, 5)) == date(2030, 12, 31)
    assert periods.month_end(date(2032, 2, 1)) == date(2032, 2, 29)
    assert periods.months_back(date(2030, 2, 14), 3) == date(2029, 12, 1)
    assert periods.month_list(date(2029, 12, 31), date(2030, 2, 1)) == [
        "2029-12",
        "2030-01",
        "2030-02",
    ]
    with pytest.raises(AnalysisError):
        periods.months_back(date(2030, 2, 14), 0)


def test_command_text_helpers() -> None:
    assert common.quantity(1, "day") == "1 day" and common.quantity(0, "day") == "0 days"
    assert common.quantity(1, "activity", "activities") == "1 activity"
    assert common.quantity(2, "activity", "activities") == "2 activities"
    assert common.sport_text("all") == "every sport"
    assert common.sport_text(["run", "ride"]) == "run, ride"

    @common.doc_help
    def command() -> None:
        """First line
        goes on.

        Second paragraph."""

    assert command.__doc__ == "First line goes on.\n\nSecond paragraph."


def test_date_window() -> None:
    assert common.date_window(7, "2030-03-10", default_days=28) == (date(2030, 3, 10), 7)
    assert common.date_window(None, None, "2030-03-01", "2030-03-10", default_days=28) == (
        date(2030, 3, 10),
        10,
    )
    with pytest.raises(ValueError, match="not both"):
        common.date_window(7, None, "2030-03-01", default_days=28)
    with pytest.raises(ValueError, match="lies after"):
        common.date_window(None, None, "2030-03-11", "2030-03-10", default_days=28)
    with pytest.raises(ValueError, match="1 to 3660"):
        common.date_window(0, "2030-03-10", default_days=28)


def test_times_are_rounded_before_they_are_split() -> None:
    from thresy.analysis import fmt, plots
    from thresy.analysis.output import speed_cell

    assert plots.minutes_text(4.99999) == "5:00" and plots.minutes_text(3 + 55.5 / 60) == "3:56"
    assert fmt.pace(1000 / (5000 / 1180)) == "3:56" and speed_cell(5000 / 1180, "run") == "3:56"
    assert fmt.duration(3599.6) == "1:00:00"
