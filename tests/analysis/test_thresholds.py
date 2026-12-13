"""Athlete thresholds: resolution by day and sport, observed fallbacks, zones in force, and
`coach athlete thresholds` with the agent's role."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import pytest

from tests import synthetic
from tests.tools.test_send import coach
from thresy import store
from thresy.analysis import thresholds as th
from thresy.analysis import zones

pytestmark = pytest.mark.db

D = date(2030, 5, 1)


@pytest.fixture
def env(test_db, tmp_path, monkeypatch) -> dict[str, str]:
    monkeypatch.chdir(tmp_path)  # no .env file
    return {"COACH_DATABASE_URL": test_db.agent_url, "COACH_TZ": "UTC"}


def ok(args: list[str], env: dict[str, str]) -> Any:
    result = coach([*args, "--json"], env)
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def runs_with_max_hr(conn, values: list[float], *, last: date = D) -> None:
    for i, hr in enumerate(values):
        day = last - timedelta(days=i * 3)
        store.upsert_activity(
            conn,
            synthetic.activity(
                9000 + i,
                start_local=f"{day} 07:00:00",
                start_gmt=f"{day} 07:00:00",
                maxHR=hr,
            ),
            source="test",
        )


def resting(conn, values: list[float], *, last: date = D) -> None:
    for i, hr in enumerate(values):
        conn.execute(
            "INSERT INTO wellness_daily (wake_date, resting_hr) VALUES (%s, %s)",
            (last - timedelta(days=i), hr),
        )


# Parsing and checking ---------------------------------------------------------------------------


def test_parse_value_accepts_paces_and_refuses_unit_mistakes() -> None:
    pace = th.METRICS["threshold_pace_s_per_km"]
    assert th.parse_value(pace, "4:05") == 245
    assert th.parse_value(pace, "4:05/km") == 245
    assert th.parse_value(pace, "245") == 245
    assert th.parse_value(th.METRICS["css_s_per_100m"], "1:45/100m") == 105
    with pytest.raises(th.ThresholdError, match="per km"):
        th.parse_value(pace, "1:45/100m")
    with pytest.raises(th.ThresholdError, match="outside"):
        th.parse_value(pace, "4.05")  # minutes, not seconds
    with pytest.raises(th.ThresholdError, match="not a pace"):
        th.parse_value(th.METRICS["max_hr"], "3:10")
    with pytest.raises(th.ThresholdError, match="outside"):
        th.parse_value(th.METRICS["max_hr"], "1900")
    with pytest.raises(th.ThresholdError, match="not a value"):
        th.parse_value(th.METRICS["ftp_w"], "high")
    assert th.parse_value(th.METRICS["max_hr"], "188bpm") == 188


def test_sports_and_sources() -> None:
    assert th.check_sport(th.METRICS["ftp_w"], None) == "ride"
    assert th.check_sport(th.METRICS["max_hr"], None) is None
    assert th.check_sport(th.METRICS["max_hr"], "all") is None
    assert th.check_sport(th.METRICS["lthr"], "Ride") == "ride"
    with pytest.raises(th.ThresholdError, match="is for run, walk"):
        th.check_sport(th.METRICS["threshold_pace_s_per_km"], "ride")
    with pytest.raises(th.ThresholdError, match="belongs to swim"):
        th.check_sport(th.METRICS["css_s_per_100m"], "all")
    with pytest.raises(th.ThresholdError, match="unknown metric"):
        th.check_metric("vo2")
    with pytest.raises(th.ThresholdError, match="unknown source"):
        th.check_source("guess")
    assert th.format_value("threshold_pace_s_per_km", 245) == "4:05/km"
    assert th.format_value("ftp_w", 251.4) == "251 W"


# Resolution -------------------------------------------------------------------------------------


def test_the_value_for_a_day(conn) -> None:
    th.add(conn, "lthr", 170, valid_from=date(2030, 1, 1))
    th.add(conn, "lthr", 174, valid_from=date(2030, 4, 1), note="test")
    th.add(conn, "lthr", 165, valid_from=date(2030, 3, 1), sport="ride")
    assert th.resolve(conn, "lthr", date(2029, 12, 31)) is None
    assert th.resolve(conn, "lthr", date(2030, 3, 31)).value == 170
    assert th.resolve(conn, "lthr", date(2030, 4, 1)).value == 174
    # The sport's own value comes first, even though the generic one is newer.
    assert th.resolve(conn, "lthr", date(2030, 4, 2), "ride").value == 165
    assert th.resolve(conn, "lthr", date(2030, 2, 1), "ride").value == 170
    assert th.resolve(conn, "lthr", date(2030, 4, 2), "run").value == 174
    # The same valid_from twice: the newer row wins (a correction).
    th.add(conn, "lthr", 175, valid_from=date(2030, 4, 1), source="estimate")
    found = th.resolve(conn, "lthr", date(2030, 4, 2))
    assert (found.value, found.source) == (175, "estimate")
    assert [t.value for t in th.history(conn, "lthr")] == [175, 174, 165, 170]
    assert [t.value for t in th.history(conn, "lthr", "all")] == [175, 174, 170]


def test_observed_fallbacks(conn) -> None:
    assert th.resolve(conn, "max_hr", D) is None
    runs_with_max_hr(conn, [170, 172, 175, 178])
    assert th.resolve(conn, "max_hr", D) is None  # fewer than 5 activities
    runs_with_max_hr(conn, [170, 172, 175, 178, 181, 240])
    found = th.resolve(conn, "max_hr", D)
    assert found.source == "observed" and found.n == 6 and found.id is None
    assert 181 <= found.value < 240  # the 98th percentile, not the faulty spike
    assert "p98" in found.basis
    assert th.resolve(conn, "max_hr", D, observe=False) is None
    # Outside the 365 days nothing is observed.
    assert th.resolve(conn, "max_hr", D + timedelta(days=400)) is None
    # A stored value wins.
    th.add(conn, "max_hr", 186, valid_from=date(2030, 1, 1))
    assert th.resolve(conn, "max_hr", D).source == "manual"

    resting(conn, [48, 50, 49, 51, 47, 50])
    assert th.resolve(conn, "resting_hr", D) is None  # fewer than 7 days
    resting(conn, [52], last=D - timedelta(days=6))
    found = th.resolve(conn, "resting_hr", D)
    assert (found.value, found.source, found.n) == (50, "observed", 7)


def test_all_in_force_lists_stored_and_observed(conn) -> None:
    runs_with_max_hr(conn, [180] * 5)
    th.add(conn, "ftp_w", 240, valid_from=date(2030, 1, 1), sport="ride")
    th.add(conn, "ftp_w", 230, valid_from=date(2029, 1, 1), sport="ride")
    found = th.all_in_force(conn, D)
    assert [(t.metric, t.value, t.source) for t in found] == [
        ("max_hr", 180, "observed"),
        ("ftp_w", 240, "manual"),
    ]


def test_zones_in_force(conn) -> None:
    th.add(conn, "max_hr", 190, valid_from=date(2030, 1, 1))
    th.add(conn, "resting_hr", 50, valid_from=date(2030, 1, 1))
    th.add(conn, "threshold_pace_s_per_km", 300, valid_from=date(2030, 1, 1), sport="run")
    run = zones.zones_in_force(conn, "run", D)
    assert run.hr.model == "pct_max_hr" and run.hr.source == "manual"
    assert run.hr.zones[1].low == 114  # 60 % of 190
    assert run.pace.zones[-1].high == 300 and run.power is None
    assert run.missing == {"power": "no ftp_w stored for run"}
    hrr = zones.zones_in_force(conn, "run", D, hr_model="hrr")
    assert [t.metric for t in hrr.hr.basis] == ["max_hr", "resting_hr"]
    ride = zones.zones_in_force(conn, "ride", D, hr_model="pct_lthr")
    assert ride.hr is None and ride.missing["hr"] == "no lthr stored"
    assert ride.missing["pace"] == "pace zones are for run and walk"
    data = run.as_dict()
    assert data["hr"]["zones"][0] == {"zone": 1, "name": "Z1", "low_bpm": None, "high_bpm": 114}
    assert data["hr"]["basis"][0]["metric"] == "max_hr"
    with pytest.raises(ValueError, match="unknown heart-rate model"):
        zones.zones_in_force(conn, "run", D, hr_model="karvonen")


# The command, with the agent's role -------------------------------------------------------------


def test_the_agent_sets_shows_and_deletes_thresholds(conn, env) -> None:
    stored = ok(
        ["athlete", "thresholds", "set", "threshold_pace_s_per_km", "4:05", "--from", "2030-04-01",
         "--note", "10 km race"],
        env,
    )["threshold"]  # fmt: skip
    assert stored["sport"] == "run" and stored["value"] == 245 and stored["text"] == "4:05/km"
    assert stored["valid_from"] == "2030-04-01" and stored["source"] == "manual"
    ok(["athlete", "thresholds", "set", "max_hr", "189", "--from", "2030-01-01"], env)
    ok(["athlete", "thresholds", "set", "ftp_w", "250", "--from", "2030-01-01"], env)

    shown = ok(["athlete", "thresholds", "show", "--sport", "run", "--day", "2030-05-01"], env)
    assert shown["day"] == "2030-05-01" and shown["sport"] == "run"
    assert {t["metric"]: t["value"] for t in shown["thresholds"]} == {
        "max_hr": 189,
        "threshold_pace_s_per_km": 245,
    }
    assert shown["zones"]["hr"]["model"] == "pct_max_hr"
    assert shown["zones"]["pace"]["zones"][-1]["high_s_per_km"] == 245
    assert shown["zones"]["power"] is None  # ftp_w is for rides

    everything = ok(["athlete", "thresholds", "show", "--day", "2030-05-01"], env)
    assert everything["zones"] is None
    assert [t["metric"] for t in everything["thresholds"]] == [
        "max_hr", "threshold_pace_s_per_km", "ftp_w",
    ]  # fmt: skip
    before = ok(["athlete", "thresholds", "show", "--day", "2030-03-01"], env)["thresholds"]
    assert "threshold_pace_s_per_km" not in {t["metric"] for t in before}

    history = ok(["athlete", "thresholds", "history", "max_hr"], env)["thresholds"]
    assert [t["value"] for t in history] == [189]
    deleted = ok(["athlete", "thresholds", "delete", str(history[0]["id"])], env)["deleted"]
    assert deleted["metric"] == "max_hr"
    assert ok(["athlete", "thresholds", "history", "max_hr"], env)["thresholds"] == []

    text = coach(["athlete", "thresholds", "show", "--sport", "run", "--day", "2030-05-01"], env)
    assert text.exit_code == 0, text.output
    assert "4:05/km" in text.output and "pace zones (pct_threshold_pace" in text.output
    assert "no hr zones: no max_hr stored or observed" in text.output


def test_the_command_refuses_bad_input(conn, env) -> None:
    for args, code, message in [
        (["set", "max_hr", "1900"], 2, "outside"),
        (["set", "pace", "4:05"], 2, "unknown metric"),
        (["set", "threshold_pace_s_per_km", "4:05", "--sport", "swim"], 2, "is for run"),
        (["set", "max_hr", "180", "--source", "guess"], 2, "unknown source"),
        (["set", "max_hr", "180", "--from", "someday"], 1, "not a date"),
        (["show", "--sport", "running"], 2, "unknown sport"),
        (["show", "--sport", "run", "--hr-model", "karvonen"], 2, "unknown --hr-model"),
        (["delete", "12345"], 1, "no threshold #12345"),
    ]:
        result = coach(["athlete", "thresholds", *args, "--json"], env)
        assert result.exit_code == code, (args, result.output)
        assert message in json.loads(result.output)["error"], args


def test_the_read_only_role_may_not_write(conn, test_db, tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    env = {"COACH_DATABASE_URL": test_db.ro_url, "COACH_TZ": "UTC"}
    result = coach(["athlete", "thresholds", "set", "max_hr", "185", "--json"], env)
    assert result.exit_code == 1
    assert "may not change the thresholds" in json.loads(result.output)["error"]
    assert ok(["athlete", "thresholds", "history"], env)["thresholds"] == []
