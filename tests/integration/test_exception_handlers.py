"""Exercise error translation through FastAPI's ASGI stack."""

import asyncio
import json
import logging
from io import StringIO
from typing import Annotated
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
import structlog
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_core import PydanticCustomError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import exception_handlers
from app.core.config import AppSettings, Environment
from app.core.exceptions import (
    ApplicationError,
    AuthenticationError,
    ConflictError,
    InvalidOperationError,
    PermissionDeniedError,
    ResourceNotFoundError,
    ServiceUnavailableError,
)
from app.core.logging import configure_logging

pytestmark = pytest.mark.asyncio
SECRET = "synthetic-private-value"


class ExpiredError(ConflictError):
    code = "OFFER_EXPIRED"
    message = "The rider offer has expired."


class LateError(ExpiredError):
    code = "TOO_LATE"


class MixedError(ExpiredError, InvalidOperationError):
    code = "MIXED_CONFLICT"


class UnknownError(ApplicationError):
    code = "PRIVATE"
    message = SECRET


class Item(BaseModel):
    quantity: int = Field(gt=0)


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[Item]
    labels: dict[str, int] = Field(default_factory=dict)
    name: str = "example"

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        if value == SECRET:
            raise PydanticCustomError("private_code", SECRET)
        return value


ERRORS = {
    "auth": AuthenticationError,
    "denied": PermissionDeniedError,
    "missing": ResourceNotFoundError,
    "conflict": ConflictError,
    "invalid": InvalidOperationError,
    "unavailable": ServiceUnavailableError,
    "base": ApplicationError,
    "unknown": UnknownError,
    "expired": ExpiredError,
    "late": LateError,
    "mixed": MixedError,
}


@pytest.fixture
def app():
    api = FastAPI(debug=False)
    exception_handlers.register_exception_handlers(api)
    registered = api.exception_handlers.copy()
    exception_handlers.register_exception_handlers(api)
    assert api.exception_handlers == registered

    @api.get("/errors/{kind}")
    async def errors(kind: str, request: Request):
        if kind == "conflict":
            request.state.request_id = "existing-123"
        if kind == "invalid":
            request.state.request_id = "bad\r\nheader"
        raise ERRORS[kind]()

    @api.post("/orders")
    async def orders(payload: Payload):
        return {"count": len(payload.items)}

    @api.get("/inputs/{item_id}")
    async def inputs(item_id: UUID, limit: int, x_count: Annotated[int, Header()]):
        return limit

    @api.api_route("/http/{status}", methods=["GET", "HEAD"])
    async def http_error(status: int):
        headers = {"X-Private": SECRET, "X-Request-ID": SECRET}
        if status == 401:
            headers["WwW-AuThEnTiCaTe"] = 'Bearer realm="test"'
        if status == 429:
            headers["RETRY-after"] = "60"
        if status == 403:
            raise StarletteHTTPException(status, detail=SECRET, headers=headers)
        raise HTTPException(status, detail={"private": SECRET}, headers=headers)

    @api.get("/challenge")
    async def challenge():
        raise HTTPException(401, detail=SECRET)

    @api.get("/failure/{kind}", response_model=Item)
    async def failure(kind: str):
        if kind == "response":
            return {"quantity": SECRET}
        if kind == "internal":
            return Item.model_validate({"quantity": SECRET})
        if kind == "database":
            raise ConnectionError(f"SELECT * FROM private WHERE token={SECRET}")
        raise RuntimeError(f"/srv/private.py {SECRET}") from ValueError(SECRET)

    return api


@pytest_asyncio.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as session:
        yield session


@pytest.fixture(autouse=True)
def log_output(monkeypatch):
    root = logging.getLogger()
    handlers = root.handlers.copy()
    level = root.level
    logger_class = logging.getLoggerClass()
    config = structlog.get_config()
    configured = structlog.is_configured()
    httpx_logger = logging.getLogger("httpx")
    previous_level = httpx_logger.level
    httpx_logger.setLevel(logging.WARNING)
    try:
        output = StringIO()
        with monkeypatch.context() as patch:
            patch.setattr("sys.stdout", output)
            configure_logging(
                AppSettings(environment=Environment.TESTING, log_level="DEBUG")
            )
        yield output
    finally:
        for handler in root.handlers.copy():
            if handler not in handlers and handler.name == "tomato_live.stdout":
                root.removeHandler(handler)
                handler.close()
        root.setLevel(level)
        logging.setLoggerClass(logger_class)
        httpx_logger.setLevel(previous_level)
        if configured:
            structlog.configure(**config)
        else:
            structlog.reset_defaults()


