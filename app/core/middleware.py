from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Awaitable, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.exceptions import AppException

logger = logging.getLogger(__name__)


class TraceIDMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        trace_id = (
            request.headers.get("X-Trace-ID")
            or request.headers.get("X-Request-ID")
            or f"trace_{uuid.uuid4().hex[:16]}"
        )
        request.state.trace_id = trace_id
        start = time.monotonic()
        response = await call_next(request)
        elapsed_ms = (time.monotonic() - start) * 1000
        response.headers["X-Trace-ID"] = trace_id
        response.headers["X-Response-Time-Ms"] = f"{elapsed_ms:.2f}"
        return response


class ExceptionHandlerMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        try:
            return await call_next(request)
        except AppException as exc:
            return JSONResponse(
                status_code=exc.http_status,
                content={
                    "code": exc.code,
                    "msg": exc.msg,
                    "data": None,
                    "trace_id": getattr(request.state, "trace_id", ""),
                },
            )
        except Exception:
            trace_id = getattr(request.state, "trace_id", "")
            logger.exception(
                f"Unhandled exception for {request.method} {request.url.path}"
                f" (trace_id={trace_id})"
            )
            return JSONResponse(
                status_code=500,
                content={
                    "code": 9999,
                    "msg": "Internal server error",
                    "data": None,
                    "trace_id": trace_id,
                },
            )


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add standard security headers to all responses.

    HSTS is only set in production (behind HTTPS).  Forcing it in dev
    would instruct browsers to always use HTTPS for localhost, which
    is broken and confusing.
    """

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        from app.core.config import get_settings

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Cache-Control"] = "no-store, max-age=0"
        # Content-Security-Policy (replaces deprecated X-XSS-Protection)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
            "style-src 'self' 'unsafe-inline'; "
            "connect-src 'self' http://localhost:* ws://localhost:*; "
            "img-src 'self' data:; "
            "font-src 'self' data:; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self'"
        )

        if get_settings().app_env == "production":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Simple in-memory token-bucket rate limiter (per IP + endpoint)."""

    def __init__(self, app, rate_limit_rps: int = 10):
        super().__init__(app)
        self._rate = rate_limit_rps
        self._burst = rate_limit_rps * 3
        self._buckets: dict[str, tuple[float, float]] = {}  # key → (tokens, last_refill_ts)
        self._lock = asyncio.Lock()
        self._last_cleanup = 0.0  # monotonic timestamp of last bucket expiry sweep

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        client_ip = request.client.host if request.client else "unknown"
        endpoint = request.url.path
        # Distinguish authenticated users by API key hash; unauthenticated users
        # share a per-IP bucket to prevent one noisy client from starving others.
        # NOTE: Python's hash() is seeded per-process — keys won't survive a
        # restart, which is acceptable for in-memory rate limiting.
        api_key = request.headers.get("X-API-Key", "")
        user_id = f"key:{hash(api_key)}" if api_key else f"ip:{client_ip}"
        bucket_key = f"{user_id}:{endpoint}"

        async with self._lock:
            now = time.monotonic()
            tokens, last_refill = self._buckets.get(bucket_key, (self._burst, now))

            elapsed = now - last_refill
            tokens = min(self._burst, tokens + elapsed * self._rate)
            self._buckets[bucket_key] = (tokens, now)

            if tokens < 1.0:
                # Reflect actual bucket debt: how long until the client has ≥1 token
                retry_after = max(1, int((1.0 - tokens) / self._rate))
                return JSONResponse(
                    status_code=429,
                    content={
                        "code": 6001,
                        "msg": "Rate limit exceeded. Please retry later.",
                        "data": None,
                        "retry_after_seconds": retry_after,
                    },
                    headers={"Retry-After": str(retry_after)},
                )

            self._buckets[bucket_key] = (tokens - 1.0, now)

            # Expire stale entries at most once per 60 s (lazy cleanup).
            # Prevents O(n) dict rebuild inside every hot-path lock acquisition.
            if len(self._buckets) > 5000 and now - self._last_cleanup > 60:
                cutoff = now - 60
                self._buckets = {k: v for k, v in self._buckets.items() if v[1] > cutoff}
                self._last_cleanup = now

        # Release lock before calling downstream (don't serialize request processing)
        return await call_next(request)
