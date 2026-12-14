"""coach plan by sport: --sport, the sport-aware auto link, logged sessions in the week."""

from __future__ import annotations

from datetime import timedelta

import pytest

from tests import synthetic
from thresy import store
from thresy.tools.dates import local_today

from .test_plan import env, ok, run_on  # noqa: F401  (env is a fixture)
from .test_send import coach

pytestmark = pytest.mark.db


def ride_on(conn, activity_id: int, day, *, hour: int = 9, key: str = "road_biking") -> None:
    clock = f"{day.isoformat()} {hour:02d}:00:00"
    store.upsert_activity(
        conn,
        synthetic.activity(activity_id, type_key=key, start_local=clock, start_gmt=clock),
        source="test",
    )


def test_sport_defaults_and_validation(conn, env) -> None:  # noqa: F811
    assert ok(["plan", "add", "today", "Easy"], env)["sport"] == "run"
    assert ok(["plan", "add", "today", "Gym", "--kind", "strength"], env)["sport"] == "strength"
    assert ok(["plan", "add", "today", "Any", "--kind", "cross"], env)["sport"] == "other"
    ride = ok(["plan", "add", "today", "Long ride", "--sport", "Ride", "--kind", "long"], env)
    assert (ride["sport"], ride["kind"], ride["manual_id"]) == ("ride", "long", None)
    for kind in ("endurance", "technique"):
        assert ok(["plan", "add", "today", kind, "--kind", kind, "--sport", "swim"], env)
    bad = coach(["plan", "add", "today", "Chess", "--sport", "chess"], env)
    assert bad.exit_code == 2 and "unknown sport 'chess'" in bad.output
    bad = coach(["plan", "change", str(ride["id"]), "--sport", "chess"], env)
    assert bad.exit_code == 2

    # a new kind moves a sport that followed the old kind; an explicit sport stays
    gym = ok(["plan", "add", "today", "Gym", "--kind", "strength"], env)
    assert ok(["plan", "change", str(gym["id"]), "--kind", "easy"], env)["sport"] == "run"
    assert ok(["plan", "change", str(ride["id"]), "--kind", "strength"], env)["sport"] == "ride"
    swim = ok(["plan", "change", str(ride["id"]), "--sport", "swim", "--kind", "easy"], env)
    assert swim["sport"] == "swim"

    text = coach(["plan", "show"], env).output
    assert "] swim easy: Long ride" in text  # the sport when the kind does not imply it
    assert "[planned] Easy" in text and "] easy: Gym" in text  # gym is now easy, a run


def test_auto_link_respects_the_sport(conn, env) -> None:  # noqa: F811
    day = local_today()
    run_on(conn, 801, day)
    ride_on(conn, 802, day)
    ride = ok(["plan", "add", "today", "Ride", "--sport", "ride"], env)
    done = ok(["plan", "done", str(ride["id"])], env)
    assert done["workout"]["activity_id"] == 802 and done["remark"] is None
    easy = ok(["plan", "add", "today", "Easy"], env)
    assert ok(["plan", "done", str(easy["id"])], env)["workout"]["activity_id"] == 801

    swim = ok(["plan", "add", "today", "Swim", "--sport", "swim"], env)
    nothing = ok(["plan", "done", str(swim["id"])], env)
    assert nothing["workout"]["activity_id"] is None
    assert (
        "no unlinked swim session" in nothing["remark"] and "coach manual add" in nothing["remark"]
    )

    # a logged session of the sport is linked like an activity
    other = ok(["plan", "add", "today", "Swim again", "--sport", "swim"], env)
    logged = coach(["manual", "add", "swim", "40", "--kind", "pool"], env)
    assert f"coach plan done {other['id']} --manual 1" in logged.output
    linked = ok(["plan", "done", str(other["id"])], env)
    assert (linked["workout"]["activity_id"], linked["workout"]["manual_id"]) == (None, 1)

    # several sessions of the sport: nothing is linked, both kinds of id are listed
    ride_on(conn, 803, day, hour=17)
    coach(["manual", "add", "ride", "1h", "--kind", "commute"], env)
    second = ok(["plan", "add", "today", "Ride 2", "--sport", "ride"], env)
    several = ok(["plan", "done", str(second["id"])], env)
    assert "several ride sessions" in several["remark"]
    assert "803, logged #2" in several["remark"] and "--manual ID" in several["remark"]


