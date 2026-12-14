"""Race-time prediction: Riegel fit, weights, terrain, course, heat, range and the command."""

from __future__ import annotations

import json
import math

import pytest
from typer.testing import CliRunner

from tests.analysis.fitness_data import (  # noqa: F401
    ROAD_10K_S,
    TODAY,
    days_before,
    fixed_today,
    polluted,
    race,
    recorded,
    summary,
)
from tests.analysis.synth import Phase
from thresy.analysis import predict as pr
from thresy.analysis import terrain
from thresy.analysis.cli import app
from thresy.config import get_settings

runner = CliRunner()


def riegel(d: float, b: float = 1.08) -> float:
    """A made-up athlete who runs 10 km in 40:00 and follows t = a d^b exactly."""
    return 2400.0 * (d / 10000) ** b


@pytest.fixture
def env(monkeypatch, tmp_path, test_db, fixed_today):  # noqa: F811
    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("COACH_TZ", "UTC")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def as_json(*args: str) -> dict:
    result = runner.invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


@pytest.mark.db
def test_the_exponent_is_fitted_to_consistent_races(conn) -> None:
    for days, km in ((30, 5.0), (60, 10.0), (90, 21.0975)):
        race(conn, days_before(days), f"Race {km}", km, time_s=riegel(km * 1000))
    out = pr.predict(conn, 42195, day=TODAY)
    assert out["exponent"]["fitted"] and out["exponent"]["b"] == pytest.approx(1.08, abs=1e-3)
    assert out["time_s"] == pytest.approx(riegel(42195), rel=1e-4)
    # no scatter: only the exponent's uncertainty, 0.02 per unit of log distance from the inputs
    mean_log = sum(i["weight_share_pct"] / 100 * math.log(i["distance_m"]) for i in out["inputs"])
    spread = 0.02 * (math.log(42195) - mean_log)
    assert out["scatter_pct"] == 0.0
    assert out["range_pct"] == pytest.approx((math.exp(spread) - 1) * 100, abs=0.06)
    assert out["low_s"] < out["time_s"] < out["high_s"]
    assert out["n_inputs"] == 3 and all(i["used"] for i in out["inputs"])
    assert [i["predicted_s"] for i in out["inputs"]] == pytest.approx([riegel(42195)] * 3, rel=1e-3)
    assert any("far beyond the longest input" in n for n in out["notes"])


@pytest.mark.db
def test_one_input_uses_riegel_and_its_weight_is_all(conn) -> None:
    race(conn, days_before(10), "10k", 10.0, time_s=2400.0)
    out = pr.predict(conn, 21097.5, day=TODAY)
    assert not out["exponent"]["fitted"] and out["exponent"]["b"] == 1.06
    assert "too few distances" in out["exponent"]["reason"]
    assert out["time_s"] == pytest.approx(2400 * 2.10975**1.06, rel=1e-4)
    # exponent spread 0.02 * ln(2.11) = 1.5 % < the 2 % floor
    assert out["range_pct"] == 2.0
    assert out["inputs"][0]["weight_share_pct"] == 100.0
    assert out["pace_s_per_km"] == pytest.approx(out["time_s"] / 21.0975, abs=0.1)


@pytest.mark.db
def test_recent_results_weigh_more(conn) -> None:
    race(conn, days_before(90), "old 10k", 10.0, time_s=2450.0)
    race(conn, TODAY, "today", 10.0, time_s=2000.0)  # the race day itself: never an input
    race(conn, days_before(400), "too old", 10.0, time_s=2000.0)
    race(conn, days_before(1), "new 10k", 10.0, time_s=2400.0)
    out = pr.predict(conn, 10000, day=TODAY)
    shares = {i["name"]: i["weight_share_pct"] for i in out["inputs"]}
    assert set(shares) == {"old 10k", "new 10k"}
    w_old, w_new = 0.5 ** (90 / 90), 0.5 ** (1 / 90)
    assert shares["new 10k"] == pytest.approx(w_new / (w_old + w_new) * 100, abs=0.1)
    expected = math.exp((w_old * math.log(2450) + w_new * math.log(2400)) / (w_old + w_new))
    assert out["time_s"] == pytest.approx(expected, rel=1e-4)
    assert out["inputs_to"] == days_before(1)


