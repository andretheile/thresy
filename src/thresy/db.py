"""Postgres connection helpers.

Conventions for every connection returned here:

* ``autocommit=True``. Each statement commits on its own. Group statements with
  ``with conn.transaction(): ...``; the functions in :mod:`thresy.store` do this themselves,
  and nest as savepoints when you call them inside your own ``conn.transaction()`` block.
* Rows are dictionaries (``psycopg.rows.dict_row``) unless you pass another ``row_factory``.
* Timestamps come back as timezone-aware ``datetime`` objects; the session time zone is UTC.

:func:`connect` uses ``COACH_DATABASE_URL``: role ``coach_app`` in the services, and role
``coach_agent`` inside agent runs, where the bridge sets the agent's ``COACH_DATABASE_URL`` to
``COACH_AGENT_DATABASE_URL``. Code running for the agent therefore gets the agent's limited
rights without doing anything special. :func:`connect_ro` uses ``COACH_DATABASE_URL_RO``
(role ``coach_ro``, for ``coach sql``).

Without ``COACH_DATABASE_URL`` both connect with libpq's own variables (``PGHOST``,
``PGDATABASE``, ``PGOPTIONS``, ...) when they name a server, as inside a host (docs/hosted.md);
:meth:`thresy.config.Settings.require_database_url` has the rule.
"""

from __future__ import annotations

import os
from typing import Any

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import RowFactory, dict_row

from thresy.config import get_settings

DEFAULT_CONNECT_TIMEOUT_S = 10


class ConnectionFailed(psycopg.OperationalError):
    """No connection could be opened: this connection read and wrote nothing. An
    :class:`psycopg.OperationalError` like any other to who does not need to know."""


def _inherited_options(conninfo: str | None) -> str:
    """Options from ``conninfo`` when present, else ``PGOPTIONS`` (matching libpq precedence)."""
    if conninfo:
        try:
            raw = conninfo_to_dict(conninfo).get("options")
        except psycopg.ProgrammingError:
            raw = None
        if raw:
            return str(raw).strip()
    return os.environ.get("PGOPTIONS", "").strip()


def connection_options(
    conninfo: str | None = None,
    *,
    read_only: bool = False,
    statement_timeout_s: float | None = None,
    schema: str | None = None,
) -> str:
    """Build libpq ``options`` preserving ``PGOPTIONS`` / URL options (such as ``search_path``)."""
    opts: list[str] = []
    inherited = _inherited_options(conninfo)
    if inherited:
        opts.append(inherited)
    resolved_schema = schema if schema is not None else get_settings().database_schema
    if resolved_schema:
        opts.append(f"-c search_path={resolved_schema}")
    opts.append("-c TimeZone=UTC")
    if read_only:
        opts.append("-c default_transaction_read_only=on")
    if statement_timeout_s is not None:
        opts.append(f"-c statement_timeout={int(statement_timeout_s * 1000)}")
    return " ".join(opts)


def database_url(*, read_only: bool = False) -> str:
    """Return the configured URL; raises :class:`thresy.config.ConfigError` when there is none."""
    return get_settings().require_database_url(read_only=read_only)


def connect(
    url: str | None = None,
    *,
    row_factory: RowFactory[Any] = dict_row,
    autocommit: bool = True,
    statement_timeout_s: float | None = None,
) -> psycopg.Connection[Any]:
    """Open a read/write connection (``COACH_DATABASE_URL`` unless ``url`` is given).

    Use it as a context manager so it is closed: ``with connect() as conn: ...``. Raises
    :class:`ConnectionFailed` when no connection can be opened.
    """
    target = url or database_url()
    options = connection_options(target, read_only=False, statement_timeout_s=statement_timeout_s)
    try:
        return psycopg.connect(
            target,
            autocommit=autocommit,
            row_factory=row_factory,
            connect_timeout=DEFAULT_CONNECT_TIMEOUT_S,
            options=options,
        )
    except psycopg.OperationalError as exc:
        raise ConnectionFailed(str(exc)) from exc


def connect_ro(
    url: str | None = None,
    *,
    row_factory: RowFactory[Any] = dict_row,
    statement_timeout_s: float | None = 30,
) -> psycopg.Connection[Any]:
    """Open a read-only connection (``COACH_DATABASE_URL_RO`` unless ``url`` is given).

    The session is read-only (``default_transaction_read_only``) and statements time out after
    ``statement_timeout_s`` seconds (``None`` disables the limit). The ``coach_ro`` role has
    SELECT privileges only, so this is defence in depth, not the only barrier.
    """
    target = url or database_url(read_only=True)
    return psycopg.connect(
        target,
        autocommit=True,
        row_factory=row_factory,
        connect_timeout=DEFAULT_CONNECT_TIMEOUT_S,
        options=connection_options(target, read_only=True, statement_timeout_s=statement_timeout_s),
    )


async def connect_async(
    url: str | None = None,
    *,
    read_only: bool = False,
    row_factory: Any = dict_row,
    statement_timeout_s: float | None = None,
) -> psycopg.AsyncConnection[Any]:
    """Async variant of :func:`connect` / :func:`connect_ro` for asyncio code (the bridge)."""
    target = url or database_url(read_only=read_only)
    return await psycopg.AsyncConnection.connect(
        target,
        autocommit=True,
        row_factory=row_factory,
        connect_timeout=DEFAULT_CONNECT_TIMEOUT_S,
        options=connection_options(
            target, read_only=read_only, statement_timeout_s=statement_timeout_s
        ),
    )
