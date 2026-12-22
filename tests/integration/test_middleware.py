"""Correlation through FastAPI and unbuffered ASGI lifecycle contracts."""

import asyncio
import importlib
import json
import logging
from io import StringIO
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
import structlog
from fastapi import FastAPI, HTTPException, Request
from starlette.background import BackgroundTask
from starlette.responses import JSONResponse, Response, StreamingResponse
from structlog.contextvars import bind_contextvars, clear_contextvars, get_contextvars

from app.api import middleware
from app.api.exception_handlers import register_exception_handlers
from app.api.middleware import RequestContextMiddleware, register_middleware
from app.core.config import AppSettings, Environment
from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    ServiceUnavailableError,
)
from app.core.logging import configure_logging

pytestmark = pytest.mark.asyncio
SECRET = "synthetic-private-payload"


@pytest.fixture(autouse=True)
def logs(monkeypatch):
    root = logging.getLogger()
    handlers, level = root.handlers.copy(), root.level
    config, configured = structlog.get_config(), structlog.is_configured()
    logger_class = logging.getLoggerClass()
    context = get_contextvars()
    clear_contextvars()
    output = StringIO()
    httpx_log = logging.getLogger("httpx")
    httpx_level = httpx_log.level
    httpx_log.setLevel(logging.WARNING)
    try:
        with monkeypatch.context() as patch:
            patch.setattr("sys.stdout", output)
            configure_logging(
                AppSettings(environment=Environment.TESTING, log_level="DEBUG")
            )
        yield lambda: [
            event
            for line in output.getvalue().splitlines()
            if (event := json.loads(line))["logger"].startswith(
                ("app.", "test_middleware")
            )
        ]
    finally:
        clear_contextvars()
        bind_contextvars(**context)
        for handler in root.handlers.copy():
            if handler not in handlers:
                root.removeHandler(handler)
                handler.close()
        root.setLevel(level)
        logging.setLoggerClass(logger_class)
        httpx_log.setLevel(httpx_level)
        if configured:
            structlog.configure(**config)
        else:
            structlog.reset_defaults()


def make_app():
    app = FastAPI()
    register_exception_handlers(app)
    register_middleware(app)
    return app


def client(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    )


def scope(**extra):
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "method": "GET",
        "scheme": "http",
        "path": "/stream",
        "raw_path": b"/stream",
        "query_string": b"",
        "headers": [],
        "server": ("test", 80),
        "client": ("test", 123),
        **extra,
    }


async def receive():
    return {"type": "http.request", "body": b"", "more_body": False}


def events(logs, name):
    return [event for event in logs() if event["event"] == name]


@pytest.mark.parametrize("incoming", [None, "invalid", str(uuid4())])
async def test_ids_response_integrity(incoming, logs):
    app = make_app()

    @app.get("/items/{item_id}")
    async def item(item_id: str, request: Request):
        result = JSONResponse({"id": request.state.request_id, "item": item_id})
        result.raw_headers.extend(
            [(b"X-Request-ID", b"old"), (b"x-request-id", b"duplicate")]
        )
        result.set_cookie("first", "one")
        result.set_cookie("second", "two")
        return result

    async with client(app) as session:
        first = await session.get(
            "/items/example", headers={"X-Request-ID": incoming} if incoming else {}
        )
        second = await session.get("/items/example")
    identifier = first.headers["x-request-id"]
    assert str(UUID(identifier)) == identifier and UUID(identifier).version == 4
    assert identifier != incoming and identifier != second.headers["x-request-id"]
    assert first.headers.get_list("x-request-id") == [identifier]
    assert first.json() == {"id": identifier, "item": "example"}
    assert len(first.headers.get_list("set-cookie")) == 2
    assert int(first.headers["content-length"]) == len(first.content)
    completed = events(logs, "http.request_completed")
    assert len(completed) == 2
    for event in completed:
        assert event["route"] == "/items/{item_id}"
        assert event["level"] == "info" and event["outcome"] == "completed"
        assert 0 <= event["response_start_ms"] <= event["duration_ms"]
        assert not event["is_sse"]
    assert get_contextvars() == {}


@pytest.mark.parametrize("status", [400, 401, 403, 404, 405, 409, 422, 500, 503])
async def test_error_correlation(status, logs):
    app = make_app()

    @app.get("/error")
    async def error_endpoint():
        if status == 500:
            raise RuntimeError(SECRET)
        if status == 409:
            raise ConflictError()
        if status == 503:
            raise ServiceUnavailableError()
        if status == 401:
            raise AuthenticationError()
        raise HTTPException(
            status, SECRET, headers={"Allow": "POST", "Retry-After": "30"}
        )

    async with client(app) as session:
        response = await session.get("/error", headers={"X-Request-ID": SECRET})
    assert response.status_code == status
    assert set(response.json()) == {"error"}
    error = response.json()["error"]
    assert set(error) == {"code", "message", "details", "request_id"}
    assert error["request_id"] == response.headers["x-request-id"]
    assert UUID(error["request_id"]).version == 4
    (event,) = logs()
    assert event["status_code"] == status and event["request_id"] == error["request_id"]
    assert SECRET not in str(logs())
    if status == 401:
        assert response.headers["www-authenticate"] == "Bearer"
    if status == 405:
        assert response.headers["allow"] == "POST"
    if status == 400:
        assert response.headers["retry-after"] == "30"
    assert get_contextvars() == {}


