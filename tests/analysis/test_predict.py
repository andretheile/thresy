"""Race-time prediction: Riegel fit, weights, terrain, course, heat, range and the command."""

from __future__ import annotations

import json
import math
from datetime import timedelta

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


def item(d: float, t: float, kind: str = "race", age: int = 10) -> pr.Input:
    day = TODAY - timedelta(days=age)
    return pr.Input(kind, day, d, t, None, None, "official", flat_time_s=t, age_days=age)


def test_select_envelope_and_slack() -> None:
    # races always count; a best within 3 % of the race of its time counts, slower ones do not
    race_in, slower_race = item(10000, 2400), item(10000, 2600, age=12)
    ok, slow = item(10000, 2470, "best"), item(10000, 2480, "best")
    pr.select([race_in, slower_race, ok, slow], 10000)
    assert (race_in.used, slower_race.used, ok.used, slow.used) == (True, True, True, False)
    assert slower_race.reason is None and slower_race.vs_envelope_pct is None
    assert slow.vs_envelope_pct == pytest.approx(3.3, abs=0.05)
    assert slow.reference["rule"] == "races within 90 days"
    # a half 4 % slower than the 10 km's Riegel equivalent still counts (exponent slack)
    half = item(21097.5, 2400 * 2.10975**1.06 * 1.04, "best")
    ten = item(10000, 2400)
    pr.select([ten, half], 10000)
    assert half.used and half.weight > 0
    allowed = (1.03 * 2.10975**pr.EXPONENT_SLACK - 1) * 100
    assert 4 < allowed < 6


def test_a_best_is_compared_with_the_races_of_its_time() -> None:
    spring = item(10000, 2400, age=210)
    autumn = item(10000, 2520, age=7)
    # a recent 5 km best, 1 % slower than the recent race by Riegel 1.06: it counts,
    # although it is 6 % slower than the older race
    recent_best = item(5000, 2520 / 2**1.06 * 1.01, "best", age=20)
    # a best with no race within 90 days is compared with the fastest candidate
    lonely = item(5000, 2400 / 2**1.06 * 1.06, "best", age=330)
    pr.select([spring, autumn, recent_best, lonely], 10000)
    assert recent_best.used and recent_best.vs_envelope_pct == pytest.approx(1.0, abs=0.05)
    assert recent_best.reference["local_date"] == autumn.local_date
    assert not lonely.used and lonely.reference["rule"] == "all candidates"
    assert lonely.reference["local_date"] == spring.local_date


@pytest.mark.db
def test_form_dropped(conn) -> None:
    """A fast race and a matching best seven months ago, a slower race a week ago: every one
    counts, and the answer follows the recent race."""
    race(conn, days_before(210), "Fast 10k", 10.0, time_s=2400.0)
    summary(conn, 80, days_before(212), distance=12000.0, fastestSplit_10000=2410.0)
    race(conn, days_before(7), "Recent 10k", 10.0, time_s=2520.0)
    out = pr.predict(conn, 10000, day=TODAY)
    shares = {i["name"] or i["kind"]: i["weight_share_pct"] for i in out["inputs"]}
    assert out["n_inputs"] == 3 and out["n_left_out"] == 0
    assert shares["Recent 10k"] > 70
    assert out["time_s"] == pytest.approx(2520, rel=0.02) and out["time_s"] > 2400 * 1.02
    assert out["range_pct"] < 5
    assert not any("newest race" in n for n in out["notes"])
    best = next(i for i in out["inputs"] if i["kind"] == "best")
    assert best["reference"]["label"] == "10 km" and best["vs_envelope_pct"] == 0.4


@pytest.mark.db
def test_an_old_newest_race_gets_a_note(conn) -> None:
    race(conn, days_before(200), "10k", 10.0, time_s=2400.0)
    out = pr.predict(conn, 10000, day=TODAY)
    assert any(n.startswith("the newest race (10 km) is from") for n in out["notes"])
    summary(conn, 81, days_before(5), distance=12000.0, fastestSplit_10000=2390.0)
    race_free = pr.predict(conn, 5000, day=TODAY)
    assert race_free["n_inputs"] == 2


@pytest.mark.db
def test_garmins_own_prediction_beside_and_never_in_the_fit(env, conn) -> None:
    from tests import garmin_synth as gs

    race(conn, days_before(10), "10k", 10.0, time_s=2400.0)
    alone = pr.predict(conn, 21097.5, day=TODAY)
    assert alone["garmin_prediction"] is None
    for days, half in ((40, 5400.0), (3, 5300.0)):
        day = days_before(days)
        gs.put(conn, "race_predictions", day.isoformat(),
               [gs.race_prediction(day, 1150, 2390, half, 11200)], day=day)  # fmt: skip
    # Today's prediction may already know today's race: like the inputs it is not used.
    gs.put(conn, "race_predictions", TODAY.isoformat(),
           [gs.race_prediction(TODAY, 1000, 2000, 4000, 9000)], day=TODAY)  # fmt: skip
    out = pr.predict(conn, 21097.5, day=TODAY)
    assert out["time_s"] == alone["time_s"] and out["inputs"] == alone["inputs"]
    g = out["garmin_prediction"]
    assert (g["date"], g["time_s"], g["distance_m"]) == (days_before(3), 5300.0, 21097.5)
    assert g["vs_flat_time_s"] == pytest.approx(5300 - out["flat_time_s"], abs=0.1)
    assert g["source"].startswith("Garmin's own estimate")
    assert pr.predict(conn, 15000, day=TODAY)["garmin_prediction"] is None  # not Garmin's
    text = runner.invoke(app, ["predict", "half"]).output
    assert f"Garmin's own prediction ({days_before(3)}): 1:28:20, " in text
    assert (
        "0.1 % slower than thresy's flat-course time (Garmin's estimate, not part of the fit)"
        in text
    )
    before = as_json("predict", "5k", "--date", days_before(20).isoformat())
    assert before["garmin_prediction"]["time_s"] == 1150.0  # the one of 40 days before
    nothing = runner.invoke(app, ["predict", "marathon", "--date", days_before(300).isoformat()])
    assert "no prediction" in nothing.output and "Garmin's own" not in nothing.output
