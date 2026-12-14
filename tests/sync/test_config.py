from __future__ import annotations

from datetime import time
from pathlib import Path

import pytest

from thresy.config import ConfigError, Settings
from thresy.garmin import feeds as garmin_feeds
from thresy.sync.config import SyncConfig, SyncSettings, setting_field


def test_defaults_and_core_settings(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)  # no .env
    for name in ("COACH_GARMIN_EMAIL", "COACH_GARMIN_PASSWORD", "COACH_SYNC_INTERVAL_S"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("COACH_TZ", "America/Chicago")
    monkeypatch.setenv("COACH_GARMIN_TOKEN_DIR", "/garmin")
    config = SyncConfig.load(Settings(), SyncSettings())
    assert config.zone.key == "America/Chicago" and config.token_dir == Path("/garmin")
    assert config.lookback_days == 7 and config.interval_s == 1200
    assert config.new_activity_max_age_h == 48
    assert (config.morning_start, config.morning_end) == (time(5), time(11))
    assert not config.has_credentials and config.garmin_password is None


def test_sync_variables(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("COACH_GARMIN_EMAIL", "athlete@example.invalid")
    monkeypatch.setenv("COACH_GARMIN_PASSWORD", "secret")
    monkeypatch.setenv("COACH_SYNC_INTERVAL_S", "900")
    monkeypatch.setenv("COACH_SYNC_MORNING_START", "04:30")
    monkeypatch.setenv("COACH_SYNC_LOOKBACK_DAYS", "14")
    monkeypatch.setenv("COACH_SYNC_BACKFILL_PAUSE_S", "")  # empty means unset
    config = SyncConfig.load(Settings(), SyncSettings())
    assert config.has_credentials and config.garmin_password == "secret"
    assert "secret" not in repr(config)
    assert config.interval_s == 900 and config.morning_start == time(4, 30)
    assert config.lookback_days == 14 and config.backfill_pause_s == 2.0


def test_invalid_values_are_rejected(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("COACH_SYNC_LOOKBACK_DAYS", "0")
    with pytest.raises(ValueError, match="lookback"):
        SyncSettings()


ROOT = Path(__file__).resolve().parents[2]


def test_every_sync_setting_reaches_the_container_and_the_example() -> None:
    """A COACH_SYNC_* setting missing from compose.yml cannot be set in production; one missing
    from .env.example is undiscoverable. The example may list rarer ones by suffix
    (`_PR_REFRESH_H`) in its "also" note."""
    compose = (ROOT / "compose.yml").read_text("utf-8")
    sync_block = compose.split("\n  sync:\n", 1)[1].split("\n  bridge:\n", 1)[0]
    example = (ROOT / ".env.example").read_text("utf-8")
    names = [
        f"COACH_{field.upper()}" for field in SyncSettings.model_fields if field.startswith("sync_")
    ]
    # The opt-in settings of the feeds decide what the sync fetches.
    names += garmin_feeds.opt_in_settings()
    assert "COACH_SYNC_GEAR_REFRESH_H" in names and "COACH_CYCLE_TRACKING" in names
    assert "COACH_LIFESTYLE_TRACKING" in names
    missing_compose = [n for n in names if f"\n      {n}:" not in sync_block]
    missing_example = [
        n for n in names if n not in example and n.removeprefix("COACH_SYNC") not in example
    ]
    assert missing_compose == [] and missing_example == []


def test_opt_in_settings_are_core_settings_off_by_default(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    for name in garmin_feeds.opt_in_settings():
        field = Settings.model_fields[setting_field(name)]
        assert field.annotation is bool and field.default is False, name
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("COACH_SYNC_FEEDS", raising=False)
    config = SyncConfig.load(Settings(), SyncSettings())
    assert config.opt_ins == frozenset()
    names = {f.name for f in config.feeds}
    assert not names & {"menstrual", "pregnancy_summary"} and "stress" in names
    assert not names & {"lifestyle_logging", "nutrition_food_log", "hydration", "glucose"}
    assert "usermenstrualcyclesettings" in config.drop_keys(garmin_feeds.get("user_profile"))


def test_cycle_tracking_switches_the_cycle_feeds_on(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("COACH_CYCLE_TRACKING", "true")
    monkeypatch.setenv("COACH_SYNC_FEEDS", "menstrual,stress")
    config = SyncConfig.load(Settings(), SyncSettings())
    assert config.opt_ins == {"COACH_CYCLE_TRACKING"}
    assert [f.name for f in config.feeds] == ["stress", "menstrual"]
    assert "usermenstrualcyclesettings" not in config.drop_keys(garmin_feeds.get("user_profile"))


def test_lifestyle_tracking_switches_the_intake_feeds_on(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COACH_CYCLE_TRACKING", raising=False)
    monkeypatch.setenv("COACH_SYNC_FEEDS", "glucose,lifestyle_logging")
    with pytest.raises(ConfigError, match="are fetched only with COACH_LIFESTYLE_TRACKING=true"):
        SyncConfig.load(Settings(), SyncSettings())
    monkeypatch.setenv("COACH_LIFESTYLE_TRACKING", "true")
    config = SyncConfig.load(Settings(), SyncSettings())
    assert config.opt_ins == {"COACH_LIFESTYLE_TRACKING"}
    assert [f.name for f in config.feeds] == ["lifestyle_logging", "glucose"]
    monkeypatch.delenv("COACH_SYNC_FEEDS")
    names = {f.name for f in SyncConfig.load(Settings(), SyncSettings()).feeds}
    assert {"lifestyle_logging", "nutrition_food_log", "hydration", "glucose"} <= names
    assert "menstrual" not in names  # each setting switches only its own feeds


def test_naming_an_opt_in_feed_while_its_setting_is_off_is_a_settings_error(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COACH_CYCLE_TRACKING", raising=False)
    monkeypatch.setenv("COACH_SYNC_FEEDS", "stress,menstrual,pregnancy_summary")
    with pytest.raises(ConfigError, match="menstrual, pregnancy_summary are fetched only with"):
        SyncConfig.load(Settings(), SyncSettings())
    monkeypatch.setenv("COACH_SYNC_FEEDS", "stress")
    monkeypatch.setenv("COACH_SYNC_FEEDS_EXCLUDE", "menstrual")  # excluding one is fine
    assert [f.name for f in SyncConfig.load(Settings(), SyncSettings()).feeds] == ["stress"]
