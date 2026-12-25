"""Translate failures before response headers are sent.

Once streaming starts, a handler cannot replace the response with JSON.
"""

import re
from http import HTTPStatus
from json import JSONDecodeError
from typing import get_args, get_origin
from uuid import uuid4

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.middleware import _access_fields
from app.core.exceptions import (
    ApplicationError,
    AuthenticationError,
    ConflictError,
    InvalidOperationError,
    PermissionDeniedError,
    ResourceNotFoundError,
    ServiceUnavailableError,
)

logger = structlog.get_logger(__name__)


class ErrorDetail(BaseModel):
    field: str
    code: str
    message: str


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[ErrorDetail] = Field(default_factory=list)
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorBody


_APPLICATION_STATUS = {
    AuthenticationError: HTTPStatus.UNAUTHORIZED,
    PermissionDeniedError: HTTPStatus.FORBIDDEN,
    ResourceNotFoundError: HTTPStatus.NOT_FOUND,
    ConflictError: HTTPStatus.CONFLICT,
    InvalidOperationError: HTTPStatus.UNPROCESSABLE_ENTITY,
    ServiceUnavailableError: HTTPStatus.SERVICE_UNAVAILABLE,
}
_INTERNAL = ("INTERNAL_SERVER_ERROR", "An unexpected error occurred.")
_MALFORMED = ("MALFORMED_JSON", "Request body contains invalid JSON.")
_HTTP_ERRORS = {
    400: ("BAD_REQUEST", "The request is invalid."),
    401: (AuthenticationError.code, AuthenticationError.message),
    403: (PermissionDeniedError.code, PermissionDeniedError.message),
    404: ("NOT_FOUND", ResourceNotFoundError.message),
    405: ("METHOD_NOT_ALLOWED", "The request method is not allowed."),
    409: (ConflictError.code, ConflictError.message),
    413: ("PAYLOAD_TOO_LARGE", "The request body is too large."),
    415: ("UNSUPPORTED_MEDIA_TYPE", "The media type is not supported."),
    422: ("UNPROCESSABLE_ENTITY", "The request could not be processed."),
    429: ("RATE_LIMIT_EXCEEDED", "Too many requests."),
    500: _INTERNAL,
    503: (ServiceUnavailableError.code, ServiceUnavailableError.message),
}
# Limit response size while logging the full failure count.
_MAX_DETAILS = 20
_VALIDATION_MESSAGES = {
    "missing": "This field is required.",
    "int_parsing": "Value must be an integer.",
    "int_type": "Value must be an integer.",
    "float_parsing": "Value must be a number.",
    "bool_parsing": "Value must be a boolean.",
    "string_type": "Value must be a string.",
    "string_too_short": "Value is too short.",
    "string_too_long": "Value is too long.",
    "greater_than": "Value is below the allowed minimum.",
    "greater_than_equal": "Value is below the allowed minimum.",
    "less_than": "Value exceeds the allowed maximum.",
    "less_than_equal": "Value exceeds the allowed maximum.",
    "uuid_parsing": "Value must be a valid UUID.",
    "enum": "Value is not an allowed choice.",
    "extra_forbidden": "Unexpected field.",
    "json_invalid": "Value must contain valid JSON.",
    "invalid": "Invalid value.",
}


def _request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", value):
        return value
    request.state.request_id = str(uuid4())
    return request.state.request_id


def _log_failure(
    request: Request,
    request_id: str,
    status: int,
    code: str,
    failure: Exception | None,
    validation_count: int | None,
) -> None:
    lifecycle = request.scope.get("state", {}).get("http_lifecycle")
    timing = {}
    if lifecycle is not None:
        lifecycle["failure_logged"] = True
        timing = _access_fields(request.scope)
        # The outer handler owns pre-start failures; no start has been observed.
        timing.pop("status_code")
        timing.pop("request_id")
        timing.pop("method")
        timing.pop("route")
    log = logger.bind(
        error_code=code,
        status_code=int(status),
        request_id=request_id,
        method=request.method,
        route=getattr(request.scope.get("route"), "path", "unmatched"),
        **timing,
    )
    if failure is not None:
        log.error("http.unhandled_exception", exc_info=failure)
    elif validation_count is not None:
        log.info("http.validation_failed", validation_count=validation_count)
    elif status == 503:
        log.error("http.service_unavailable")
    elif status >= 500:
        log.error("http.request_rejected")
    elif status == 429:
        log.warning("http.request_rejected")
    elif status == 404:
        log.debug("http.request_rejected")
    else:
        log.info("http.request_rejected")


