from __future__ import annotations

import json
import sys
import types

import pytest
import typer
from typer.testing import CliRunner

from thresy import cli

runner = CliRunner()


@pytest.fixture
def fake_plugins(monkeypatch):
    """Install fake thresy.sync.cli and thresy.tools.cli modules."""
    sync_app = typer.Typer()

    @sync_app.command()
    def once(json_out: cli.JsonOption = False) -> None:
        cli.emit({"synced": 2}, as_json=json_out, text="synced 2")

    @sync_app.command()
    def poll() -> None:
        typer.echo("polling")

    tools_app = typer.Typer()

    @tools_app.command()
    def sql(query: str) -> None:
        typer.echo(f"ran {query}")

    send_app = typer.Typer()

    @send_app.command("text")
    def send_text(message: str) -> None:
        typer.echo(f"sent {message}")

    tools_app.add_typer(send_app, name="send")

    for name, sub in (("sync", sync_app), ("tools", tools_app)):
        pkg = types.ModuleType(f"thresy.{name}")
        pkg.__path__ = []  # mark as package
        mod = types.ModuleType(f"thresy.{name}.cli")
        mod.app = sub  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, f"thresy.{name}", pkg)
        monkeypatch.setitem(sys.modules, f"thresy.{name}.cli", mod)
    yield


def _fresh_root() -> typer.Typer:
    root = typer.Typer(no_args_is_help=True)

    @root.command()
    def version() -> None:
        typer.echo("0")

    return root


def test_plugins_are_discovered_and_missing_ones_skipped(fake_plugins, monkeypatch) -> None:
    # Independent of which real packages exist: two fakes and one package that does not exist.
    monkeypatch.setattr(cli, "PLUGINS", {"sync": "sync", "nosuchpackage": "x", "tools": None})
    root = _fresh_root()
    mounted = cli.register_plugins(root)
    assert mounted == ["sync", "tools"]

    result = runner.invoke(root, ["sync", "once"])
    assert result.exit_code == 0 and result.output.strip() == "synced 2"
    result = runner.invoke(root, ["sync", "once", "--json"])
    assert json.loads(result.output) == {"synced": 2}
    # tools is merged into the top level
    assert runner.invoke(root, ["sql", "select 1"]).output.strip() == "ran select 1"
    assert runner.invoke(root, ["send", "text", "hi"]).output.strip() == "sent hi"


def test_broken_plugin_is_not_hidden(monkeypatch) -> None:
    pkg = types.ModuleType("thresy.bridge")
    pkg.__path__ = []
    monkeypatch.setitem(sys.modules, "thresy.bridge", pkg)
    bad = types.ModuleType("thresy.bridge.cli")
    bad.app = object()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "thresy.bridge.cli", bad)
    with pytest.raises(TypeError, match=r"typer\.Typer"):
        cli.register_plugins(_fresh_root())


def test_missing_optional_dependency_is_skipped_but_internal_error_raises(monkeypatch) -> None:
    monkeypatch.setattr(cli, "PLUGINS", {"opt": "opt", "broken": "broken"})
    real_import = cli.importlib.import_module

    def fake_import(name: str, package: str | None = None):
        if name == "thresy.opt.cli":
            raise ModuleNotFoundError("No module named 'pandas'", name="pandas")
        if name == "thresy.broken.cli":
            raise ModuleNotFoundError(
                "No module named 'thresy.missing_mod'", name="thresy.missing_mod"
            )
        return real_import(name, package)

    monkeypatch.setattr(cli.importlib, "import_module", fake_import)
    monkeypatch.setattr(cli, "PLUGINS", {"opt": "opt"})
    assert cli.register_plugins(_fresh_root()) == []

    monkeypatch.setattr(cli, "PLUGINS", {"broken": "broken"})
    with pytest.raises(ModuleNotFoundError, match=r"thresy\.missing_mod"):
        cli.register_plugins(_fresh_root())


# -- extras that are not installed -----------------------------------------------------------------


