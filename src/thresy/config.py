"""Settings, read from environment variables prefixed ``COACH_`` and an optional ``.env`` file.

Usage::

    from thresy.config import get_settings

    settings = get_settings()
    settings.database_url

Packages that need settings of their own should not edit this module. They define a small
settings class that reuses the same configuration::

    from pydantic_settings import BaseSettings
    from thresy.config import SETTINGS_CONFIG

    class WeatherSettings(BaseSettings):
        model_config = SETTINGS_CONFIG
        weather_api_key: str | None = None   # read from COACH_WEATHER_API_KEY

Unknown ``COACH_*`` variables (in the environment or in ``.env``) are ignored, so each package
can read its own without the others failing.

**Inside a host** (docs/hosted.md) a command may get none of them. What a host gives every program
then fills the gaps, and only the gaps, an explicit ``COACH_*`` value always wins: libpq's own
variables (:data:`LIBPQ_SERVER_ENV`) for the database, :data:`HOST_TIME_ZONE_ENV` and
:data:`HOST_LANGUAGE_ENV` for the time zone and the language.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    NoDecode,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

SETTINGS_CONFIG = SettingsConfigDict(
    env_prefix="COACH_",
    env_file=".env",
    env_file_encoding="utf-8",
    extra="ignore",  # other packages' COACH_* keys
    env_ignore_empty=True,  # `COACH_X=` (as copied from .env.example) means "not set"
)

LIBPQ_SERVER_ENV = ("PGHOST", "PGSERVICE")
"""libpq's variables that name a server. With one of them set and no ``COACH_DATABASE_URL``, the
commands connect with libpq's own settings (``PGHOST``, ``PGDATABASE``, ``PGOPTIONS``, ...)."""
LIBPQ_URL = "postgresql://"
"""A connection URL that says nothing, so that libpq takes everything from its variables."""
HOST_TIME_ZONE_ENV = "BOARD_TIME_ZONE"
HOST_LANGUAGE_ENV = "BOARD_LANGUAGE"
_LANGUAGE_TAG = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{1,8}){0,2}")


def libpq_names_a_server() -> bool:
    """Whether libpq's own variables say where the database is."""
    return any(os.environ.get(name, "").strip() for name in LIBPQ_SERVER_ENV)


def dotenv_disabled() -> bool:
    """True when ``COACH_NO_DOTENV`` disables reading ``.env`` from the working directory."""
    return os.environ.get("COACH_NO_DOTENV", "").strip().lower() in ("1", "true", "yes")


class CoachSettings(BaseSettings):
    """Base settings class honouring ``COACH_NO_DOTENV``."""

    model_config = SETTINGS_CONFIG

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        if dotenv_disabled():
            return (init_settings, env_settings, file_secret_settings)
        return (init_settings, env_settings, dotenv_settings, file_secret_settings)


class ConfigError(RuntimeError):
    """A required setting is missing or invalid."""


def _is_time_zone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False
    return True


