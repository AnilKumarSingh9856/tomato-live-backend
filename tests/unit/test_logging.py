"""Exercise the actual stdout handler and restore process-wide logging state."""

import asyncio
import importlib
import json
import logging
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest
import structlog
from pydantic import SecretStr
from structlog.contextvars import bind_contextvars, bound_contextvars, clear_contextvars

from app.core import logging as log_module
from app.core.config import AppSettings, Environment

LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
NAME = "app.modules.orders"


@pytest.fixture(autouse=True)
def isolate_logging():
    root = logging.getLogger()
    handlers = root.handlers.copy()
    level = root.level
    logger_class = logging.getLoggerClass()
    config = structlog.get_config()
    configured = structlog.is_configured()
    clear_contextvars()
    yield
    clear_contextvars()
    for handler in root.handlers.copy():
        if handler not in handlers and handler.name == "tomato_live.stdout":
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)
    logging.setLoggerClass(logger_class)
    if configured:
        structlog.configure(**config)
    else:
        structlog.reset_defaults()


def configure(environment=Environment.TESTING, level="INFO"):
    log_module.configure_logging(
        AppSettings(name="Test Service", environment=environment, log_level=level)
    )


def read_event(capsys):
    output = capsys.readouterr()
    assert not output.err
    assert len(output.out.splitlines()) == 1
    assert "\x1b" not in output.out
    return json.loads(output.out)


def test_import_has_no_side_effects():
    root = logging.getLogger()
    before = (
        root.level,
        root.handlers.copy(),
        structlog.get_config(),
        structlog.is_configured(),
    )
    importlib.reload(log_module)
    assert (
        root.level,
        root.handlers,
        structlog.get_config(),
        structlog.is_configured(),
    ) == before


def test_reconfigure_preserves_existing_handlers(capsys):
    root = logging.getLogger()
    other = logging.NullHandler()
    other.close = Mock()
    root.addHandler(other)
    try:
        original = root.handlers.copy()
        configure(Environment.DEVELOPMENT, "ERROR")
        logger = structlog.get_logger(NAME).bind(order_id=1)
        logger.info("hidden")
        assert not capsys.readouterr().out
        configure()
        configure()
        logger.info("visible")
        assert read_event(capsys)["event"] == "visible"
        assert root.handlers[:-1] == original
        other.close.assert_not_called()
    finally:
        root.removeHandler(other)


def test_console(capsys):
    configure(Environment.DEVELOPMENT)
    structlog.get_logger(NAME).info("order.created", order_id=12)
    out = capsys.readouterr().out
    assert "order.created" in out and "order_id=12" in out
    assert NAME in out and "development" in out and "Test Service" in out
    assert "\x1b" not in out


@pytest.mark.parametrize(
    "environment", [Environment.TESTING, Environment.STAGING, Environment.PRODUCTION]
)
@pytest.mark.parametrize("native", [True, False])
def test_fields_and_metadata(capsys, environment, native):
    configure(environment)
    fields = {
        "service": "spoof",
        "environment": "spoof",
        "order_id": 3,
        "rider_id": 5,
        "duration_ms": 2.5,
        "retry_count": 0,
    }
    if native:
        structlog.get_logger(NAME).bind(offer_id=8).info("order.created", **fields)
    else:
        logging.getLogger(NAME).info(
            "order.%s", "created", extra={**fields, "offer_id": 8}
        )
    event = read_event(capsys)
    assert datetime.fromisoformat(event.pop("timestamp")).utcoffset() == timedelta(0)
    assert event == {
        **fields,
        "offer_id": 8,
        "level": "info",
        "logger": NAME,
        "event": "order.created",
        "service": "Test Service",
        "environment": environment.value,
    }


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("native", [True, False])
def test_thresholds(capsys, level, native):
    configure(level=level)
    logger = structlog.get_logger(NAME) if native else logging.getLogger(NAME)
    for name in LEVELS:
        getattr(logger, name.lower())("level.check")
    assert [
        json.loads(line)["level"] for line in capsys.readouterr().out.splitlines()
    ] == [name.lower() for name in LEVELS[LEVELS.index(level) :]]


def test_context(capsys):
    configure()
    bind_contextvars(request_id="one")
    logging.getLogger(NAME).info("started")
    assert read_event(capsys)["request_id"] == "one"
    clear_contextvars()
    structlog.get_logger(NAME).info("ended")
    assert "request_id" not in read_event(capsys)


