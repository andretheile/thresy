"""``coach workspace check``: is the workspace still in the shape the coach relies on?

* **Memory budget.** The coach reads every ``memory/*.md`` in full at the start of a session,
  so together they stay at about 10 KB (docs/ARCHITECTURE.md, "Coach workspace contract"); a
  larger set gets cut off by the harness's output limit or crowds the context of every run. The
  check reports the size of each file and the total against the budget (``--budget-kb``,
  default :data:`MEMORY_BUDGET_KB`) and says by how much the total is over.
* **Kept scripts.** The problems ``coach workspace scripts`` reports (no header, no ``Usage:``
  line, does not parse, a link).

Nothing is changed. The command exits 0 either way, so a playbook step can run it without
special handling; what is over is in the output.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .scripts import ScriptIndex, index_scripts

MEMORY_BUDGET_KB = 10.0
KB = 1024


def kb(n_bytes: float) -> str:
    return f"{n_bytes / KB:.1f} KB"


@dataclass
class MemoryFile:
    path: str
    """Relative to the workspace (``memory/<name>.md``)."""
    bytes: int = 0
    problem: str | None = None

    def as_dict(self) -> dict:
        return {"path": self.path, "bytes": self.bytes, "problem": self.problem}


@dataclass
class MemoryReport:
    directory: Path
    exists: bool
    budget_bytes: int
    files: list[MemoryFile] = field(default_factory=list)

    @property
    def total_bytes(self) -> int:
        return sum(f.bytes for f in self.files)

    @property
    def over_by_bytes(self) -> int:
        return max(0, self.total_bytes - self.budget_bytes)

    def as_dict(self) -> dict:
        return {
            "directory": str(self.directory),
            "exists": self.exists,
            "files": [f.as_dict() for f in self.files],
            "total_bytes": self.total_bytes,
            "budget_bytes": self.budget_bytes,
            "over_budget": self.over_by_bytes > 0,
            "over_by_bytes": self.over_by_bytes,
        }

    def text(self) -> list[str]:
        budget = f"{self.budget_bytes / KB:g} KB"
        if not self.exists:
            return [f"memory: no memory/ directory in {self.directory.parent}"]
        n = len(self.files)
        head = f"memory: {kb(self.total_bytes)} in {n} file{'' if n == 1 else 's'}"
        if self.over_by_bytes:
            lines = [
                f"{head}, OVER the budget of {budget} by {kb(self.over_by_bytes)}. Compact it:"
                " journal entries older than about three months into one summary per month,"
                " superseded entries out, standing instructions kept"
                " (playbooks/morning-briefing.md)."
            ]
        else:
            lines = [f"{head}, within the budget of {budget}"]
        width = max((len(f.path) for f in self.files), default=0)
        for f in sorted(self.files, key=lambda f: (-f.bytes, f.path)):
            note = f"  PROBLEM: {f.problem}" if f.problem else ""
            lines.append(f"  {f.path.ljust(width)}  {kb(f.bytes):>8}{note}")
        return lines


@dataclass
class CheckReport:
    workspace: Path
    memory: MemoryReport
    scripts: ScriptIndex

    def as_dict(self) -> dict:
        with_problems = [s for s in self.scripts.scripts if s.problems]
        return {
            "workspace": str(self.workspace),
            "memory": self.memory.as_dict(),
            "scripts": {
                "directory": str(self.scripts.directory),
                "exists": self.scripts.exists,
                "count": len(self.scripts.scripts),
                "with_problems": [{"path": s.path, "problems": s.problems} for s in with_problems],
            },
        }

    def text(self) -> str:
        lines = self.memory.text()
        entries = self.scripts.scripts
        with_problems = [s for s in entries if s.problems]
        if not entries:
            lines.append("scripts: none kept yet")
        elif not with_problems:
            lines.append(f"scripts: {len(entries)} kept, no problems")
        else:
            lines.append(
                f"scripts: {len(entries)} kept, {len(with_problems)} with problems"
                " (coach workspace scripts; playbooks/scripts.md):"
            )
            lines += [f"  {s.path}: {'; '.join(s.problems)}" for s in with_problems]
        return "\n".join(lines)


def check_memory(workspace: Path, budget_kb: float = MEMORY_BUDGET_KB) -> MemoryReport:
    """Sizes of ``<workspace>/memory/*.md`` against ``budget_kb``. Links are reported, not
    followed or counted, because the backup skips them."""
    directory = workspace.expanduser() / "memory"
    report = MemoryReport(
        directory=directory,
        exists=directory.is_dir() and not directory.is_symlink(),
        budget_bytes=round(budget_kb * KB),
    )
    if not report.exists:
        return report
    for path in sorted(directory.glob("*.md")):
        rel = f"memory/{path.name}"
        if path.is_symlink():
            report.files.append(MemoryFile(rel, problem="a link: not backed up; keep a file"))
        elif path.is_file():
            report.files.append(MemoryFile(rel, bytes=path.stat().st_size))
    return report


def check_workspace(workspace: Path, budget_kb: float = MEMORY_BUDGET_KB) -> CheckReport:
    workspace = workspace.expanduser()
    return CheckReport(
        workspace=workspace,
        memory=check_memory(workspace, budget_kb),
        scripts=index_scripts(workspace),
    )
