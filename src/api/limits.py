"""Size limits on every request, before any endpoint sees it.

The API is public and runs in one process with 512 MB. Two things had no
limit at all: the length of a path (a "symbol" in /instrument/{symbol}/...
could be thousands of characters of any text, which went into cache keys and
into a paid model's prompt) and the size of a request body (read whole into
memory before any field limit is checked).

No route's path is longer than about 60 characters and no page sends a body
over a few kilobytes (the largest allowed is 50,000 characters of pasted
portfolio text), so the limits below only ever refuse abuse.
"""

from __future__ import annotations

import math

MAX_PATH = 200
MAX_BODY = 256 * 1024


class _TooLarge(Exception):
    pass


async def _answer(send, status: int, detail: str) -> None:
    body = ('{"detail":"%s"}' % detail).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


class RequestLimits:
    """ASGI middleware: 404 for a path over MAX_PATH characters, 413 for a
    body over MAX_BODY bytes (by its Content-Length, or counted as it
    arrives when it has none or lies)."""

    def __init__(self, app, max_path: int = MAX_PATH, max_body: int = MAX_BODY):
        self.app, self.max_path, self.max_body = app, max_path, max_body

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if len(scope.get("path") or "") > self.max_path:
            await _answer(send, 404, "Not Found")
            return
        for name, value in scope.get("headers") or []:
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = 0
                if declared > self.max_body:
                    await _answer(send, 413, "Request body too large")
                    return
        seen = 0
        started = too_large = answered = False

        async def counted_receive():
            nonlocal seen, too_large
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body") or b"")
                if seen > self.max_body:
                    too_large = True
                    raise _TooLarge()
            return message

        async def tracked_send(message):
            # Once the body is over the limit the answer is 413, whatever the
            # app makes of the error (FastAPI turns it into "400, could not
            # parse the body" for an endpoint with a body model).
            nonlocal started, answered
            if too_large and not started:
                if not answered:
                    answered = True
                    await _answer(send, 413, "Request body too large")
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, tracked_send)
        except _TooLarge:
            pass
        if too_large and not started and not answered:
            await _answer(send, 413, "Request body too large")


def _finite(value):
    """The value with NaN and the infinities as text, so it can go out as JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    return value


MAX_ECHO = 120      # characters of an offending value sent back in a refusal


def _brief(value):
    """An offending input as it is sent back: a short value as it is, a long
    text cut, a whole body or list only described. FastAPI quotes the input in
    full: a refused 200 KB body was answered with 200 KB."""
    if isinstance(value, str):
        return value if len(value) <= MAX_ECHO else value[:MAX_ECHO] + "..."
    if isinstance(value, dict):
        return f"(an object with {len(value)} fields)"
    if isinstance(value, (list, tuple)):
        return f"(a list of {len(value)} items)"
    return value


async def _validation_error(request, exc):
    """HTTP 422 for a request that fails validation. FastAPI's own answer
    quotes the offending input, and a NaN in a JSON body cannot be written
    as JSON: the refusal itself failed with HTTP 500."""
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse
    errors = _finite(jsonable_encoder(exc.errors()))
    for error in errors if isinstance(errors, list) else []:
        if isinstance(error, dict) and "input" in error:
            error["input"] = _brief(error["input"])
    return JSONResponse(status_code=422, content={"detail": errors})


def install(app) -> None:
    """Add the size limits and the validation answer to an app."""
    from fastapi.exceptions import RequestValidationError
    app.add_middleware(RequestLimits)
    app.add_exception_handler(RequestValidationError, _validation_error)
