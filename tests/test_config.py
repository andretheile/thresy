from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from thresy.config import ConfigError, Settings

RUNNER_KEYS = (
    "COACH_CLAUDE_BIN",
    "COACH_CLAUDE_MODEL_FAST",
    "COACH_CODEX_PERMISSION_ARGS",
    "COACH_CURSOR_ENV",
    "COACH_RUNNER_TIMEOUT_S",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch) -> None:
    import os

    for key in list(os.environ):
        if key.startswith(("COACH_", "BOARD_", "PG")):
            monkeypatch.delenv(key)


def test_defaults_are_generic() -> None:
    s = Settings(_env_file=None)
    assert s.tz == "UTC"
    assert s.language == "en"
    assert s.name == "Thresy"
    assert s.runner == "claude"
    assert s.database_url is None and s.database_url_ro is None
    assert s.agent_database_url is None
    assert s.telegram_chat_ids == ()
    assert s.legacy_dir is None
    assert s.data_dir == Path("private/data")
    assert s.garmin_token_dir == Path("private/garmin")
    assert s.garmin_email is None and s.garmin_password is None


def test_runner_settings_live_in_the_runner_package() -> None:
    fields = set(Settings.model_fields)
    assert not {f for f in fields if f.startswith("runner_")}
    assert "runner" in fields


def test_reads_prefixed_environment(monkeypatch) -> None:
    monkeypatch.setenv("COACH_TZ", "America/Chicago")
    monkeypatch.setenv("COACH_LANGUAGE", "de")
    monkeypatch.setenv("COACH_NAME", "Coachy")
    monkeypatch.setenv("COACH_TELEGRAM_CHAT_IDS", "123, -456,")
    monkeypatch.setenv("COACH_TELEGRAM_TOKEN", "secret")
    monkeypatch.setenv("COACH_LEGACY_DIR", "/tmp/legacy")
    monkeypatch.setenv("COACH_AGENT_DATABASE_URL", "postgresql://coach_agent@h/db")
    monkeypatch.setenv("COACH_GARMIN_EMAIL", "athlete@example.org")
    monkeypatch.setenv("COACH_GARMIN_PASSWORD", "hunter2")
    monkeypatch.setenv("COACH_GARMIN_TOKEN_DIR", "/garmin")
    s = Settings(_env_file=None)
    assert s.zone.key == "America/Chicago"
    assert (s.language, s.name) == ("de", "Coachy")
    assert s.telegram_chat_ids == ("123", "-456")
    assert s.telegram_token is not None and s.telegram_token.get_secret_value() == "secret"
    assert s.legacy_dir == Path("/tmp/legacy")
    assert s.require_agent_database_url() == "postgresql://coach_agent@h/db"
    assert s.garmin_email == "athlete@example.org"
    assert s.garmin_password is not None and s.garmin_password.get_secret_value() == "hunter2"
    assert s.garmin_token_dir == Path("/garmin")
    assert "secret" not in repr(s) and "hunter2" not in repr(s)


