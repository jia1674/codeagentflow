"""Unit tests for app.core.exceptions — AppException hierarchy."""

from __future__ import annotations

import pytest

from app.core.exceptions import (
    AppException,
    AuthError,
    AuthExpiredError,
    BatchNotFoundError,
    ContextPermissionError,
    ContextSnapshotNotFoundError,
    ContextTokenOverflowError,
    HarnessFuseError,
    HighRiskOperationError,
    ModelCallError,
    ModelFallbackError,
    ModelQuotaExhaustedError,
    ModelTimeoutError,
    RAGIndexError,
    RAGNoValidChunksError,
    RAGRetrievalError,
    SandboxExecutionError,
    SystemError,
    TaskInvalidStateError,
    TaskNotFoundError,
    ToolRateLimitError,
    ToolTimeoutError,
    ToolUnauthorizedError,
    ValidationError,
)


class TestAppException:
    def test_requires_code_and_msg(self):
        exc = AppException(code=5000, msg="test error")
        assert exc.code == 5000
        assert exc.msg == "test error"
        assert exc.http_status == 500

    def test_custom_http_status(self):
        exc = AppException(code=6001, msg="rate limited", http_status=429)
        assert exc.code == 6001
        assert exc.http_status == 429

    def test_str_shows_msg(self):
        exc = AppException(code=5001, msg="task not found")
        assert str(exc) == "task not found"

    def test_is_exception_subclass(self):
        with pytest.raises(AppException):
            raise AppException(code=5999, msg="test")


# ── LLM errors (1000-1999) ──


class TestLLMErrors:
    def test_model_timeout(self):
        exc = ModelTimeoutError()
        assert exc.code == 1001
        assert exc.http_status == 504

    def test_model_call_error(self):
        exc = ModelCallError("model crashed")
        assert exc.code == 1002
        assert exc.http_status == 502
        assert "model crashed" in exc.msg

    def test_model_quota_exhausted(self):
        exc = ModelQuotaExhaustedError()
        assert exc.code == 1003
        assert exc.http_status == 429

    def test_model_fallback_error(self):
        exc = ModelFallbackError()
        assert exc.code == 1004
        assert exc.http_status == 503


# ── Harness errors (2000-2999) ──


class TestHarnessErrors:
    def test_harness_fuse(self):
        exc = HarnessFuseError()
        assert exc.code == 2001
        assert exc.http_status == 503

    def test_tool_unauthorized(self):
        exc = ToolUnauthorizedError("rm_rf")
        assert exc.code == 2002
        assert exc.http_status == 403
        assert "rm_rf" in exc.msg

    def test_sandbox_execution(self):
        exc = SandboxExecutionError("segfault")
        assert exc.code == 2003
        assert "segfault" in exc.msg

    def test_tool_timeout(self):
        exc = ToolTimeoutError("pytest")
        assert exc.code == 2004
        assert exc.http_status == 504

    def test_tool_rate_limited(self):
        exc = ToolRateLimitError("docker")
        assert exc.code == 2005
        assert exc.http_status == 429

    def test_high_risk_operation(self):
        exc = HighRiskOperationError()
        assert exc.code == 2006
        assert exc.http_status == 403


# ── Context errors (3000-3999) ──


class TestContextErrors:
    def test_token_overflow(self):
        exc = ContextTokenOverflowError()
        assert exc.code == 3001
        assert exc.http_status == 400

    def test_snapshot_not_found(self):
        exc = ContextSnapshotNotFoundError("snap_123")
        assert exc.code == 3002
        assert exc.http_status == 404
        assert "snap_123" in exc.msg

    def test_context_permission(self):
        exc = ContextPermissionError("code_dev_agent", "global")
        assert exc.code == 3003
        assert exc.http_status == 403
        assert "code_dev_agent" in exc.msg
        assert "global" in exc.msg


# ── RAG errors (4000-4999) ──


