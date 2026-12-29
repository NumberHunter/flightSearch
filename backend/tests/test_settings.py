"""Settings: environment variables, the .env file and the defaults."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from flightsearch.cache import DEFAULT_REDIS_URL
from flightsearch.providers.wizzair.provider import DEFAULT_API_VERSION
from flightsearch.settings import ENV_FILE, Settings


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WIZZAIR_API_VERSION", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("CITY_DATABASE", raising=False)
    monkeypatch.delenv("LOG_FORMAT", raising=False)


@pytest.fixture
def env_file(tmp_path: Path) -> Path:
    path = tmp_path / ".env"
    path.write_text("WIZZAIR_API_VERSION=30.1.0\nSOMETHING_ELSE=1\n", encoding="utf-8")
    return path


def test_defaults_come_from_the_code() -> None:
    settings = Settings(_env_file=None)

    assert settings.wizzair_api_version == DEFAULT_API_VERSION
    assert settings.redis_url == DEFAULT_REDIS_URL
    assert settings.city_database is None
    assert settings.log_format == "text"


def test_environment_variables_override_the_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WIZZAIR_API_VERSION", "31.0.2")
    monkeypatch.setenv("REDIS_URL", "redis://cache:6379/1")

    settings = Settings(_env_file=None)

    assert settings.wizzair_api_version == "31.0.2"
    assert settings.redis_url == "redis://cache:6379/1"


def test_reads_the_env_file_and_ignores_other_variables(env_file: Path) -> None:
    assert Settings(_env_file=env_file).wizzair_api_version == "30.1.0"


def test_an_environment_variable_wins_over_the_env_file(
    env_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WIZZAIR_API_VERSION", "31.0.2")

    assert Settings(_env_file=env_file).wizzair_api_version == "31.0.2"


def test_an_empty_variable_uses_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WIZZAIR_API_VERSION", "")

    assert Settings(_env_file=None).wizzair_api_version == DEFAULT_API_VERSION


@pytest.mark.parametrize("value", ["https://be.wizzair.com/29.33.0/Api", "29", "latest", "29.33."])
def test_rejects_anything_but_a_version_number(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WIZZAIR_API_VERSION", value)

    with pytest.raises(ValidationError, match="wizzair_api_version"):
        Settings(_env_file=None)


def test_the_env_file_sits_next_to_pyproject() -> None:
    assert (ENV_FILE.parent / "pyproject.toml").is_file()