def envelope(response, status, code):
    assert response.status_code == status
    assert SECRET not in response.text
    assert set(response.json()) == {"error"}
    error = response.json()["error"]
    assert set(error) == {"code", "message", "details", "request_id"}
    assert error["code"] == code
    assert error["message"]
    assert error["request_id"] == response.headers["x-request-id"]
    if error["request_id"] != "existing-123":
        assert UUID(error["request_id"]).version == 4
    if code != "REQUEST_VALIDATION_ERROR":
        assert error["details"] == []
    for detail in error["details"]:
        assert set(detail) == {"field", "code", "message"}
    return error


def application_log(log_output, error, status):
    lines = [json.loads(line) for line in log_output.getvalue().splitlines()]
    (event,) = [line for line in lines if line["logger"] == exception_handlers.__name__]
    assert SECRET not in str(event)
    assert event["error_code"] == error["code"]
    assert event["request_id"] == error["request_id"]
    assert event["status_code"] == status
    return event


@pytest.mark.parametrize(
    "kind,status",
    [
        ("auth", 401),
        ("denied", 403),
        ("missing", 404),
        ("conflict", 409),
        ("invalid", 422),
        ("unavailable", 503),
        ("expired", 409),
        ("late", 409),
        ("mixed", 409),
    ],
)
async def test_application_error(client, log_output, kind, status):
    response = await client.get(f"/errors/{kind}", headers={"X-Request-ID": SECRET})
    error = envelope(response, status, ERRORS[kind].code)
    assert error["message"] == ERRORS[kind].message
    if status == 401:
        assert response.headers["www-authenticate"] == "Bearer"
    if kind == "conflict":
        assert error["request_id"] == "existing-123"
    event = application_log(log_output, error, status)
    assert event["route"] == "/errors/{kind}"
    assert event["method"] == "GET"
    assert event["level"] == {404: "debug", 503: "error"}.get(status, "info")


@pytest.mark.parametrize(
    "path,exception_type",
    [
        ("errors/base", "ApplicationError"),
        ("errors/unknown", "UnknownError"),
        ("failure/runtime", "RuntimeError"),
        ("failure/database", "ConnectionError"),
        ("failure/response", "ResponseValidationError"),
        ("failure/internal", "ValidationError"),
    ],
)
async def test_server_failure(client, log_output, path, exception_type):
    response = await client.get(
        f"/{path}?private={SECRET}", headers={"Authorization": SECRET}
    )
    error = envelope(response, 500, "INTERNAL_SERVER_ERROR")
    assert error["message"] == "An unexpected error occurred."
    assert "Traceback" not in response.text and ".py" not in response.text
    event = application_log(log_output, error, 500)
    assert event["event"] == "http.unhandled_exception"
    assert event["exception"]["type"] == exception_type
    assert event["exception"]["frames"]
    assert "SELECT" not in str(event)
    assert "private=" not in str(event)


@pytest.mark.parametrize(
    "payload,field,code",
    [
        ({}, "body.items", "missing"),
        ({"items": [{}]}, "body.items.0.quantity", "missing"),
        ({"items": [{"quantity": SECRET}]}, "body.items.0.quantity", "int_parsing"),
        ({"items": [{"quantity": 0}]}, "body.items.0.quantity", "greater_than"),
        ({"items": [SECRET]}, "body.items.0", "invalid"),
        ({"items": [], "name": SECRET}, "body.name", "invalid"),
        ({"items": [], SECRET: 123}, "body", "extra_forbidden"),
        ({"items": [], "labels": {SECRET: SECRET}}, "body.labels", "int_parsing"),
    ],
)
async def test_validation(client, log_output, payload, field, code):
    response = await client.post("/orders", json=payload)
    error = envelope(response, 422, "REQUEST_VALIDATION_ERROR")
    assert error["message"] == "Request validation failed."
    (detail,) = error["details"]
    assert detail["field"] == field
    assert detail["code"] == code
    if code == "invalid":
        assert detail["message"] == "Invalid value."
    event = application_log(log_output, error, 422)
    assert event["event"] == "http.validation_failed"
    assert event["validation_count"] == 1
    assert "private_code" not in str(event)