@pytest.fixture
def without(monkeypatch):
    """Make imports look as if they were not installed: ``without("pandas", ...)``."""
    real = cli.importlib.util.find_spec

    def hide(*names: str) -> None:
        def find_spec(name: str, package: str | None = None):
            return None if name in names else real(name, package)

        monkeypatch.setattr(cli.importlib.util, "find_spec", find_spec)
        for package in cli.PLUGIN_EXTRAS:  # as in a process that has not imported them yet
            monkeypatch.delitem(sys.modules, f"thresy.{package}.cli", raising=False)

    return hide


EXTRA_ARGS = [[], ["day", "--date", "today"], ["--help"], ["load", "--unknown=1", "--", "-x"]]


@pytest.mark.parametrize("package", sorted(cli.PLUGIN_EXTRAS))
def test_a_plugin_without_its_extra_says_so_whatever_follows(package, without, monkeypatch) -> None:
    extra, modules = cli.PLUGIN_EXTRAS[package]
    without(modules[0])
    monkeypatch.setattr(cli, "PLUGINS", {package: cli.PLUGINS[package]})
    root = _fresh_root()
    assert cli.register_plugins(root) == []
    for args in EXTRA_ARGS:
        result = runner.invoke(root, [package, *args])
        assert result.exit_code == 1, (args, result.output)
        assert result.stdout == ""
        assert result.stderr == (
            f"error: coach {package} needs the extra '{extra}', which is not installed here:"
            f" install thresy[{extra}]\n"
        )
    result = runner.invoke(root, [package, "x", "--json"])
    assert result.exit_code == 1
    assert f"thresy[{extra}]" in json.loads(result.stdout)["error"]


def test_help_lists_what_is_not_installed(without, monkeypatch) -> None:
    without("pandas")
    monkeypatch.setattr(cli, "PLUGINS", {"analysis": "analysis"})
    root = _fresh_root()
    cli.register_plugins(root)
    text = " ".join(runner.invoke(root, ["--help"]).output.split())
    assert "analysis Not installed: needs the extra 'analysis' (install" in text
    assert "thresy[analysis]" in text


def test_an_extra_installed_in_part_says_so_too(monkeypatch) -> None:
    real_import = cli.importlib.import_module

    def fake_import(name: str, package: str | None = None):
        if name == "thresy.web.cli":
            raise ModuleNotFoundError("No module named 'markdown_it'", name="markdown_it")
        return real_import(name, package)

    monkeypatch.setattr(cli.importlib, "import_module", fake_import)
    monkeypatch.setattr(cli, "PLUGINS", {"web": "web"})
    root = _fresh_root()
    assert cli.register_plugins(root) == []
    assert "thresy[web]" in runner.invoke(root, ["web", "run"]).stderr


@pytest.mark.parametrize(
    "missing,args,said",
    [
        ("httpx", ["weather", "Springfield"], "coach weather needs the extra 'tools'"),
        ("gpxpy", ["route", "plan"], "coach route needs the extra 'tools'"),
        ("gpxpy", ["route", "show", "x.gpx"], "install thresy[tools]"),
        ("pandas", ["route", "export"], "install thresy[analysis]"),
    ],
)
def test_single_commands_name_the_extra_they_need(without, missing, args, said) -> None:
    app = cli.get_app()
    without(missing)
    result = runner.invoke(app, args)
    assert result.exit_code == 1 and said in result.stderr, result.output


def test_core_commands_start_without_the_heavy_packages() -> None:
    """`coach db` and `coach sync` run every few minutes inside a host: no pandas, no plots."""
    code = (
        "import sys; from thresy.cli import get_app; get_app();"
        "print([m for m in ('pandas', 'numpy', 'matplotlib', 'telegram', 'starlette')"
        " if m in sys.modules])"
    )
    import subprocess

    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert proc.stdout.strip() == "[]", proc.stderr


def test_help_lists_db_commands() -> None:
    result = runner.invoke(cli.get_app(), ["--help"])
    assert result.exit_code == 0
    assert "db" in result.output
    result = runner.invoke(cli.get_app(), ["db", "--help"])
    assert "migrate" in result.output and "status" in result.output


