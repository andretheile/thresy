"""Dates and periods shared by the evaluations: weeks, months, seasons, year over year.

Weeks run Monday to Sunday; a month is a calendar month (``2030-04``); a season is a calendar
year. Moving a date by whole years turns 29 February into 28 February. Standard library only.
"""

from __future__ import annotations

from datetime import date, timedelta

from thresy.analysis.errors import AnalysisError


def change_pct(now: float | None, before: float | None) -> float | None:
    """``(now - before) / before`` in percent, one decimal; None without a base."""
    if now is None or not before:
        return None
    return round((now - before) / before * 100, 1)


def shift_year(day: date, years: int) -> date:
    """``day`` moved by whole years (29 February becomes 28 February)."""
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def same_day_last_year(day: date) -> date:
    """The same calendar day a year earlier (28 February for 29 February)."""
    return shift_year(day, -1)


def monday_of(day: date) -> date:
    """The Monday of ``day``'s week."""
    return day - timedelta(days=day.weekday())


def month_start(day: date) -> date:
    """The first day of ``day``'s month."""
    return day.replace(day=1)


def month_end(day: date) -> date:
    """The last day of ``day``'s month."""
    first_next = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    return first_next - timedelta(days=1)


def month_key(day: date) -> str:
    """``2030-04`` for any day of April 2030."""
    return f"{day.year:04d}-{day.month:02d}"


def months_back(today: date, months: int) -> date:
    """The first day of the month ``months - 1`` months before ``today``'s month, so that
    ``months`` calendar months end with the current one."""
    if months < 1:
        raise AnalysisError("--months must be at least 1")
    index = today.year * 12 + today.month - 1 - (months - 1)
    return date(index // 12, index % 12 + 1, 1)


def month_list(first: date, last: date) -> list[str]:
    """Every month from ``first`` to ``last`` as :func:`month_key` strings."""
    out = []
    index = first.year * 12 + first.month - 1
    end = last.year * 12 + last.month - 1
    while index <= end:
        out.append(f"{index // 12:04d}-{index % 12 + 1:02d}")
        index += 1
    return out


def season(day: date) -> tuple[date, date]:
    """The calendar year of ``day`` as ``(1 January, 31 December)``: a season, in the fitness
    evaluations."""
    return date(day.year, 1, 1), date(day.year, 12, 31)
