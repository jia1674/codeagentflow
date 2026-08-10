"""Unit tests for app.core.middleware — TraceID, ExceptionHandler, SecurityHeaders, RateLimit."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from app.core.exceptions import AppException
from app.core.middleware import (
    ExceptionHandlerMiddleware,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    TraceIDMiddleware,
)


# ── Shared test app factory ──


def _make_app(*middlewares) -> FastAPI:
    """Create a minimal FastAPI app with the given middleware stack."""
    app = FastAPI()
    for mw in middlewares:
        app.add_middleware(mw)
    return app


# ── TraceIDMiddleware ──


class TestTraceIDMiddleware:
    async def test_generates_trace_id_when_missing(self):
        app = _make_app(TraceIDMiddleware)

        @app.get("/")
        async def home(request: Request):
            return {"trace_id": request.state.trace_id}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/")
        assert resp.status_code == 200
        data = resp.json()
        assert data["trace_id"].startswith("trace_")
        assert len(data["trace_id"]) == 22  # "trace_" + 16 hex
        assert "X-Trace-ID" in resp.headers
        assert resp.headers["X-Trace-ID"] == data["trace_id"]
        assert "X-Response-Time-Ms" in resp.headers

    async def test_uses_x_trace_id_header(self):
        app = _make_app(TraceIDMiddleware)

        @app.get("/")
        async def home(request: Request):
            return {"trace_id": request.state.trace_id}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/", headers={"X-Trace-ID": "my-trace-123"})
        assert resp.status_code == 200
        assert resp.json()["trace_id"] == "my-trace-123"
        assert resp.headers["X-Trace-ID"] == "my-trace-123"

    async def test_falls_back_to_x_request_id(self):
        app = _make_app(TraceIDMiddleware)

        @app.get("/")
        async def home(request: Request):
            return {"trace_id": request.state.trace_id}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/", headers={"X-Request-ID": "req-id-456"})
        assert resp.status_code == 200
        assert resp.json()["trace_id"] == "req-id-456"

    async def test_x_trace_id_takes_priority(self):
        """X-Trace-ID should win over X-Request-ID when both are present."""
        app = _make_app(TraceIDMiddleware)

        @app.get("/")
        async def home(request: Request):
            return {"trace_id": request.state.trace_id}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/", headers={
                "X-Trace-ID": "primary",
                "X-Request-ID": "fallback",
            })
        assert resp.json()["trace_id"] == "primary"


# ── ExceptionHandlerMiddleware ──


class TestExceptionHandlerMiddleware:
    async def test_passes_through_normal_responses(self):
        app = _make_app(ExceptionHandlerMiddleware)

        @app.get("/ok")
        async def ok():
            return {"status": "ok"}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/ok")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}

    async def test_catches_app_exception(self):
        app = _make_app(ExceptionHandlerMiddleware)

        @app.get("/fail")
        async def fail():
            raise AppException(code=6001, msg="rate limited", http_status=429)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/fail")
        assert resp.status_code == 429
        data = resp.json()
        assert data["code"] == 6001
        assert data["msg"] == "rate limited"
        assert "trace_id" in data

    async def test_catches_generic_exception(self):
        app = _make_app(ExceptionHandlerMiddleware)

        @app.get("/boom")
        async def boom():
            raise RuntimeError("unexpected")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/boom")
        assert resp.status_code == 500
        data = resp.json()
        assert data["code"] == 9999
        assert "Internal server error" in data["msg"]

    async def test_includes_trace_id_when_set(self):
        """Exception handler should pick up trace_id from TraceIDMiddleware when stacked."""
        app = _make_app(TraceIDMiddleware, ExceptionHandlerMiddleware)

        @app.get("/boom")
        async def boom():
            raise RuntimeError("uh-oh")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/boom", headers={"X-Trace-ID": "trace-boom-999"})
        assert resp.status_code == 500
        assert resp.json()["trace_id"] == "trace-boom-999"


# ── SecurityHeadersMiddleware ──


class TestSecurityHeadersMiddleware:
    async def test_sets_security_headers(self):
        app = _make_app(SecurityHeadersMiddleware)

        @app.get("/")
        async def home():
            return {"ok": True}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/")
        assert resp.status_code == 200
        assert resp.headers["X-Content-Type-Options"] == "nosniff"
        assert resp.headers["X-Frame-Options"] == "DENY"
        assert resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert resp.headers["Cache-Control"] == "no-store, max-age=0"
        # Content-Security-Policy replaces the deprecated X-XSS-Protection header
        assert "Content-Security-Policy" in resp.headers

    async def test_no_hsts_in_dev(self):
        """HSTS should only be set in production (not in dev/test)."""
        app = _make_app(SecurityHeadersMiddleware)

        @app.get("/")
        async def home():
            return {"ok": True}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/")
        assert "Strict-Transport-Security" not in resp.headers


# ── RateLimitMiddleware ──


class TestRateLimitMiddleware:
    async def test_allows_requests_within_limit(self):
        app = _make_app(RateLimitMiddleware)

        @app.get("/")
        async def home():
            return {"ok": True}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            for _ in range(5):
                resp = await client.get("/")
                assert resp.status_code == 200

    async def test_blocks_after_burst_exhausted(self):
        """With rate_limit_rps=1 (burst=3), the 4th immediate request should be 429."""
        app = _make_app(RateLimitMiddleware)

        @app.get("/")
        async def home():
            return {"ok": True}

        # Override the middleware's rate after app creation
        from app.core.middleware import RateLimitMiddleware as RLM
        # Re-create with rate=1
        app2 = FastAPI()
        app2.add_middleware(RLM, rate_limit_rps=1)

        @app2.get("/")
        async def home2():
            return {"ok": True}

        transport = ASGITransport(app=app2)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Burst = rate * 3 = 3
            # First 3 should pass
            for i in range(3):
                resp = await client.get("/")
                assert resp.status_code == 200, f"Request {i} should pass"

            # 4th should be rate limited
            resp = await client.get("/")
            assert resp.status_code == 429
            data = resp.json()
            assert data["code"] == 6001
            assert "Rate limit" in data["msg"]
            assert "Retry-After" in resp.headers

    async def test_different_endpoints_separate_buckets(self):
        """Rate limit is per IP+endpoint; /a and /b have independent buckets."""
        app = FastAPI()
        app.add_middleware(RateLimitMiddleware, rate_limit_rps=1)

        @app.get("/a")
        async def a():
            return {"path": "a"}

        @app.get("/b")
        async def b():
            return {"path": "b"}

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Exhaust /a
            for _ in range(3):
                await client.get("/a")
            resp_a = await client.get("/a")
            assert resp_a.status_code == 429, "/a should be rate-limited"

            # /b should still work
            resp_b = await client.get("/b")
            assert resp_b.status_code == 200, "/b should use a separate bucket"