def test_emit_and_to_json(capsys) -> None:
    from datetime import date

    cli.emit({"d": date(2030, 1, 2)}, as_json=True)
    assert json.loads(capsys.readouterr().out) == {"d": "2030-01-02"}
    cli.emit({"d": 1}, as_json=False, text="hello")
    assert capsys.readouterr().out == "hello\n"


@pytest.mark.db
def test_db_commands_against_test_database(test_db, monkeypatch) -> None:
    from thresy.config import get_settings

    monkeypatch.setenv("COACH_DATABASE_URL", test_db.app_url)
    get_settings.cache_clear()
    try:
        result = runner.invoke(cli.get_app(), ["db", "migrate", "--json"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output) == {"applied": []}
        result = runner.invoke(cli.get_app(), ["db", "status"])
        assert result.exit_code == 0 and "0001_init" in result.output
        assert "applied" in result.output
        result = runner.invoke(cli.get_app(), ["db", "status", "--json"])
        assert json.loads(result.output)[0]["state"] == "applied"
    finally:
        get_settings.cache_clear()


def test_db_migrate_without_url_fails_cleanly(monkeypatch, tmp_path) -> None:
    from thresy.config import get_settings

    monkeypatch.delenv("COACH_DATABASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)  # no .env
    get_settings.cache_clear()
    try:
        result = runner.invoke(cli.get_app(), ["db", "migrate", "--json"])
        assert result.exit_code == 1
        assert "COACH_DATABASE_URL" in json.loads(result.output)["error"]
    finally:
        get_settings.cache_clear()


# -- plain help for the agent and for pipes -------------------------------------------------------

FORCING = {"GITHUB_ACTIONS": "true", "FORCE_COLOR": "0", "PY_COLORS": "1", "TTY_COMPATIBLE": "1"}


def _coach_output(args: list[str], env: dict[str, str], *, terminal: bool) -> str:
    """Run ``coach`` in a fresh interpreter (typer reads the environment at import) with stdout
    on a pipe or on a pseudo-terminal."""
    import os
    import pty
    import subprocess

    argv = [sys.executable, "-c", "from thresy.cli import main; main()", *args]
    env = {**os.environ, **env}
    if not terminal:
        proc = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60)
        return proc.stdout
    leader, follower = pty.openpty()
    proc = subprocess.Popen(
        argv, env=env, stdin=subprocess.DEVNULL, stdout=follower, stderr=subprocess.DEVNULL
    )
    os.close(follower)
    chunks = []
    try:
        while True:
            try:
                data = os.read(leader, 65536)
            except OSError:  # Linux: EIO once the child has closed the terminal
                break
            if not data:
                break
            chunks.append(data)
    finally:
        os.close(leader)
        proc.wait(timeout=60)
    return b"".join(chunks).decode("utf-8", "replace")


@pytest.mark.parametrize("name", sorted(FORCING))
def test_help_on_a_pipe_is_plain_whatever_forces_a_terminal(name) -> None:
    out = _coach_output(["sql", "--help"], {name: FORCING[name]}, terminal=False)
    assert "\x1b" not in out
    assert "wake_date" in out and "--limit" in out


def test_help_on_a_terminal_keeps_its_styling() -> None:
    out = _coach_output(["sql", "--help"], FORCING, terminal=True)
    assert "\x1b[" in out


def test_plain_unless_terminal_leaves_rich_alone_without_a_forcing_variable(monkeypatch) -> None:
    from typer import rich_utils

    monkeypatch.setattr(rich_utils, "FORCE_TERMINAL", None)
    cli.plain_unless_terminal()  # the autouse fixture removed every forcing variable
    assert rich_utils.FORCE_TERMINAL is None
    monkeypatch.setenv("FORCE_COLOR", "1")
    cli.plain_unless_terminal(types.SimpleNamespace(isatty=lambda: True))
    assert rich_utils.FORCE_TERMINAL is None  # a terminal keeps what typer decided
    cli.plain_unless_terminal(types.SimpleNamespace(isatty=lambda: False))
    assert rich_utils.FORCE_TERMINAL is False
