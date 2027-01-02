"""Thresy inside a host (docs/hosted.md): one schema owned by a plain role, a second role that may
only read it, and processes that get a small, clean environment instead of ``COACH_*`` settings.

A host's database is usually a socket (``PGHOST=/run/...``); the tests' Postgres listens on TCP, so
``PGPORT``, ``PGUSER`` and ``PGPASSWORD`` stand in for it."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from thresy import db, migrate

SCHEMA = "thresy"
TIME_ZONE = "America/Chicago"
COACH = Path(sys.executable).with_name("coach")
READ_ONLY = "-c default_transaction_read_only=on"


def today() -> date:
    return datetime.now(ZoneInfo(TIME_ZONE)).date()


@dataclass(frozen=True)
class Host:
    """The database side of a host, and how it starts a command."""

    params: dict[str, str]
    owner: str
    reader: str
    password: str

    def connect(self) -> psycopg.Connection[Any]:
        """As the owner of the schema, for a test to put data in or look at it."""
        return db.connect(
            make_conninfo(
                **{**self.params, "user": self.owner, "password": self.password},
                options=f"-c search_path={SCHEMA}",
            )
        )

    def _env(self, home: Path, role: str, options: str) -> dict[str, str]:
        return {
            "PATH": "/usr/bin:/bin",
            "HOME": str(home),
            "TMPDIR": str(home),
            "LANG": "C.UTF-8",
            "PGHOST": self.params["host"],
            "PGPORT": self.params["port"],
            "PGDATABASE": self.params["dbname"],
            "PGUSER": role,
            "PGPASSWORD": self.password,
            "PGOPTIONS": options,
            "PROJECT_NAME": "thresy",
            "PROJECT_SCHEMA": SCHEMA,
            "BOARD_TIME_ZONE": TIME_ZONE,
        }

    def assistant_env(self, home: Path) -> dict[str, str]:
        """What a command of the assistant gets: nothing that names Thresy's own settings."""
        return self._env(home, self.reader, f"-c search_path={SCHEMA} {READ_ONLY}")

    def script_env(self, home: Path) -> dict[str, str]:
        """What a tile's refresh script gets: the role that owns the schema."""
        return self._env(home, self.owner, f"-c search_path={SCHEMA}") | {"BOARD_LANGUAGE": "en"}


def run_coach(
    args: list[str], env: dict[str, str], cwd: Path, stdin: str | None = None
) -> subprocess.CompletedProcess[str]:
    """``coach ...`` as its own process, with exactly this environment."""
    return subprocess.run(
        [str(COACH), *args],
        env=env,
        cwd=cwd,
        input=stdin,
        stdin=subprocess.DEVNULL if stdin is None else None,
        capture_output=True,
        text=True,
        timeout=60,
    )


def files_in(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*"))


@pytest.fixture(scope="session")
def empty_host(pg_server) -> Iterator[Host]:
    """A host whose schema exists but holds nothing yet."""
    if not COACH.exists():
        pytest.skip(f"{COACH} is missing: run uv sync")
    suffix = uuid.uuid4().hex[:10]
    password = uuid.uuid4().hex
    params = {k: str(v) for k, v in conninfo_to_dict(pg_server.admin_url).items()}
    params = {
        "host": params["host"],
        "port": params.get("port", "5432"),
        "dbname": f"thresy_host_{suffix}",
    }
    host = Host(params, f"host_owner_{suffix}", f"host_reader_{suffix}", password)
    owner, reader = sql.Identifier(host.owner), sql.Identifier(host.reader)
    dbname, schema = sql.Identifier(params["dbname"]), sql.Identifier(SCHEMA)
    with pg_server.admin() as admin:
        for role in (owner, reader):
            admin.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(password))
            )
        admin.execute(sql.SQL("CREATE DATABASE {}").format(dbname))
    try:
        with pg_server.admin(params["dbname"]) as admin:
            for statement in (
                "REVOKE ALL ON DATABASE {db} FROM PUBLIC",
                "GRANT CONNECT ON DATABASE {db} TO {owner}, {reader}",
                "REVOKE ALL ON SCHEMA public FROM PUBLIC",
                "CREATE SCHEMA {schema} AUTHORIZATION {owner}",
                "GRANT USAGE ON SCHEMA {schema} TO {reader}",
                "ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA {schema}"
                " GRANT SELECT ON TABLES TO {reader}",
            ):
                admin.execute(
                    sql.SQL(statement).format(db=dbname, owner=owner, reader=reader, schema=schema)
                )
        yield host
    finally:
        pg_server.drop_database(params["dbname"])
        with pg_server.admin() as admin:
            for role in (owner, reader):
                admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(role))


@pytest.fixture(scope="session")
def host(empty_host: Host, tmp_path_factory) -> Host:
    """The same with Thresy's tables, migrated by ``coach db migrate`` in a script's environment."""
    home = tmp_path_factory.mktemp("migrate")
    done = run_coach(["db", "migrate", "--json"], empty_host.script_env(home), home)
    assert done.returncode == 0, done.stderr
    with empty_host.connect() as conn:
        assert all(s.state == "applied" for s in migrate.status(conn))
    return empty_host


@pytest.fixture(autouse=True)
def no_settings_of_the_developer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing here may depend on the environment the tests were started in."""
    for name in list(os.environ):
        if name.startswith(("COACH_", "BOARD_", "PG")) and not name.startswith("COACH_TEST_"):
            monkeypatch.delenv(name)
