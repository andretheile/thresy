"""coach analysis cycle: now, the cycles against FIGO, the own pattern by phase, flags,
pregnancy (database; synthetic data from tests.analysis.cycle_synth)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.analysis import cycle_synth as cs
from thresy.analysis import cycle as cy

pytestmark = pytest.mark.db

ZONE = ZoneInfo("UTC")
D = cs.D
NOW = cs.UTC_NOON


def analyze(conn, day: date = D, **kw) -> dict:
    return cy.analyze(conn, day, zone=ZONE, now=NOW, **kw)


def test_now_cycles_and_the_own_pattern(conn) -> None:
    starts = cs.athlete(conn)
    cs.put_view(conn, D, cs.day_view(starts[-1], D, phase=4))
    r = analyze(conn)
    assert r["enabled"] is True and r["pregnancy"]["active"] is False
    now = r["now"]
    assert now["cycle_day"] == 22 and now["phase"] == "luteal"
    assert now["last_start"] == {
        "date": starts[-1],
        "source": "garmin",
        "period_days": 5,
        "log_id": None,
    }
    assert now["estimate"]["basis"] == "own_median" and now["estimate"]["cycle_days"] == 28
    assert now["expected_next_start"] == starts[-1] + timedelta(days=28)
    assert now["expected_range"] == {"from": D + timedelta(days=7), "to": D + timedelta(days=7)}
    assert now["estimate"]["ovulation_estimate"] == starts[-1] + timedelta(days=13)
    assert now["garmin_phase"] == "luteal" and now["garmin_predicted_start"] == D + timedelta(7)

    cyc = r["cycles"]
    assert cyc["lengths_days"] == [28, 28, 28, 28] and cyc["variation_days"] == 0
    assert cyc["figo"]["frequency_counts"]["normal"] == 4 and cyc["figo"]["regular"] is True

    pat = r["pattern"]
    assert pat["available"] is True and pat["n_cycles"] == 4 and pat["needed"] == 0
    luteal, follicular = pat["phases"]["luteal"], pat["phases"]["follicular"]
    # Luteal nights: HRV lower, resting HR, breathing and skin temperature higher than the
    # baseline, which holds both phases; the follicular nights the other way round.
    assert luteal["hrv_pct"]["mean"] < -3 and follicular["hrv_pct"]["mean"] > 3
    assert 1 < luteal["resting_hr_bpm"]["mean"] < 3 and follicular["resting_hr_bpm"]["mean"] < -1
    assert luteal["resp_rate_per_min"]["mean"] > 0.1 and luteal["skin_temp_c"]["mean"] > 0.1
    assert luteal["hrv_pct"]["n"] == 4 * 14 and luteal["hrv_pct"]["n_cycles"] == 4
    assert r["flags"] == [] and r["adjusts_recovery"] is True


def test_the_pattern_needs_three_cycles(conn) -> None:
    cs.athlete(conn, cycles=2)
    r = analyze(conn)
    assert r["now"]["phase"] == "luteal" and r["cycles"]["n"] == 2
    assert r["pattern"]["available"] is False and r["pattern"]["needed"] == 1
    assert r["pattern"]["phases"] is None  # not shown from fewer than 3 cycles
    assert r["adjusts_recovery"] is False
    assert r["cycles"]["figo"]["regular"] is None  # regularity from 3 cycles


def test_manual_starts_say_their_source(conn) -> None:
    starts = cs.athlete(conn, cycles=3, source="manual")
    r = analyze(conn)
    assert [s["source"] for s in r["starts"]] == ["manual"] * 4
    assert r["now"]["last_start"]["date"] == starts[-1] and r["pattern"]["available"] is True


def test_no_period_for_ninety_days_is_flagged_unless_explained(conn) -> None:
    last = D - timedelta(days=95)
    for k in range(4):
        cs.log(conn, last - timedelta(days=28 * (3 - k)))
    r = analyze(conn)
    assert [f["kind"] for f in r["flags"]] == ["no_period"]
    flag = r["flags"][0]
    assert flag["days"] == 95 and flag["last_start"] == last and "doctor" in flag["note"]
    assert r["now"]["phase"] is None and r["now"]["later_than_longest"] is True
    # A cycle without a bleed (hormonal contraception) explains it.
    cs.log(conn, D - timedelta(days=60), "none", "on the pill")
    assert analyze(conn)["flags"] == []


def test_frequency_and_regularity_against_figo(conn) -> None:
    day = date(2030, 1, 1)
    for length in (28, 22, 40, 45, 30):  # the last three: 40, 45, 30
        cs.log(conn, day)
        day += timedelta(days=length)
    cs.log(conn, day)
    r = analyze(conn, day + timedelta(days=3))
    assert r["cycles"]["lengths_days"] == [28, 22, 40, 45, 30]
    assert r["cycles"]["figo"]["frequency_counts"] == {
        "frequent": 1,
        "normal": 2,
        "infrequent": 2,
    }
    kinds = {f["kind"]: f for f in r["flags"]}
    assert set(kinds) == {"frequency", "regularity"}
    assert kinds["frequency"]["outside"] == 2 and kinds["frequency"]["cycles"] == [40, 45, 30]
    assert kinds["regularity"]["variation_days"] == 23
    assert "a signal, not a diagnosis" in kinds["regularity"]["note"]


def test_a_pregnancy_turns_phase_flags_and_adjustments_off(conn) -> None:
    last = D - timedelta(days=100)
    for k in range(4):
        cs.log(conn, last - timedelta(days=28 * (3 - k)))
    due = D + timedelta(days=180)
    cs.put_view(conn, D - timedelta(days=2), cs.pregnancy_view(last, D, due, 14))
    r = analyze(conn)
    assert r["pregnancy"] == {
        "active": True,
        "source": "garmin_day_view",
        "start": last,
        "due_date": due,
        "week": 14,
    }
    assert r["now"]["phase"] is None and r["flags"] == [] and r["adjusts_recovery"] is False


def test_the_pregnancy_snapshot_counts_while_fresh(conn) -> None:
    cs.log(conn, D - timedelta(days=100))
    snapshot = {"dueDate": (D + timedelta(days=150)).isoformat()}
    cs.put_snapshot(conn, snapshot, fetched_at=datetime(2030, 3, 3, 6, tzinfo=ZONE))
    assert analyze(conn)["pregnancy"]["source"] == "garmin_pregnancy_summary"
    # Fetched long ago (Garmin answers 204 once it ends, which never overwrites): not current.
    old = cy.load(conn, D + timedelta(days=30), zone=ZONE, wellness=False)
    assert old.pregnancy(D + timedelta(days=30)).active is False


def test_nothing_known_yet(conn) -> None:
    r = analyze(conn)
    assert r["now"]["last_start"] is None and r["now"]["phase"] is None
    assert r["cycles"]["n"] == 0 and r["flags"] == [] and r["pattern"]["n_cycles"] == 0