class Settings(CoachSettings):
    """Deployment settings. Every field maps to ``COACH_<FIELD_NAME_IN_UPPER_CASE>``."""

    database_url: str | None = None
    """Read/write connection URL (role ``coach_app``), e.g. ``postgresql://coach_app:...@db/thresy``."""

    database_url_ro: str | None = None
    """Read-only connection URL (role ``coach_ro``), used by ``coach sql``."""

    agent_database_url: str | None = None
    """URL of the ``coach_agent`` role. The bridge hands it to the agent as the agent's own
    ``COACH_DATABASE_URL``; services never connect with it themselves."""

    database_schema: str | None = None
    """Optional Postgres schema for ``search_path`` (``COACH_DATABASE_SCHEMA``); alternatively
    pass ``-c search_path=...`` through ``PGOPTIONS`` or the database URL."""

    data_dir: Path = Path("private/data")
    """FIT files, plots and other runtime files. ``activities.fit_path`` is relative to this."""

    workspace_dir: Path = Path("private/workspace")
    """The coach workspace the agent runs in."""

    tz: str = "UTC"
    """The athlete's IANA time zone, e.g. ``America/Chicago``. Unset or empty: the host's
    (``BOARD_TIME_ZONE``), else UTC."""

    language: str = "en"
    """Language the coach speaks (an ISO 639-1 code such as ``en`` or ``de``). Unset or empty:
    the host's (``BOARD_LANGUAGE``), else English."""

    name: str = "Thresy"
    """The name the coach uses for itself (``COACH_NAME``)."""

    athlete_sex: str | None = None
    """``COACH_ATHLETE_SEX``: ``m`` or ``f``, the default of ``coach analysis effort --sex``
    (Banister's TRIMP weights heart rate differently for women and men). Unset or empty: the
    command's own default, ``m``. The bridge hands it to the agent."""

    sports: Annotated[tuple[str, ...], NoDecode] = ("run",)
    """``COACH_SPORTS``: the sports the coach coaches, a comma list of families of
    :mod:`thresy.sports` (``run,ride,strength``). Unset or empty: ``run``, a running coach as
    before. The bridge hands it to the agent, whose brief reads it."""

    debrief_sports: Annotated[tuple[str, ...], NoDecode] = ()
    """``COACH_DEBRIEF_SPORTS``: the families whose uploads get a debrief from the bridge, a
    comma list like ``COACH_SPORTS``. Unset or empty: the same as ``COACH_SPORTS``. The bridge
    hands it to the agent."""

    cycle_tracking: bool = False
    """``COACH_CYCLE_TRACKING``: opt in to menstrual-cycle and pregnancy data. Off (the
    default): the sync neither fetches nor stores Garmin's cycle and pregnancy feeds, and the
    cycle commands (``coach analysis cycle``, ``coach athlete cycle``) say that tracking is off.
    Cycle and pregnancy data are special-category health data under the GDPR, and the agent
    reads what is stored, so it reaches the model provider. The bridge hands it to the agent."""

    lifestyle_tracking: bool = False
    """``COACH_LIFESTYLE_TRACKING``: opt in to what the athlete logs about intake (alcohol,
    caffeine and other lifestyle entries, food, water, blood glucose). Off (the default): the
    sync neither fetches nor stores those feeds, the lifestyle commands (``coach athlete log``,
    ``coach analysis lifestyle``) say that tracking is off, and the night context of ``coach
    analysis night`` and ``readiness`` leaves the logged entries out. The agent reads what is
    stored, so it reaches the model provider. The bridge hands it to the agent."""

    runner: str = "claude"
    """Coding agent CLI: ``claude``, ``codex``, ``cursor`` or ``fake``. Everything else about
    the runners (``COACH_<NAME>_MODEL_FAST`` etc.) is read by :mod:`thresy.runner.config`."""

    telegram_token: SecretStr | None = None
    telegram_chat_ids: Annotated[tuple[str, ...], NoDecode] = ()
    """Allow-listed chat ids, comma separated in the environment (``123,-456``)."""

    garmin_email: str | None = None
    garmin_password: SecretStr | None = None
    garmin_token_dir: Path = Path("private/garmin")
    """Where the Garmin session tokens are kept (a volume of the sync service only)."""

    legacy_dir: Path | None = None
    """The old bot's export (``COACH_LEGACY_DIR``); used by the importer and parity tests."""

    @model_validator(mode="before")
    @classmethod
    def _host_defaults(cls, data: Any) -> Any:
        """The host's time zone and language where the settings name none."""
        if not isinstance(data, dict):
            return data
        values = dict(data)
        tz = os.environ.get(HOST_TIME_ZONE_ENV, "").strip()
        if tz and not values.get("tz"):
            if not _is_time_zone(tz):
                raise ValueError(f"{HOST_TIME_ZONE_ENV}: unknown time zone {tz!r}")
            values["tz"] = tz
        language = os.environ.get(HOST_LANGUAGE_ENV, "").strip()
        if language and not values.get("language"):
            if not _LANGUAGE_TAG.fullmatch(language):
                raise ValueError(f"{HOST_LANGUAGE_ENV}: {language!r} is no language code like en")
            values["language"] = language
        return values

    @field_validator("database_schema")
    @classmethod
    def _check_schema(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.isidentifier():
            raise ValueError(f"invalid Postgres schema name {value!r}")
        return value

    @field_validator("telegram_chat_ids", mode="before")
    @classmethod
    def _split_chat_ids(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(part.strip() for part in value.split(",") if part.strip())
        if isinstance(value, int):
            return (str(value),)
        return value

    @field_validator("athlete_sex", mode="before")
    @classmethod
    def _check_sex(cls, value: object) -> object:
        if value is None:
            return None
        text = str(value).strip().lower()
        if not text:
            return None
        if text not in ("m", "f"):
            raise ValueError(f"COACH_ATHLETE_SEX must be m or f, not {value!r}")
        return text

    @field_validator("sports", "debrief_sports", mode="before")
    @classmethod
    def _check_sports(cls, value: object, info: ValidationInfo) -> object:
        from thresy.sports import SPORTS

        if value is None:
            return ()
        if isinstance(value, str):
            parts: list[object] = list(value.split(","))
        elif isinstance(value, list | tuple):
            parts = list(value)
        else:
            return value
        families: list[str] = []
        for part in parts:
            name = str(part).strip().lower()
            if not name or name in families:
                continue
            if name not in SPORTS:
                env = f"COACH_{info.field_name.upper()}"
                raise ValueError(
                    f"{env}: unknown sport {str(part).strip()!r}; use families of"
                    f" {', '.join(SPORTS)}"
                )
            families.append(name)
        return tuple(families)

    @model_validator(mode="after")
    def _default_sports(self) -> Settings:
        if not self.sports:
            self.sports = ("run",)
        if not self.debrief_sports:
            self.debrief_sports = self.sports
        return self

    @field_validator("tz")
    @classmethod
    def _check_tz(cls, value: str) -> str:
        if not _is_time_zone(value):
            raise ValueError(f"unknown time zone {value!r}")
        return value

    @property
    def zone(self) -> ZoneInfo:
        """``tz`` as a :class:`zoneinfo.ZoneInfo`."""
        return ZoneInfo(self.tz)

    def require_database_url(self, *, read_only: bool = False, explicit: bool = False) -> str:
        """Return the read/write (or read-only) URL, or raise :class:`ConfigError`.

        Without ``COACH_DATABASE_URL``, libpq's own variables do when they name a server
        (``PGHOST`` or ``PGSERVICE``): the URL is then :data:`LIBPQ_URL`. That holds for the
        read-only URL too, but only while ``COACH_DATABASE_URL`` is unset as well: where a
        deployment configures its roles by URL, a missing read-only URL stays an error, so that
        ``coach sql`` never runs with a stronger role than the one meant for it.

        ``explicit=True`` is for what belongs to a deployment with URLs of its own (the bridge,
        the dashboard, the backup): libpq's variables do not count there.
        """
        url = self.database_url_ro if read_only else self.database_url
        if url:
            return url
        name = "COACH_DATABASE_URL_RO" if read_only else "COACH_DATABASE_URL"
        if explicit or (read_only and self.database_url):
            raise ConfigError(f"{name} is not set (see .env.example)")
        if libpq_names_a_server():
            return LIBPQ_URL
        raise ConfigError(
            f"{name} is not set (see .env.example), and libpq's own variables name no server"
            f" either ({' or '.join(LIBPQ_SERVER_ENV)})"
        )

    def require_agent_database_url(self) -> str:
        """Return the ``coach_agent`` URL, or raise :class:`ConfigError` if unset."""
        if not self.agent_database_url:
            raise ConfigError("COACH_AGENT_DATABASE_URL is not set (see .env.example)")
        return self.agent_database_url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings (cached; call ``get_settings.cache_clear()`` in tests)."""
    return Settings()