def test_cross_and_strength_link_their_sports(conn, env) -> None:  # noqa: F811
    """0.2.0 linked a run to every kind; kind cross takes any sport but run and strength,
    kind strength a strength session."""
    day = local_today()
    run_on(conn, 901, day)
    ride_on(conn, 902, day, key="strength_training")
    gym = ok(["plan", "add", "today", "Gym", "--kind", "strength"], env)
    assert ok(["plan", "done", str(gym["id"])], env)["workout"]["activity_id"] == 902
    ride_on(conn, 903, day + timedelta(days=-1), key="indoor_cycling")
    cross = ok(["plan", "add", "yesterday", "Cross", "--kind", "cross"], env)
    assert ok(["plan", "done", str(cross["id"])], env)["workout"]["activity_id"] == 903


def test_manual_links(conn, env) -> None:  # noqa: F811
    day = local_today()
    run_on(conn, 950, day)
    coach(["manual", "add", "climb", "90min", "--kind", "bouldering", "--rpe", "8"], env)
    w = ok(["plan", "add", "today", "Bouldering", "--sport", "climb", "--kind", "technique"], env)
    both = coach(["plan", "change", str(w["id"]), "--activity", "950", "--manual", "1"], env)
    assert both.exit_code == 2
    linked = ok(["plan", "done", str(w["id"]), "--manual", "1"], env)
    assert (linked["workout"]["manual_id"], linked["workout"]["status"]) == (1, "done")
    # linking an activity replaces the logged session, and the other way round
    swapped = ok(["plan", "change", str(w["id"]), "--activity", "950"], env)
    assert (swapped["activity_id"], swapped["manual_id"]) == (950, None)
    back = ok(["plan", "change", str(w["id"]), "--manual", "1"], env)
    assert (back["activity_id"], back["manual_id"]) == (None, 1)
    cleared = ok(["plan", "change", str(w["id"]), "--manual", "none"], env)
    assert cleared["manual_id"] is None
    missing = coach(["plan", "done", str(w["id"]), "--manual", "9"], env)
    assert missing.exit_code == 1 and "no logged session #9" in missing.output
    ok(["plan", "done", str(w["id"]), "--manual", "1"], env)

    view = ok(["plan", "show"], env)
    (today_view,) = [d for d in view["days"] if d["date"] == day.isoformat()]
    assert [m["id"] for m in today_view["manual"]] == [1]
    assert today_view["manual"][0]["workout_ids"] == [w["id"]]
    assert (view["totals"]["manual_sessions"], view["totals"]["manual_time_s"]) == (1, 5400)
    text = coach(["plan", "show"], env).output
    assert "climb technique: Bouldering → logged session #1" in text
    assert "  logged #1 climb, bouldering · 1:30:00 · RPE 8 (hard)" in text
    assert "Logged without a watch: 1 session · 1:30:00" in text


def test_a_moved_workout_keeps_its_sport(conn, env) -> None:  # noqa: F811
    past = ok(["plan", "add", "yesterday", "Ride", "--sport", "ride", "--kind", "endurance"], env)
    moved = ok(["plan", "move", str(past["id"]), "tomorrow"], env)
    assert moved["new"]["sport"] == "ride" and moved["new"]["id"] != past["id"]
    future = ok(["plan", "add", "+2", "Swim", "--sport", "swim"], env)
    assert ok(["plan", "move", str(future["id"]), "+3"], env)["new"]["sport"] == "swim"
