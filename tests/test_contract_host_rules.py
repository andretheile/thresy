"""``contract.toml`` against what a host accepts in ``[package]``, ``[settings]`` and
``[assistant]``. A host that finds one of these broken drops the whole section, so the coach would
lose every command (or setting) at once; here it fails before a release does."""

from __future__ import annotations

import importlib.resources
import json
import re
import tomllib
import unicodedata
from pathlib import Path
from typing import Any

import pytest
import typer

from thresy.cli import PLUGIN_EXTRAS, get_app

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


@pytest.fixture(scope="module")
def contract() -> dict[str, Any]:
    text = importlib.resources.files("thresy").joinpath("contract.toml").read_text("utf-8")
    return tomllib.loads(text)


@pytest.fixture(scope="module")
def project() -> dict[str, Any]:
    return tomllib.loads(PYPROJECT.read_text("utf-8"))["project"]


def one_plain_line(text: Any, most: int) -> bool:
    """Visible text on one line: no control, format or line-separating characters."""
    return (
        isinstance(text, str)
        and 0 < len(text.strip()) <= most
        and not any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Cs") for c in text)
    )


# [package] -----------------------------------------------------------------------------------


def test_the_extra_exists_and_serves_the_assistants_commands(contract, project) -> None:
    extra = contract["package"]["extra"]
    assert extra in project["optional-dependencies"]
    named = {entry["argv"][1] for entry in contract["assistant"]["commands"]}
    needed = {PLUGIN_EXTRAS[name][0] for name in named if name in PLUGIN_EXTRAS}
    assert needed == {extra}


# [settings] ----------------------------------------------------------------------------------

OLDER_TYPES = {
    "string": "text",
    "int": "number",
    "bool": "switch",
    "iana_timezone": "time_zone",
}
OWN_FIELDS = {
    "text": {"max_length"},
    "number": {"min", "max"},
    "switch": {"consent"},
    "choice": {"choices"},
    "choices": {"choices"},
    "time_zone": set(),
    "language": set(),
}
NOT_A_SETTINGS_NAME = re.compile(
    r"(BOARD|CLAUDE|ANTHROPIC|OPENAI|CODEX|CURSOR|GROK|XAI|GEMINI|GOOGLE|AGY|NODE|NPM|GIT|LD|DYLD"
    r"|LC|PROJECT|SSL_CERT)_.*|PG.*|PYTHON.*|.*(PROXY|CA_BUNDLE).*"
    r"|PATH|HOME|USER|SHELL|TMPDIR|LANG|TZ"
)


def declared_settings(contract) -> list[dict[str, Any]]:
    section = contract["settings"]
    return [s for s in section["optional"] if s["env"] != section["no_dotenv_env"]]


def test_settings_have_names_a_host_takes(contract) -> None:
    section = contract["settings"]
    names = [s["env"] for s in declared_settings(contract)]
    assert 0 < len(names) <= 32 and len(names) == len(set(names))
    elsewhere = {
        *contract["secrets"]["env"],
        *contract["database"]["env"],
        *contract["database"]["schema_env"],
        contract["disk"]["token_dir_env"],
        contract["disk"]["data_dir_env"],
    }
    for name in [*names, section["no_dotenv_env"]]:
        assert re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", name), name
        assert not NOT_A_SETTINGS_NAME.fullmatch(name), name
        assert name not in elsewhere, name


def test_settings_have_a_form_a_host_takes(contract) -> None:
    together = 0
    for setting in declared_settings(contract):
        name = setting["env"]
        kind = OLDER_TYPES.get(setting["type"], setting["type"])
        common = {"env", "type", "default", "label", "help", "description", "advanced"}
        assert set(setting) <= common | OWN_FIELDS[kind], name
        assert not {"help", "description"} <= set(setting), name
        for field, most in (("label", 60), ("help", 300), ("description", 300)):
            if field in setting:
                assert one_plain_line(setting[field], most), (name, field)
        default = setting.get("default", "")
        if kind == "text":
            most = setting.get("max_length", 120)
            assert 1 <= most <= 200 and isinstance(default, str) and len(default) <= most, name
        elif kind == "number":
            number = int(default)
            assert setting.get("min", number) <= number <= setting.get("max", number), name
        elif kind == "switch":
            assert str(default).lower() in ("true", "false", ""), name
            if "consent" in setting:
                assert setting["consent"] == "health" and str(default).lower() == "false", name
        if kind not in ("time_zone", "language"):
            together += len(str(default).encode())
    assert together <= 4096
    assert len(json.dumps(contract["settings"]).encode()) <= 64 * 1024