@pytest.mark.parametrize(
    "kind,status",
    [("missing", 404), ("method", 405), ("validation", 422), ("malformed", 400)],
)
async def test_framework_errors(kind, status, logs):
    app = make_app()

    @app.post("/items")
    async def items(payload: dict[str, int]):
        return payload

    async with client(app) as session:
        if kind == "missing":
            response = await session.get(f"/{SECRET}?token={SECRET}")
        elif kind == "method":
            response = await session.get("/items")
        elif kind == "validation":
            response = await session.post("/items", json={"count": SECRET})
        else:
            response = await session.post(
                "/items", content="{", headers={"content-type": "application/json"}
            )
    assert response.status_code == status
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]
    (event,) = logs()
    assert event["request_id"] == response.headers["x-request-id"]
    assert SECRET not in str(event)
    if kind == "missing":
        assert event["route"] == "unmatched"
    if kind == "method":
        assert "POST" in response.headers["allow"]


@pytest.mark.parametrize("failure", [False, True])
async def test_concurrent_context_and_restoration(failure, logs):
    app = make_app()
    ready = asyncio.Event()
    count = 0

    @app.get("/work/{index}")
    async def work(index: int, request: Request):
        nonlocal count
        assert set(get_contextvars()) == {"request_id"}
        bind_contextvars(business=index)
        count += 1
        if count == 8:
            ready.set()
        await ready.wait()
        await asyncio.sleep(0)
        structlog.get_logger(__name__).info("business.work")
        assert get_contextvars() == {
            "business": index,
            "request_id": request.state.request_id,
        }
        if failure:
            raise RuntimeError(SECRET)
        return {"request_id": request.state.request_id}

    bind_contextvars(caller="outer", business="stale", request_id="old")
    outer = get_contextvars()
    async with client(app) as session:

        async def run(index):
            result = await session.get(f"/work/{index}")
            assert get_contextvars() == outer
            return result

        responses = await asyncio.gather(*(run(index) for index in range(8)))
    assert get_contextvars() == outer
    identifiers = {response.headers["x-request-id"] for response in responses}
    assert len(identifiers) == 8
    business = events(logs, "business.work")
    assert {event["business"] for event in business} == set(range(8))
    assert {event["request_id"] for event in business} == identifiers
    assert all("caller" not in event for event in business)


@pytest.mark.parametrize("status", [200, 409, 503])
async def test_location_logging_and_secrets(status, logs):
    app = make_app()

    @app.post("/riders/{rider_id}", name="rider_location_update")
    async def location(rider_id: str, request: Request):
        assert await request.body() == SECRET.encode()
        return Response(status_code=status)

    async with client(app) as session:
        await session.post(
            f"/riders/{SECRET}?token={SECRET}",
            content=SECRET,
            headers={"Authorization": SECRET, "Cookie": SECRET, "X-Signature": SECRET},
        )
    (event,) = logs()
    assert event["level"] == ("debug" if status == 200 else "info")
    assert event["route"] == "/riders/{rider_id}"
    assert event["status_code"] == status
    assert SECRET not in str(event)


@pytest.mark.parametrize("method,status", [("HEAD", 200), ("GET", 204), ("GET", 304)])
async def test_bodyless(method, status):
    app = make_app()

    @app.api_route("/empty", methods=[method])
    async def empty():
        return Response(status_code=status)

    async with client(app) as session:
        response = await session.request(method, "/empty")
    assert response.status_code == status and response.content == b""
    assert UUID(response.headers["x-request-id"]).version == 4


async def test_raw_body_state_and_message_forwarding():
    body = b' { "signed": "untouched" }\r\n\x00\xff'
    incoming = {"type": "http.request", "body": body, "more_body": False}
    request_scope = scope(state={"preserved": "yes"})
    output = []
    chunks = [
        {"type": "http.response.body", "body": b"first", "more_body": True},
        {"type": "http.response.body", "body": b"last"},
    ]

    async def source():
        return incoming

    async def send(message):
        output.append(message)

    async def app(scope, receive, send):
        assert await receive() is incoming
        assert scope["state"]["preserved"] == "yes"
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-length", b"9")],
            }
        )
        await send(chunks[0])
        assert output[-1] is chunks[0]
        await send(chunks[1])

    await RequestContextMiddleware(app)(request_scope, source, send)
    assert output[1:] == chunks
    assert output[2] is chunks[1]
    assert dict(output[0]["headers"])[b"content-length"] == b"9"


