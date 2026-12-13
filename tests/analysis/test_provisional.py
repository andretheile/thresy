"""Whether a day's resting heart rate is provisional (no database)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from thresy.analysis import provisional as pv

ZONE = ZoneInfo("Europe/Berlin")  # UTC+1 in January
TODAY = date(2030, 1, 10)


def _local(*args: int) -> datetime:
    return datetime(*args, tzinfo=ZONE)


def test_without_a_record_only_today_and_later_are_provisional() -> None:
    assert pv.is_provisional(TODAY, today=TODAY, fetched_at=None, zone=ZONE, after_h=12)
    assert pv.is_provisional(date(2030, 1, 11), today=TODAY, fetched_at=None, zone=ZONE, after_h=12)
    assert not pv.is_provisional(
        date(2030, 1, 9), today=TODAY, fetched_at=None, zone=ZONE, after_h=12
    )


def test_a_record_says_whether_the_stats_were_fetched_late_enough() -> None:
    day = date(2030, 1, 9)

    def check(fetched: datetime) -> bool:
        return pv.is_provisional(day, today=TODAY, fetched_at=fetched, zone=ZONE, after_h=12)

    assert check(_local(2030, 1, 9, 21, 0))  # during the day
    assert check(_local(2030, 1, 10, 11, 59))  # after midnight, before the 12 h
    assert not check(_local(2030, 1, 10, 12, 0))
    # an old day whose stats were never fetched again after it ended stays provisional
    assert pv.is_provisional(
        date(2030, 1, 2), today=TODAY, fetched_at=_local(2030, 1, 2, 9), zone=ZONE, after_h=12
    )
    # today can never be final yet
    assert pv.is_provisional(
        TODAY, today=TODAY, fetched_at=_local(2030, 1, 10, 23), zone=ZONE, after_h=12
    )


def test_stats_at_reads_the_sync_state() -> None:
    state = {
        "2030-01-09": {"checked_at": "2030-01-10T11:00:00+00:00",
                       "stats_at": "2030-01-10T11:00:00+00:00"},
        "2030-01-08": {"checked_at": "2030-01-08T10:00:00+00:00"},
        "2030-01-07": {"stats_at": "not a time"},
        "2030-01-06": {"stats_at": "2030-01-07T12:00:00"},
    }  # fmt: skip
    assert pv.stats_at(state, date(2030, 1, 9)) == datetime(2030, 1, 10, 11, tzinfo=UTC)
    assert pv.stats_at(state, date(2030, 1, 8)) is None
    assert pv.stats_at(state, date(2030, 1, 7)) is None
    assert pv.stats_at(state, date(2030, 1, 6)) == datetime(2030, 1, 7, 12, tzinfo=UTC)
    assert pv.stats_at(None, date(2030, 1, 9)) is None
    assert pv.stats_at(["x"], date(2030, 1, 9)) is None
    # the 9th was fetched at 12:00 Berlin time the next day and the 6th at 13:00: both final;
    # the 8th has no stats time and is not today; the 10th is today
    days = [date(2030, 1, d) for d in (6, 8, 9, 10)]
    assert pv.provisional_days(state, days, today=TODAY, zone=ZONE, after_h=12) == {TODAY}
    assert pv.provisional_days(state, days, today=TODAY, zone=ZONE, after_h=13) == {
        date(2030, 1, 9),
        TODAY,
    }


def test_final_after_h_follows_the_sync_setting(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)  # no .env
    monkeypatch.delenv("COACH_SYNC_STEPS_FINAL_AFTER_H", raising=False)
    assert pv.final_after_h() == 12
    monkeypatch.setenv("COACH_SYNC_STEPS_FINAL_AFTER_H", "6")
    assert pv.final_after_h() == 6
