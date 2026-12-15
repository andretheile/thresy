"""``coach hangboard boards | board | grips``: text, stable JSON, errors, and no database or
heavy import."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from thresy.cli import get_app

runner = CliRunner()
BM = "beastmaker-2000"
GRIP_KEYS = {
    "key",
    "name",
    "label",
    "holds",
    "hands",
    "use",
    "fingers",
    "grip",
    "depth_mm",
    "angle_deg",
    "load_factor",
    "factors",
    "required_s20_pct",
    "grade",
    "prescribed",
    "flags",
}


def run(*args: str) -> tuple[int, str]:
    result = runner.invoke(get_app(), ["hangboard", *args])
    return result.exit_code, result.output


def run_json(*args: str) -> object:
    code, output = run(*args, "--json")
    assert code == 0, output
    return json.loads(output)


def test_boards() -> None:
    code, text = run("boards")
    assert code == 0
    assert "beastmaker-2000  Beastmaker 2000  580 x 150 x 58 mm" in text
    data = run_json("boards")
    assert data == [
        {
            "key": BM,
            "name": "Beastmaker 2000",
            "maker": "Beastmaker",
            "size_mm": [580.0, 150.0, 58.0],
            "holds": 25,
            "grips": 39,
            "level": data[0]["level"],
            "level_grade": "7C",
            "level_scale": "font",
        }
    ]


def test_board_json_is_stable_and_sorted_by_difficulty() -> None:
    data = run_json("board", BM)
    assert set(data) == {"board", "scale", "fit", "grips", "open_questions", "tests"}
    assert data["scale"] == "font"
    assert set(data["fit"]) == {
        "intercept",
        "slope",
        "residual_sd_pct",
        "anchors",
        "ircra_low",
        "ircra_high",
        "low_label",
        "high_label",
        "margin",
    }
    grips = data["grips"]
    assert len(grips) == 39
    for g in grips:
        assert set(g) == GRIP_KEYS
        assert set(g["grade"]) == {"ircra", "label", "band", "s20_pct"}
        assert set(g["factors"]) == {"hold", "fingers", "grip", "hands"}
    factors = [g["load_factor"] for g in grips]
    assert factors == sorted(factors, reverse=True)
    assert [g["grade"]["ircra"] for g in grips] == sorted(g["grade"]["ircra"] for g in grips)
    big = next(g for g in grips if g["key"] == "big-edge:4F:half-crimp")
    assert big["holds"] == ["big-edge-l", "big-edge-r"] and big["depth_mm"] == [33.0, 33.0]
    assert big["grade"]["label"] == "< 5" and big["grade"]["band"] == "below"
    assert big["prescribed"]
    mono = next(g for g in grips if g["key"] == "mono-deep:mono:open")
    assert not mono["prescribed"] and "not-prescribed" in mono["flags"]


def test_board_text_lists_every_grip_with_notes() -> None:
    code, text = run("board", BM, "--scale", "french")
    assert code == 0
    assert "Grades in French, easiest grip first." in text
    table = text.split("\n\n")[1].splitlines()
    assert table[0].split() == [
        "grip",
        "size",
        "fingers",
        "grip",
        "type",
        "hands",
        "factor",
        "grade",
        "flags",
    ]
    assert len(table) == 1 + 39
    assert "3-finger pocket, medium / small  40/20 mm" in text
    assert "warm-up" not in text
    assert "< 6b+: easier than the lowest grade the data cover (French 6b+)" in text
    for word in ("> 8b+", "not prescribed", "Open questions:", "Strength tests"):
        assert word in text


def test_board_scales() -> None:
    labels = {
        scale: {
            g["key"]: g["grade"]["label"] for g in run_json("board", BM, "--scale", scale)["grips"]
        }
        for scale in ("font", "v", "french", "uiaa", "yds")
    }
    key = "pocket-2f-30:2F-IM:open"
    assert {s: labels[s][key] for s in labels} == {
        "font": "7B+",
        "v": "V9",
        "french": "8a+",
        "uiaa": "X-",
        "yds": "5.13c",
    }


def test_grips_around_a_grade() -> None:
    data = run_json("grips", BM, "--grade", "6C", "--scale", "font")
    assert data["grade"] == {
        "input": "6C",
        "ircra": 18.7,
        "label": "6C",
        "s20_pct": data["grade"]["s20_pct"],
        "within_data": True,
    }
    assert data["spread"] == 2.0
    assert data["grips"], data
    for g in data["grips"]:
        assert set(g) == GRIP_KEYS | {"intensity_pct"}
        assert abs(g["grade"]["ircra"] - 18.7) <= 2
        assert g["prescribed"]
    assert data["easier"] + data["harder"] + data["not_prescribed"] + len(data["grips"]) == 39
    wider = run_json("grips", BM, "--grade", "6C", "--spread", "4")
    assert len(wider["grips"]) > len(data["grips"])


def test_grips_reads_the_scale_from_the_grade() -> None:
    data = run_json("grips", BM, "--grade", "7b")
    assert data["scale"] == "french" and data["grade"]["ircra"] == 19
    code, text = run("grips", BM, "--grade", "V5")
    assert code == 0 and "grips around V V5" in text
    code, text = run("grips", BM, "--grade", "4")
    assert code == 2 and "give the scale" in text
    code, text = run("grips", BM, "--grade", "V3", "--scale", "v")
    assert code == 0
    low = run_json("grips", BM, "--grade", "5", "--scale", "french")
    assert not low["grade"]["within_data"]


@pytest.mark.parametrize(
    "args",
    [
        ("board", "no-such-board"),
        ("board", BM, "--scale", "ewbank"),
        ("grips", BM, "--grade", "9z"),
    ],
)
def test_bad_arguments_exit_2(args: tuple[str, ...]) -> None:
    code, _ = run(*args)
    assert code == 2
    result = runner.invoke(get_app(), ["hangboard", *args, "--json"])
    assert result.exit_code == 2 and "error" in json.loads(result.output)


HEAVY = ("pandas", "numpy", "matplotlib", "scipy", "psycopg", "psycopg_pool")


def _python(code: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("COACH_")}
    env |= {
        "COACH_DATABASE_URL": "postgresql://coach_agent@127.0.0.1:1/none",
        "COACH_NO_DOTENV": "1",
    }
    return subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60
    )


def test_runs_without_a_database() -> None:
    """The commands need no database: they run with an unreachable URL."""
    code = (
        "from thresy.cli import get_app\n"
        "for args in (['boards'], ['board', 'beastmaker-2000'],\n"
        "             ['grips', 'beastmaker-2000', '--grade', '7A']):\n"
        "    try:\n"
        "        get_app()(['hangboard', *args, '--json'], prog_name='coach')\n"
        "    except SystemExit as exc:\n"
        "        assert not exc.code, exc.code\n"
    )
    result = _python(code)
    assert result.returncode == 0, result.stderr


def test_the_package_needs_no_extra_dependency() -> None:
    """Core install: the hangboard modules import the standard library, typer and thresy's
    light modules only, so `coach hangboard` belongs in the core."""
    code = (
        "import sys, json\n"
        "import thresy.hangboard.cli, thresy.hangboard.grades, thresy.hangboard.strength\n"
        "from thresy.hangboard import catalogue, cli\n"
        "cli._rows(catalogue.board('beastmaker-2000'), 'font')\n"
        "cli._table(cli._rows(catalogue.board('beastmaker-2000'), 'font'))\n"
        f"heavy = sorted(m for m in sys.modules if m.split('.')[0] in {HEAVY!r})\n"
        "print(json.dumps(heavy), file=sys.stderr)\n"
    )
    result = _python(code)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stderr.strip().splitlines()[-1]) == []