@pytest.mark.db
def test_bests_join_but_not_from_inside_a_race(conn) -> None:
    summary(conn, 30, days_before(20), distance=10000, fastestSplit_5000=1150.0)
    race(conn, days_before(20), "10k", 10.0, time_s=2400.0, activity_id=30)
    summary(conn, 31, days_before(40), distance=6000, fastestSplit_5000=1160.0)
    out = pr.predict(conn, 10000, day=TODAY)
    kinds = [(i["kind"], i["activity_id"]) for i in out["inputs"]]
    assert ("best", 31) in kinds and ("best", 30) not in kinds
    best = next(i for i in out["inputs"] if i["kind"] == "best")
    race_in = next(i for i in out["inputs"] if i["kind"] == "race")
    assert best["weight"] == pytest.approx(0.5 * 0.5 ** (40 / 90), rel=1e-3)
    assert race_in["weight"] == pytest.approx(0.5 ** (20 / 90), rel=1e-3)
    assert best["source"] == "fastestSplit" and race_in["source"] == "official"


@pytest.mark.db
def test_a_slow_best_is_left_out(conn) -> None:
    race(conn, days_before(30), "5k", 5.0, time_s=riegel(5000))
    race(conn, days_before(40), "10k", 10.0, time_s=riegel(10000))
    summary(conn, 40, days_before(50), distance=25000, fastestSplit_21098=riegel(21098) * 1.15)
    out = pr.predict(conn, 21097.5, day=TODAY)
    left = [i for i in out["inputs"] if not i["used"]]
    assert len(left) == 1 and left[0]["kind"] == "best"
    assert left[0]["reason"].startswith("sub-maximal: ") and left[0]["vs_envelope_pct"] > 10
    assert out["n_inputs"] == 2
    assert out["time_s"] == pytest.approx(riegel(21097.5), rel=1e-3)


@pytest.mark.db
def test_inputs_go_onto_flat_ground(conn) -> None:
    # a 5 km race run entirely 1 % downhill: Minetti credits it with about 5 % less time
    recorded(conn, 50, days_before(10), [Phase(1250, speed=4.0, grade=-0.01)])
    race(conn, days_before(10), "downhill 5k", 5.0, time_s=1250.0, activity_id=50)
    out = pr.predict(conn, 5000, day=TODAY)
    item = out["inputs"][0]
    factor = terrain.relative_cost(-1.0)
    assert item["terrain_factor"] == pytest.approx(factor, abs=0.005)
    assert item["flat_time_s"] == pytest.approx(1250 / factor, rel=0.005)
    assert out["time_s"] == pytest.approx(1250 / factor, rel=0.005)
    flat = pr.predict(conn, 5000, day=TODAY, terrain=False)
    assert flat["time_s"] == pytest.approx(1250, rel=1e-4)
    assert flat["inputs"][0]["terrain_factor"] is None


@pytest.mark.db
def test_course_and_heat(conn, tmp_path) -> None:
    race(conn, days_before(10), "10k", 10.0, time_s=2400.0)
    recorded(conn, 60, days_before(5), [Phase(2500, speed=4.0, grade=0.02)])
    course = pr.course_for(conn, "60", tmp_path)
    assert course["cost_factor"] == pytest.approx(terrain.relative_cost(2.0), abs=0.005)
    assert course["length_km"] == pytest.approx(10.0, abs=0.05)
    out = pr.predict(conn, 10000, day=TODAY, course=course, temp_c=20.0)
    assert out["heat"]["slowing_pct"] == pytest.approx(4.0)
    expected = 2400 * course["cost_factor"] * 1.04
    assert out["time_s"] == pytest.approx(expected, rel=1e-4)
    assert out["flat_time_s"] == pytest.approx(2400, rel=1e-4)
    cool = pr.predict(conn, 10000, day=TODAY, temp_c=5.0)
    assert cool["heat"]["factor"] == 1.0
    short = pr.predict(conn, 21097.5, day=TODAY, course=course)
    assert any("the course measures 10.00 km" in n for n in short["notes"])


@pytest.mark.db
def test_no_inputs(conn) -> None:
    out = pr.predict(conn, 10000, day=TODAY)
    assert out["time_s"] is None and "nothing to predict from" in out["notes"][0]
    assert "no prediction" in pr.format_text(out)


