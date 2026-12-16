"""Without logged sessions every evaluation prints what 0.2.0 printed.

The files in ``golden_020/`` were written by thresy 0.2.0 (tag v0.2.0) from the synthetic
history below: text output byte for byte, and the JSON output. This test runs the same commands
with the current code and compares. Text must be identical. JSON must hold every key and value
of 0.2.0 (in lists the same items in the same order); the only keys it may add are
:data:`NEW_KEYS`, the additive keys of 0.3.0 for sessions logged without a watch
(``coach manual``) and the sport of planned workouts, and the night context's ``day`` (the
evening's day, added after 0.4.0; its text line shows only when the night is below normal, which
no night of this history is).

One change is deliberate (:data:`CHANGED_ON_PURPOSE`), the CHANGELOG entry under
"[Unreleased]", "Changed": "`coach analysis readiness --json`: `garmin_readiness` replaces
`garmin` (always null) and `garmin_note`; the text's last line shows Garmin's readiness or
"none stored for DATE"". 0.2.0 said Garmin's readiness was not read yet; 0.3.0 reads it. So the
readiness JSON may lose ``garmin`` and ``garmin_note`` and gain ``garmin_readiness`` (null here:
the history has no Garmin payloads), and its text may differ in its last line only, the
"Garmin training readiness" line. Every other line, key and command stays strict.

To write the files again from 0.2.0 (only when an output of 0.2.0 is meant to change, and then
from the release that changes it)::

    git archive v0.2.0 src | tar -x -C /tmp/thresy020
    export COACH_GOLDEN_WRITE=1 PYTHONPATH=/tmp/thresy020/src
    uv run pytest tests/analysis/test_unchanged_020.py

The data is made up; the dates lie in the past, so that nothing depends on the real clock.
"""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.analysis.load_data import act, hr_zones, race, workout
from tests.analysis.recovery_synth import put_day, stats_final

pytestmark = pytest.mark.db

GOLDEN = Path(__file__).parent / "golden_020"
WRITE = os.environ.get("COACH_GOLDEN_WRITE") == "1"
TODAY = date(2025, 6, 18)  # a Wednesday
NEW_KEYS = frozenset(
    {
        "manual_sessions",
        "srpe_load",
        "without_rpe",
        "manual_id",
        "manual_ids",
        "manual_candidates",
        "manual_time_s",
        "manual",
        "rpe",
        "hard_rpe",
        "sport",
        "day",
    }
)
"""Keys 0.3.0 and later may add to an object of 0.2.0's JSON."""
CHANGED_ON_PURPOSE: dict[str, dict[str, Any]] = {
    "readiness": {
        "json": frozenset(
            {"$.garmin: missing", "$.garmin_note: missing", "$.garmin_readiness: new key"}
        ),
        "last_line": (
            "Garmin training readiness: not read yet",
            f"Garmin training readiness: none stored for {TODAY}",
        ),
    },
}
"""The one deliberate change against 0.2.0 (see the module docstring): per command, the JSON
differences allowed (each exactly as :func:`_same` reports it) and the last text line of 0.2.0
with the line that replaces it. Nothing else of these commands may differ."""
VOLATILE = frozenset({"created_at", "updated_at", "sleep_synced_at"})
"""Keys whose values are the time the test ran: left out of the comparison."""

COMMANDS: dict[str, list[str]] = {
    "load": ["analysis", "load"],
    "load_run": ["analysis", "load", "--sport", "run", "--windows", "7,56"],
    "weeks": ["analysis", "weeks", "--weeks", "6"],
    "weeks_all_types": ["analysis", "weeks", "--weeks", "3", "--all-types"],
    "weeks_sport_all": ["analysis", "weeks", "--weeks", "6", "--sport", "all"],
    "months": ["analysis", "months"],
    "months_ride": ["analysis", "months", "--sport", "ride"],
    "consistency": ["analysis", "consistency", "--days", "42"],
    "adherence": ["analysis", "adherence", "--weeks", "6"],
    "quality": ["analysis", "quality", "--days", "56"],
    "quality_run": ["analysis", "quality", "--sport", "run"],
    "hrv": ["analysis", "hrv", "--days", "28"],
    "readiness": ["analysis", "readiness"],
    "night": ["analysis", "night"],
    "plan_show": ["plan", "show"],
    "plan_show_last": ["plan", "show", "last", "--weeks", "2"],
}