def test_reads_env_file(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("COACH_DATABASE_URL=postgresql://u@h/db\nUNRELATED=1\nDB_APP_PASSWORD=x\n")
    s = Settings(_env_file=env)
    assert s.require_database_url() == "postgresql://u@h/db"
    with pytest.raises(ConfigError, match="COACH_DATABASE_URL_RO"):
        s.require_database_url(read_only=True)
    with pytest.raises(ConfigError, match="COACH_AGENT_DATABASE_URL"):
        s.require_agent_database_url()


def test_unknown_coach_keys_are_tolerated(tmp_path: Path, monkeypatch) -> None:
    """Other packages (the runner, later ones) read COACH_* keys this class does not know."""
    env = tmp_path / ".env"
    env.write_text("".join(f"{key}=x\n" for key in RUNNER_KEYS) + "COACH_LANGUAGE=fr\n")
    monkeypatch.setenv("COACH_SOMETHING_NEW", "1")
    s = Settings(_env_file=env)
    assert s.language == "fr"
    assert not hasattr(s, "claude_bin")


def test_empty_values_count_as_unset(tmp_path: Path, monkeypatch) -> None:
    env = tmp_path / ".env"
    env.write_text("COACH_GARMIN_EMAIL=\nCOACH_TELEGRAM_TOKEN=\nCOACH_TZ=\n")
    monkeypatch.setenv("COACH_AGENT_DATABASE_URL", "")
    s = Settings(_env_file=env)
    assert s.garmin_email is None and s.telegram_token is None
    assert s.tz == "UTC" and s.agent_database_url is None


def test_example_env_file_loads(monkeypatch) -> None:
    example = Path(__file__).resolve().parents[1] / ".env.example"
    s = Settings(_env_file=example)
    assert s.require_database_url().startswith("postgresql://coach_app:")
    assert s.require_database_url(read_only=True).startswith("postgresql://coach_ro:")
    assert s.require_agent_database_url().startswith("postgresql://coach_agent:")
    assert s.garmin_email is None and s.telegram_token is None


def test_rejects_unknown_time_zone(monkeypatch) -> None:
    monkeypatch.setenv("COACH_TZ", "Mars/Olympus")
    with pytest.raises(ValidationError, match="unknown time zone"):
        Settings(_env_file=None)


def test_athlete_sex_is_m_or_f(monkeypatch) -> None:
    assert Settings(_env_file=None).athlete_sex is None
    monkeypatch.setenv("COACH_ATHLETE_SEX", " F ")
    assert Settings(_env_file=None).athlete_sex == "f"
    monkeypatch.setenv("COACH_ATHLETE_SEX", "")
    assert Settings(_env_file=None).athlete_sex is None
    monkeypatch.setenv("COACH_ATHLETE_SEX", "x")
    with pytest.raises(ValidationError, match="m or f"):
        Settings(_env_file=None)


def test_sports_default_to_run_and_debriefs_to_the_sports(monkeypatch) -> None:
    monkeypatch.delenv("COACH_SPORTS", raising=False)
    monkeypatch.delenv("COACH_DEBRIEF_SPORTS", raising=False)
    plain = Settings(_env_file=None)
    assert plain.sports == ("run",) and plain.debrief_sports == ("run",)
    monkeypatch.setenv("COACH_SPORTS", " Run, ride ,strength,run,")
    s = Settings(_env_file=None)
    assert s.sports == ("run", "ride", "strength") and s.debrief_sports == s.sports
    monkeypatch.setenv("COACH_DEBRIEF_SPORTS", "ride")
    assert Settings(_env_file=None).debrief_sports == ("ride",)
    monkeypatch.setenv("COACH_SPORTS", "")  # as copied from .env.example: unset
    assert Settings(_env_file=None).sports == ("run",)
    monkeypatch.setenv("COACH_SPORTS", "run,bike")
    with pytest.raises(ValidationError, match="COACH_SPORTS: unknown sport 'bike'"):
        Settings(_env_file=None)
    monkeypatch.setenv("COACH_SPORTS", "run")
    monkeypatch.setenv("COACH_DEBRIEF_SPORTS", "swimming")
    with pytest.raises(ValidationError, match="COACH_DEBRIEF_SPORTS: unknown sport"):
        Settings(_env_file=None)


@pytest.mark.parametrize("field", ["cycle_tracking", "lifestyle_tracking"])
def test_opt_in_settings_are_off_unless_set(monkeypatch, field: str) -> None:
    env = f"COACH_{field.upper()}"
    monkeypatch.delenv(env, raising=False)
    assert getattr(Settings(_env_file=None), field) is False
    monkeypatch.setenv(env, "true")
    assert getattr(Settings(_env_file=None), field) is True
    monkeypatch.setenv(env, "")  # as copied from .env.example: unset
    assert getattr(Settings(_env_file=None), field) is False
    monkeypatch.setenv(env, "perhaps")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_no_dotenv_switch_ignores_cwd_env_file(tmp_path: Path, monkeypatch) -> None:
    from thresy.sync.config import SyncSettings

    (tmp_path / ".env").write_text(
        "COACH_TZ=Europe/Berlin\nCOACH_SYNC_LOOKBACK_DAYS=21\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    assert Settings().tz == "Europe/Berlin"
    assert SyncSettings().sync_lookback_days == 21

    monkeypatch.setenv("COACH_NO_DOTENV", "1")
    assert Settings().tz == "UTC"
    assert SyncSettings().sync_lookback_days == 7


# Inside a host: libpq's variables, the host's time zone and language ------------------------------

URL = "postgresql://u@h/db"
RO_URL = "postgresql://ro@h/db"


def test_libpqs_own_variables_stand_in_for_a_missing_url(monkeypatch) -> None:
    for name, value in (("PGHOST", "/run/db"), ("PGSERVICE", "coach")):
        with monkeypatch.context() as m:
            m.setenv(name, value)
            s = Settings(_env_file=None)
            assert s.require_database_url() == "postgresql://"
            assert s.require_database_url(read_only=True) == "postgresql://"


def test_an_explicit_url_wins_over_libpqs_variables(monkeypatch) -> None:
    monkeypatch.setenv("PGHOST", "/run/db")
    monkeypatch.setenv("COACH_DATABASE_URL", URL)
    monkeypatch.setenv("COACH_DATABASE_URL_RO", RO_URL)
    s = Settings(_env_file=None)
    assert s.require_database_url() == URL
    assert s.require_database_url(read_only=True) == RO_URL


def test_a_missing_read_only_url_stays_an_error_beside_a_read_write_url(monkeypatch) -> None:
    """Else `coach sql` would silently run with whatever role libpq's variables name."""
    monkeypatch.setenv("PGHOST", "/run/db")
    monkeypatch.setenv("COACH_DATABASE_URL", URL)
    with pytest.raises(
        ConfigError, match=r"^COACH_DATABASE_URL_RO is not set \(see .env.example\)$"
    ):
        Settings(_env_file=None).require_database_url(read_only=True)


def test_a_read_only_url_alone_serves_the_read_only_connection(monkeypatch) -> None:
    monkeypatch.setenv("PGHOST", "/run/db")
    monkeypatch.setenv("COACH_DATABASE_URL_RO", RO_URL)
    s = Settings(_env_file=None)
    assert s.require_database_url(read_only=True) == RO_URL
    assert s.require_database_url() == "postgresql://"


@pytest.mark.parametrize("read_only", [False, True])
def test_without_any_database_the_error_names_both_ways(monkeypatch, read_only: bool) -> None:
    monkeypatch.setenv("PGHOST", "")  # an empty variable names no server
    monkeypatch.setenv("PGDATABASE", "thresy")  # nor does a database's name alone
    with pytest.raises(ConfigError, match=r"COACH_DATABASE_URL.*PGHOST or PGSERVICE"):
        Settings(_env_file=None).require_database_url(read_only=read_only)


@pytest.mark.parametrize("read_only", [False, True])
def test_services_with_urls_of_their_own_take_no_libpq_variables(monkeypatch, read_only) -> None:
    monkeypatch.setenv("PGHOST", "/run/db")
    with pytest.raises(ConfigError, match="is not set"):
        Settings(_env_file=None).require_database_url(read_only=read_only, explicit=True)


def test_the_hosts_time_zone_and_language_fill_the_gaps(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("BOARD_TIME_ZONE", "America/Chicago")
    monkeypatch.setenv("BOARD_LANGUAGE", "de")
    s = Settings(_env_file=None)
    assert (s.tz, s.zone.key, s.language) == ("America/Chicago", "America/Chicago", "de")

    monkeypatch.setenv("COACH_TZ", "")  # empty counts as unset
    monkeypatch.setenv("COACH_LANGUAGE", "")
    s = Settings(_env_file=None)
    assert (s.tz, s.language) == ("America/Chicago", "de")

    monkeypatch.setenv("COACH_TZ", "Asia/Tokyo")
    monkeypatch.setenv("COACH_LANGUAGE", "fr")
    s = Settings(_env_file=None)
    assert (s.tz, s.language) == ("Asia/Tokyo", "fr")

    monkeypatch.delenv("COACH_TZ")
    monkeypatch.delenv("COACH_LANGUAGE")
    env = tmp_path / ".env"
    env.write_text("COACH_TZ=Asia/Tokyo\nCOACH_LANGUAGE=fr\n")  # an .env file is explicit too
    s = Settings(_env_file=env)
    assert (s.tz, s.language) == ("Asia/Tokyo", "fr")


def test_empty_host_variables_leave_the_defaults(monkeypatch) -> None:
    monkeypatch.setenv("BOARD_TIME_ZONE", "")
    monkeypatch.setenv("BOARD_LANGUAGE", " ")
    s = Settings(_env_file=None)
    assert (s.tz, s.language) == ("UTC", "en")


@pytest.mark.parametrize(
    "name,value", [("BOARD_TIME_ZONE", "Mars/Olympus"), ("BOARD_LANGUAGE", "../deutsch")]
)
def test_an_invalid_host_value_is_a_settings_error_unless_overridden(
    monkeypatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError, match=name):
        Settings(_env_file=None)
    monkeypatch.setenv("COACH_TZ", "UTC")
    monkeypatch.setenv("COACH_LANGUAGE", "en")
    assert Settings(_env_file=None).tz == "UTC"


def test_no_dotenv_switch_holds_for_the_tools_settings_too(tmp_path: Path, monkeypatch) -> None:
    from thresy.tools.route import RouteSettings
    from thresy.tools.weather import WeatherSettings

    (tmp_path / ".env").write_text("COACH_ROUTE_PROVIDER=none\nCOACH_HOME_LOCATION=Nowhere\n")
    monkeypatch.chdir(tmp_path)
    assert RouteSettings().provider == "none" and WeatherSettings().home_location == "Nowhere"
    monkeypatch.setenv("COACH_NO_DOTENV", "1")
    assert RouteSettings().provider == "openrouteservice"
    assert WeatherSettings().home_location is None
