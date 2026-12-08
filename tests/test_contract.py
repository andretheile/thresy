"""Verify packaged migrations and the Tilee runtime contract file."""

from __future__ import annotations

import importlib.resources
import tomllib

from thresy import migrate


def test_packaged_migrations_are_discoverable() -> None:
    migrations = migrate.discover()
    assert [m.version for m in migrations] == [1, 2, 3, 4]
    assert migrations[0].filename == "0001_init.sql"
    assert migrations[-1].filename == "0004_gear.sql"
    assert migrations[0].path.parent == migrate.default_migrations_dir()


def test_contract_toml_is_valid_and_complete() -> None:
    raw = importlib.resources.files("thresy").joinpath("contract.toml").read_text("utf-8")
    contract = tomllib.loads(raw)

    assert contract["schema_version"] == 1
    assert contract["package"]["name"] == "thresy"

    net = contract["network"]
    assert net["protocol"] == "https"
    assert len(net["hosts"]) >= 4
    assert all(h.endswith(".garmin.com") and "://" not in h for h in net["hosts"])

    secrets = contract["secrets"]
    assert set(secrets["env"]) >= {"COACH_GARMIN_EMAIL", "COACH_GARMIN_PASSWORD"}
    assert secrets["outputs"]

    db = contract["database"]
    assert db["migrate"][:3] == ["coach", "db", "migrate"]
    assert {"runs", "shoes"} <= set(db["views"])
    assert {
        "activities",
        "activity_records",
        "activity_gear",
        "gear",
        "wellness_daily",
        "sync_state",
    } <= set(db["tables"])

    # Every table and view named in the contract must exist in the packaged SQL migrations.
    all_sql = "\n".join(m.path.read_text("utf-8") for m in migrate.discover())
    for view in db["views"]:
        assert f"CREATE VIEW {view}" in all_sql
    for table in db["tables"]:
        assert f"CREATE TABLE {table}" in all_sql

    cmds = contract["commands"]
    assert cmds["login_start"][:3] == ["coach", "sync", "login"]
    assert "--code" in cmds["login_code"]
    assert cmds["sync_once"][:3] == ["coach", "sync", "once"]
    assert cmds["sync_once_budget_s"] <= 60
    assert cmds["backfill"][:3] == ["coach", "sync", "backfill"]
    assert cmds["status"][:3] == ["coach", "sync", "status"]

    disk = contract["disk"]
    assert disk["token_dir_env"] == "COACH_GARMIN_TOKEN_DIR"
    assert disk["data_dir_env"] == "COACH_DATA_DIR"
    assert disk["fit_bytes_per_1000km"] > 0