def _history(conn: Any) -> None:
    """Fourteen months of a runner who also rides, swims and lifts; a plan for the last six
    weeks and the next days; a race; ten weeks of nights."""
    for k in range(430, -1, -1):
        day = TODAY - timedelta(days=k)
        n = 10_000 + k
        slot = k % 7
        if slot == 0 and k:
            continue  # rest day
        if slot == 2:
            act(conn, n, day, km=12, minutes=60, load=180, aerobic_te=3.8, anaerobic_te=2.6,
                **hr_zones(14, 4))  # fmt: skip
        elif slot == 5:
            act(conn, n, day, km=22, minutes=125, load=210, ascent=240, **hr_zones(2))
        elif slot == 3:
            act(conn, n, day, type_key="cycling", km=60, minutes=120, load=110, ascent=400)
        elif slot == 4:
            act(conn, n, day, type_key="strength_training", km=0, minutes=45, load=30,
                ascent=0, hour=18)  # fmt: skip
        else:
            act(conn, n, day, km=8, minutes=45, load=70, **hr_zones(0))
        if k % 14 == 6:
            act(conn, 20_000 + k, day, type_key="lap_swimming", km=2, minutes=45, load=40,
                ascent=0, hour=19)  # fmt: skip
    # two runs on one day with a run planned: unclear which one it was
    act(conn, 30_001, TODAY - timedelta(days=10), km=6, minutes=35, load=50, hour=6)
    act(conn, 30_002, TODAY - timedelta(days=10), km=7, minutes=40, load=55, hour=19)

    for k in range(41, -1, -1):
        day = TODAY - timedelta(days=k)
        slot = k % 7
        if slot == 2:
            linked = 10_000 + k if k % 14 == 2 else None
            kind = "easy" if k == 30 else "intervals"  # an easy run that turned into intervals
            workout(conn, day, kind, "6x800", status="done" if linked else "planned",
                    activity_id=linked, distance_km=12)  # fmt: skip
        elif slot == 5:
            workout(conn, day, "long", "Long run", distance_km=22, duration_min=120)
        elif slot == 3:
            workout(conn, day, "cross", "Ride", duration_min=120)
        elif slot == 4:
            workout(conn, day, "strength", "Gym")
        elif slot == 0:
            workout(conn, day, "rest", "Rest")
        elif slot == 1 and k > 20:
            workout(conn, day, "easy", "Easy", status="skipped", distance_km=8)
        else:
            workout(conn, day, "easy", "Easy", distance_km=8, duration_min=45)
    workout(conn, TODAY - timedelta(days=14), "tempo", "Tempo on a rest day", distance_km=10)
    workout(conn, TODAY - timedelta(days=10), "easy", "Easy, which run?", distance_km=7)
    workout(conn, TODAY + timedelta(days=1), "threshold", "3x10 min", distance_km=13)
    workout(conn, TODAY + timedelta(days=2), "strength", "Gym")
    workout(conn, TODAY + timedelta(days=3), "long", "Long run", distance_km=24)
    workout(conn, TODAY + timedelta(days=5), "cross", "Swim", duration_min=45)
    race(
        conn, TODAY - timedelta(days=20), "Synthetic 10k", result={"time": "40:00", "time_s": 2400}
    )
    race(conn, TODAY + timedelta(days=30), "Synthetic half", status="planned", distance_km=21.1)

    for k in range(75, -1, -1):
        day = TODAY - timedelta(days=k)
        after_hard = k % 7 == 1
        hrv = 47 if after_hard else (58 if k % 2 else 62)
        rhr = 54 if after_hard else (49 if k % 2 else 51)
        put_day(conn, day, hrv=hrv, rhr=rhr, sleep_min=430 - 40 * after_hard)
    stats_final(conn, *(TODAY - timedelta(days=k) for k in range(1, 76)))


@pytest.fixture
def outputs(conn, test_db, tmp_path, monkeypatch) -> dict[str, tuple[str, Any]]:
    """Text and JSON of every command in :data:`COMMANDS` on the history."""
    from thresy.analysis.commands import common
    from thresy.cli import get_app
    from thresy.config import get_settings
    from thresy.tools import planning_cli

    _history(conn)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(common, "today", lambda: TODAY)
    monkeypatch.setattr(planning_cli, "_today", lambda: TODAY)
    env = {k: None for k in os.environ if k.startswith("COACH_")}
    env.update(
        COACH_DATABASE_URL=test_db.agent_url,
        COACH_TZ="UTC",
        COACH_LANGUAGE="en",
        COACH_WORKSPACE_DIR=str(tmp_path / "ws"),
    )
    runner = CliRunner()
    out = {}
    for name, args in COMMANDS.items():
        get_settings.cache_clear()
        shown = runner.invoke(get_app(), args, env=env)
        assert shown.exit_code == 0, (name, shown.output)
        data = runner.invoke(get_app(), [*args, "--json"], env=env)
        assert data.exit_code == 0, (name, data.output)
        out[name] = (shown.output, json.loads(data.output))
    get_settings.cache_clear()
    return out


