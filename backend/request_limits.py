"""Bound HTTP request bodies before expensive endpoint work."""
from __future__ import annotations

from starlette.responses import JSONResponse


class RequestBodyTooLarge(Exception):
    """Raised when a streamed HTTP request exceeds its configured byte limit."""


class RequestSizeLimitMiddleware:
    def __init__(self, app, max_bytes: int):
        if type(max_bytes) is not int or max_bytes < 1:
            raise ValueError("max_bytes must be a positive integer.")
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        lengths = [value for key, value in scope.get("headers", []) if key.lower() == b"content-length"]
        if len(lengths) > 1:
            response = JSONResponse({"detail": "Invalid Content-Length header."}, status_code=400)
            await response(scope, receive, send)
            return
        if lengths:
            try:
                content_length = int(lengths[0])
            except (TypeError, ValueError):
                response = JSONResponse({"detail": "Invalid Content-Length header."}, status_code=400)
                await response(scope, receive, send)
                return
            if content_length < 0:
                response = JSONResponse({"detail": "Invalid Content-Length header."}, status_code=400)
                await response(scope, receive, send)
                return
            if content_length > self.max_bytes:
                response = JSONResponse(
                    {"detail": f"Request body exceeds the {self.max_bytes}-byte limit."},
                    status_code=413,
                )
                await response(scope, receive, send)
                return

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise RequestBodyTooLarge()
            return message

        await self.app(scope, limited_receive, send)
