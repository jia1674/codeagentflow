from __future__ import annotations

import time
import uuid
from collections import defaultdict
from typing import Awaitable, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.exceptions import AppException


class TraceIDMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        trace_id = request.headers.get("X-Trace-ID", f"trace_{uuid.uuid4().hex[:16]}")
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
    """Add standard security headers to all responses."""

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Cache-Control"] = "no-store, max-age=0"
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Simple in-memory token-bucket rate limiter (per IP + endpoint)."""

    # rate_limit_rps, window_seconds, burst_multiplier
    _DEFAULT_RATE = (10, 1, 3)  # 10 req/s, 1s window, 3x burst

    def __init__(self, app, rate_limit_rps: int = 10):
        super().__init__(app)
        self._rate = rate_limit_rps
        self._window = 1.0
        self._burst = rate_limit_rps * 3
        self._buckets: dict[str, tuple[float, float]] = {}  # key → (tokens, last_refill_ts)

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        client_ip = request.client.host if request.client else "unknown"
        endpoint = request.url.path
        bucket_key = f"{client_ip}:{endpoint}"

        now = time.monotonic()
        tokens, last_refill = self._buckets.get(bucket_key, (self._burst, now))

        elapsed = now - last_refill
        tokens = min(self._burst, tokens + elapsed * self._rate)
        self._buckets[bucket_key] = (tokens, now)

        if tokens < 1.0:
            retry_after = max(1, int(1.0 / self._rate))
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

        # Expire stale entries every ~1000 requests (lazy cleanup)
        if len(self._buckets) > 5000:
            cutoff = now - 60
            self._buckets = {k: v for k, v in self._buckets.items() if v[1] > cutoff}

        return await call_next(request)
