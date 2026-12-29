"""
Middleware for MEMEX API.

- Loopback-only enforcement
- Request timing
- Request ID injection
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from ..observability.logging import get_logger

logger = get_logger("api.middleware")

_ALLOWED_CLIENT_HOSTS = {
    "127.0.0.1",
    "::1",
    "::ffff:127.0.0.1",
    "localhost",
    "testclient",
}
_ALLOWED_HOST_HEADERS = {"127.0.0.1", "localhost", "::1", "[::1]", "testserver"}


def _host_header_name(host_header: str) -> str:
    """Extract the hostname from a Host header, without the optional port."""
    value = host_header.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return ""
        return value[: end + 1]
    if value.count(":") == 1:
        return value.split(":", 1)[0]
    return value


class LoopbackOnlyMiddleware(BaseHTTPMiddleware):
    """Reject any request from non-loopback addresses.

    INV-001: API server never binds to non-loopback.
    INV-002: Non-loopback HTTP request receives 403.
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        client_host = request.client.host if request.client else "unknown"

        if client_host not in _ALLOWED_CLIENT_HOSTS:
            logger.warning(
                "non_loopback_request_rejected",
                client_host=client_host,
                path=str(request.url.path),
            )
            return Response(
                content="Remote access forbidden",
                status_code=403,
                media_type="text/plain",
            )

        # Reject DNS-rebinding requests whose Host header is not loopback.
        headers = getattr(request, "headers", None)
        host_header = headers.get("host") if headers is not None else None
        if isinstance(host_header, str) and host_header:
            host_name = _host_header_name(host_header)
            if host_name not in _ALLOWED_HOST_HEADERS:
                logger.warning(
                    "invalid_host_header_rejected",
                    host=host_header,
                    path=str(request.url.path),
                )
                return Response(
                    content="Remote access forbidden",
                    status_code=403,
                    media_type="text/plain",
                )

        return await call_next(request)


class RequestTimingMiddleware(BaseHTTPMiddleware):
    """Add request timing and request ID to all responses."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = str(uuid.uuid4())[:8]
        start = time.monotonic()

        response = await call_next(request)

        duration_ms = (time.monotonic() - start) * 1000
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Duration-Ms"] = f"{duration_ms:.2f}"

        return response
