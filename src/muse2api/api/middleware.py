"""ASGI middleware that writes one request-log row per ``/v1/*`` call.

Implemented as plain ASGI (not ``BaseHTTPMiddleware``) so streamed responses
pass through untouched and latency is measured to the last body chunk.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, cast

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..services.request_log import RequestLog, current_record

# 100 MiB decoded + base64 expansion and a bounded envelope for prompts and fields.
MAX_MEDIA_BODY_BYTES = 140 * 1024 * 1024
MAX_UPLOAD_BODY_BYTES = 51 * 1024 * 1024
_MEDIA_POSTS = {
    "/v1/images/generations", "/v1/images/edits", "/v1/videos",
    "/v1/media/preflight", "/v1/files", "/admin/sample-videos",
}


class MediaBodyTooLarge(HTTPException):
    def __init__(self) -> None:
        super().__init__(413, "Media request body exceeds the Router size limit.")

    def response(self) -> JSONResponse:
        return JSONResponse(
            {"error": {"type": "invalid_request_error", "code": "media_body_too_large",
                       "message": self.detail}},
            status_code=self.status_code,
        )


class MediaBodyLimit:
    """Limit JSON and multipart bodies before FastAPI materializes them, including chunks."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "").removeprefix(scope.get("root_path", ""))
        if scope["type"] != "http" or scope["method"] != "POST" or path not in _MEDIA_POSTS:
            await self.app(scope, receive, send)
            return
        limit = MAX_UPLOAD_BODY_BYTES if path in {"/v1/files", "/admin/sample-videos"} else MAX_MEDIA_BODY_BYTES
        for key, val in scope.get("headers", []):
            if key.lower() == b"content-length" and (
                not val.isdigit() or len(val) > 16 or int(val) > limit
            ):
                await MediaBodyTooLarge().response()(scope, receive, send)
                return
        remaining = limit

        async def limited_receive() -> Message:
            nonlocal remaining
            msg = await receive()
            remaining -= len(msg.get("body", b""))
            if remaining < 0:
                raise MediaBodyTooLarge()
            return msg

        await self.app(scope, limited_receive, send)


# Public media downloads and binary Edit V2 result range downloads are not API calls worth logging.
_SKIP_PREFIXES = ("/v1/media/",)
_RESULT_RE = re.compile(r"^/v2/edit/jobs/[^/]+/result$")
# Task status & capability polls: logged, but flagged so the UI and stats can leave them out.
_POLL_RE = re.compile(
    r"^(?:/v1/(?:images/generations|videos)/([^/]+)"
    r"|/v2/edit/jobs/([^/]+)"
    r"|/v2/edit/(?:capabilities|availability|openapi\.json)"
    r"|/v2/edit/accounts/[^/]+/(?:status|skills|cleanup/[^/]+))$"
)
# Error bodies are small JSON; never buffer more than this.
_MAX_ERROR_BODY = 8192
_MAX_ERROR_LEN = 300


def client_ip(scope: Scope) -> str | None:
    """Client address, honouring the headers set by the Cloudflare tunnel / proxies."""
    headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope.get("headers", [])}
    if ip := headers.get("cf-connecting-ip", "").strip():
        return ip
    if fwd := headers.get("x-forwarded-for", "").split(",")[0].strip():
        return fwd
    if ip := headers.get("x-real-ip", "").strip():
        return ip
    client = scope.get("client")
    return client[0] if client else None


def _error_message(body: bytes) -> str | None:
    try:
        data: dict[str, Any] = json.loads(body)
    except ValueError:
        text = body.decode("utf-8", "replace").strip()
        return text[:_MAX_ERROR_LEN] or None
    err: Any = data.get("error")
    msg: Any = (cast(dict[str, Any], err).get("message") if isinstance(err, dict) else err) or data.get("detail")
    return str(msg)[:_MAX_ERROR_LEN] if msg else None


