"""Unit tests for app.core.auth — API key authentication dependency."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, Request

from app.core.auth import _get_api_key_dependency, require_api_key
from app.core.exceptions import AuthError


# ── Helpers ──


def _mock_request(client_host: str = "127.0.0.1") -> MagicMock:
    """Create a mock FastAPI Request with a given client host."""
    req = MagicMock(spec=Request)
    req.client = MagicMock()
    req.client.host = client_host
    return req


# ── Tests ──


class TestApiKeyRequireAuth:
    """Tests for require_api_key (require_auth=True)."""

    async def test_missing_api_key_configured_raises(self):
        """When API_KEY is set but header is missing → 401."""
        with patch("app.core.auth.get_settings") as mock_settings:
            settings = MagicMock()
            settings.api_key = "secret-key"
            settings.app_env = "development"
            mock_settings.return_value = settings
            request = _mock_request()
            with pytest.raises(AuthError, match="Invalid or missing API key"):
                await require_api_key(request, api_key_header=None)

    async def test_wrong_api_key_raises(self):
        with patch("app.core.auth.get_settings") as mock_settings:
            settings = MagicMock()
            settings.api_key = "secret-key"
            settings.app_env = "development"
            mock_settings.return_value = settings
            request = _mock_request()
            with pytest.raises(AuthError, match="Invalid or missing API key"):
                await require_api_key(request, api_key_header="wrong-key")

    async def test_correct_api_key_passes(self):
        with patch("app.core.auth.get_settings") as mock_settings:
            settings = MagicMock()
            settings.api_key = "secret-key"
            settings.app_env = "development"
            mock_settings.return_value = settings
            request = _mock_request()
            result = await require_api_key(request, api_key_header="secret-key")
            assert result is True

    async def test_no_api_key_configured_dev_bypasses(self):
        """When API_KEY is empty and not in production, auth is bypassed."""
        with patch("app.core.auth.get_settings") as mock_settings:
            settings = MagicMock()
            settings.api_key = None
            settings.app_env = "development"
            mock_settings.return_value = settings
            request = _mock_request()
            result = await require_api_key(request, api_key_header=None)
            assert result is True

    async def test_no_api_key_configured_production_blocks(self):
        """When API_KEY is empty in production → all requests blocked."""
        with patch("app.core.auth.get_settings") as mock_settings:
            settings = MagicMock()
            settings.api_key = None
            settings.app_env = "production"
            mock_settings.return_value = settings
            request = _mock_request()
            with pytest.raises(AuthError, match="no API key set in production"):
                await require_api_key(request, api_key_header=None)


class TestApiKeyAdvisory:
    """Tests for the advisory auth mode (require_auth=False)."""

    async def test_advisory_missing_key_passes(self):
        dep = _get_api_key_dependency(require_auth=False)
        with patch("app.core.auth.get_settings") as mock_settings:
            settings = MagicMock()
            settings.api_key = "secret-key"
            settings.app_env = "development"
            mock_settings.return_value = settings
            request = _mock_request()
            # Even with missing key, advisory mode returns True
            result = await dep(request, api_key_header=None)
            assert result is True

    async def test_advisory_wrong_key_passes(self):
        dep = _get_api_key_dependency(require_auth=False)
        with patch("app.core.auth.get_settings") as mock_settings:
            settings = MagicMock()
            settings.api_key = "secret-key"
            settings.app_env = "development"
            mock_settings.return_value = settings
            request = _mock_request()
            result = await dep(request, api_key_header="wrong")
            assert result is True

    async def test_advisory_correct_key_passes(self):
        dep = _get_api_key_dependency(require_auth=False)
        with patch("app.core.auth.get_settings") as mock_settings:
            settings = MagicMock()
            settings.api_key = "secret-key"
            settings.app_env = "development"
            mock_settings.return_value = settings
            request = _mock_request()
            result = await dep(request, api_key_header="secret-key")
            assert result is True


class TestAuthErrorConsistency:
    """AuthError should align with the expected interface in exceptions.py."""

    def test_auth_error_default_message(self):
        exc = AuthError()
        assert "Authentication failed" in exc.msg
        assert exc.code == 6001
        assert exc.http_status == 401

    def test_auth_error_custom_message(self):
        exc = AuthError("custom rejection reason")
        assert exc.msg == "custom rejection reason"