# [assistant] ---------------------------------------------------------------------------------

RUNS_ANY_TEXT = {
    "sql", "psql", "eval", "exec", "execute", "shell", "repl", "console", "run-sql", "run-script",
    "python", "sh", "bash",
}  # fmt: skip
NEEDS_NETWORK_OR_CHANGES_THE_SCHEMA = (
    ("database", "migrate"),
    ("commands", "login_start"),
    ("commands", "login_code"),
    ("commands", "sync_once"),
    ("commands", "backfill"),
)


def begin_alike(a: list[str], b: list[str]) -> bool:
    shorter = min(len(a), len(b))
    return a[:shorter] == b[:shorter]


def fixed_words(argv: list[str]) -> list[str]:
    """What a command is: its words before the first option or placeholder."""
    for i, word in enumerate(argv):
        if word.startswith("-") or "{" in word:
            return argv[:i]
    return argv


def test_assistant_commands_have_a_form_a_host_takes(contract, project) -> None:
    commands = contract["assistant"]["commands"]
    assert set(contract["assistant"]) == {"commands"}
    assert 0 < len(commands) <= 24
    assert len({c["name"] for c in commands}) == len(commands)
    for c in commands:
        name, argv = c["name"], c["argv"]
        assert set(c) <= {"name", "argv", "summary", "writes", "tables", "timeout_s"}, name
        assert re.fullmatch(r"[a-z][a-z0-9-]{0,31}", name), name
        assert one_plain_line(c["summary"], 120), name
        assert type(c["timeout_s"]) is int and 1 <= c["timeout_s"] <= 60, name
        assert 1 <= len(argv) <= 6 and argv[0] in project["scripts"], name
        for word in argv[1:]:
            assert re.fullmatch(r"(--)?[A-Za-z0-9][A-Za-z0-9._-]{0,39}", word), (name, word)
            assert word.removeprefix("--").lower() not in RUNS_ANY_TEXT, (name, word)
    assert len(json.dumps(contract["assistant"]).encode()) <= 32 * 1024


def test_no_assistant_command_reaches_another_or_a_guarded_one(contract) -> None:
    commands = contract["assistant"]["commands"]
    for i, c in enumerate(commands):
        for other in commands[:i]:
            assert not begin_alike(c["argv"], other["argv"]), (c["name"], other["name"])
        for table, key in NEEDS_NETWORK_OR_CHANGES_THE_SCHEMA:
            guarded = fixed_words(contract[table][key])
            assert not begin_alike(c["argv"], guarded), (c["name"], key)


def test_assistant_commands_only_read(contract) -> None:
    for c in contract["assistant"]["commands"]:
        assert c["writes"] is False and "tables" not in c, c["name"]
    first = {c["argv"][1] for c in contract["assistant"]["commands"]}
    assert not first & {"sql", "weather", "route", "send", "chat", "db", "import", "apply"}


def test_assistant_commands_exist(contract) -> None:
    for c in contract["assistant"]["commands"]:
        command: Any = typer.main.get_command(get_app())
        for word in c["argv"][1:]:
            command = command.commands[word]
        is_group = hasattr(command, "commands")
        assert is_group == (c["name"] == "analysis"), c["name"]


# [commands] ----------------------------------------------------------------------------------


def test_exit_codes_have_a_form_a_host_takes(contract) -> None:
    codes = contract["commands"]["exit_codes"]
    assert len(codes) <= 16
    for name, code in codes.items():
        assert re.fullmatch(r"[a-z][a-z0-9_]{0,31}", name) and 0 <= code <= 255
    for name, possible in contract["commands"]["exit_codes_by_command"].items():
        assert name in contract["commands"] and set(possible) <= set(codes.values()), name
