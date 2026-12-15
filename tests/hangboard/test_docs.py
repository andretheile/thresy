"""docs/hangboard.md states the numbers the code uses: every constant (the model's and those of
the athlete's side), the IRCRA table, the anchors and the fit."""

from __future__ import annotations

from pathlib import Path

import pytest

from thresy.hangboard import grades, model, rules

DOC = Path(__file__).resolve().parents[2] / "docs" / "hangboard.md"


@pytest.fixture(scope="module")
def doc() -> str:
    return DOC.read_text(encoding="utf-8")


def _number(value: float) -> str:
    return f"{value:g}".replace("-", "−")


@pytest.mark.parametrize("constants", [model.CONSTANTS, rules.CONSTANTS], ids=["model", "rules"])
def test_every_constant_is_in_the_docs_with_its_value_and_basis(doc, constants) -> None:
    rows = {line.split("|")[1].strip(): line for line in doc.splitlines() if line.startswith("| `")}
    for c in constants.values():
        row = rows.get(f"`{c.name}`")
        assert row, c.name
        cells = [cell.strip() for cell in row.split("|")[1:-1]]
        value = (
            ", ".join(_number(v) for v in c.value)
            if isinstance(c.value, tuple)
            else _number(c.value)
        )
        assert cells[1] == value, c.name
        assert cells[3] == c.basis, c.name


def test_the_ircra_table_matches_the_code(doc) -> None:
    for r in grades.ircra_rows():
        line = (
            f"| {r['ircra']} | {r['french']} | {r['uiaa']} | {r['yds']} | {r['font']} | {r['v']} |"
        )
        assert line in doc
    for scale, name in (("font", "Font"), ("v", "V"), ("uiaa", "UIAA")):
        text = ", ".join(f"{label} {position:g}" for label, position in grades.POSITIONS[scale])
        assert text in " ".join(doc.split()), name


def test_the_anchors_and_the_fit_match_the_code(doc) -> None:
    line = grades.line()
    for a in grades.ANCHORS:
        residual = f"{a.s20 - line.s20(a.ircra):+.1f}".replace("-", "−")
        assert f"| {a.load_pct:.1f} | {a.s20:.1f} | {residual} |" in doc, a.study
    assert f"S20 = {line.intercept:.2f} + {line.slope:.3f} × IRCRA" in doc
    assert f"{line.n} anchors, IRCRA {line.low:g}-{line.high:.1f}" in doc
    assert f"residual SD is {line.residual_sd:.1f}% of body weight" in doc
    assert f"margin = relative_load(10 s) / relative_load(13 s) = {model.MARGIN:.3f}" in doc


def test_the_two_registries_do_not_share_a_name() -> None:
    assert not set(model.CONSTANTS) & set(rules.CONSTANTS)
