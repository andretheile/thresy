"""coach schema: the tables and views a role can read, and one table's columns."""

from __future__ import annotations

import json
from typing import Any

import pytest

from thresy.tools import schema

from .test_send import coach

pytestmark = pytest.mark.db


@pytest.fixture
def agent_env(test_db, tmp_path, monkeypatch) -> dict[str, str]:
    """The agent's settings: its own role for writes, the read-only role for reading."""
    monkeypatch.chdir(tmp_path)
    return {"COACH_DATABASE_URL": test_db.agent_url, "COACH_DATABASE_URL_RO": test_db.ro_url}


def ok(args: list[str], env: dict[str, str]) -> Any:
    result = coach([*args, "--json"], env)
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_lists_the_readable_tables_and_views(conn, agent_env) -> None:
    data = ok(["schema"], agent_env)
    assert data["schema"] == "public"
    kinds = {t["name"]: t["kind"] for t in data["tables"]}
    assert kinds["activities"] == "table" and kinds["runs"] == "view"
    assert kinds["athlete_thresholds"] == "table" and kinds["schema_migrations"] == "table"
    first = data["tables"][0]
    assert list(first) == ["name", "kind", "rows_estimate", "comment"]
    views = [t for t in data["tables"] if t["kind"] == "view"]
    assert all(v["rows_estimate"] is None for v in views)
    comment = next(t["comment"] for t in data["tables"] if t["name"] == "athlete_thresholds")
    assert "coach athlete thresholds" in comment


def test_one_table_has_its_columns(conn, agent_env) -> None:
    data = ok(["schema", "athlete_thresholds"], agent_env)
    assert data["name"] == "athlete_thresholds" and data["kind"] == "table"
    columns = {c["name"]: c for c in data["columns"]}
    assert list(columns)[:4] == ["id", "sport", "metric", "value"]
    assert columns["value"]["type"] == "double precision"
    assert columns["metric"]["nullable"] is False and columns["sport"]["nullable"] is True
    assert "every sport" in columns["sport"]["comment"]
    text = coach(["schema", "runs"], agent_env)
    assert text.exit_code == 0 and text.output.startswith("runs (view")
    assert "pace_s_per_km" in text.output


def test_unknown_tables_are_errors(conn, agent_env) -> None:
    for name in ("no_such_table", "pg_catalog.pg_authid", "bad name("):
        result = coach(["schema", name, "--json"], agent_env)
        assert result.exit_code == 1, (name, result.output)
        assert "no table or view" in json.loads(result.output)["error"]


def test_text_lists_one_line_per_table(conn, agent_env) -> None:
    result = coach(["schema"], agent_env)
    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    assert lines[0].split() == ["name", "kind", "rows", "(est.)", "comment"]
    assert any(line.startswith("activities ") for line in lines)
    assert "coach schema TABLE" in lines[-1]


def test_the_agent_role_reads_the_same_tables(conn, agent_conn, ro_conn) -> None:
    """Whichever of the agent's two roles reads, it sees every table (SELECT on all)."""
    names = lambda c: [t["name"] for t in schema.tables(c)["tables"]]  # noqa: E731
    assert names(agent_conn) == names(ro_conn)
    assert {"activities", "athlete_thresholds", "messages", "planned_workouts"} <= set(
        names(agent_conn)
    )


def test_needs_the_read_only_url(conn, test_db, tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = coach(["schema", "--json"], {"COACH_DATABASE_URL": test_db.agent_url})
    assert result.exit_code == 1
    assert "COACH_DATABASE_URL_RO is not set" in json.loads(result.output)["error"]
