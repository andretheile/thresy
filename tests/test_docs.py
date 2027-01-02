"""The docs point to what is there: the component table of docs/ARCHITECTURE.md knows every
package, and every link within the repository leads to a file and a heading that exist."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
ARCHITECTURE = ROOT / "docs" / "ARCHITECTURE.md"
PAGES = [ROOT / "README.md", ROOT / "AGENTS.md", *sorted((ROOT / "docs").rglob("*.md"))]


def component_rows() -> list[list[str]]:
    text = ARCHITECTURE.read_text("utf-8")
    section = text.split("\n## Components\n", 1)[1].split("\n## ", 1)[0]
    return [line.split("|")[1:-1] for line in section.splitlines() if line.startswith("|")]


def modules(text: str) -> set[str]:
    return set(re.findall(r"`(thresy\.[\w.]+)`", text))


def without_code(page: Path) -> str:
    return re.sub(r"^( *)```.*?^\1```", "", page.read_text("utf-8"), flags=re.M | re.S)


def anchors(page: Path) -> set[str]:
    """The anchors GitHub gives the headings; one that repeats gets -1, -2, ..."""
    found: Counter[str] = Counter()
    for heading in re.findall(r"^#{1,6} +(.+?) *$", without_code(page), flags=re.M):
        found[re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")] += 1
    repeats = {f"{slug}-{n}" for slug, count in found.items() for n in range(1, count)}
    return found.keys() | repeats


def test_every_package_has_its_line_among_the_components() -> None:
    packages = {f"thresy.{init.parent.name}" for init in SRC.glob("thresy/*/__init__.py")}
    listed = set().union(*(modules(row[1]) for row in component_rows()))
    missing = sorted(packages - listed)
    assert not missing, f"docs/ARCHITECTURE.md, Components: no line for {', '.join(missing)}"


def test_every_component_exists() -> None:
    named = set().union(*(modules(cell) for row in component_rows() for cell in row))
    paths = {name: SRC / name.replace(".", "/") for name in named}
    gone = sorted(
        name
        for name, path in paths.items()
        if not path.with_suffix(".py").is_file() and not (path / "__init__.py").is_file()
    )
    assert not gone, f"docs/ARCHITECTURE.md, Components: there is no {', '.join(gone)}"


def test_every_link_within_the_repository_leads_somewhere() -> None:
    broken = []
    for page in PAGES:
        links = re.findall(r'\]\(([^)\s]+)|\b(?:href|src)="([^"]+)"', without_code(page))
        for link in (markdown or html for markdown, html in links):
            if re.match(r"[a-z]+:", link):
                continue
            path, _, anchor = link.partition("#")
            target = page.parent / path if path else page
            if not target.exists():
                broken.append(f"{page.relative_to(ROOT)}: {link}: no such file")
            elif anchor and target.suffix == ".md" and anchor not in anchors(target):
                broken.append(f"{page.relative_to(ROOT)}: {link}: no such heading")
    assert not broken, "\n".join(["broken links:", *broken])