@pytest.mark.asyncio
async def test_concurrent_contexts(capsys):
    configure()
    logger = structlog.get_logger(NAME)

    async def operation(identifier):
        with bound_contextvars(request_id=identifier):
            await asyncio.sleep(0)
            logger.info("task.started", task_id=identifier)
        assert not structlog.contextvars.get_contextvars()

    await asyncio.gather(operation("a"), operation("b"))
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert sorted((e["request_id"], e["task_id"]) for e in events) == [
        ("a", "a"),
        ("b", "b"),
    ]
    assert not structlog.contextvars.get_contextvars()


@pytest.mark.parametrize("native", [True, False])
def test_redaction(capsys, native):
    configure()
    keys = [
        "Password",
        "PASSWORD-HASH",
        "new_password",
        "old_password",
        "secret",
        "secret_key",
        "jwt_secret",
        "JWT-Secret-Key",
        "token",
        "access_token",
        "refresh_token",
        "Authorization",
        "cookie",
        "Set-Cookie",
        "api_key",
        "DATABASE_URL",
        "redis_url",
        "webhook_secret",
        "payment-webhook-secret",
        "X-Signature",
        "signature",
        "raw_body",
        "request_body",
        "response_body",
        "headers",
        "email",
        "phone",
        "phone_number",
        "address",
        "latitude",
        "longitude",
        "lat",
        "lng",
    ]
    private = dict.fromkeys(keys, "sensitive")
    data = {"items": [(private, {"order_id": 42})], "password": "sensitive"}
    bind_contextvars(token="sensitive")
    if native:
        structlog.get_logger(NAME).info("order.updated", **data)
    else:
        logging.getLogger(NAME).info("order.updated", extra=data)
    event = read_event(capsys)
    assert event["password"] == event["token"] == "[REDACTED]"
    assert event["items"] == [[dict.fromkeys(keys, "[REDACTED]"), {"order_id": 42}]]
    assert data == {
        "items": [(dict.fromkeys(keys, "sensitive"), {"order_id": 42})],
        "password": "sensitive",
    }


def test_unsafe_metadata(capsys):
    configure()

    class Unsafe:
        def __repr__(self):
            raise AssertionError("Do not inspect arbitrary objects")

    cycle = []
    cycle.append(cycle)
    deep = {}
    for _ in range(100):
        deep = {"child": deep}
    structlog.get_logger(NAME).info(
        "odd.metadata",
        cycle=cycle,
        deep=deep,
        unknown=Unsafe(),
        value=SecretStr("hidden"),
        number=float("nan"),
        exc_info="invalid",
    )
    event = read_event(capsys)
    assert event["unknown"] == event["value"] == "[REDACTED]"
    assert event["number"] is None
    assert event["cycle"] == ["[TRUNCATED]"]
    assert "[TRUNCATED]" in str(event["deep"])


@pytest.mark.parametrize("native", [True, False])
@pytest.mark.parametrize("method", ["exception", "error"])
def test_safe_exception(capsys, native, method):
    configure(Environment.PRODUCTION)
    logger = structlog.get_logger(NAME) if native else logging.getLogger(NAME)
    local_secret = "private-local"
    try:
        raise ValueError("private-message", local_secret)
    except ValueError:
        if method == "exception":
            logger.exception("order.failed")
        else:
            logger.error("order.failed", exc_info=True)  # noqa: G201 - exercise explicit exc_info
    event = read_event(capsys)
    assert event["level"] == "error"
    assert event["exception"]["type"] == "ValueError"
    frame = event["exception"]["frames"][-1]
    assert set(frame) == {"file", "line", "function"}
    assert frame["function"] == "test_safe_exception"
    assert "private-" not in str(event)
    assert "local_secret" not in str(event)
    assert "Traceback" not in str(event)


def test_console_exception(capsys):
    configure(Environment.DEVELOPMENT)
    try:
        raise RuntimeError("private-message")
    except RuntimeError:
        structlog.get_logger(NAME).exception("order.failed")
    out = capsys.readouterr().out
    assert out.count("Traceback") == 1
    assert "test_console_exception" in out and "RuntimeError" in out
    assert "private-message" not in out


def test_native_record_is_safe_for_other_handlers(caplog, capsys):
    configure(Environment.PRODUCTION)
    try:
        raise RuntimeError("private-message")
    except RuntimeError:
        structlog.get_logger(NAME).exception(
            "order.failed", password="private-password"
        )
    assert read_event(capsys)["password"] == "[REDACTED]"
    assert "order.failed" in caplog.text
    assert "private-" not in caplog.text


def test_multiline_event_is_one_json_record(capsys):
    configure(Environment.PRODUCTION)
    logging.getLogger(NAME).warning("first\nsecond")
    assert read_event(capsys)["event"] == "first\nsecond"
