"""coach hangboard my-board | test | log | plan | list | delete, as the coach runs them
(coach_agent), on synthetic data: a 70 kg athlete on the Beastmaker 2000."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import pytest

from tests import synthetic
from tests.tools.test_send import coach
from thresy import store as garmin_store
from thresy.tools import plan as plan_tools

pytestmark = pytest.mark.db

TODAY = date(2030, 3, 6)  # a Wednesday
BOARD = "beastmaker-2000"


@pytest.fixture
def env(test_db, conn, tmp_path, monkeypatch) -> dict[str, str]:
    """The agent's settings; ``conn`` empties the database first. Today is fixed."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("thresy.hangboard.athlete_cli._today", lambda: TODAY)
    monkeypatch.setattr("thresy.analysis.commands.common.today", lambda: TODAY)
    return {"COACH_DATABASE_URL": test_db.agent_url, "COACH_TZ": "UTC"}


def run(env: dict[str, str], *args: str, code: int = 0) -> Any:
    result = coach(list(args), env)
    assert result.exit_code == code, result.output
    return result


def run_json(env: dict[str, str], *args: str, code: int = 0) -> Any:
    return json.loads(run(env, *args, "--json", code=code).output)


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


def board(env: dict[str, str]) -> None:
    run(env, "hangboard", "my-board", "add", BOARD)


def a_test(env: dict[str, str], added: float, offset: int = 0, **kw: str) -> dict[str, Any]:
    args = ["hangboard", "test", "two-arm-little-edges", "--added", str(added)]
    args += ["--weight", kw.pop("weight", "70"), "--date", day(offset)]
    for name, value in kw.items():
        args += [f"--{name.replace('_', '-')}", value]
    return run_json(env, *args)


# my-board --------------------------------------------------------------------------------------


def test_my_board_add_list_default_remove(env) -> None:
    bad = run(env, "hangboard", "my-board", "add", "no-such-board", code=2)
    assert "beastmaker-2000" in bad.output
    first = run_json(env, "hangboard", "my-board", "add", BOARD)
    assert first["stored"] and first["board"]["default"]
    again = run_json(env, "hangboard", "my-board", "add", BOARD)
    assert not again["stored"] and again["board"]["id"] == first["board"]["id"]
    gym = run_json(env, "hangboard", "my-board", "add", BOARD, "--label", "gym")
    assert gym["stored"] and not gym["board"]["default"]
    assert run_json(env, "hangboard", "my-board", "default", "gym")["board"]["default"]
    listed = run_json(env, "hangboard", "my-board", "list")["boards"]
    assert [b["label"] for b in listed] == ["gym", None]
    removed = run_json(env, "hangboard", "my-board", "remove", "gym")
    assert removed["board"]["removed_at"] and removed["default"]["id"] == first["board"]["id"]
    assert len(run_json(env, "hangboard", "my-board", "list", "--all")["boards"]) == 2
    run(env, "hangboard", "my-board", "remove", "gym", code=1)


# test ------------------------------------------------------------------------------------------


def test_a_test_needs_a_board_and_a_body_weight(env, conn) -> None:
    out = run(env, "hangboard", "test", "two-arm-little-edges", "--added", "20", code=1)
    assert "my-board add" in out.output
    board(env)
    out = run(env, "hangboard", "test", "two-arm-little-edges", "--added", "20", code=1)
    assert "coach athlete thresholds set weight_kg" in out.output
    run(env, "athlete", "thresholds", "set", "weight_kg", "70", "--from", day(-30))
    data = run_json(env, "hangboard", "test", "two-arm-little-edges", "--added", "20")
    assert data["body_weight"]["weight_kg"] == 70
    assert data["s20"]["s20_pct"] == pytest.approx(140.0, abs=0.1)
    assert data["grade"]["band"] == "within" and data["grade"]["low"] and data["grade"]["high"]
    session = data["session"]
    assert (session["sport"], session["kind"], session["duration_s"]) == (
        "climb",
        "hangboard",
        1800,
    )