async def test_parameter_locations(client, log_output):
    response = await client.get(
        f"/inputs/{SECRET}?limit={SECRET}", headers={"X-Count": SECRET}
    )
    error = envelope(response, 422, "REQUEST_VALIDATION_ERROR")
    assert {d["field"]: d["code"] for d in error["details"]} == {
        "query.limit": "int_parsing",
        "path.item_id": "uuid_parsing",
        "header.x-count": "int_parsing",
    }
    event = application_log(log_output, error, 422)
    assert event["route"] == "/inputs/{item_id}"
    assert event["validation_count"] == 3


async def test_malformed_json(client, log_output):
    response = await client.post(
        "/orders",
        content='{"items":' + SECRET,
        headers={"content-type": "application/json"},
    )
    error = envelope(response, 400, "MALFORMED_JSON")
    assert error["message"] == "Request body contains invalid JSON."
    application_log(log_output, error, 400)


async def test_detail_limit(client, log_output):
    response = await client.post("/orders", json={"items": [{}] * 30})
    error = envelope(response, 422, "REQUEST_VALIDATION_ERROR")
    assert len(error["details"]) == 20
    assert application_log(log_output, error, 422)["validation_count"] == 30


@pytest.mark.parametrize(
    "status,code",
    [
        (400, "BAD_REQUEST"),
        (401, "AUTHENTICATION_ERROR"),
        (403, "PERMISSION_DENIED"),
        (404, "NOT_FOUND"),
        (405, "METHOD_NOT_ALLOWED"),
        (409, "CONFLICT"),
        (413, "PAYLOAD_TOO_LARGE"),
        (415, "UNSUPPORTED_MEDIA_TYPE"),
        (422, "UNPROCESSABLE_ENTITY"),
        (429, "RATE_LIMIT_EXCEEDED"),
        (500, "INTERNAL_SERVER_ERROR"),
        (503, "SERVICE_UNAVAILABLE"),
        (418, "HTTP_ERROR"),
    ],
)
async def test_http_errors(client, status, code):
    response = await client.get(f"/http/{status}")
    envelope(response, status, code)
    assert "x-private" not in response.headers
    if status == 401:
        assert response.headers["www-authenticate"] == 'Bearer realm="test"'
    if status == 429:
        assert response.headers["retry-after"] == "60"


async def test_routing(client, log_output):
    error = envelope(await client.get(f"/{SECRET}"), 404, "NOT_FOUND")
    assert application_log(log_output, error, 404)["route"] == "unmatched"
    response = await client.get("/orders")
    envelope(response, 405, "METHOD_NOT_ALLOWED")
    assert "POST" in response.headers["allow"]


@pytest.mark.parametrize(
    "method,status", [("HEAD", 400), ("GET", 204), ("GET", 205), ("GET", 304)]
)
async def test_bodyless(client, method, status):
    response = await client.request(method, f"/http/{status}")
    assert response.status_code == status
    assert not response.content
    assert UUID(response.headers["x-request-id"]).version == 4


async def test_concurrent_ids(client):
    responses = await asyncio.gather(*(client.get("/errors/auth") for _ in range(8)))
    assert (
        len({envelope(r, 401, "AUTHENTICATION_ERROR")["request_id"] for r in responses})
        == 8
    )


async def test_success(client, log_output):
    response = await client.post("/orders", json={"items": []})
    assert response.status_code == 200
    assert response.json() == {"count": 0}
    assert "x-request-id" not in response.headers
    assert "http.request_rejected" not in log_output.getvalue()


async def test_default_challenge(client):
    response = await client.get("/challenge")
    envelope(response, 401, "AUTHENTICATION_ERROR")
    assert response.headers["www-authenticate"] == "Bearer"