class TestRAGErrors:
    def test_retrieval_error(self):
        exc = RAGRetrievalError()
        assert exc.code == 4001
        assert exc.http_status == 500

    def test_index_error(self):
        exc = RAGIndexError("corrupt chunk")
        assert exc.code == 4002
        assert "corrupt chunk" in exc.msg

    def test_no_valid_chunks(self):
        exc = RAGNoValidChunksError()
        assert exc.code == 4003
        assert exc.http_status == 200  # not an error for the caller


# ── Task errors (5000-5999) ──


class TestTaskErrors:
    def test_task_not_found(self):
        exc = TaskNotFoundError("task_abc")
        assert exc.code == 5001
        assert exc.http_status == 404
        assert "task_abc" in exc.msg

    def test_invalid_state(self):
        exc = TaskInvalidStateError("task_1", "completed")
        assert exc.code == 5002
        assert exc.http_status == 409
        assert "task_1" in exc.msg
        assert "completed" in exc.msg

    def test_validation_error(self):
        exc = ValidationError("missing field")
        assert exc.code == 5003
        assert exc.http_status == 422

    def test_batch_not_found(self):
        exc = BatchNotFoundError("batch_x")
        assert exc.code == 5004
        assert exc.http_status == 404


# ── Auth errors (6000-6999) ──


class TestAuthErrors:
    def test_auth_error_default(self):
        exc = AuthError()
        assert exc.code == 6001
        assert exc.http_status == 401
        assert "Authentication failed" in exc.msg

    def test_auth_error_custom(self):
        exc = AuthError("invalid API key")
        assert exc.msg == "invalid API key"

    def test_auth_expired(self):
        exc = AuthExpiredError()
        assert exc.code == 6002
        assert exc.http_status == 401

    def test_auth_expired_extends_app_exception(self):
        """AuthExpiredError extends AppException directly (separate code, same semantics)."""
        assert issubclass(AuthExpiredError, AppException)
        # Note: AuthExpiredError does NOT extend AuthError — both are direct
        # AppException subclasses with distinct codes (6001 vs 6002).  A generic
        # handler should catch AppException, not AuthError, to cover both.


# ── System ──


class TestSystemError:
    def test_system_error(self):
        exc = SystemError()
        assert exc.code == 9999
        assert exc.http_status == 500

    def test_system_error_custom(self):
        exc = SystemError("disk full")
        assert "disk full" in exc.msg


# ── Inheritance integrity ──


class TestInheritanceIntegrity:
    """Every domain exception must extend AppException for consistent middleware handling."""

    ALL_CLASSES = [
        ModelTimeoutError, ModelCallError, ModelQuotaExhaustedError, ModelFallbackError,
        HarnessFuseError, ToolUnauthorizedError, SandboxExecutionError,
        ToolTimeoutError, ToolRateLimitError, HighRiskOperationError,
        ContextTokenOverflowError, ContextSnapshotNotFoundError, ContextPermissionError,
        RAGRetrievalError, RAGIndexError, RAGNoValidChunksError,
        TaskNotFoundError, TaskInvalidStateError, ValidationError, BatchNotFoundError,
        SystemError,
        AuthError, AuthExpiredError,
    ]

    @pytest.mark.parametrize("cls", ALL_CLASSES)
    def test_extends_app_exception(self, cls):
        assert issubclass(cls, AppException), f"{cls.__name__} must extend AppException"

    def test_code_ranges_do_not_overlap(self):
        """Verify the documented error code ranges are non-overlapping."""
        ranges = {
            "llm": (1001, 1999),
            "harness": (2001, 2999),
            "context": (3001, 3999),
            "rag": (4001, 4999),
            "task": (5001, 5999),
            "auth": (6001, 6999),
            "system": (9999, 9999),
        }
        seen: set[tuple[int, int]] = set()
        for name, (lo, hi) in ranges.items():
            for other in seen:
                if not (hi < other[0] or lo > other[1]):
                    pytest.fail(f"Code range overlap: {name} {lo}-{hi} vs {other}")
            seen.add((lo, hi))
