"""Verify packaged migrations and the Tilee runtime contract file."""

from __future__ import annotations

import importlib.metadata
import importlib.resources
import tomllib
from pathlib import Path

import thresy
from thresy import migrate


def test_version_matches_the_package_metadata() -> None:
    assert thresy.__version__ == importlib.metadata.version("thresy")


def test_packaged_migrations_are_discoverable() -> None:
    migrations = migrate.discover()
    assert [m.version for m in migrations] == list(range(1, 17))
    assert migrations[0].filename == "0001_init.sql"
    assert migrations[-1].filename == "0016_apple_health.sql"
    assert migrations[0].path.parent == migrate.default_migrations_dir()


def test_contract_toml_is_valid_and_complete() -> None:
    raw = importlib.resources.files("thresy").joinpath("contract.toml").read_text("utf-8")
    contract = tomllib.loads(raw)

    assert contract["schema_version"] == 1
    pkg = contract["package"]
    assert pkg["name"] == "thresy"
    assert pkg["extra"] == "analysis"  # a host installs thresy[analysis]
    pyproject = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text("utf-8")
    )
    assert pkg["name"] == pyproject["project"]["name"]

    net = contract["network"]
    assert net["protocol"] == "https"
    assert len(net["hosts"]) >= 4
    assert all(h.endswith(".garmin.com") and "://" not in h for h in net["hosts"])
    assert net["honours_proxy_env"] is True
    assert net["honours_ca_env"] is True

    secrets = contract["secrets"]
    assert set(secrets["env"]) >= {"COACH_GARMIN_EMAIL", "COACH_GARMIN_PASSWORD"}
    assert secrets["outputs"]

    settings = contract["settings"]
    assert settings["no_dotenv_env"] == "COACH_NO_DOTENV"
    optional_envs = {item["env"] for item in settings["optional"]}
    assert {
        "COACH_TZ",
        "COACH_ATHLETE_SEX",
        "COACH_SPORTS",
        "COACH_DEBRIEF_SPORTS",
        "COACH_CYCLE_TRACKING",
        "COACH_LIFESTYLE_TRACKING",
        "COACH_NO_DOTENV",
        "COACH_SYNC_FEEDS",
        "COACH_SYNC_FEEDS_EXCLUDE",
        "COACH_SYNC_FEEDS_PER_PASS",
    } <= optional_envs

    db = contract["database"]
    assert db["migrate"][:3] == ["coach", "db", "migrate"]
    assert db["migrate_idempotent"] is True
    assert {"runs", "shoes", "wellness", "training_log", "bikes"} <= set(db["views"])
    assert {
        "activities",
        "activity_records",
        "activity_lengths",
        "activity_gear",
        "gear",
        "wellness_daily",
        "apple_health_daily",
        "garmin_payloads",
        "athlete_thresholds",
        "cycle_log",
        "lifestyle_log",
        "manual_sessions",
        "planned_workouts",
        "races",
        "hangboard_boards",
        "hangboard_sets",
        "applied_changes",
        "sync_state",
    } <= set(db["tables"])
    view_cols = db["view_columns"]
    assert set(view_cols) == set(db["views"])
    assert {"id", "local_date", "distance_km", "pace_s_per_km", "pace"} <= set(view_cols["runs"])
    assert {"uuid", "name", "total_distance_km", "max_distance_km"} <= set(view_cols["shoes"])
    assert {"wake_date", "sleep_s", "sleep_h", "hrv_night_avg", "resting_hr", "steps"} <= set(
        view_cols["wellness"]
    )
    assert {"id", "local_date", "sport", "type", "distance_km", "training_load"} <= set(
        view_cols["training_log"]
    )
    # training_log has no personal columns
    assert not {"name", "location", "fit_path", "raw", "lat", "lon"} & set(
        view_cols["training_log"]
    )
    assert view_cols["bikes"] == view_cols["shoes"]
    # The Garmin views (0012) hold no account or device ids and no position.
    garmin = [v for v in db["views"] if v.startswith("garmin_")] + ["body_weight"]
    assert len(garmin) == 8
    # daily_activity (0014): Garmin's daily summary as columns, without the raw payload.
    assert view_cols["daily_activity"][0] == "day"
    assert {"steps", "stress_high_min", "bb_low", "intensity_min"} <= set(
        view_cols["daily_activity"]
    )
    assert not any(c.startswith("raw") for c in view_cols["daily_activity"])
    for view in garmin:
        cols = set(view_cols[view])
        assert not {"user_id", "device_id", "lat", "lon", "latitude", "longitude"} & cols, view
        assert not any("profile" in c or "station" in c for c in cols), view

    # Every table and view named in the contract must exist in the packaged SQL migrations.
    all_sql = "\n".join(m.path.read_text("utf-8") for m in migrate.discover())
    for view in db["views"]:
        assert f"CREATE VIEW {view}" in all_sql
    for table in db["tables"]:
        assert f"CREATE TABLE {table}" in all_sql

    cmds = contract["commands"]
    assert cmds["login_start"][:3] == ["coach", "sync", "login"]
    assert cmds["login_code"][:5] == ["coach", "sync", "login", "--code", "-"]
    assert cmds["login_code_pattern"] == "^[0-9]{6}$"
    assert cmds["sync_once"][:3] == ["coach", "sync", "once"]
    assert "--budget-s" in cmds["sync_once"]
    assert cmds["sync_once_budget_s"] == 25
    assert cmds["backfill"][:3] == ["coach", "sync", "backfill"]
    assert cmds["backfill_timeout_s"] >= 21600
    assert cmds["backfill_progress"] == "ndjson"
    assert cmds["status"][:3] == ["coach", "sync", "status"]
    assert cmds["import_apple_health"] == ["coach", "import", "apple-health", "-", "--json"]
    assert cmds["apply"] == ["coach", "apply", "--budget-s", "45", "--json"]
    assert cmds["exit_codes_by_command"]["apply"] == [0, 1, 2, 5]
    assert cmds["exit_codes"] == {
        "ok": 0,
        "error": 1,
        "usage": 2,
        "mfa_required": 3,
        "auth_required": 4,
        "busy": 5,
        "rate_limited": 75,
    }
    assert {"poller_running", "backfill_running", "garmin_auth", "token", "today"} <= set(
        cmds["status_schema"]
    )

    disk = contract["disk"]
    assert disk["token_dir_env"] == "COACH_GARMIN_TOKEN_DIR"
    assert 0 < disk["token_dir_approx_bytes"] < 5900
    assert disk["data_dir_env"] == "COACH_DATA_DIR"
    assert disk["fit_bytes_per_1000km"] > 0
