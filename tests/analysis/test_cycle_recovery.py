"""The recovery evaluations with the menstrual cycle: hrv and rhr name the phase and the usual
shift, readiness and illness-watch take the shift out before their thresholds. Without
tracking, or with fewer than 3 cycles, every output stays as it was (database; synthetic data
from tests.analysis.cycle_synth)."""

from __future__ import annotations

import json
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.analysis import cycle_synth as cs
from tests.analysis.recovery_synth import stats_final
from tests.tools.test_send import coach
from thresy.analysis import cycle as cy
from thresy.analysis import hrv as hv
from thresy.analysis import illness as il
from thresy.analysis import readiness as rd
from thresy.analysis import rhr as rh

pytestmark = pytest.mark.db

ZONE = ZoneInfo("UTC")
D = cs.D
NOW = cs.UTC_NOON


def model(conn) -> cy.CycleModel | None:
    return cy.recovery_context(conn, D, zone=ZONE, now=NOW)


def watch(conn, cycle=None) -> dict:
    return il.watch(conn, D, 7, zone=ZONE, now=NOW, cycle=cycle)


def test_a_luteal_rise_alone_is_no_longer_an_illness_watch_match(conn) -> None:
    cs.athlete(conn, shift=cs.STRONG)
    plain = watch(conn)
    # Without the cycle, the phase alone looks like a coming illness ...
    assert D in plain["matches"] and "cycle" not in plain
    assert set(plain["latest"]["fired"]) >= {"resting_hr", "resp_rate"}
    # ... with it, the usual luteal shift is taken out first.
    cycle = model(conn)
    assert cycle is not None
    r = watch(conn, cycle)
    assert r["matches"] == []
    today = r["latest"]
    assert today["cycle_phase"] == "luteal" and today["cycle_day"] == 22
    assert today["match"] is False and today["match_unadjusted"] is True
    assert set(today["fired_unadjusted"]) >= {"resting_hr", "resp_rate"}
    # The raw values stay; the adjusted ones sit next to them.
    assert today["resting_hr_delta_bpm"] == plain["latest"]["resting_hr_delta_bpm"]
    assert abs(today["resting_hr_delta_adjusted_bpm"]) < 2
    assert abs(today["resp_rate_delta_adjusted"]) < 0.5
    assert r["cycle"]["phase"] == "luteal" and r["cycle"]["wake_date"] == D
    assert D in r["cycle"]["changed"] and r["cycle"]["n_cycles"] == 4
    assert r["cycle"]["usual_shift"]["resting_hr_bpm"] > 5


def test_an_illness_on_top_of_the_luteal_shift_is_still_caught(conn) -> None:
    sick = {"rhr_bpm": 8.0, "resp": 2.0, "hrv_factor": 0.7}
    cs.athlete(conn, shift=cs.STRONG, extra={D - timedelta(days=1): sick, D: sick})
    r = watch(conn, model(conn))
    today = r["latest"]
    assert today["cycle_phase"] == "luteal" and today["match"] is True
    assert {"resting_hr", "resp_rate"} <= set(today["fired"])
    assert today["resting_hr_delta_adjusted_bpm"] >= 5 and today["resp_rate_delta_adjusted"] >= 1
    assert D in r["matches"] and D not in r["cycle"]["changed"]


def test_readiness_takes_the_shift_out_and_says_when_it_changed_the_verdict(conn) -> None:
    cs.athlete(conn, shift=cs.STRONG)
    plain = rd.readiness(conn, D, zone=ZONE, now=NOW)
    assert plain["components"]["resting_hr"]["verdict"] == "high" and "cycle" not in plain
    r = rd.readiness(conn, D, zone=ZONE, now=NOW, cycle=model(conn))
    rhr = r["components"]["resting_hr"]
    assert rhr["verdict"] == "normal" and rhr["verdict_unadjusted"] == "high"
    assert rhr["z"] == plain["components"]["resting_hr"]["z"]  # the raw value stays
    assert abs(rhr["z_adjusted"]) < 1
    assert "resting_hr" in r["cycle"]["changed"] and r["cycle"]["phase"] == "luteal"
    assert "resting_hr high" in plain["deviations"]
    assert "resting_hr high" not in r["deviations"]


