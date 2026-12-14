"""thresy.analysis.lifestyle: Garmin's lifestyle logging, the log and the merge (synthetic)."""

from __future__ import annotations

from datetime import date, time

import pytest

from tests.analysis import lifestyle_synth as ls_synth
from tests.analysis.lifestyle_synth import (
    ALCOHOL,
    HEALTHY_MEALS,
    ILLNESS,
    LATE_CAFFEINE,
    LATE_MEALS,
    MORNING_CAFFEINE,
    behaviour,
    day_log,
)
from thresy.analysis import lifestyle as ls

E = date(2030, 3, 3)  # an evening


def test_parse_garmin_reads_logged_behaviours_and_amounts() -> None:
    raw = day_log(
        E,
        behaviour(ALCOHOL, amounts=[("BEER", 2), ("WINE", 1)]),
        behaviour(LATE_CAFFEINE, "NO"),
        behaviour(LATE_MEALS),
        behaviour(ILLNESS, None),
        behaviour(MORNING_CAFFEINE, amounts=[("COFFEE", 2)]),
    )
    found = {b.behaviour_id: b for b in ls.parse_garmin(raw)}
    alcohol = found[1]
    assert alcohol.logged is True and alcohol.amount == 3 and alcohol.kind == "alcohol"
    assert alcohol.sub_types == ("BEER", "WINE") and alcohol.category == "LIFESTYLE"
    assert found[42].logged is False and found[42].amount is None
    assert found[42].kind == "caffeine_late"
    assert found[6].kind == "late_meal" and found[6].amount is None
    assert found[35].logged is None and found[35].kind is None
    assert found[2].kind is None  # morning caffeine is no kind of the log


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {},
        {"dailyLogsReport": None},
        {"dailyLogsReport": []},
        {"dailyLogsReport": "?"},
        {"dailyLogsReport": [None, 3, "x"]},
        [],
    ],
)
def test_parse_garmin_never_fails(raw) -> None:
    assert ls.parse_garmin(raw) == []


def test_parse_garmin_tolerates_odd_entries() -> None:
    raw = {
        "dailyLogsReport": [
            {"name": "Alcohol", "logStatus": "YES", "details": [{"amount": "2"}, {"amount": 1}]},
            {"behaviourId": True, "name": "Late Meals", "logStatus": "YES", "details": "x"},
            {"behaviourId": 1, "logStatus": "NO", "details": [{"subTypeName": "BEER"}]},
            {"behaviourId": 900001, "name": "Custom", "logStatus": "YES",
             "details": [{"amount": 1}], "category": "CUSTOM"},
        ]
    }  # fmt: skip
    first, second, third, custom = ls.parse_garmin(raw)
    assert first.behaviour_id is None and first.kind == "alcohol" and first.amount == 1
    assert second.behaviour_id is None and second.kind == "late_meal"
    assert third.logged is False and third.amount is None and third.sub_types == ()
    assert custom.kind is None and custom.amount == 1


def test_a_bare_list_is_read() -> None:
    assert [b.kind for b in ls.parse_garmin([behaviour(ALCOHOL, amounts=[("BEER", 1)])])] == [
        "alcohol"
    ]


def test_merge_manual_replaces_garmin_of_the_same_kind() -> None:
    manual = [
        ls.Entry(day=E, kind="alcohol", source="manual", id=7, amount=4, at=time(21, 0)),
        ls.Entry(day=E, kind="other", source="manual", id=8, note="a party next door"),
    ]
    garmin = {
        E: ls.parse_garmin(
            day_log(
                E,
                behaviour(ALCOHOL, amounts=[("BEER", 2)]),
                behaviour(LATE_MEALS),
                behaviour(LATE_CAFFEINE, "NO"),
                behaviour(ILLNESS),
                behaviour(HEALTHY_MEALS),
            )
        ),
        date(2030, 3, 1): ls.parse_garmin(day_log(date(2030, 3, 1), behaviour(ALCOHOL, "NO"))),
    }
    evenings = ls.merge(manual, garmin)
    assert list(evenings) == [E]  # an evening with nothing logged YES is left out
    ev = evenings[E]
    assert [(e.kind, e.source, e.amount) for e in ev.entries] == [
        ("alcohol", "manual", 4),
        ("late_meal", "garmin", None),
        ("other", "manual", None),
    ]
    assert ev.kinds == ["alcohol", "late_meal", "other"]
    assert [b.name for b in ev.garmin_other] == ["Illness", "Healthy Meals"]
    d = ev.as_dict()
    assert d["wake_date"] == date(2030, 3, 4)
    assert d["entries"][0]["time_local"] == "21:00" and d["entries"][0]["unit"] == "standard drinks"
    assert ev.entries[0].text() == "alcohol (4 standard drinks, 21:00)"
    assert ev.entries[1].text() == "late_meal (in Garmin)"
    assert ev.entries[2].text() == "other: a party next door"
    one = ls.Entry(day=E, kind="caffeine_late", source="manual", amount=1)
    assert one.text() == "caffeine_late (1 serving)"


def test_checks() -> None:
    assert ls.check_kind("Late-Meal") == "late_meal"
    with pytest.raises(ls.LifestyleError, match="unknown kind"):
        ls.check_kind("wine")
    assert ls.check_amount("alcohol", 2.5) == 2.5
    with pytest.raises(ls.LifestyleError, match="takes no amount"):
        ls.check_amount("late_meal", 1)
    with pytest.raises(ls.LifestyleError, match="positive"):
        ls.check_amount("alcohol", 0)
    with pytest.raises(ls.LifestyleError, match="looks like a mistake"):
        ls.check_amount("alcohol", 60)
    assert ls.check_time("21:30") == time(21, 30) and ls.check_time(None) is None
    with pytest.raises(ls.LifestyleError, match="not a time of day"):
        ls.check_time("9pm")
    with pytest.raises(ls.LifestyleError, match="needs a --note"):
        ls.check_note("other", "  ")
    assert ls.check_note("stress", "  a  deadline ") == "a deadline"


@pytest.mark.db
def test_the_log_and_garmin_from_the_database(conn) -> None:
    entry, new = ls.add(conn, E, "alcohol", amount=3, at=time(22, 15), note="a birthday")
    assert new and entry.id and entry.amount == 3.0 and entry.at == time(22, 15)
    again, new = ls.add(conn, E, "alcohol", amount=5)
    assert not new and again.id == entry.id and again.amount == 3.0
    first_other, _ = ls.add(conn, E, "other", note="noise")
    second_other, new = ls.add(conn, E, "other", note="a late call")
    assert new and second_other.id != first_other.id
    ls_synth.put_garmin(conn, E, behaviour(ALCOHOL, amounts=[("BEER", 1)]), behaviour(LATE_MEALS))
    ev = ls.evenings(conn, E, E)[E]
    assert [(e.kind, e.source) for e in ev.entries] == [
        ("alcohol", "manual"),
        ("late_meal", "garmin"),
        ("other", "manual"),
        ("other", "manual"),
    ]
    gone = ls.delete(conn, entry.id)
    assert gone.kind == "alcohol"
    assert [e.source for e in ls.evenings(conn, E, E)[E].entries][:1] == ["garmin"]
    with pytest.raises(ls.LifestyleError, match="no lifestyle log entry #999"):
        ls.delete(conn, 999)


@pytest.mark.db
def test_the_table_refuses_bad_rows(conn) -> None:
    import psycopg

    for kind, amount, note in (("wine", None, None), ("other", None, " "), ("late_meal", 2, None)):
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            ls_synth.log(conn, E, kind, amount=amount, note=note)
