"""What a tile's refresh script runs inside a host: ``coach apply`` and ``coach route plan``, as
the role that owns the schema and with libpq's variables only."""

from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.analysis.synth import T0, Phase, put_activity, records
from tests.hosted.conftest import files_in, run_coach, today
from tests.tools.route_fakes import FakeORS, FakeTiles, mock_client
from tests.tools.test_send import coach
from thresy.tools import route_plot, route_provider
from thresy.tools.route import read_gpx

pytestmark = pytest.mark.db


def test_apply_end_to_end(host, tmp_path) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    env = host.script_env(home)
    day = (today() + timedelta(days=3)).isoformat()
    add = {"id": "w1", "do": ["plan", "add", day, "Easy hour", "--duration-min", "60"]}
    wishes = [
        add,
        {"id": "w2", "do": ["coach", "athlete", "thresholds", "set", "max_hr", "191"]},
        {"id": "w3", "do": ["sql", "DELETE FROM runs"]},
        {"id": "w4", "do": ["plan", "done", "99999"]},
    ]

    def apply(*changes: Any) -> dict[str, Any]:
        text = json.dumps({"changes": list(changes)})
        done = run_coach(["apply", "--budget-s", "45", "--json"], env, work, stdin=text)
        assert (done.returncode, done.stderr) == (0, ""), done.stdout
        return json.loads(done.stdout)

    first = apply(*wishes)
    assert [r["status"] for r in first["results"]] == ["done", "done", "refused", "failed"]
    assert first["error"] is None
    again = apply(*wishes)
    assert [r["status"] for r in again["results"]] == ["already", "already", "refused", "already"]
    assert [r.get("outcome") for r in again["results"]] == ["done", "done", None, "failed"]

    # The assistant sees the result with its own, read-only command.
    shown = run_coach(["plan", "show", day, "--json"], host.assistant_env(home), work)
    assert shown.stdout.count("Easy hour") == 1, shown.stderr
    assert files_in(home) == files_in(work) == []


@pytest.fixture
def script(host, tmp_path, monkeypatch) -> dict[str, str]:
    """This process with a script's environment, in an empty working directory."""
    env = host.script_env(tmp_path / "home")
    for name in ("PATH", "HOME", "TMPDIR", "LANG"):
        env.pop(name)  # this process keeps its own
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    files = tmp_path / "files"
    return {
        "COACH_WORKSPACE_DIR": str(files),
        "COACH_ROUTE_TILE_CACHE_DIR": str(files / "tiles"),
        "COACH_ROUTE_API_KEY": "test-route-key-0123456789abcdef",
    }


def test_route_plan_in_a_scripts_environment(host, script, tmp_path, monkeypatch) -> None:
    """The start comes from the athlete's history, so this needs the database; the GPX file and
    the picture land in the folder that was given, nothing in the working directory."""
    assert not any(name.startswith("COACH_DATABASE") for name in os.environ)
    ors, tiles = FakeORS(), FakeTiles()
    monkeypatch.setattr(route_provider, "make_client", lambda: mock_client(ors))
    monkeypatch.setattr(route_plot, "make_tile_client", lambda: mock_client(tiles))
    out_and_back = [Phase(600, speed=3.0), Phase(600, speed=3.0, direction=-1)]
    with host.connect() as conn:
        for n in range(3):
            t0 = T0 + timedelta(days=n)
            put_activity(conn, 9000 + n, records(out_and_back, t0=t0), t0=t0)
    try:
        args = ["route", "plan", "--distance", "5", "--candidates", "1", "--plot", "--json"]
        result = coach(args, script)
        assert result.exit_code == 0, result.output
        (route,) = json.loads(result.stdout)["candidates"]
        out = tmp_path / "files" / "out"
        gpx = Path(route["file"])
        assert gpx.parent == out and len(read_gpx(gpx)) > 2
        assert sorted(p.suffix for p in out.iterdir()) == [".gpx", ".png"]
        assert ors.requests and tiles.requests
        assert files_in(tmp_path / "work") == []
    finally:
        with host.connect() as conn:
            conn.execute("DELETE FROM activities WHERE id BETWEEN 9000 AND 9002")


def test_route_plan_says_both_ways_to_name_a_database(script, monkeypatch) -> None:
    for name in ("PGHOST", "PGSERVICE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(route_provider, "make_client", lambda: mock_client(FakeORS()))
    result = coach(["route", "plan", "--distance", "5", "--json"], script)
    assert result.exit_code == 1
    message = json.loads(result.stdout)["error"]
    assert "COACH_DATABASE_URL" in message and "PGHOST" in message
