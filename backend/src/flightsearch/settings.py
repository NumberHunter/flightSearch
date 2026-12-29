"""Settings that change without a code change, read from the environment.

Each field is an environment variable of the same name (`WIZZAIR_API_VERSION`,
`REDIS_URL`), which can also be set in `backend/.env`; copy `.env.example` to start.
A real environment variable wins over the file, and an unset or empty one uses the
default from the code.

Only the code that starts the app reads these and passes the values on, e.g.
`WizzAirProvider(api_version=settings.wizzair_api_version)`. Providers and the cache
never read the environment themselves, so tests don't depend on it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from flightsearch.cache import DEFAULT_REDIS_URL
from flightsearch.logs import LogFormat
from flightsearch.providers.wizzair.provider import DEFAULT_API_VERSION

# An absolute path, so the file is found whichever folder a command runs from.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """Read once at startup: a running process doesn't notice later changes."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",  # .env may hold variables for other tools
        frozen=True,
    )

    # Only the number, so pasting the whole apiUrl fails at startup, not as a 404 later.
    wizzair_api_version: Annotated[str, Field(pattern=r"^\d+(\.\d+)+$")] = DEFAULT_API_VERSION
    redis_url: str = DEFAULT_REDIS_URL
    # Made by scripts/download_cities.py. Optional; the Dockerfile sets it.
    city_database: Path | None = None
    # How `flightsearch serve` logs. The Dockerfile sets json.
    log_format: LogFormat = "text"