def test_hrv_and_rhr_name_the_phase_and_the_usual_shift(conn) -> None:
    cs.athlete(conn)
    cycle = model(conn)
    h = hv.analyze(conn, D, 7, zone=ZONE, now=NOW, cycle=cycle)
    assert h["cycle"]["phase"] == "luteal" and h["cycle"]["day"] == 22
    assert h["cycle"]["usual_shift"]["hrv_pct"] < -3 and h["cycle"]["n_cycles"] == 4
    today = h["cycle"]["today"]
    assert today["wake_date"] == D and today["adjusted_verdict"] == "normal"
    assert today["z"] < today["adjusted_z"]  # a luteal night is lower than the baseline
    # Context only: the night's own verdict is the same as without the cycle.
    assert h["latest"] == hv.analyze(conn, D, 7, zone=ZONE, now=NOW)["latest"]
    r = rh.analyze(conn, D, 7, zone=ZONE, now=NOW, cycle=cycle)
    assert r["cycle"]["usual_shift"]["resting_hr_bpm"] > 1
    assert r["cycle"]["today"]["adjusted_z"] < r["cycle"]["today"]["z"]


def test_no_adjustment_in_a_pregnancy(conn) -> None:
    starts = cs.athlete(conn, shift=cs.STRONG)
    cs.put_view(conn, D, cs.pregnancy_view(starts[-1], D, D + timedelta(days=250), 4))
    cycle = cy.load(conn, D, zone=ZONE, now=NOW)
    assert cycle.pattern()["available"] is True and cycle.adjustment(D) is None
    assert "cycle" not in watch(conn, cycle) and D in watch(conn, cycle)["matches"]


@pytest.fixture
def env(test_db, tmp_path, monkeypatch) -> dict[str, str]:
    monkeypatch.chdir(tmp_path)
    return {"COACH_DATABASE_URL": test_db.agent_url, "COACH_TZ": "UTC"}


COMMANDS = (
    ["analysis", "hrv", "--days", "7", "--end", D.isoformat()],
    ["analysis", "rhr", "--days", "7", "--end", D.isoformat()],
    ["analysis", "readiness", "--date", D.isoformat()],
    ["analysis", "illness-watch", "--days", "7", "--end", D.isoformat()],
)


def outputs(env: dict[str, str], tracking: str) -> list[tuple[str, str]]:
    out = []
    for args in COMMANDS:
        env_ = {**env, "COACH_CYCLE_TRACKING": tracking}
        text, data = coach(args, env_), coach([*args, "--json"], env_)
        assert text.exit_code == 0 and data.exit_code == 0, text.output + data.output
        out.append((text.output, data.output))
    return out


def without_context(text: str, data: str) -> tuple[str, dict]:
    """An output without the night context (readiness): its text lines and its JSON key."""
    lines = text.splitlines()
    if any(line.startswith("night context") for line in lines):
        start = next(k for k, line in enumerate(lines) if line.startswith("night context"))
        end = start + 1
        while end < len(lines) and lines[end].startswith("  "):
            end += 1
        lines = lines[:start] + lines[end:]
    parsed = json.loads(data)
    parsed.pop("context", None)
    return "\n".join(lines), parsed


def test_outputs_are_unchanged_without_tracking_or_with_too_few_cycles(conn, env) -> None:
    cs.athlete(conn, cycles=2, shift=cs.STRONG)
    stats_final(conn, *[D - timedelta(days=k) for k in range(1, 200)])
    off = outputs(env, "false")
    on = outputs(env, "true")
    # 2 cycles: no pattern yet, so nothing is adjusted; only the night context names the phase
    assert [without_context(*o) for o in on] == [without_context(*o) for o in off]
    for _, data in off:
        assert "cycle" not in json.loads(data)
    ready_off, ready_on = json.loads(off[2][1])["context"], json.loads(on[2][1])["context"]
    assert "cycle" not in ready_off
    assert ready_on["cycle"]["adjusted"] is False and ready_on["cycle"]["phase"]
    assert "  cycle day " in on[2][0] and "  cycle day " not in off[2][0]


def test_the_commands_with_tracking_on(conn, env) -> None:
    cs.athlete(conn, shift=cs.STRONG)
    stats_final(conn, *[D - timedelta(days=k) for k in range(1, 260)])
    off = outputs(env, "false")
    on = outputs(env, "true")
    for (_, data_off), (_, data_on) in zip(off, on, strict=True):
        assert "cycle" not in json.loads(data_off) and "cycle" in json.loads(data_on)
    hrv_text, rhr_text, ready_text, watch_text = (text for text, _ in on)
    assert "cycle day 22, luteal (estimated): your HRV in this phase is usually" in hrv_text
    assert "% lower than your baseline; allowing for that, last night is normal" in hrv_text
    assert "your resting HR in this phase is usually" in rhr_text
    assert "(without your usual luteal shift: high)" in ready_text
    assert "is taken out before the thresholds" in watch_text
    dropped = next(line for line in watch_text.splitlines() if line.startswith("no match once"))
    assert dropped.endswith(str(D))
    assert "matches: none" in watch_text and "matches: none" not in off[3][0]
