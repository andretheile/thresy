"""Every `coach …` command the workspace's instructions name exists, with the options named.

The coach learns its commands from the template's AGENTS.md and playbooks; a renamed or removed
command left there sends it to an error (or to writing SQL instead). The test walks the typer
apps of `coach` for each command named in backticks, and checks the options written with it
(`coach plan done ID --manual SESSION`) and the bare ones (`--compare-last-season`) against the
commands of the same file."""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Any

import pytest
import typer

from thresy.cli import get_app
from thresy.workspace.seed import TEMPLATE_DIR

ROOT = Path(__file__).resolve().parents[2]
WORKSPACE = TEMPLATE_DIR
FILES = sorted(WORKSPACE.rglob("*.md"))
SPAN = re.compile(r"`([^`\n]+)`")
WORD = re.compile(r"[a-z][a-z0-9-]*")
"""A word that can only be a command name: options, placeholders (ID, <run>, [TABLE]) and
arguments in quotes are not."""
OPTION = re.compile(r"\[?(--?[A-Za-z][A-Za-z0-9-]*)")
"""An option word, also inside the brackets of a usage line (`[--rpe 1-10]`); `-` (stdin) and
negative numbers are not."""


def is_group(command: Any) -> bool:
    """Typer ships its own copy of click, so test for a group by its sub-commands."""
    return isinstance(getattr(command, "commands", None), dict)


@pytest.fixture(scope="module")
def root() -> Any:
    return typer.main.get_command(get_app())


def words(span: str) -> list[str]:
    try:
        return shlex.split(span)
    except ValueError:  # an unbalanced quote in prose
        return span.split()


def resolve(root: Any, path: list[str]) -> tuple[tuple[str, ...], str | None]:
    """Walk ``path`` from ``root`` through the groups; returns the command's words and, when a
    word inside a group is no sub-command of it, the error."""
    command, found = root, []
    for word in path:
        if not is_group(command) or not WORD.fullmatch(word):
            break  # a command's arguments, or a group named without a sub-command
        if word not in command.commands:
            where = " ".join(["coach", *found])
            return tuple(found), f"{where} has no command {word!r}"
        command = command.commands[word]
        found.append(word)
    return tuple(found), None


def command_at(root: Any, path: tuple[str, ...]) -> Any:
    command = root
    for word in path:
        command = command.commands[word]
    return command


def options(command: Any) -> set[str]:
    return {o for p in command.params for o in (*p.opts, *p.secondary_opts)} | {"--help"}


def unknown_options(root: Any, path: list[str]) -> list[str]:
    """The options in ``path`` (words after `coach`) that its command does not have."""
    found, error = resolve(root, path)
    if error is not None:
        return []
    known = options(command_at(root, found))
    named = [m.group(1) for w in path[len(found) :] if (m := OPTION.match(w))]
    return [o for o in named if o not in known]


def mentions(root: Any) -> list[tuple[str, list[str]]]:
    """(where, words after `coach`) for every command named in the workspace's Markdown.

    Besides spans that start with `coach`: in a line that names `coach analysis …`, a span
    whose first word is a group of `coach analysis` (`route find`, `segments history`) is one of
    its commands; in the first cell of a command table row, bare spans after a `coach …` span
    (`coach analysis readiness`, `hrv`, `rhr`) are commands of the same group."""
    analysis = root.commands["analysis"]
    found = []
    for path in FILES:
        for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            where = f"{path.relative_to(ROOT)}:{number}"
            spans = [words(s) for s in SPAN.findall(line)]
            spans = [s for s in spans if s]
            for s in spans:
                if s[0] == "coach":
                    found.append((where, s[1:]))
            if any(s[:2] == ["coach", "analysis"] for s in spans):
                for s in spans:
                    if is_group(analysis.commands.get(s[0])):
                        found.append((where, ["analysis", *s]))
            if line.startswith("| "):
                cell = [words(s) for s in SPAN.findall(line.split(" | ", 1)[0])]
                first = next((s for s in cell if s and s[0] == "coach"), None)
                if first is not None:
                    group, _ = resolve(root, first[1:])
                    found += [(where, [*group[:-1], *s]) for s in cell if s and s[0] != "coach"]
    return found


def test_the_workspace_files_are_read() -> None:
    names = {p.relative_to(WORKSPACE).as_posix() for p in FILES}
    assert {
        "AGENTS.md",
        "playbooks/post-session.md",
        "playbooks/race-prep.md",
        "playbooks/sports/run.md",
    } <= names


def test_every_command_named_in_the_workspace_exists(root) -> None:
    found = mentions(root)
    assert len(found) > 100
    named = {resolve(root, w)[0] for _, w in found}
    assert {("analysis", "readiness"), ("analysis", "hrv"), ("analysis", "route", "find")} <= named
    dead = [f"{where}: {error}" for where, w in found if (error := resolve(root, w)[1])]
    assert dead == []


def test_every_option_named_with_a_command_exists(root) -> None:
    found = mentions(root)
    checked = [(where, w) for where, w in found if any(OPTION.match(x) for x in w)]
    assert len(checked) > 50
    dead = [
        f"{where}: coach {' '.join(w)}: no option {o}"
        for where, w in checked
        for o in unknown_options(root, w)
    ]
    assert dead == []


def test_every_bare_option_belongs_to_a_command_of_its_file(root) -> None:
    """A bare option (`--compare-last-season`, `--t400`) is an option of some command the same
    file names: a renamed option is caught even where the prose leaves the command implied."""
    commands: dict[str, set[tuple[str, ...]]] = {}
    for where, w in mentions(root):
        found, error = resolve(root, w)
        if error is None:
            commands.setdefault(where.rsplit(":", 1)[0], set()).add(found)
    dead, checked = [], 0
    for path in FILES:
        name = str(path.relative_to(ROOT))
        known = set().union(*(options(command_at(root, c)) for c in commands.get(name, ())))
        for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            for span in SPAN.findall(line):
                first = (words(span) or [""])[0]
                if first.startswith("-") and (m := OPTION.match(first)):
                    checked += 1
                    if m.group(1) not in known:
                        dead.append(f"{name}:{number}: {span}")
    assert checked > 50
    assert dead == []


def test_a_dead_reference_is_found(root) -> None:
    assert resolve(root, ["analysis", "nights", "--days", "3"])[1] == (
        "coach analysis has no command 'nights'"
    )
    assert resolve(root, ["analysis", "route", "show"])[1] is not None
    assert resolve(root, ["analysis", "predict", "half", "--temp", "18"]) == (
        ("analysis", "predict"),
        None,
    )
    assert resolve(root, ["schema", "[TABLE]"]) == (("schema",), None)


def test_a_dead_option_is_found(root) -> None:
    assert unknown_options(root, ["plan", "done", "7", "--manual", "3"]) == []
    assert unknown_options(root, ["plan", "done", "7", "--logged", "3"]) == ["--logged"]
    assert unknown_options(root, ["manual", "add", "SPORT", "DURATION", "[--rpe", "1-10]"]) == []
    assert unknown_options(root, ["manual", "add", "climb", "1h", "[--effort", "7]"]) == [
        "--effort"
    ]
    assert unknown_options(root, ["send", "text", "-"]) == []
