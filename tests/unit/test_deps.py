"""Unit tests for app.core.deps — DI functions, session factory, orchestrator lifecycle."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi import Request

from app.core import deps


class TestGetDbSessionmaker:
    def test_creates_engine_once(self):
        """Double-checked locking: first call creates, second reuses."""
        sm1 = deps.get_db_sessionmaker()
        sm2 = deps.get_db_sessionmaker()
        assert sm1 is sm2
        assert deps._engine is not None


class TestLegacyDI:
    """Legacy singleton-based DI functions return instances."""

    def test_get_llm_manager(self):
        instance = deps.get_llm_manager()
        assert instance is not None

    def test_get_observation_logger(self):
        instance = deps.get_observation_logger()
        assert instance is not None

    def test_get_context_manager(self):
        instance = deps.get_context_manager()
        assert instance is not None

    def test_get_agent_registry(self):
        instance = deps.get_agent_registry()
        assert instance is not None

    def test_get_tool_whitelist(self):
        instance = deps.get_tool_whitelist()
        assert instance is not None

    def test_get_mcp_bus(self):
        instance = deps.get_mcp_bus()
        assert instance is not None


class TestContainerDI:
    """_from_container variants prefer container when available."""

    def _make_request(self, container: MagicMock | None) -> MagicMock:
        req = MagicMock(spec=Request)
        if container is not None:
            req.app.state.container = container
        else:
            req.app.state.container = None
        return req

    def test_llm_manager_from_container(self):
        container = MagicMock()
        container.llm_manager = "container-llm"
        req = self._make_request(container)
        result = deps.get_llm_manager_from_container(req)
        assert result == "container-llm"

    def test_llm_manager_falls_back_to_singleton(self):
        req = self._make_request(None)
        result = deps.get_llm_manager_from_container(req)
        assert result is not None  # singleton fallback

    def test_context_manager_from_container(self):
        container = MagicMock()
        container.context_manager = "container-ctx"
        req = self._make_request(container)
        result = deps.get_context_manager_from_container(req)
        assert result == "container-ctx"

    def test_agent_registry_from_container(self):
        container = MagicMock()
        container.agent_registry = "container-ar"
        req = self._make_request(container)
        result = deps.get_agent_registry_from_container(req)
        assert result == "container-ar"

    def test_tool_whitelist_from_container(self):
        container = MagicMock()
        container.tool_whitelist = "container-tw"
        req = self._make_request(container)
        result = deps.get_tool_whitelist_from_container(req)
        assert result == "container-tw"

    def test_mcp_bus_from_container(self):
        container = MagicMock()
        container.mcp_bus = "container-mcp"
        req = self._make_request(container)
        result = deps.get_mcp_bus_from_container(req)
        assert result == "container-mcp"

    def test_observation_logger_from_container(self):
        container = MagicMock()
        container.observation_logger = "container-obs"
        req = self._make_request(container)
        result = deps.get_observation_logger_from_container(req)
        assert result == "container-obs"


class TestOrchestratorLifecycle:
    def test_get_orchestrator_returns_singleton(self):
        """First call creates, second returns same instance."""
        orch1 = deps.get_orchestrator()
        orch2 = deps.get_orchestrator()
        assert orch1 is orch2

    def test_create_orchestrator_always_returns_new(self):
        """create_orchestrator should return a fresh instance every call."""
        orch1 = deps.create_orchestrator()
        orch2 = deps.create_orchestrator()
        assert orch1 is not orch2

    def test_reset_orchestrator_nulls_singleton(self):
        # Make sure an orchestrator exists
        orch1 = deps.get_orchestrator()
        assert deps._orchestrator is not None
        deps.reset_orchestrator()
        assert deps._orchestrator is None

    def test_reset_orchestrator_when_none_is_noop(self):
        deps._orchestrator = None
        # Should not raise
        deps.reset_orchestrator()
        assert deps._orchestrator is None


class TestHelperFunction:
    def test_get_from_container_with_container(self):
        container = MagicMock()
        container.some_attr = "value"
        req = MagicMock(spec=Request)
        req.app.state.container = container
        result = deps._get_from_container(req, "some_attr")
        assert result == "value"

    def test_get_from_container_without_container(self):
        req = MagicMock(spec=Request)
        req.app.state.container = None
        result = deps._get_from_container(req, "some_attr")
        assert result is None

    def test_get_from_container_missing_attr(self):
        container = MagicMock(spec=[])  # no attributes at all
        req = MagicMock(spec=Request)
        req.app.state.container = container
        result = deps._get_from_container(req, "nonexistent")
        assert result is None