def _drop_volatile(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _drop_volatile(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [_drop_volatile(v) for v in value]
    return value


def _same(old: Any, new: Any, path: str = "$") -> list[str]:
    """Where ``new`` differs from ``old`` other than by :data:`NEW_KEYS` added to objects."""
    if isinstance(old, dict) and isinstance(new, dict):
        problems = [f"{path}.{k}: missing" for k in old if k not in new]
        problems += [f"{path}.{k}: new key" for k in new if k not in old and k not in NEW_KEYS]
        for k in old:
            if k in new:
                problems += _same(old[k], new[k], f"{path}.{k}")
        return problems
    if isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            return [f"{path}: {len(old)} items, now {len(new)}"]
        return [
            p
            for i, (a, b) in enumerate(zip(old, new, strict=True))
            for p in _same(a, b, f"{path}[{i}]")
        ]
    return [] if old == new else [f"{path}: {old!r}, now {new!r}"]


def test_every_output_is_that_of_020(outputs) -> None:
    if WRITE:
        GOLDEN.mkdir(exist_ok=True)
        for name, (text, data) in outputs.items():
            (GOLDEN / f"{name}.txt").write_text(text)
            dumped = json.dumps(_drop_volatile(data), indent=1, sort_keys=True, ensure_ascii=False)
            (GOLDEN / f"{name}.json").write_text(dumped + "\n")
        pytest.skip("golden files written")
    problems = []
    for name, (text, data) in outputs.items():
        golden_text = (GOLDEN / f"{name}.txt").read_text()
        changed = CHANGED_ON_PURPOSE.get(name)
        if changed is not None:
            golden_text = _replace_last_line(golden_text, *changed["last_line"])
        if text != golden_text:
            problems.append(f"{name}: the text differs from 0.2.0")
        golden = _drop_volatile(json.loads((GOLDEN / f"{name}.json").read_text()))
        found = _same(golden, _drop_volatile(data))
        if changed is not None:
            allowed = changed["json"]
            problems += [f"{name}: {p}: expected" for p in sorted(allowed) if p not in found]
            found = [p for p in found if p not in allowed]
        problems += [f"{name}: {p}" for p in found]
    assert not problems, "\n".join(problems)


def _replace_last_line(text: str, old: str, new: str) -> str:
    """``text`` with its last line, which must be ``old``, replaced by ``new``."""
    lines = text.split("\n")
    assert lines[-1] == "" and lines[-2] == old, f"the golden file does not end with {old!r}"
    return "\n".join([*lines[:-2], new, ""])


def test_the_readiness_exception_is_only_the_garmin_line(outputs) -> None:
    """The exception of :data:`CHANGED_ON_PURPOSE`: everything of readiness before its last
    line is 0.2.0's, the new key holds nothing without Garmin payloads, and the three keys are
    the only JSON differences."""
    if WRITE:
        pytest.skip("golden files written")
    text, data = outputs["readiness"]
    golden_text = (GOLDEN / "readiness.txt").read_text()
    assert text.split("\n")[:-2] == golden_text.split("\n")[:-2]
    assert text.split("\n")[-2] == f"Garmin training readiness: none stored for {TODAY}"
    assert data["garmin_readiness"] is None
    golden = _drop_volatile(json.loads((GOLDEN / "readiness.json").read_text()))
    assert sorted(_same(golden, _drop_volatile(data))) == sorted(
        CHANGED_ON_PURPOSE["readiness"]["json"]
    )
    assert set(CHANGED_ON_PURPOSE) == {"readiness"}


def test_the_history_reaches_every_part_of_the_outputs(outputs) -> None:
    """The comparison means something only if the history exercises the outputs: hard
    sessions from plan, Garmin and a race, unclear and missed workouts, several sports."""
    load = outputs["load_run"][1]
    sources = {s["source"] for w in load["windows"] for s in w["hard_sessions"]["sessions"]}
    assert {"plan", "garmin", "race"} <= sources
    assert len(outputs["load"][1]["windows"][0]["per_sport"]) >= 3
    states = {w["state"] for wk in outputs["adherence"][1]["weeks"] for w in wk["workouts"]}
    assert {"done", "skipped", "missed", "unclear"} <= states
    quality = outputs["quality"][1]["sessions"]
    assert {"race", "plan", "garmin"} <= {s["source"] for s in quality}
    assert any(s["harder_than_planned"] for s in quality)
    assert outputs["hrv"][1]["nights"]
    assert "Ran:" in outputs["plan_show"][0]