@pytest.mark.db
def test_predict_command(env, conn) -> None:
    for days, km in ((30, 5.0), (60, 10.0)):
        race(conn, days_before(days), f"Race {km}", km, time_s=riegel(km * 1000))
    result = runner.invoke(app, ["predict", "half", "--temp", "15", "--json"])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output)
    assert set(out) >= {"time_s", "low_s", "high_s", "range_pct", "exponent", "inputs", "heat"}
    assert out["distance_m"] == 21097.5 and out["heat"]["temp_c"] == 15.0
    text = runner.invoke(app, ["predict", "10k"]).output
    assert "10 km on 2030-06-15: 40:00" in text and "likely" in text and "weight" in text
    past = as_json("predict", "10k", "--date", "2030-05-10")
    assert past["n_inputs"] == 1  # the 10k of 2030-04-16 only
    bad = runner.invoke(app, ["predict", "far"])
    assert bad.exit_code == 2 and "not a distance" in bad.output


@pytest.mark.db
def test_a_polluted_season(conn) -> None:
    """Two road races, a hilly trail race and a slow best inside a training run: the answer is
    what the road races say, with a narrow range."""
    polluted(conn)
    out = pr.predict(conn, 10000, day=TODAY)
    assert out["time_s"] == pytest.approx(ROAD_10K_S, rel=0.02)
    assert out["range_pct"] <= 5.0
    used = {i["name"] for i in out["inputs"] if i["used"]}
    assert used == {"Road 10k", "Road half"}
    reasons = {(i["kind"], i["label"]): i["reason"] for i in out["inputs"] if not i["used"]}
    assert reasons[("race", "30 km")].startswith("a trail result (trail_running)")
    assert reasons[("best", "half marathon")].startswith("sub-maximal: ")
    assert reasons[("best", "10 km")].startswith("sub-maximal: ")
    text = pr.format_text(out)
    assert text.count("left out: ") == 3
    half = pr.predict(conn, 21097.5, day=TODAY)
    assert half["time_s"] == pytest.approx(ROAD_10K_S * 2.10975**1.06, rel=0.02)


@pytest.mark.db
def test_a_hilly_course_compares_with_hilly_results(conn, tmp_path) -> None:
    polluted(conn)
    course = pr.course_for(conn, "103", tmp_path)  # the trail course itself
    assert course["cost_factor"] > pr.ROAD_MAX_COST
    out = pr.predict(conn, 30000, day=TODAY, course=course)
    used = [i for i in out["inputs"] if i["used"]]
    assert [i["name"] for i in used] == ["Mountain trail 30k"]
    assert out["time_s"] == pytest.approx(13500, rel=0.01)  # its own course again
    road = next(i for i in out["inputs"] if i["name"] == "Road 10k")
    assert road["reason"].startswith("a road result: the course is hilly")


@pytest.mark.db
def test_a_hilly_course_without_hilly_results(conn, tmp_path) -> None:
    race(conn, days_before(10), "10k", 10.0, time_s=2400.0)
    recorded(conn, 60, days_before(5), [Phase(2500, speed=4.0, grade=0.02)])
    course = pr.course_for(conn, "60", tmp_path)
    out = pr.predict(conn, 10000, day=TODAY, course=course)
    assert out["n_inputs"] == 1 and any("likely too fast" in n for n in out["notes"])


@pytest.mark.db
def test_only_trail_results_for_a_road_course(conn) -> None:
    recorded(conn, 70, days_before(10), [Phase(3000, speed=3.0)], type_key="trail_running")
    race(conn, days_before(10), "Trail 9k", 9.0, time_s=3000.0, activity_id=70)
    out = pr.predict(conn, 10000, day=TODAY)
    assert out["time_s"] is None and "no road results" in out["notes"][0]
    assert "left out: " in pr.format_text(out)


def test_select_envelope_and_slack() -> None:
    def item(d: float, t: float, kind: str = "race") -> pr.Input:
        return pr.Input(kind, TODAY, d, t, None, None, "official", flat_time_s=t, age_days=10)

    # same distance: 3 % allowed
    a, b, c = item(10000, 2400), item(10000, 2470), item(10000, 2480)
    pr.select([a, b, c], 10000)
    assert (a.used, b.used, c.used) == (True, True, False)
    assert c.vs_envelope_pct == pytest.approx(3.3, abs=0.05)
    # a half 4 % slower than the 10 km's Riegel equivalent still counts (exponent slack)
    half = item(21097.5, 2400 * 2.10975**1.06 * 1.04)
    ten = item(10000, 2400)
    pr.select([ten, half], 10000)
    assert half.used and half.weight > 0
    allowed = (1.03 * 2.10975**pr.EXPONENT_SLACK - 1) * 100
    assert 4 < allowed < 6