def test_tests_show_change_and_the_best_of_the_day_counts(env) -> None:
    board(env)
    first = a_test(env, 10, -60)
    assert first["change"] == {"previous": None, "first": None}
    a_test(env, 16, -30)
    a_test(env, 18, 0, rpe="8")
    lower = a_test(env, 14, 0)
    assert lower["day_s20_pct"] > lower["s20"]["s20_pct"]
    text = run(
        env, "hangboard", "test", "two-arm-little-edges", "--added", "18", "--weight", "70"
    ).output
    assert "already stored" in text
    assert "since the first test" in text


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--added", "5", "--assist", "5"], "not both"),
        (["--seconds", "60"], "test hangs last"),
        (["--grip", "little-edge:4F:open"], "TEST or --grip"),
        (["--manual", "1", "--activity", "2"], "--manual or --activity"),
        (["--manual", "1", "--rpe", "7"], "new session"),
    ],
)
def test_test_bad_options(env, args: list[str], message: str) -> None:
    board(env)
    out = run(env, "hangboard", "test", "two-arm-little-edges", "--weight", "70", *args, code=2)
    assert message in out.output


def test_unknown_test_and_grip_exit_2(env) -> None:
    board(env)
    out = run(env, "hangboard", "test", "one-arm-pinky", "--weight", "70", code=2)
    assert "two-arm-little-edges" in out.output
    run(env, "hangboard", "test", "--grip", "nowhere:4F:open", "--weight", "70", code=2)


def test_grip_test_calibrates(env) -> None:
    board(env)
    a_test(env, 20, -1)
    data = run_json(
        env,
        "hangboard",
        "test",
        "--grip",
        "big-edge:3F:half-crimp",
        "--added",
        "18",
        "--weight",
        "70",
    )
    assert data["s20"] is None and data["test"] is None
    c = data["calibration"]
    assert c["efforts"] == 1 and c["prior"] == pytest.approx(0.916, abs=0.001)
    observed = (70 + 18) / 70 * 100 / 140
    assert c["personal"] == pytest.approx((2 * c["prior"] + observed) / 3, abs=0.002)


# log -------------------------------------------------------------------------------------------


def test_log_groups_into_one_new_session(env, conn) -> None:
    board(env)
    data = run_json(
        env,
        "hangboard",
        "log",
        "--set",
        "little-edge:4F:half-crimp 5x1 10s/3min +12kg fail=5",
        "--set",
        "big-edge:4F:open 3x6 7s/3s/3min -2kg",
        "--weight",
        "70",
        "--rpe",
        "7",
    )
    first, second = data["stored"]
    assert (first["protocol"], first["effort"], first["failed_rep"]) == ("max-hang", "max", 5)
    assert first["set_rest_s"] == 180 and first["rest_s"] is None
    assert (second["protocol"], second["effort"], second["added_kg"]) == ("repeater", "reserve", -2)
    session = data["session"]
    assert session["kind"] == "hangboard" and session["rpe"] == 7
    assert session["duration_s"] % 300 == 0
    again = run_json(
        env,
        "hangboard",
        "log",
        "--set",
        "little-edge:4F:half-crimp 5x1 10s/3min +12kg fail=5",
        "--manual",
        str(session["id"]),
        "--weight",
        "70",
    )
    assert again["stored"][0]["new"] is False
    count = conn.execute("SELECT count(*) AS n FROM hangboard_sets").fetchone()["n"]
    assert count == 2


def test_log_checks_grips_and_options(env) -> None:
    board(env)
    out = run(env, "hangboard", "log", "--set", "little-edge:2F:open 3x1 10s", code=2)
    assert "little-edge:4F:open" in out.output
    run(env, "hangboard", "log", "--set", "little-edge:4F:open 3x1", code=2)
    run(env, "hangboard", "log", code=2)
    out = run(
        env,
        "hangboard",
        "log",
        "--set",
        "little-edge:4F:open 3x1 10s",
        "--set",
        "big-edge:4F:open 3x1 10s",
        "--failed-rep",
        "2",
        code=2,
    )
    assert "exactly one --set" in out.output
    warned = run_json(
        env,
        "hangboard",
        "log",
        "--set",
        "little-edge:4F:full-crimp 2x1 10s easy",
        "--weight",
        "70",
    )
    assert any("not prescribed" in n for n in warned["notes"])


def test_log_into_a_garmin_activity(env, conn) -> None:
    board(env)
    garmin_store.upsert_activity(
        conn,
        synthetic.activity(
            7001,
            type_key="indoor_climbing",
            start_local=f"{day(-1)} 18:00:00",
            start_gmt=f"{day(-1)} 17:00:00",
            name="Climbing",
        ),
        source="test",
    )
    data = run_json(
        env,
        "hangboard",
        "log",
        "--set",
        "big-edge:4F:open 3x1 10s",
        "--activity",
        "7001",
        "--weight",
        "70",
    )
    assert data["stored"][0]["activity_id"] == 7001
    assert data["stored"][0]["date"] == day(-1)
    run(env, "hangboard", "log", "--set", "big-edge:4F:open 3x1 10s", "--activity", "9", code=1)


