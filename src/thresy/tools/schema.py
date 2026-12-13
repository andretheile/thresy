"""``coach schema``: the tables and views the current role can read, and their columns.

Read from the Postgres catalog on the read-only connection, so the agent learns the schema
without writing ``information_schema`` queries. Without a table: every table, view and
materialised view of the current schema that the role may SELECT, with its kind, the planner's
row estimate (``pg_class.reltuples``; None for views and for tables never analysed) and its
comment. With a table: its columns in order, with type, whether they may be NULL, and comments.
"""

from __future__ import annotations

from typing import Any

import psycopg

KINDS = {"r": "table", "p": "table", "v": "view", "m": "materialized view"}

_LIST = """
SELECT c.relname AS name,
       c.relkind AS relkind,
       CASE WHEN c.relkind IN ('r', 'p', 'm') AND c.reltuples >= 0
            THEN c.reltuples::bigint END AS rows_estimate,
       obj_description(c.oid, 'pg_class') AS comment
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname = current_schema()
   AND c.relkind IN ('r', 'p', 'v', 'm')
   AND has_table_privilege(c.oid, 'SELECT')
 ORDER BY c.relname
"""

_TABLE = """
SELECT c.oid, c.relname AS name, n.nspname AS schema, c.relkind AS relkind,
       CASE WHEN c.relkind IN ('r', 'p', 'm') AND c.reltuples >= 0
            THEN c.reltuples::bigint END AS rows_estimate,
       obj_description(c.oid, 'pg_class') AS comment,
       has_table_privilege(c.oid, 'SELECT') AS readable
  FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.oid = to_regclass(%s)
   AND c.relkind IN ('r', 'p', 'v', 'm')
"""

_COLUMNS = """
SELECT a.attname AS name,
       format_type(a.atttypid, a.atttypmod) AS type,
       NOT a.attnotnull AS nullable,
       col_description(a.attrelid, a.attnum) AS comment
  FROM pg_attribute a
 WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped
 ORDER BY a.attnum
"""


class SchemaError(ValueError):
    """The table is unknown or not readable; the message says what to do."""


def tables(conn: psycopg.Connection[Any]) -> dict[str, Any]:
    schema = conn.execute("SELECT current_schema() AS s").fetchone()["s"]
    rows = conn.execute(_LIST).fetchall()
    return {
        "schema": schema,
        "tables": [
            {
                "name": r["name"],
                "kind": KINDS[r["relkind"]],
                "rows_estimate": r["rows_estimate"],
                "comment": r["comment"],
            }
            for r in rows
        ],
    }


def table(conn: psycopg.Connection[Any], name: str) -> dict[str, Any]:
    try:
        row = conn.execute(_TABLE, (name,)).fetchone()
    except (
        psycopg.errors.InvalidName,
        psycopg.errors.SyntaxError,
        psycopg.errors.FeatureNotSupported,
    ):
        row = None
    if row is None or not row["readable"]:
        raise SchemaError(f"no table or view {name!r} that this role can read (see coach schema)")
    columns = conn.execute(_COLUMNS, (row["oid"],)).fetchall()
    return {
        "schema": row["schema"],
        "name": row["name"],
        "kind": KINDS[row["relkind"]],
        "rows_estimate": row["rows_estimate"],
        "comment": row["comment"],
        "columns": [dict(c) for c in columns],
    }


def _aligned(rows: list[list[str]]) -> list[str]:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return ["  ".join(v.ljust(w) for v, w in zip(r, widths, strict=True)).rstrip() for r in rows]


def tables_text(data: dict[str, Any]) -> str:
    if not data["tables"]:
        return f"no readable tables or views in schema {data['schema']}"
    rows = [["name", "kind", "rows (est.)", "comment"]]
    for t in data["tables"]:
        est = t["rows_estimate"]
        rows.append([t["name"], t["kind"], "-" if est is None else str(est), t["comment"] or ""])
    lines = _aligned(rows)
    lines.append(f"({len(data['tables'])} in schema {data['schema']}; coach schema TABLE: columns)")
    return "\n".join(lines)


def table_text(data: dict[str, Any]) -> str:
    est = data["rows_estimate"]
    head = f"{data['name']} ({data['kind']}" + (f", about {est} rows)" if est is not None else ")")
    if data["comment"]:
        head += f": {data['comment']}"
    rows = [["column", "type", "null", "comment"]]
    for c in data["columns"]:
        rows.append([c["name"], c["type"], "yes" if c["nullable"] else "no", c["comment"] or ""])
    return "\n".join([head, *_aligned(rows)])
