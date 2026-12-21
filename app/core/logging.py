"""Synchronous structured logging. Keep secrets out of free-text messages."""

import logging
import math
import sys
import traceback
from functools import partial
from types import TracebackType
from typing import cast
from uuid import UUID

import structlog
from structlog.stdlib import ProcessorFormatter
from structlog.typing import EventDict, WrappedLogger

from app.core.config import AppSettings, Environment

_SENSITIVE = frozenset(
    [
        "password",
        "password_hash",
        "new_password",
        "old_password",
        "secret",
        "secret_key",
        "jwt_secret",
        "jwt_secret_key",
        "token",
        "access_token",
        "refresh_token",
        "authorization",
        "cookie",
        "set_cookie",
        "api_key",
        "database_url",
        "redis_url",
        "webhook_secret",
        "payment_webhook_secret",
        "x_signature",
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
)
_REDACTED = "[REDACTED]"
_HANDLER_NAME = "tomato_live.stdout"


def _safe_value(
    value: object, depth: int = 0, ancestors: frozenset[int] = frozenset()
) -> object:
    """Copy plain data without invoking arbitrary repr or serialization hooks."""
    if depth >= 16 or id(value) in ancestors:
        return "[TRUNCATED]"
    if value is None or type(value) in (str, bool):
        return value
    if type(value) is int and value.bit_length() <= 4096:
        return value
    if type(value) is float:
        return value if math.isfinite(value) else None
    if type(value) is UUID:
        return str(value)
    path = ancestors | {id(value)}
    if type(value) is dict:
        return {
            key: _REDACTED
            if key.casefold().replace("-", "_") in _SENSITIVE
            else _safe_value(item, depth + 1, path)
            for key, item in value.items()
            if type(key) is str
        }
    if type(value) in (tuple, list):
        return [_safe_value(item, depth + 1, path) for item in value]
    return _REDACTED


def _exception_details(info: object) -> dict | None:
    """Walk frames directly so neither exception text nor source lines are read."""
    if info is True:
        info = sys.exc_info()
    if isinstance(info, BaseException):
        info = (type(info), info, info.__traceback__)
    if (
        not isinstance(info, tuple)
        or len(info) != 3
        or not isinstance(info[1], BaseException)
    ):
        return None
    name = type(info[1]).__name__
    frames = []
    if isinstance(info[2], TracebackType):
        for frame, line in traceback.walk_tb(info[2]):
            code = frame.f_code
            frames.append(
                {"file": code.co_filename, "line": line, "function": code.co_name}
            )
    return {"type": name, "frames": frames}


def _redact(_: WrappedLogger, __: str, event: EventDict) -> EventDict:
    """Remove unsafe data before native records reach any standard handler."""
    details = _exception_details(event.pop("exc_info", None))
    for key in ("exception", "stack", "stack_info", "message", "asctime"):
        event.pop(key, None)
    if details:
        event["exception"] = details
    return cast(EventDict, _safe_value(event))


def _wrap(logger: WrappedLogger, method: str, event: EventDict) -> tuple[tuple, dict]:
    args, kwargs = ProcessorFormatter.wrap_for_formatter(logger, method, event)
    # Logger.exception would otherwise reattach the original traceback.
    if method == "exception":
        return args, {**kwargs, "exc_info": False}
    return args, kwargs


def _enrich(
    _: WrappedLogger, __: str, event: EventDict, *, settings: AppSettings
) -> EventDict:
    event.update(service=settings.name, environment=settings.environment.value)
    if settings.environment is Environment.DEVELOPMENT and "exception" in event:
        details = event["exception"]
        lines = [
            f'  File "{f["file"]}", line {f["line"]}, in {f["function"]}'
            for f in details["frames"]
        ]
        event["exception"] = "\n".join(
            ["Traceback (most recent call last):", *lines, details["type"]]
        )
    return event


def configure_logging(settings: AppSettings) -> None:
    """Install or update the application's stdout handler at process startup."""
    renderer = (
        structlog.dev.ConsoleRenderer(colors=sys.stdout.isatty())
        if settings.environment is Environment.DEVELOPMENT
        else structlog.processors.JSONRenderer(allow_nan=False)
    )
    shared = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _redact,
    ]
    formatter = ProcessorFormatter(
        foreign_pre_chain=[structlog.stdlib.ExtraAdder(), *shared],
        processors=[
            ProcessorFormatter.remove_processors_meta,
            partial(_enrich, settings=settings),
            renderer,
        ],
    )
    root = logging.getLogger()
    handler = next(
        (
            h
            for h in root.handlers
            if isinstance(h, logging.StreamHandler) and h.name == _HANDLER_NAME
        ),
        None,
    )
    if handler is None:
        handler = logging.StreamHandler(sys.stdout)
        handler.set_name(_HANDLER_NAME)
    else:
        handler.setStream(sys.stdout)
    handler.setLevel(settings.log_level)
    handler.setFormatter(formatter)
    root.addHandler(handler)
    # Leave explicitly configured library levels and handlers untouched.
    root.setLevel(settings.log_level)

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.PositionalArgumentsFormatter(),
            *shared,
            _wrap,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )
