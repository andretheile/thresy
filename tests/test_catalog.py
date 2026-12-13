"""The evaluation catalog: the registry, its checks, `coach analysis catalog`, and that every
command under `coach analysis` (and every helper) has an entry pointing at a real command."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import typer
from typer.testing import CliRunner

from thresy import catalog
from thresy.analysis.cli import app as analysis_app
from thresy.cli import get_app

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()


def is_group(command: Any) -> bool:
    """Typer ships its own copy of click, so test for a group by its sub-commands."""
    return isinstance(getattr(command, "commands", None), dict)


def leaves(command: Any, path: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    """Every runnable command under ``command``, as its words."""
    if is_group(command):
        found = []
        for name, sub in command.commands.items():
            found += leaves(sub, (*path, name))
        return found
    return [path]


def find(path: tuple[str, ...]) -> Any:
    command = typer.main.get_command(get_app())
    for word in path:
        if not is_group(command) or word not in command.commands:
            return None
        command = command.commands[word]
    return command


def option_names(command: Any) -> set[str]:
    return {opt for p in command.params for opt in (*p.opts, *p.secondary_opts)}


@pytest.fixture(scope="module")
def registered() -> list[catalog.Entry]:
    catalog.load()
    return catalog.entries()


# The registry --------------------------------------------------------------------------------


def test_make_entry_derives_the_command_and_options() -> None:
    entry = catalog.make_entry(
        "coach analysis intervals-compare --rep-m M|--rep-s S [--since D]",
        question="How did the reps develop?",
        group="session",
        outputs=("reps",),
        doc="docs/analysis/session.md#intervals-compare",
        sports=("run",),
    )
    assert entry.path == ("analysis", "intervals-compare")
    assert entry.command == "coach analysis intervals-compare"
    assert entry.options == ("--rep-m", "--rep-s", "--since")
    assert entry.as_dict() == {
        "name": "coach analysis intervals-compare --rep-m M|--rep-s S [--since D]",
        "command": "coach analysis intervals-compare",
        "question": "How did the reps develop?",
        "group": "session",
        "sports": ["run"],
        "outputs": ["reps"],
        "doc": "docs/analysis/session.md#intervals-compare",
    }
    assert tuple(entry.as_dict()) == catalog.ENTRY_KEYS


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"name": "analysis list"}, "must start with 'coach <command>'"),
        ({"question": "Which runs"}, "ending in '?'"),
        ({"group": "misc"}, "group"),
        ({"outputs": ()}, "outputs"),
        ({"doc": "docs/analysis.md"}, "doc"),
        ({"sports": ("running",)}, "sport"),
    ],
)
def test_make_entry_refuses_bad_fields(change: dict, message: str) -> None:
    fields = {
        "name": "coach analysis list",
        "question": "Which runs?",
        "group": "helpers",
        "outputs": ("activities",),
        "doc": "docs/analysis.md#list",
        "sports": "all",
    } | change
    with pytest.raises(ValueError, match=re.escape(message)):
        catalog.make_entry(fields.pop("name"), **fields)


def test_register_twice_is_a_no_op_but_a_clash_is_an_error(monkeypatch) -> None:
    monkeypatch.setattr(catalog, "_REGISTRY", {})
    fields = {
        "question": "Q?",
        "group": "load",
        "outputs": ("weeks",),
        "doc": "docs/analysis/load.md#weeks",
    }
    first = catalog.register("coach analysis weeks", **fields)
    assert catalog.register("coach analysis weeks", **fields) == first
    with pytest.raises(ValueError, match="registered twice"):
        catalog.register("coach analysis weeks", **(fields | {"question": "Other?"}))


def test_the_decorator_returns_the_function_unchanged(monkeypatch) -> None:
    monkeypatch.setattr(catalog, "_REGISTRY", {})

    def command() -> str:
        return "ran"

    wrapped = catalog.evaluation(
        "coach analysis night",
        question="How was the night?",
        group="recovery",
        outputs=("night",),
        doc="docs/analysis/recovery.md#night",
    )(command)
    assert wrapped is command and wrapped() == "ran"
    assert [e.name for e in catalog.entries()] == ["coach analysis night"]


def test_search_needs_every_word_in_name_question_or_outputs(monkeypatch) -> None:
    monkeypatch.setattr(catalog, "_REGISTRY", {})
    catalog.register(
        "coach analysis activity [ACTIVITY]",
        question="Did the heart rate drift?",
        group="session",
        outputs=("decoupling_pct",),
        doc="docs/analysis/session.md#activity",
        sports=("run",),
    )
    catalog.register(
        "coach analysis wellness",
        question="How has HRV developed?",
        group="recovery",
        outputs=("days",),
        doc="docs/analysis/recovery.md#wellness",
    )
    names = lambda **kw: [e.name.split()[2] for e in catalog.entries(**kw)]  # noqa: E731
    assert names(search="HEART drift") == ["activity"]
    assert names(search="decoupling") == ["activity"]  # an output key
    assert names(search="heart-rate") == ["activity"]  # - counts as a space
    assert names(search="drifts") == ["activity"]  # a plural matches the singular
    assert names(search="heart hrv") == []
    assert names(group="recovery") == ["wellness"]
    assert names(sport="run") == ["activity", "wellness"]  # the family or every sport
    assert names(sport="swim") == ["wellness"]
    assert names(sport="all") == ["wellness"]
    with pytest.raises(ValueError, match="group"):
        catalog.entries(group="misc")
    with pytest.raises(ValueError, match="sport"):
        catalog.entries(sport="running")


# The catalog and the real commands -----------------------------------------------------------


def test_every_analysis_command_has_an_entry(registered) -> None:
    covered = {e.path for e in registered}
    commands = [("analysis", *p) for p in leaves(typer.main.get_command(analysis_app))]
    assert len(commands) >= 15
    missing = [" ".join(p) for p in commands if p not in covered]
    assert missing == []


def test_every_entry_names_an_existing_command_and_options(registered) -> None:
    for entry in registered:
        command = find(entry.path)
        assert command is not None and not is_group(command), entry.name
        unknown = set(entry.options) - option_names(command)
        assert not unknown, f"{entry.name}: {sorted(unknown)}"
        assert entry.question.strip() and entry.question.endswith("?")


def test_the_helpers_are_registered(registered) -> None:
    helpers = {" ".join(e.path) for e in registered if e.group == "helpers"}
    assert {
        "analysis list",
        "analysis catalog",
        "sql",
        "schema",
        "chat search",
        "plan show",
        "weather",
        "sync feeds",
        "sync feed",
        "athlete thresholds show",
        "athlete thresholds history",
    } <= helpers


def test_the_group_modules_hold_their_commands(registered) -> None:
    group_of = {" ".join(e.path): e.group for e in registered}
    assert group_of["analysis activity"] == "session"
    assert group_of["analysis intervals"] == "session"
    assert group_of["analysis intervals-compare"] == "session"
    assert group_of["analysis sensor"] == "session"
    assert group_of["analysis night"] == "recovery"
    assert group_of["analysis wellness"] == "recovery"
    assert group_of["analysis weeks"] == "load"
    assert group_of["analysis grades"] == "fitness"
    assert group_of["analysis route find"] == "fitness"
    assert group_of["analysis segments history"] == "fitness"


def github_anchors(markdown: str) -> set[str]:
    anchors = set()
    in_code = False
    for line in markdown.splitlines():
        if line.startswith("```"):
            in_code = not in_code
        if in_code or not line.startswith("#"):
            continue
        title = line.lstrip("#").strip().lower()
        title = re.sub(r"[^\w\- ]", "", title).replace(" ", "-")
        anchors.add(title)
    return anchors


def test_every_entry_points_at_an_existing_doc_section(registered) -> None:
    for entry in registered:
        file, anchor = entry.doc.split("#")
        path = ROOT / file
        assert path.is_file(), entry.doc
        assert anchor in github_anchors(path.read_text("utf-8")), entry.doc


# coach analysis catalog ----------------------------------------------------------------------


def test_catalog_text_is_one_line_per_entry(registered) -> None:
    result = runner.invoke(get_app(), ["analysis", "catalog", "--group", "recovery"])
    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    assert len(lines) == len([e for e in registered if e.group == "recovery"])
    assert all(line.startswith("coach analysis ") and "  — " in line for line in lines)


def test_catalog_json_shape(registered) -> None:
    result = runner.invoke(
        get_app(), ["analysis", "catalog", "--search", "heart rate", "--sport", "run", "--json"]
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert list(data) == ["group", "sport", "search", "count", "entries"]
    assert data["search"] == "heart rate" and data["sport"] == "run"
    assert data["count"] == len(data["entries"]) >= 3
    for entry in data["entries"]:
        assert tuple(entry) == catalog.ENTRY_KEYS
        assert entry["sports"] == ["all"] or "run" in entry["sports"]
        text = " ".join([entry["name"], entry["question"], *entry["outputs"]]).lower()
        assert "heart" in text and "rate" in text.replace("_", " ")


def test_catalog_refuses_an_unknown_group_or_sport() -> None:
    for args in (["--group", "misc"], ["--sport", "running"]):
        result = runner.invoke(get_app(), ["analysis", "catalog", *args, "--json"])
        assert result.exit_code == 2
        assert "error" in json.loads(result.output)


def test_catalog_says_so_when_nothing_matches() -> None:
    result = runner.invoke(get_app(), ["analysis", "catalog", "--search", "xylophone"])
    assert result.exit_code == 0
    assert "no entry matches" in result.output


def test_catalog_runs_without_pandas_and_without_a_database() -> None:
    """The catalog is read by the agent before anything else: no heavy imports, no database
    (an unreachable URL, like an agent whose database is down)."""
    code = (
        "import sys, json\n"
        "from thresy.cli import get_app\n"
        "try:\n"
        "    get_app()(['analysis', 'catalog', '--json'], prog_name='coach')\n"
        "except SystemExit as exc:\n"
        "    assert not exc.code, exc.code\n"
        "heavy = sorted(m for m in sys.modules if m.split('.')[0] in\n"
        "    ('pandas', 'numpy', 'matplotlib', 'scipy'))\n"
        "print(json.dumps(heavy), file=sys.stderr)\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("COACH_")}
    env |= {
        "COACH_DATABASE_URL": "postgresql://coach_agent@127.0.0.1:1/none",
        "COACH_NO_DOTENV": "1",
    }
    result = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stderr.strip().splitlines()[-1]) == []
    data = json.loads(result.stdout)
    assert data["count"] == len(data["entries"]) > 15