def test_list_and_delete(env) -> None:
    board(env)
    a_test(env, 20, -2)
    run(env, "hangboard", "log", "--set", "big-edge:4F:open 3x1 10s", "--weight", "70")
    listed = run_json(env, "hangboard", "list", "--days", "7")
    assert listed["sessions"] == 2 and listed["hangs"] == 4
    set_id = listed["sets"][-1]["id"]
    run_json(env, "hangboard", "delete", str(set_id))
    assert run_json(env, "hangboard", "list")["hangs"] == 1
    run(env, "hangboard", "delete", str(set_id), code=1)


# plan ------------------------------------------------------------------------------------------

PLAN = ["hangboard", "plan", "--age", "30", "--years-climbing", "5"]


@pytest.mark.parametrize(
    ("extra", "reason"),
    [
        (["--age", "15"], "under-16"),
        (["--years-climbing", "0.5"], "beginner"),
        (["--finger-injury"], "finger-injury"),
        (["--days", "mon,tue"], "days-in-a-row"),
    ],
)
def test_plan_safety_refusals(env, extra: list[str], reason: str) -> None:
    board(env)
    a_test(env, 20, -1)
    args = [*PLAN, *extra]
    data = run_json(env, *args, code=1)
    assert data["refused"] == reason


@pytest.mark.parametrize(
    "extra",
    [["--goal", "power"], ["--focus", "slopers"], ["--weeks", "9"], ["--per-week", "4"],
     ["--age", "-3"], ["--days", "mon,xyz"], ["--weight", "300"]],
)  # fmt: skip
def test_plan_bad_options_exit_2_before_anything_else(env, extra: list[str]) -> None:
    run(env, *PLAN, *extra, code=2)  # no board, no test: the option is checked first


def test_plan_needs_a_recent_test(env) -> None:
    board(env)
    assert run_json(env, *PLAN, code=1)["refused"] == "no-recent-test"
    a_test(env, 20, -43)
    data = run_json(env, *PLAN, code=1)
    assert data["refused"] == "no-recent-test" and "43 days old" in data["error"]


def test_plan_print_save_log_and_retest(env, conn) -> None:
    board(env)
    a_test(env, 20, -3)
    printed = run_json(env, *PLAN, "--goal", "mixed")
    assert printed["saved"] is None
    assert printed["start"] == day(5)  # the next Monday
    assert [s["kind"] for s in printed["sessions"]] == ["max-hang", "repeater"] * 3 + [
        "max-hang",
        "test",
    ]
    first = printed["sessions"][0]["target"]["hangboard"]
    assert first["groups"][0]["added_kg"] == 12.0 and first["s20_pct"] == 140.0
    text = run(env, *PLAN, "--goal", "mixed").output
    assert "Not saved" in text and "Warm-up" in text

    saved = run_json(env, *PLAN, "--goal", "mixed", "--save")["saved"]
    assert len(saved) == 8
    assert all(w["kind"] == "hangboard" and w["sport"] == "climb" for w in saved)
    # the same block again would put hangboard days on top of the saved ones
    assert run_json(env, *PLAN, "--save", code=1)["refused"] == "days-in-a-row"

    logged = run_json(env, "hangboard", "log", "--planned", str(saved[0]["id"]), "--weight", "70")
    assert [g["grip"] for g in logged["stored"]] == [
        "little-edge:4F:half-crimp",
        "little-edge:4F:open",
    ]
    assert all(
        g["effort"] == "reserve" and g["planned_id"] == saved[0]["id"] for g in logged["stored"]
    )
    workout = plan_tools.get(conn, saved[0]["id"])
    assert workout["status"] == "done" and workout["manual_id"] == logged["session"]["id"]

    retest_id = str(saved[-1]["id"])
    out = run(env, "hangboard", "log", "--planned", retest_id, code=2)
    assert "coach hangboard test two-arm-little-edges" in out.output
    tested = run_json(
        env, "hangboard", "test", "--planned", retest_id, "--added", "22", "--weight", "70"
    )
    assert tested["test"] == "two-arm-little-edges"
    assert plan_tools.get(conn, saved[-1]["id"])["status"] == "done"


def test_young_climber_gets_repeaters_only(env) -> None:
    board(env)
    a_test(env, 20, -1)
    data = run_json(env, *PLAN[:-1], "2")
    assert {s["kind"] for s in data["sessions"]} == {"repeater", "test"}
