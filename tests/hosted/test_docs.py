"""docs/hosted.md says what is true: its script runs, its lists and hosts match the code."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from tests.hosted.conftest import COACH
from thresy.tools import apply_list, weather
from thresy.tools.route import HOSTED_ORS_URL, OSM_TILE_URL

DOC = (Path(__file__).resolve().parents[2] / "docs" / "hosted.md").read_text("utf-8")


def blocks(language: str) -> list[str]:
    return re.findall(rf"```{language}\n(.*?)```", DOC, re.S)


def test_the_example_list_is_accepted() -> None:
    (wishes,) = [b for b in map(json.loads, blocks("json")) if "changes" in b]
    for entry in apply_list.parse(json.dumps(wishes).encode()):
        assert isinstance(apply_list.check(entry), apply_list.Change)


def test_every_status_is_explained() -> None:
    explained = set(re.findall(r"^\| `(\w+)` \|", DOC, re.M))
    assert explained == {"done", "failed", "already", "refused", "unknown", "waiting"}


def test_the_hosts_are_those_the_code_uses() -> None:
    for url in (HOSTED_ORS_URL, OSM_TILE_URL, weather.GEOCODING_URL, weather.FORECAST_URL):
        assert f"`{urlsplit(url).hostname}`" in DOC


@pytest.fixture
def apply_changes(host, tmp_path, monkeypatch) -> Any:
    """The function of the page, running the real command in a script's environment."""
    (source,) = blocks("python")
    scope: dict[str, Any] = {}
    exec(compile(source, "docs/hosted.md", "exec"), scope)
    env, real = host.script_env(tmp_path), subprocess.run

    def run(argv: list[str], **kw: Any) -> Any:
        assert argv[0] == "coach"
        return real([str(COACH), *argv[1:]], env=env, cwd=tmp_path, **kw)

    monkeypatch.setattr(subprocess, "run", run)
    return scope["apply_changes"]


@pytest.mark.db
def test_the_example_script(host, apply_changes) -> None:
    data: dict[str, Any] = {}
    apply_changes(data)
    assert data == {}

    wish = {"id": "doc-1", "do": ["races", "add", "2030-05-05", "Sample Race"]}
    data = {"changes": [wish, {"id": "doc-2", "do": ["db", "migrate"]}]}
    apply_changes(data)
    assert data["changes"] == []
    assert [r["status"] for r in data["applied"]] == ["done", "refused"]

    data["changes"] = [{"id": f"doc-many-{i}", "do": ["plan", "skip", "999999"]} for i in range(52)]
    apply_changes(data)
    assert [c["id"] for c in data["changes"]] == ["doc-many-50", "doc-many-51"]
    assert len(data["applied"]) == 20

    data["changes"] = [{"id": "doc-big", "do": ["x" * apply_list.MAX_INPUT_BYTES]}]
    with pytest.raises(RuntimeError):
        apply_changes(data)
    assert len(data["changes"]) == 1  # not lost