def _sse_error(chunk: bytes) -> str | None:
    """Error event emitted mid-stream (the status is already 200 by then)."""
    for line in chunk.split(b"\n"):
        if line.startswith(b'data: {"error"'):
            return _error_message(line[6:])
    return None


class RequestLogMiddleware:
    def __init__(self, app: ASGIApp, request_log: RequestLog) -> None:
        self.app = app
        self.request_log = request_log
        self._pending: set[asyncio.Task[None]] = set()

    def _record_start(self, record: dict[str, Any], message: Message) -> None:
        """Record status and detect SSE streams from the response start message."""
        record["status_code"] = message["status"]
        for k, v in message.get("headers", []):
            if k.lower() == b"content-type" and v.startswith(b"text/event-stream"):
                record["stream"] = 1

    def _record_body(self, record: dict[str, Any], error_body: bytearray,
                     message: Message) -> None:
        """Capture error bodies and mid-stream SSE error events."""
        body = message.get("body", b"")
        if record["status_code"] >= 400:
            if len(error_body) < _MAX_ERROR_BODY:
                error_body.extend(body[: _MAX_ERROR_BODY - len(error_body)])
        elif record["stream"] and not record.get("error") and b'"error"' in body:
            record["error"] = _sse_error(body)

    async def _intercept(self, record: dict[str, Any], error_body: bytearray,
                         message: Message, send: Send) -> None:
        """Inspect outgoing ASGI messages and record status/stream/SSE errors."""
        if message["type"] == "http.response.start":
            self._record_start(record, message)
        elif message["type"] == "http.response.body":
            self._record_body(record, error_body, message)
        await send(message)

    def _init_record(self, scope: Scope, path: str) -> dict[str, Any]:
        """Build the baseline request-log record (headers, poll match, client ip)."""
        poll = _POLL_RE.match(path) if scope["method"] == "GET" else None
        polled_task = (poll.group(1) or poll.group(2)) if poll else None
        record: dict[str, Any] = {
            "ts": time.time(),
            "method": scope["method"],
            "path": path,
            "poll": int(bool(poll)),
            "task_id": polled_task,
            "status_code": 500,
            "stream": 0,
            "client_ip": client_ip(scope),
        }
        for k, v in scope.get("headers", []):
            if k == b"user-agent":
                record["user_agent"] = v.decode("latin-1")[:200]
        return record

    async def _finalize(
        self, state: dict[str, Any], record: dict[str, Any],
        error_body: bytearray, started: float,
    ) -> None:
        """Persist the completed request row (shielded against cancellation)."""
        record["latency_ms"] = int((time.perf_counter() - started) * 1000)
        if error_body and not record.get("error"):
            record["error"] = _error_message(bytes(error_body))
        for field in (
            "model", "key_id", "key_name", "task_id",
            "prompt_tokens", "completion_tokens", "total_tokens",
        ):
            if state.get(field) is not None:
                record[field] = state[field]
        # Shielded so a client disconnect (task cancellation) still logs the row.
        task = asyncio.create_task(self.request_log.add(record))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        await asyncio.shield(task)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "") if scope["type"] == "http" else ""
        is_v1 = path.startswith("/v1/") and not path.startswith(_SKIP_PREFIXES)
        is_v2_edit = path.startswith("/v2/edit/") and not _RESULT_RE.match(path)
        if not (is_v1 or is_v2_edit):
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        # Route handlers and auth set request.state.*, which lives in this dict.
        state: dict[str, Any] = scope.setdefault("state", {})
        record = self._init_record(scope, path)
        error_body = bytearray()

        async def send_wrapper(message: Message) -> None:
            await self._intercept(record, error_body, message, send)

        token = current_record.set(record)
        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            record["status_code"] = 500
            record["error"] = (str(exc) or type(exc).__name__)[:_MAX_ERROR_LEN]
            raise
        finally:
            current_record.reset(token)
            await self._finalize(state, record, error_body, started)
