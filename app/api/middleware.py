"""HTTP correlation and streaming-aware access logs without body buffering.

Disconnects are observable only when the application receives http.disconnect
or the ASGI server raises OSError from send. Cancellation alone is not proof
of a disconnect. Timings measure successful ASGI forwarding, not client receipt.
"""

from asyncio import CancelledError
from time import perf_counter
from uuid import uuid4

import structlog
from fastapi import FastAPI
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from structlog.contextvars import bind_contextvars, clear_contextvars, get_contextvars

logger = structlog.get_logger(__name__)


def _access_fields(scope: Scope) -> dict:
    state = scope["state"]
    lifecycle = state["http_lifecycle"]
    route = getattr(scope.get("route"), "path", None)
    end = lifecycle["completed_at"] or lifecycle.get("interrupted_at") or perf_counter()
    return {
        "request_id": state["request_id"],
        "method": scope["method"],
        "route": route if isinstance(route, str) and route else "unmatched",
        "status_code": lifecycle["status_code"],
        "response_start_ms": lifecycle["response_start_ms"],
        "duration_ms": round((end - lifecycle["started_at"]) * 1000, 2),
        "is_sse": lifecycle["is_sse"],
    }


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = str(uuid4())
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        # Kept after context cleanup for the outer ServerErrorMiddleware handler.
        lifecycle = state["http_lifecycle"] = {
            "started_at": perf_counter(),
            "response_started": False,
            "status_code": None,
            "response_start_ms": None,
            "completed_at": None,
            "is_sse": False,
            "disconnected": False,
            "failure_logged": False,
            "terminal_logged": False,
        }
        caller_context = get_contextvars()
        clear_contextvars()
        bind_contextvars(request_id=request_id)
        send_failure: OSError | None = None

        async def observe_receive() -> Message:
            message = await receive()
            if message["type"] == "http.disconnect":
                lifecycle["disconnected"] = True
            return message

        async def observe_send(message: Message) -> None:
            nonlocal send_failure
            if message["type"] == "http.response.start":
                # Filter case-insensitively, including noncanonical ASGI headers.
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != b"x-request-id"
                ]
                message = {
                    **message,
                    "headers": [
                        *headers,
                        (b"x-request-id", request_id.encode("ascii")),
                    ],
                }
            try:
                await send(message)
            except OSError as exc:
                # Only an OSError from the transport send implies disconnect.
                lifecycle["disconnected"] = True
                send_failure = exc
                raise
            if message["type"] == "http.response.start":
                lifecycle["response_started"] = True
                lifecycle["status_code"] = message["status"]
                lifecycle["response_start_ms"] = round(
                    (perf_counter() - lifecycle["started_at"]) * 1000, 2
                )
                lifecycle["is_sse"] = any(
                    key.lower() == b"content-type"
                    and value.split(b";", 1)[0].strip().lower() == b"text/event-stream"
                    for key, value in message["headers"]
                )
                if lifecycle["is_sse"]:
                    logger.info("http.stream_started", **_access_fields(scope))
            elif message["type"] == "http.response.body" and not message.get(
                "more_body", False
            ):
                lifecycle["completed_at"] = perf_counter()

        def close(outcome: str) -> None:
            if lifecycle["terminal_logged"]:
                return
            lifecycle["terminal_logged"] = True
            lifecycle["outcome"] = outcome
            fields = _access_fields(scope)
            if lifecycle["is_sse"]:
                logger.info("http.stream_closed", outcome=outcome, **fields)
            elif outcome != "completed":
                logger.info("http.request_interrupted", outcome=outcome, **fields)
            elif not lifecycle["failure_logged"]:
                status = lifecycle["status_code"]
                location_success = (
                    scope["method"] == "POST"
                    and getattr(scope.get("route"), "name", None)
                    == "rider_location_update"
                    and 200 <= status < 300
                )
                emit = logger.debug if location_success else logger.info
                emit(
                    "http.request_completed",
                    outcome="failed" if status >= 400 else "completed",
                    **fields,
                )

        try:
            await self.app(scope, observe_receive, observe_send)
        except CancelledError:
            lifecycle["interrupted_at"] = perf_counter()
            close("disconnected" if lifecycle["disconnected"] else "cancelled")
            raise
        except Exception as exc:
            lifecycle["interrupted_at"] = perf_counter()
            if exc is send_failure or (
                isinstance(exc, ClientDisconnect) and lifecycle["disconnected"]
            ):
                close("disconnected")
            elif lifecycle["response_started"]:
                lifecycle["terminal_logged"] = True
                event = (
                    "http.post_response_failed"
                    if lifecycle["completed_at"] is not None
                    else "http.stream_failed"
                )
                logger.error(
                    event, outcome="failed", exc_info=exc, **_access_fields(scope)
                )
            # Before startup the existing outer error handler owns the 500 log.
            raise
        else:
            if lifecycle["completed_at"] is not None:
                close("completed")
            elif lifecycle["disconnected"]:
                close("disconnected")
            else:
                close("incomplete")
        finally:
            clear_contextvars()
            bind_contextvars(**caller_context)


def register_middleware(app: FastAPI) -> None:
    """Install once before startup; application factory integration is deferred."""
    if not any(item.cls is RequestContextMiddleware for item in app.user_middleware):
        app.add_middleware(RequestContextMiddleware)
