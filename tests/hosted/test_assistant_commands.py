"""Every command the contract offers a host's assistant works for a role that may only read."""

from __future__ import annotations

import importlib.resources
import json
import tomllib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
import typer

from tests import synthetic
from tests.analysis.recovery_synth import put_day, put_race
from tests.analysis.sport_synth import cp_session, ride, swim, swim_lengths
from tests.analysis.synth import (
    Phase,
    hill_out_and_back,
    interval_phases,
    laps_for,
    put_activity,
    records,
)
from tests.hosted.conftest import files_in, run_coach, today
from thresy import store
from thresy.cli import get_app

pytestmark = pytest.mark.db

COMMANDS = tomllib.loads(
    importlib.resources.files("thresy").joinpath("contract.toml").read_text("utf-8")
)["assistant"]["commands"]

BOARD = "beastmaker-2000"
HILLS, INTERVALS, LATEST, RIDE, SWIM, INDOOR = 10, 20, 30, 40, 50, 60
RACE_RUN = 70


@pytest.fixture(scope="module")
def athlete(host, tmp_path_factory) -> Any:
    """Three months of a made-up athlete: runs, rides, swims, nights, races, a plan, hangs."""
    now = today()

    def at(days_ago: int) -> datetime:
        return datetime.combine(now - timedelta(days=days_ago), time(13, 0), tzinfo=UTC)

    def run(activity_id: int, days_ago: int, phases: list[Phase], **kw: Any) -> None:
        t0 = at(days_ago)
        laps = laps_for(phases, ["manual"] * len(phases), t0=t0)
        put_activity(
            conn, activity_id, records(phases, t0=t0, noise=1.0), laps, t0=t0, utc_offset_h=-6, **kw
        )

    with host.connect() as conn:
        for k in range(90):
            day = now - timedelta(days=k)
            night = {"levels": None, "sleep_min": 420 + 10 * (k % 5)}
            put_day(conn, day, hrv=60 + k % 4, rhr=50 + k % 3, resp=14 + k % 2, **night)
            store.upsert_wellness(conn, day, stats=synthetic.daily_stats(day))
        for k in range(6):
            run(HILLS + k, 12 + 12 * k, hill_out_and_back(), name="Hills")
        run(INTERVALS, 9, interval_phases(), name="Intervals")
        run(INTERVALS + 1, 30, interval_phases(), name="Intervals")
        steady = [Phase(2400, speed=3.2, hr=(135, 150), power=260)]
        for k in range(12):
            run(LATEST + k, 1 + 7 * k, steady, name="Easy")
        run(RACE_RUN, 20, [Phase(2700, speed=3.8, hr=(160, 175), power=330)], name="Race")
        for k in range(3):
            ride(conn, RIDE + k, now - timedelta(days=5 + 20 * k), cp_session())
        ride(conn, INDOOR, now - timedelta(days=8), cp_session(), indoor=True)
        for k in range(2):
            lengths = [
                ("freestyle", 16, 24.0, 18), ("rest", 300), ("freestyle", 8, 22.0, 17),
                ("rest", 60), ("breaststroke", 8, 32.0, 14),
            ]  # fmt: skip
            swim(conn, SWIM + k, now - timedelta(days=6 + 25 * k), swim_lengths(lengths))
        put_race(conn, now - timedelta(days=20), activity_id=RACE_RUN)
        put_race(conn, now + timedelta(days=21), name="Sample Race", status="planned")
        conn.execute("UPDATE races SET distance_km = 10")
        conn.execute(
            "INSERT INTO segments (key, name, start_lat, start_lon, end_lat, end_lon, uphill)"
            " VALUES ('hill', 'Sample Hill', 10.0046, 20.0, 10.0134, 20.0, true)"
        )

    # The athlete's own records, through the commands that write them.
    home = tmp_path_factory.mktemp("seed")
    env = host.script_env(home)
    for line in (
        f"plan add {now - timedelta(days=1)} Easy --duration-min 40",
        f"plan add {now + timedelta(days=2)} Long --duration-min 90",
        "manual add climb 90min --kind bouldering --rpe 7",
        "athlete thresholds set max_hr 190",
        "athlete thresholds set ftp_w 250 --sport ride",
        f"hangboard my-board add {BOARD}",
        "hangboard test two-arm-little-edges --added 10 --weight 70",
    ):
        done = run_coach(line.split(), env, home)
        assert done.returncode == 0, (line, done.stdout, done.stderr)
    return host


SAMPLES: dict[str, list[str]] = {
    "analysis": ["day", "catalog", "readiness --json"],
    "plan-show": ["", "--weeks 2 --json"],
    "races-list": ["", "--all --json"],
    "races-show": ["1", "2 --json"],
    "manual-list": ["", "--days 7 --json"],
    "thresholds-show": ["", "--sport ride --json"],
    "thresholds-history": ["", "max_hr --json"],
    "cycle-show": ["", "--json"],
    "lifestyle-show": ["", "--json"],
    "hangboard-boards": ["", "--json"],
    "hangboard-board": [BOARD, f"{BOARD} --json"],
    "hangboard-grips": [f"{BOARD} --grade 6C", f"{BOARD} --grade V5 --json"],
    "hangboard-my-boards": ["", "--all --json"],
    "hangboard-list": ["", "--json"],
    "hangboard-plan": [
        "--age 30 --years-climbing 6",
        "--age 30 --years-climbing 6 --weeks 4 --json",
    ],
    "sync-status": ["", "--json"],
    "schema": ["", "runs --json"],
}
"""Arguments for each command of the list; every one also runs with --help."""

