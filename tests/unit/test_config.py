"""Configuration validation and source precedence with synthetic inputs."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

# The pytest entry point does not add this uninstalled project to sys.path.
with pytest.MonkeyPatch.context() as imports:
    imports.syspath_prepend(Path(__file__).resolve().parents[2])
    from app.core.config import (
        AppSettings,
        DatabaseSettings,
        Environment,
        Settings,
        get_settings,
    )

SECRET = "synthetic-password"
URL = f"postgresql+psycopg://tester:{SECRET}@localhost:5432/test_db"


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for key in tuple(os.environ):
        if key.upper().split("__", 1)[0] in {"APP", "DATABASE"}:
            monkeypatch.delenv(key)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_defaults():
    settings = Settings(_env_file=None, database={"url": URL})
    assert settings.app.name == "Tomato Live"
    assert settings.app.environment is Environment.DEVELOPMENT
    assert settings.app.debug is False
    assert settings.app.log_level == "INFO"
    assert settings.database.pool_size == 5
    assert settings.database.max_overflow == 5
    assert settings.database.pool_timeout == 30


@pytest.mark.parametrize(
    "environment", ["development", "testing", "staging", "production"]
)
def test_environment(environment):
    assert AppSettings(environment=environment).environment is Environment(environment)


@pytest.mark.parametrize(
    "value, expected", [("true", True), ("false", False), ("1", True), ("0", False)]
)
def test_debug(value, expected):
    assert AppSettings(debug=value).debug is expected


@pytest.mark.parametrize("level", ["debug", "info", "warning", "error", "critical"])
def test_log_level(level):
    assert AppSettings(log_level=f" {level} ").log_level == level.upper()


@pytest.mark.parametrize(
    "fields",
    [
        {"name": ""},
        {"name": "  \t"},
        {"environment": "preview"},
        {"log_level": "trace"},
        {"debug": "sometimes"},
        {"environment": "production", "debug": True},
    ],
)
def test_invalid_app_settings(fields):
    with pytest.raises(ValidationError):
        AppSettings(**fields)


@pytest.mark.parametrize(
    "url",
    [URL, "postgresql+psycopg://localhost/db", "postgresql+psycopg://[::1]:65535/db"],
)
def test_database_url(url):
    database = DatabaseSettings(url=url, max_overflow=0)
    assert isinstance(database.url, SecretStr)
    assert database.url.get_secret_value() == url
    assert database.max_overflow == 0


@pytest.mark.parametrize(
    "fields, location", [({}, ("database",)), ({"database": {}}, ("database", "url"))]
)
def test_required_database(fields, location):
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, **fields)
    assert error.value.errors(include_input=False)[0]["loc"] == location


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        f"invalid-{SECRET}",
        URL.replace("+psycopg", ""),
        URL.replace("psycopg", "asyncpg"),
        URL.replace("localhost", ""),
        URL.replace("test_db", ""),
        URL.replace("localhost", "bad host"),
        URL.replace("localhost", "[bad"),
        URL.replace("test_db", "%20"),
        *[
            URL.replace("5432", port)
            for port in ("", "-1", "0", "65536", "abc", "5_432")
        ],
    ],
)
def test_invalid_url_is_redacted(url):
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, database={"url": url})
    assert error.value.errors(include_input=False)[0]["loc"] == ("database", "url")
    assert SECRET not in str(error.value)
    if url.strip():
        assert url not in str(error.value)


@pytest.mark.parametrize(
    "field, value",
    [
        ("pool_size", 0),
        ("pool_size", -1),
        ("max_overflow", -1),
        ("pool_timeout", 0),
        ("pool_timeout", -1),
    ],
)
def test_pool_limits(field, value):
    with pytest.raises(ValidationError) as error:
        DatabaseSettings(url=URL, **{field: value})
    assert error.value.errors(include_input=False)[0]["loc"] == (field,)


def test_nested_environment(monkeypatch):
    monkeypatch.setenv("APP__NAME", "  Test App  ")
    monkeypatch.setenv("DATABASE__URL", URL)
    monkeypatch.setenv("DATABASE__POOL_SIZE", "9")
    settings = Settings(_env_file=None)
    assert settings.app.name == "Test App"
    assert settings.app.environment is Environment.DEVELOPMENT
    assert settings.database.url.get_secret_value() == URL
    assert settings.database.pool_size == 9
    assert settings.database.pool_timeout == 30


def test_source_precedence(tmp_path: Path, monkeypatch):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        f"APP__NAME=File\nAPP__DEBUG=true\nDATABASE__URL={URL}\nDATABASE__POOL_SIZE=2\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("app__name", "Environment")
    monkeypatch.setenv("DATABASE__POOL_SIZE", "8")
    settings = Settings(_env_file=dotenv)
    assert settings.app.name == "Environment"
    assert settings.app.debug is True
    assert settings.database.pool_size == 8
    assert settings.database.url.get_secret_value() == URL
    assert Settings(_env_file=dotenv, app={"name": "Explicit"}).app.name == "Explicit"


@pytest.mark.parametrize("group", ["APP", "DATABASE"])
def test_unknown_nested_key(tmp_path: Path, group):
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"DATABASE__URL={URL}\n{group}__TYPO=value\n", encoding="utf-8")
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=dotenv)
    assert error.value.errors(include_input=False)[0]["type"] == "extra_forbidden"
    assert SECRET not in str(error.value)


@pytest.mark.parametrize(
    "group, field", [(None, "app"), ("app", "debug"), ("database", "pool_size")]
)
def test_frozen(group, field):
    settings = Settings(_env_file=None, database={"url": URL})
    model = getattr(settings, group) if group else settings
    with pytest.raises(ValidationError) as error:
        setattr(model, field, getattr(model, field))
    assert error.value.errors(include_input=False)[0]["type"] == "frozen_instance"


def test_secret_masking():
    settings = Settings(_env_file=None, database={"url": URL})
    for obj in (settings, settings.database, settings.database.url):
        assert SECRET not in str(obj)
        assert SECRET not in repr(obj)
    assert SECRET not in settings.model_dump_json()


def test_settings_cache(monkeypatch):
    monkeypatch.setenv("DATABASE__URL", URL)
    first = get_settings()
    monkeypatch.setenv("APP__NAME", "Changed")
    assert get_settings() is first
    assert first.app.name == "Tomato Live"
    get_settings.cache_clear()
    second = get_settings()
    assert second is not first
    assert second.app.name == "Changed"