def _response(
    request: Request,
    status: int,
    code: str,
    message: str,
    *,
    details: list[ErrorDetail] | None = None,
    headers: dict[str, str] | None = None,
    failure: Exception | None = None,
    validation_count: int | None = None,
) -> Response:
    """Correlate one application log with the outgoing error response."""
    request_id = _request_id(request)
    _log_failure(request, request_id, status, code, failure, validation_count)
    outgoing = {**(headers or {}), "X-Request-ID": request_id}
    if status == 401:
        outgoing.setdefault("www-authenticate", "Bearer")
    if status < 200 or status in (204, 205, 304):
        return Response(status_code=status, headers=outgoing)
    body = ErrorBody(
        code=code, message=message, details=details or [], request_id=request_id
    )
    response = JSONResponse(
        ErrorResponse(error=body).model_dump(mode="json"),
        status_code=status,
        headers=outgoing,
    )
    if request.method == "HEAD":
        response.body = b""
    return response


async def _unexpected(request: Request, exc: Exception) -> Response:
    lifecycle = request.scope.get("state", {}).get("http_lifecycle")
    if lifecycle is not None:
        if lifecycle.get("outcome") == "disconnected":
            # No replacement response can be delivered on a failed transport.
            raise exc
        if lifecycle["response_started"]:
            # The middleware logged the actual status. ServerErrorMiddleware
            # discards this return value after startup and re-raises the error.
            return Response(status_code=lifecycle["status_code"])
    return _response(request, HTTPStatus.INTERNAL_SERVER_ERROR, *_INTERNAL, failure=exc)


async def _application(request: Request, exc: ApplicationError) -> Response:
    for parent in type(exc).__mro__:
        if parent in _APPLICATION_STATUS:
            return _response(
                request, _APPLICATION_STATUS[parent], exc.code, exc.message
            )
    return await _unexpected(request, exc)


async def _http(request: Request, exc: StarletteHTTPException) -> Response:
    headers = {
        name.lower(): value
        for name, value in (exc.headers or {}).items()
        if name.lower() in {"www-authenticate", "allow", "retry-after"}
        and isinstance(value, str)
        and value.strip()
        and value.isascii()
        and value.isprintable()
    }
    public = _HTTP_ERRORS.get(exc.status_code, ("HTTP_ERROR", "The request failed."))
    return _response(request, exc.status_code, *public, headers=headers)


def _field_path(loc: tuple, params: dict) -> str:
    """Follow declared fields and list indices only. Stop at dynamic keys."""
    if not loc or loc[0] not in params:
        return "request"
    source, *parts = loc
    path = [source]
    fields = params[source]
    if (
        len(fields) == 1
        and not getattr(fields[0].field_info, "embed", False)
        and (
            source == "body" or hasattr(fields[0].field_info.annotation, "model_fields")
        )
    ):
        annotation = fields[0].field_info.annotation
    elif parts:
        field = next((f for f in fields if f.alias == parts[0]), None)
        if field is None:
            return source
        path.append(field.alias)
        parts.pop(0)
        annotation = field.field_info.annotation
    else:
        return source

    for part in parts:
        if get_origin(annotation) is list and type(part) is int and 0 <= part < 10**9:
            path.append(str(part))
            annotation = next(iter(get_args(annotation)), None)
        elif (
            isinstance(part, str)
            and isinstance(annotation, type)
            and issubclass(annotation, BaseModel)
        ):
            field_info = next(
                (
                    f
                    for name, f in annotation.model_fields.items()
                    if part in (name, f.alias, f.validation_alias)
                ),
                None,
            )
            if field_info is None:
                break
            path.append(part)
            annotation = field_info.annotation
        else:
            break
    return ".".join(path)


async def _validation(request: Request, exc: RequestValidationError) -> Response:
    errors = exc.errors()
    # FastAPI reports a syntax offset for a malformed document. A nested
    # JSON field can also fail validation in an otherwise valid document.
    if isinstance(exc.__cause__, JSONDecodeError) and any(
        error["type"] == "json_invalid" for error in errors
    ):
        return _response(
            request, HTTPStatus.BAD_REQUEST, *_MALFORMED, validation_count=len(errors)
        )

    dependant = getattr(request.scope.get("route"), "dependant", None)
    params = {
        source: getattr(dependant, f"{source}_params", [])
        for source in ("body", "query", "path", "header")
    }
    details = []
    for error in errors[:_MAX_DETAILS]:
        code = error["type"] if error["type"] in _VALIDATION_MESSAGES else "invalid"
        loc = tuple(error["loc"])
        if code == "extra_forbidden":
            loc = loc[:-1]
        details.append(
            ErrorDetail(
                field=_field_path(loc, params),
                code=code,
                message=_VALIDATION_MESSAGES[code],
            )
        )
    return _response(
        request,
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "REQUEST_VALIDATION_ERROR",
        "Request validation failed.",
        details=details,
        validation_count=len(errors),
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register HTTP translations before the application starts serving requests."""
    app.add_exception_handler(ApplicationError, _application)
    app.add_exception_handler(RequestValidationError, _validation)
    app.add_exception_handler(StarletteHTTPException, _http)
    app.add_exception_handler(Exception, _unexpected)
