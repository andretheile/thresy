from __future__ import annotations

import random

import numpy as np
import pytest

from tests.analysis.synth import Phase, frame, records
from thresy.analysis import sensor


def _run(minutes: int = 30, seed: int = 3, power: float | None = 250.0) -> object:
    """A steady run: heart rate about 150, cadence about 172 varying independently."""
    rng = random.Random(seed)
    phases = [
        Phase(60, speed=3.2, hr=150 + rng.uniform(-2, 2), cad=172 + rng.uniform(-3, 3),
              power=power)
        for _ in range(minutes)
    ]  # fmt: skip
    return frame(records(phases, noise=1.0, seed=seed))


def _surge(t: np.ndarray, at: float, total: float = 30.0) -> np.ndarray:
    """What a surging sensor adds: 15 bpm within 10 s, on up to ``total`` bpm at 60 s, then a
    slow fall back over 5 minutes."""
    x = t - at
    add = np.zeros(len(t))
    first = (x >= 0) & (x < 10)
    add[first] = 15 * x[first] / 10
    on = (x >= 10) & (x < 60)
    add[on] = 15 + (total - 15) * (x[on] - 10) / 50
    down = (x >= 60) & (x < 360)
    add[down] = total * (1 - (x[down] - 60) / 300) ** 1.5
    return add


def test_clean_run_is_ok() -> None:
    result = sensor.check(_run())
    assert result["verdict"] == "ok"
    assert result["cadence_lock"] == [] and result["spikes"] == [] and result["jumps"] == []
    assert result["avg_hr_clean"] == pytest.approx(result["avg_hr"], abs=0.1)


def test_cadence_locked_stretch_is_flagged() -> None:
    df = _run()
    rng = random.Random(4)
    locked = (df["t"] >= 600) & (df["t"] < 1200)  # minutes 10 to 20
    # the wrist sensor reports the step rate: heart rate equals cadence (which wanders)
    df.loc[locked, "cad"] = [
        175 + 5 * ((i // 40) % 3) + rng.uniform(-1, 1) for i in range(int(locked.sum()))
    ]
    df.loc[locked, "hr"] = (
        df.loc[locked, "cad"] + [rng.choice([-1, 0, 1]) for _ in range(int(locked.sum()))]
    ).round()
    result = sensor.check(df)
    assert result["verdict"] == "unreliable"
    (lock,) = result["cadence_lock"]
    assert lock["confidence"] == "high"
    assert lock["t_start"] == pytest.approx(600, abs=60)
    assert lock["duration_s"] == pytest.approx(600, abs=90)
    assert lock["edge_jump_bpm"] >= 20  # 150 -> 175 at the edges
    assert result["avg_hr_clean"] < result["avg_hr"]
    assert result["jumps"]  # the abrupt switch is also an impossible jump


def test_spike_and_dropout() -> None:
    df = _run()
    spike = (df["t"] >= 900) & (df["t"] < 908)
    df.loc[spike, "hr"] = 185
    gap = (df["t"] >= 1500) & (df["t"] < 1560)
    df.loc[gap, "hr"] = float("nan")
    result = sensor.check(df)
    assert result["verdict"] == "suspect"
    (s,) = result["spikes"]
    assert s["max_hr"] == 185 and s["duration_s"] == 8
    assert result["max_hr"] == 185 and result["max_hr_clean"] < 160
    assert result["dropouts"] == [{"t": 1500, "duration_s": 60}]


def test_hard_effort_near_cadence_is_not_a_high_confidence_lock() -> None:
    rng = random.Random(5)
    # heart rate slowly rising 165 -> 175 while the cadence wanders independently around 172
    phases = [Phase(1800, speed=4.0, hr=(165, 175), cad=None)]
    df = frame(records(phases, seed=5))
    df["cad"] = [172 + rng.uniform(-4, 4) for _ in range(len(df))]
    result = sensor.check(df)
    assert all(x["confidence"] != "high" for x in result["cadence_lock"])
    assert result["verdict"] != "unreliable"


def test_no_heart_rate() -> None:
    df = frame(records([Phase(600, speed=3.0)]))
    df["hr"] = float("nan")
    result = sensor.check(df)
    assert result["has_hr"] is False and result["verdict"] == "none"


def test_level_shift_after_a_dropout_at_the_same_effort() -> None:
    rng = random.Random(6)
    df = _run(40)
    locked = df["t"] < 1200  # the first 20 minutes the sensor reads the step rate
    df.loc[locked, "hr"] = (
        df.loc[locked, "cad"] + [rng.uniform(-1, 1) for _ in range(int(locked.sum()))]
    ).round()
    df.loc[(df["t"] >= 1200) & (df["t"] < 1260), "hr"] = float("nan")  # a dropout
    df.loc[df["t"] >= 1260, "hr"] = 135.0
    result = sensor.check(df)
    assert result["verdict"] == "unreliable"
    (shift,) = result["level_shifts"]
    assert shift["hr_before"] == pytest.approx(172, abs=4) and shift["hr_after"] == 135
    assert shift["near_cadence_before"] > 0.9 and shift["near_cadence_after"] < 0.1
    assert shift["t"] == pytest.approx(1230, abs=60)  # around the dropout (1200-1260 s)


def test_no_level_shift_when_the_effort_changes_or_the_runner_stops() -> None:
    from tests.analysis.synth import interval_phases

    assert sensor.check(frame(records(interval_phases())))["level_shifts"] == []
    stop = [Phase(900, speed=3.5, hr=165, power=380), Phase(90, paused=True),
            Phase(900, speed=3.5, hr=(125, 165), power=380)]  # fmt: skip
    assert sensor.check(frame(records(stop)))["level_shifts"] == []


@pytest.mark.parametrize("power", [250.0, None])
def test_surge_and_slow_fall_at_the_same_effort(power: float | None) -> None:
    df = _run(40, power=power)
    df["hr"] = (df["hr"] + _surge(df["t"].to_numpy(), 900)).round()
    result = sensor.check(df)
    assert result["verdict"] == "suspect"
    assert result["level_shifts"] == [] and result["spikes"] == [] and result["jumps"] == []
    (surge,) = result["surges"]
    assert surge["effort"] == ("power" if power else "speed")
    assert surge["t_start"] == pytest.approx(900, abs=10)
    assert surge["t_peak"] == pytest.approx(960, abs=10)
    assert surge["hr_before"] == pytest.approx(150, abs=3)
    assert surge["hr_peak"] == pytest.approx(180, abs=3) and surge["rise_bpm"] >= 25
    assert 60 <= surge["decay_s"] <= 300 and surge["decay_bpm"] >= 15
    assert surge["effort_change"] <= 0.05 and surge["grade_change_pct"] == pytest.approx(0, abs=0.5)
    assert result["max_hr"] >= 178 and result["max_hr_clean"] < 165
    assert result["avg_hr_clean"] < result["avg_hr"]
    assert result["_surges"][0]["i"] < result["_surges"][0]["j"]


def test_a_big_surge_is_not_also_a_level_shift() -> None:
    df = _run(40)
    df["hr"] = (df["hr"] + _surge(df["t"].to_numpy(), 900, total=45)).round()
    result = sensor.check(df)
    assert len(result["surges"]) == 1 and result["level_shifts"] == []
    assert result["verdict"] == "suspect"


def test_a_real_effort_change_is_not_a_surge() -> None:
    # faster and harder from minute 15: heart rate follows quickly, overshoots a little, stays
    phases = [
        Phase(900, speed=3.2, hr=150, power=250),
        Phase(10, speed=4.0, hr=(150, 165), power=330),
        Phase(50, speed=4.0, hr=(165, 180), power=330),
        Phase(60, speed=4.0, hr=(180, 176), power=330),
        Phase(900, speed=4.0, hr=(176, 182), power=330),
    ]
    for df in (frame(records(phases, noise=1.0)), frame(records(phases, noise=1.0)).drop(
        columns=["power"])):  # fmt: skip
        result = sensor.check(df)
        assert result["surges"] == [] and result["level_shifts"] == []
        assert result["verdict"] == "ok"


def test_interval_starts_are_not_surges() -> None:
    # heart rate shoots up at every rep start and falls in the jog recovery: the effort changed
    phases = [Phase(600, speed=3.0, hr=(120, 140), power=240)]
    for _ in range(5):
        phases += [
            Phase(10, speed=4.6, hr=(140, 155), power=420),
            Phase(50, speed=4.6, hr=(155, 170), power=420),
            Phase(120, speed=4.6, hr=(170, 175), power=420),
            Phase(90, speed=2.8, hr=(175, 140), power=200),
        ]
    phases.append(Phase(600, speed=3.0, hr=140, power=240))
    result = sensor.check(frame(records(phases, noise=1.0)))
    assert result["surges"] == [] and result["verdict"] == "ok"
    from tests.analysis.synth import interval_phases

    assert sensor.check(frame(records(interval_phases(), noise=1.0)))["surges"] == []


def test_a_climb_at_the_same_speed_is_not_a_surge() -> None:
    # speed only (no power): up an 8 % slope heart rate rises, back on the flat it falls
    phases = [
        Phase(900, speed=3.0, hr=145, power=None),
        Phase(10, speed=3.0, hr=(145, 157), grade=0.08, power=None),
        Phase(110, speed=3.0, hr=(157, 172), grade=0.08, power=None),
        Phase(300, speed=3.0, hr=(172, 146), power=None),
        Phase(600, speed=3.0, hr=146, power=None),
    ]
    df = frame(records(phases, noise=1.0))
    result = sensor.check(df)
    assert result["surges"] == [] and result["verdict"] == "ok"
    # without altitude the gradient is unknown: the same trace is reported
    assert len(sensor.check(df.drop(columns=["alt"]))["surges"]) == 1


@pytest.mark.parametrize(("low", "ramp_s"), [(35, 60), (50, 40)])
def test_a_low_start_that_catches_up_within_a_minute_is_a_level_shift(
    low: int, ramp_s: int
) -> None:
    # the first 20 minutes of a hard, steady run read far too low; then heart rate catches up
    # within a minute and stays plausible. The short windows see only part of a slow catch-up.
    phases = [
        Phase(1200, speed=4.2, hr=165 - low, cad=184, power=380),
        Phase(ramp_s, speed=4.2, hr=(165 - low, 165), cad=184, power=380),
        Phase(1200 - ramp_s, speed=4.2, hr=(165, 170), cad=184, power=380),
    ]
    result = sensor.check(frame(records(phases, noise=2.0, seed=7)))
    assert result["verdict"] == "unreliable" and result["surges"] == []
    (shift,) = result["level_shifts"]
    assert shift["t"] == pytest.approx(1200 + ramp_s / 2, abs=30)
    assert shift["hr_before"] == pytest.approx(165 - low, abs=3)
    assert shift["hr_after"] == pytest.approx(165, abs=3)
    assert shift["effort"] == "power" and shift["grade_change_pct"] == pytest.approx(0, abs=0.5)


def test_grade() -> None:
    df = frame(records([Phase(300, speed=3.0), Phase(300, speed=3.0, grade=0.05)]))
    grade = sensor.grade_pct(df)
    assert np.nanmedian(grade[:250]) == pytest.approx(0, abs=0.1)
    assert np.nanmedian(grade[350:580]) == pytest.approx(5, abs=0.2)
    assert np.isnan(grade[:5]).all()
    assert np.isnan(sensor.grade_pct(df.drop(columns=["alt"]))).all()