@pytest.mark.parametrize("kind", ["lifespan", "websocket"])
async def test_non_http_passthrough(kind):
    original = {"type": kind}

    async def send(message):
        pass

    async def app(scope, incoming, outgoing):
        assert scope is original and incoming is receive and outgoing is send

    await RequestContextMiddleware(app)(original, receive, send)
    assert original == {"type": kind}


@pytest.mark.parametrize(
    "content_type",
    [
        "text/event-stream",
        "text/event-stream; charset=utf-8",
        "application/octet-stream",
    ],
)
@pytest.mark.parametrize("failure", [False, True])
async def test_real_stream_lifecycle(content_type, failure, logs):
    app = make_app()
    output = []

    async def send(message):
        output.append(message)

    @app.get("/stream")
    async def stream():
        async def chunks():
            bind_contextvars(stream_metadata="active")
            yield b"data: first\n\n"
            assert output[-1]["body"] == b"data: first\n\n"
            assert get_contextvars()["request_id"]
            await asyncio.sleep(0)
            if failure:
                raise RuntimeError(SECRET)
            yield b"data: second\n\n"

        return StreamingResponse(chunks(), headers={"Content-Type": content_type})

    request_scope = scope()
    if failure:
        with pytest.raises(RuntimeError, match=SECRET):
            await app(request_scope, receive, send)
    else:
        await app(request_scope, receive, send)
    assert len([m for m in output if m["type"] == "http.response.start"]) == 1
    assert output[0]["status"] == 200
    assert output[1]["body"] == b"data: first\n\n"
    identifier = dict(output[0]["headers"])[b"x-request-id"].decode()
    is_sse = content_type.startswith("text/event-stream")
    assert len(events(logs, "http.stream_started")) == int(is_sse)
    terminal = (
        "http.stream_failed"
        if failure
        else "http.stream_closed"
        if is_sse
        else "http.request_completed"
    )
    (event,) = events(logs, terminal)
    assert len(logs()) == 1 + int(is_sse)
    assert event["request_id"] == identifier and event["status_code"] == 200
    assert event["is_sse"] is is_sse
    assert 0 <= event["response_start_ms"] <= event["duration_ms"]
    if failure:
        assert event["exception"]["type"] == "RuntimeError"
        assert event["outcome"] == "failed"
        assert len(output) == 2
        assert SECRET not in str(logs())
    else:
        assert output[2]["body"] == b"data: second\n\n"
        assert output[-1]["body"] == b"" and not output[-1]["more_body"]
    assert get_contextvars() == {}


@pytest.mark.parametrize(
    "mode", ["disconnect", "cancel", "send_error", "business_oserror"]
)
async def test_interruptions(mode, logs):
    output = []
    request_scope = scope()

    async def source():
        return {"type": "http.disconnect"}

    async def send(message):
        if mode == "send_error" and message["type"] == "http.response.body":
            raise OSError("closed")
        output.append(message)

    async def downstream(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/event-stream")],
            }
        )
        if mode == "disconnect":
            assert await receive() == {"type": "http.disconnect"}
        elif mode == "cancel":
            raise asyncio.CancelledError()
        elif mode == "business_oserror":
            raise OSError(SECRET)
        else:
            await send(
                {"type": "http.response.body", "body": b"chunk", "more_body": True}
            )

    wrapped = RequestContextMiddleware(downstream)
    bind_contextvars(outer="preserved")
    if mode == "disconnect":
        await wrapped(request_scope, source, send)
    else:
        expected = asyncio.CancelledError if mode == "cancel" else OSError
        with pytest.raises(expected):
            await wrapped(request_scope, source, send)
    assert get_contextvars() == {"outer": "preserved"}
    assert len(logs()) == 2
    terminal = logs()[-1]
    assert terminal["event"] == (
        "http.stream_failed" if mode == "business_oserror" else "http.stream_closed"
    )
    assert terminal["outcome"] == {
        "cancel": "cancelled",
        "business_oserror": "failed",
    }.get(mode, "disconnected")


