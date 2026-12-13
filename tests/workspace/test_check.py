"""``coach workspace check``: memory against its budget, and the kept scripts' problems."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from thresy.cli import get_app
from thresy.workspace import default_template
from thresy.workspace.check import KB, check_memory, check_workspace

runner = CliRunner()


def make_workspace(root: Path, sizes: dict[str, int]) -> Path:
    memory = root / "memory"
    memory.mkdir(parents=True)
    for name, size in sizes.items():
        (memory / name).write_bytes(b"x" * size)
    return root


def test_memory_within_and_over_budget(tmp_path: Path) -> None:
    ws = make_workspace(tmp_path, {"journal.md": 6 * KB, "fitness.md": 3 * KB, "notes.txt": 50})
    within = check_memory(ws)
    assert [f.path for f in within.files] == ["memory/fitness.md", "memory/journal.md"]
    assert within.total_bytes == 9 * KB and within.over_by_bytes == 0
    assert within.text()[0] == "memory: 9.0 KB in 2 files, within the budget of 10 KB"
    (ws / "memory" / "goals.md").write_bytes(b"y" * (3 * KB + 512))
    over = check_memory(ws)
    assert over.as_dict()["over_budget"] is True and over.over_by_bytes == 2 * KB + 512
    lines = over.text()
    assert lines[0].startswith("memory: 12.5 KB in 3 files, OVER the budget of 10 KB by 2.5 KB.")
    assert "standing instructions kept" in lines[0]
    assert lines[1].split() == ["memory/journal.md", "6.0", "KB"]  # largest first
    assert check_memory(ws, budget_kb=20).over_by_bytes == 0


def test_links_and_a_missing_directory(tmp_path: Path) -> None:
    ws = make_workspace(tmp_path / "ws", {"athlete.md": 100})
    (ws / "memory" / "linked.md").symlink_to(ws / "memory" / "athlete.md")
    report = check_memory(ws)
    linked = next(f for f in report.files if f.path == "memory/linked.md")
    assert linked.bytes == 0 and "a link" in (linked.problem or "")
    assert report.total_bytes == 100
    missing = check_memory(tmp_path / "empty")
    assert missing.exists is False and missing.text() == [
        f"memory: no memory/ directory in {tmp_path / 'empty'}"
    ]


def test_scripts_problems_are_included(tmp_path: Path) -> None:
    ws = make_workspace(tmp_path, {"journal.md": 10})
    assert check_workspace(ws).text().splitlines()[-1] == "scripts: none kept yet"
    scripts = ws / "scripts"
    scripts.mkdir()
    (scripts / "good.sh").write_text("# What was the week?\n# Usage: sh scripts/good.sh\n")
    assert check_workspace(ws).text().splitlines()[-1] == "scripts: 1 kept, no problems"
    (scripts / "bare.py").write_text("print(1)\n")
    report = check_workspace(ws)
    assert report.text().splitlines()[-2:] == [
        "scripts: 2 kept, 1 with problems (coach workspace scripts; playbooks/scripts.md):",
        "  scripts/bare.py: no header: add one (playbooks/scripts.md)",
    ]
    data = report.as_dict()["scripts"]
    assert data["count"] == 2 and data["with_problems"] == [
        {"path": "scripts/bare.py", "problems": ["no header: add one (playbooks/scripts.md)"]}
    ]


def test_the_template_is_within_budget() -> None:
    report = check_memory(default_template())
    assert report.exists and len(report.files) == 6 and report.over_by_bytes == 0


def test_cli_exits_0_either_way(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)  # no .env
    ws = make_workspace(tmp_path / "ws", {"journal.md": 15 * KB})
    monkeypatch.setenv("COACH_WORKSPACE_DIR", str(ws))
    from thresy.config import get_settings

    get_settings.cache_clear()
    try:
        result = runner.invoke(get_app(), ["workspace", "check"])
        assert result.exit_code == 0 and "OVER the budget of 10 KB by 5.0 KB" in result.output
        data = json.loads(runner.invoke(get_app(), ["workspace", "check", "--json"]).output)
        assert data["memory"]["over_budget"] is True and data["memory"]["total_bytes"] == 15 * KB
        assert data["memory"]["budget_bytes"] == 10 * KB and data["scripts"]["exists"] is False
        loose = runner.invoke(get_app(), ["workspace", "check", "--budget-kb", "16"])
        assert loose.exit_code == 0 and "within the budget of 16 KB" in loose.output
        other = runner.invoke(
            get_app(), ["workspace", "check", "--workspace", str(tmp_path), "--json"]
        )
        assert other.exit_code == 0 and json.loads(other.output)["memory"]["exists"] is False
    finally:
        get_settings.cache_clear()