ANALYSIS: dict[str, str] = {
    "list": "--days 30",
    "catalog": "--sport run",
    "activity": "last",
    "intervals": f"{INTERVALS}",
    "intervals-compare": "--rep-s 180",
    "sensor": "last",
    "laps": f"{INTERVALS}",
    "timeline": "last",
    "stretch": f"{LATEST}@1.0-3.0",
    "drift": f"{LATEST}@10:00-38:00",
    "zones": "--days 28",
    "effort": "--days 28",
    "compare": f"{LATEST} {LATEST + 1}",
    "similar": f"{HILLS}",
    "grades": f"{HILLS} {HILLS + 1}",
    "bests": "",
    "records": "",
    "predict": "10",
    "efficiency": "",
    "heat": "",
    "terrain": "",
    "fitness": "",
    "garmin-status": "",
    "thresholds-estimate": "",
    "race-review": f"{RACE_RUN}",
    "night": "",
    "wellness": "--days 14",
    "day": "--days 7",
    "hrv": "",
    "rhr": "",
    "sleep": "",
    "readiness": "",
    "illness-watch": "",
    "cycle": "",
    "lifestyle": "",
    "load": "",
    "weeks": "",
    "months": "",
    "distribution": "",
    "consistency": "",
    "adherence": "",
    "quality": "",
    "taper": "",
    "power-curve": "",
    "ride-climbs": f"{RIDE}",
    "cadence": f"{RIDE}",
    "indoor-outdoor": "",
    "swim": f"{SWIM}",
    "swim-trend": "",
    "css": "",
    "finger-strength": "",
    "segments list": "",
    "segments history": "hill",
    "segments match": f"{HILLS}",
    "route find": f"{HILLS}",
    "route compare": f"{HILLS} {HILLS + 1}",
}
WRITES = {"segments import"}


def run_all(host, calls: list[list[str]], tmp_path: Path) -> list[Any]:
    """Each call in the assistant's environment, with an empty HOME and working directory of its
    own, outside the repository; several at a time."""

    def one(numbered: tuple[int, list[str]]) -> Any:
        i, args = numbered
        home, work = tmp_path / f"home{i}", tmp_path / f"work{i}"
        home.mkdir()
        work.mkdir()
        done = run_coach(args, host.assistant_env(home), work)
        return args, done, files_in(home) + files_in(work)

    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(one, enumerate(calls)))


def problems(results: list[Any]) -> list[Any]:
    found = []
    for args, done, files in results:
        if done.returncode != 0 or done.stderr or not done.stdout.strip() or files:
            said = (done.stdout[-300:], done.stderr[-600:])
            found.append((" ".join(args), done.returncode, *said, files))
        elif "--json" in args:
            json.loads(done.stdout)
    return found


def test_every_offered_command_reads(athlete, tmp_path) -> None:
    assert set(SAMPLES) == {c["name"] for c in COMMANDS}
    calls = [
        [*c["argv"][1:], *sample.split()]
        for c in COMMANDS
        for sample in [*SAMPLES[c["name"]], "--help"]
    ]
    found = problems(run_all(athlete, calls, tmp_path))
    assert not found, "\n\n".join(map(str, found))


def leaves(command: Any, path: str = "") -> set[str]:
    children = getattr(command, "commands", None)
    if children is None:
        return {path}
    return {leaf for name, c in children.items() for leaf in leaves(c, f"{path} {name}".strip())}


def test_every_evaluation_reads(athlete, tmp_path) -> None:
    """`coach analysis` is one entry of the list, so everything under it has to work."""
    group = typer.main.get_command(get_app()).commands["analysis"]
    assert set(ANALYSIS) | WRITES == leaves(group)
    calls = [
        ["analysis", *leaf.split(), *args.split(), "--json"] for leaf, args in ANALYSIS.items()
    ]
    found = problems(run_all(athlete, calls, tmp_path))
    assert not found, "\n\n".join(map(str, found))


def test_nothing_the_assistant_runs_can_write(athlete, tmp_path) -> None:
    """The commands it may reach that would write say so, and write nothing."""
    calls = [
        ["hangboard", "plan", "--age", "30", "--years-climbing", "6", "--save"],
        ["plan", "add", "tomorrow", "Easy"],
        ["apply", "--json"],
    ]

    def counts() -> list[int]:
        with athlete.connect() as conn:
            return [
                conn.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"]
                for t in ("planned_workouts", "applied_changes")
            ]

    before = counts()
    home = tmp_path / "home"
    home.mkdir()
    for args in calls:
        wish = json.dumps({"changes": [{"id": "x", "do": ["plan", "add", "tomorrow", "Easy"]}]})
        done = run_coach(args, athlete.assistant_env(home), home, stdin=wish)
        assert done.returncode == 1, (args, done.stdout, done.stderr)
        assert "may not change" in done.stderr or "may only read" in done.stdout, args
        assert "Traceback" not in done.stderr
    assert counts() == before


def test_the_hosts_time_zone_decides_what_today_is(athlete, tmp_path) -> None:
    env = athlete.assistant_env(tmp_path)
    for zone in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):  # never on the same day
        done = run_coach(["sync", "status", "--json"], env | {"BOARD_TIME_ZONE": zone}, tmp_path)
        from zoneinfo import ZoneInfo

        assert json.loads(done.stdout)["today"]["wake_date"] == str(
            datetime.now(ZoneInfo(zone)).date()
        )