@pytest.mark.parametrize("failure", [False, True])
async def test_background_failure_and_timing(failure, logs, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(middleware, "perf_counter", lambda: clock[0])
    app = make_app()

    async def background():
        clock[0] = 150.0
        if failure:
            raise RuntimeError(SECRET)

    @app.get("/stream")
    async def endpoint():
        return Response(b"done", background=BackgroundTask(background))

    async def send(message):
        clock[0] += 0.01

    if failure:
        with pytest.raises(RuntimeError):
            await app(scope(), receive, send)
    else:
        await app(scope(), receive, send)
    (event,) = logs()
    assert event["event"] == (
        "http.post_response_failed" if failure else "http.request_completed"
    )
    assert event["status_code"] == 200
    assert event["response_start_ms"] == 10.0
    assert event["duration_ms"] == 20.0


async def test_registration_has_no_side_effects(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("registration must not configure infrastructure")

    monkeypatch.setattr("app.core.config.get_settings", forbidden)
    monkeypatch.setattr("app.core.logging.configure_logging", forbidden)
    before = (
        structlog.get_config(),
        logging.getLogger().handlers.copy(),
        logging.getLogger().level,
    )
    importlib.reload(middleware)
    app = FastAPI()
    middleware.register_middleware(app)
    middleware.register_middleware(app)
    assert len(app.user_middleware) == 1
    assert before == (
        structlog.get_config(),
        logging.getLogger().handlers,
        logging.getLogger().level,
    )


async def test_unknown_route_does_not_log_raw_path(logs):
    async def app(scope, receive, send):
        scope["route"] = SimpleNamespace(path=None)
        await send({"type": "http.response.start", "status": 404, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def send(message):
        pass

    await RequestContextMiddleware(app)(scope(path=f"/{SECRET}"), receive, send)
    (event,) = logs()
    assert event["route"] == "unmatched" and SECRET not in str(event)


async def test_webhook_bytes_reach_endpoint_unchanged():
    app = make_app()
    original = b' { "amount": 1 }\r\n\x00\xff'

    @app.post("/webhook")
    async def webhook(request: Request):
        assert await request.body() == original
        return Response(b"accepted")

    async with client(app) as session:
        response = await session.post("/webhook", content=original)
    assert response.content == b"accepted"


@pytest.mark.parametrize("spec", ["2.3", "2.4"])
async def test_stream_disconnect_through_framework(spec, logs):
    app = make_app()
    first_chunk = asyncio.Event()
    output = []

    @app.get("/stream")
    async def stream():
        async def chunks():
            yield b"data: first\n\n"
            if spec == "2.3":
                await asyncio.Event().wait()
            yield b"data: second\n\n"

        return StreamingResponse(chunks(), media_type="text/event-stream")

    async def source():
        await first_chunk.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body":
            if first_chunk.is_set():
                raise OSError("transport closed")
            first_chunk.set()
        output.append(message)

    request_scope = scope(asgi={"version": "3.0", "spec_version": spec})
    if spec == "2.4":
        from starlette.requests import ClientDisconnect

        with pytest.raises(ClientDisconnect):
            await asyncio.wait_for(app(request_scope, source, send), timeout=2)
    else:
        await asyncio.wait_for(app(request_scope, source, send), timeout=2)
    assert [m["type"] for m in output] == ["http.response.start", "http.response.body"]
    assert len(logs()) == 2
    assert logs()[-1]["event"] == "http.stream_closed"
    assert logs()[-1]["outcome"] == "disconnected"
    assert get_contextvars() == {}


async def test_real_task_cancellation(logs):
    app = make_app()
    opened = asyncio.Event()
    restored = []

    @app.get("/stream")
    async def stream():
        async def chunks():
            yield b"data: first\n\n"
            await asyncio.Event().wait()

        return StreamingResponse(chunks(), media_type="text/event-stream")

    async def send(message):
        if message["type"] == "http.response.body":
            opened.set()

    async def run():
        bind_contextvars(caller="preserved")
        try:
            await app(scope(), receive, send)
        finally:
            restored.append(get_contextvars())

    task = asyncio.create_task(run())
    await asyncio.wait_for(opened.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert restored == [{"caller": "preserved"}]
    assert len(logs()) == 2
    assert logs()[-1]["outcome"] == "cancelled"
    assert not events(logs, "http.stream_failed")


async def test_failed_start_send_is_not_visible_or_retried(logs):
    app = make_app()
    attempts = []

    @app.get("/stream")
    async def endpoint():
        return Response(b"done")

    async def send(message):
        attempts.append(message)
        raise OSError("closed")

    request_scope = scope()
    with pytest.raises(OSError):
        await app(request_scope, receive, send)
    assert len(attempts) == 1
    (event,) = logs()
    assert event["outcome"] == "disconnected"
    assert event["status_code"] is None and event["response_start_ms"] is None
    assert get_contextvars() == {}


async def test_timing_waits_for_successful_sends(logs, monkeypatch):
    clock = [10.0]
    monkeypatch.setattr(middleware, "perf_counter", lambda: clock[0])

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        clock[0] += 0.2
        await send({"type": "http.response.body", "body": b"done"})
        clock[0] += 100

    async def send(message):
        clock[0] += 0.1

    await RequestContextMiddleware(app)(scope(), receive, send)
    (event,) = logs()
    assert event["response_start_ms"] == 100.0
    assert event["duration_ms"] == 400.0
