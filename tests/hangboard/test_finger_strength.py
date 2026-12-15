"""coach analysis finger-strength, on synthetic data written with coach hangboard (a 70 kg
athlete on the Beastmaker 2000)."""

from __future__ import annotations

import pytest

from tests.hangboard.test_athlete_cli import PLAN, a_test, board, day, env, run, run_json

pytestmark = pytest.mark.db
__all__ = ["env"]  # the fixture


def test_finger_strength_after_three_tests(env) -> None:
    board(env)
    a_test(env, 10, -70)
    a_test(env, 16, -35)
    a_test(env, 20, -1)
    run(
        env,
        "hangboard",
        "test",
        "--grip",
        "big-edge:3F:half-crimp",
        "--added",
        "18",
        "--weight",
        "70",
        "--date",
        day(-1),
    )
    run(env, *PLAN, "--save")
    data = run_json(env, "analysis", "finger-strength", "--weeks", "12", "--scale", "v")
    assert [t["s20_pct"] for t in data["tests"]] == pytest.approx([124.4, 133.8, 140.0], abs=0.1)
    latest = data["latest"]
    assert latest["change_previous_pct"] == pytest.approx(6.2, abs=0.1)
    assert latest["change_first_pct"] == pytest.approx(15.6, abs=0.1)
    assert latest["grade"]["label"].startswith("V")
    assert data["retest"]["days_since"] == 1 and data["retest"]["due"] is False
    assert [c["grip"] for c in data["calibration"]] == ["big-edge:3F:half-crimp"]
    assert len(data["volume"]) == 12 and sum(w["tests"] for w in data["volume"]) >= 2
    assert data["plan"]["planned"] == 8 and data["plan"]["to_come"] == 8
    text = run(env, "analysis", "finger-strength").output
    assert "Retest" in text and "Grip calibration" in text


def test_finger_strength_without_data(env) -> None:
    text = run(env, "analysis", "finger-strength").output
    assert "No hangs logged yet" in text
