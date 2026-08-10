from __future__ import annotations


class AppException(Exception):
    """Base application exception with error code."""

    def __init__(self, code: int, msg: str, http_status: int = 500):
        self.code = code
        self.msg = msg
        self.http_status = http_status
        super().__init__(msg)


# ── LLM errors (1000~1999) ──


class ModelTimeoutError(AppException):
    def __init__(self, detail: str = "LLM call timed out"):
        super().__init__(code=1001, msg=detail, http_status=504)


class ModelCallError(AppException):
    def __init__(self, detail: str = "LLM call failed"):
        super().__init__(code=1002, msg=detail, http_status=502)


class ModelQuotaExhaustedError(AppException):
    def __init__(self, detail: str = "API quota exhausted"):
        super().__init__(code=1003, msg=detail, http_status=429)


class ModelFallbackError(AppException):
    def __init__(self, detail: str = "Model fallback failed"):
        super().__init__(code=1004, msg=detail, http_status=503)


# ── Harness errors (2000~2999) ──


class HarnessFuseError(AppException):
    def __init__(self, detail: str = "Harness circuit breaker activated"):
        super().__init__(code=2001, msg=detail, http_status=503)


class ToolUnauthorizedError(AppException):
    def __init__(self, tool_name: str):
        super().__init__(code=2002, msg=f"Tool unauthorized: {tool_name}", http_status=403)


class SandboxExecutionError(AppException):
    def __init__(self, detail: str = "Sandbox execution failed"):
        super().__init__(code=2003, msg=detail, http_status=500)


class ToolTimeoutError(AppException):
    def __init__(self, tool_name: str):
        super().__init__(code=2004, msg=f"Tool timed out: {tool_name}", http_status=504)


class ToolRateLimitError(AppException):
    def __init__(self, tool_name: str):
        super().__init__(code=2005, msg=f"Tool rate limited: {tool_name}", http_status=429)


class HighRiskOperationError(AppException):
    def __init__(self, detail: str = "High-risk operation blocked"):
        super().__init__(code=2006, msg=detail, http_status=403)


# ── Context errors (3000~3999) ──


class ContextTokenOverflowError(AppException):
    def __init__(self, detail: str = "Context token overflow"):
        super().__init__(code=3001, msg=detail, http_status=400)


class ContextSnapshotNotFoundError(AppException):
    def __init__(self, snapshot_id: str):
        super().__init__(code=3002, msg=f"Context snapshot not found: {snapshot_id}", http_status=404)


class ContextPermissionError(AppException):
    def __init__(self, agent_role: str, layer: str):
        super().__init__(
            code=3003,
            msg=f"Agent {agent_role} not authorized for layer {layer}",
            http_status=403,
        )


# ── RAG errors (4000~4999) ──


class RAGRetrievalError(AppException):
    def __init__(self, detail: str = "Vector retrieval failed"):
        super().__init__(code=4001, msg=detail, http_status=500)


class RAGIndexError(AppException):
    def __init__(self, detail: str = "RAG chunk indexing failed"):
        super().__init__(code=4002, msg=detail, http_status=500)


class RAGNoValidChunksError(AppException):
    def __init__(self, detail: str = "No valid RAG chunks after reranking"):
        super().__init__(code=4003, msg=detail, http_status=200)


# ── Task errors (5000~5999) ──


class TaskNotFoundError(AppException):
    def __init__(self, task_id: str):
        super().__init__(code=5001, msg=f"Task not found: {task_id}", http_status=404)


class TaskInvalidStateError(AppException):
    def __init__(self, task_id: str, current_status: str):
        super().__init__(
            code=5002,
            msg=f"Invalid state for task {task_id} (current: {current_status})",
            http_status=409,
        )


class ValidationError(AppException):
    def __init__(self, detail: str = "Parameter validation failed"):
        super().__init__(code=5003, msg=detail, http_status=422)


class BatchNotFoundError(AppException):
    def __init__(self, batch_id: str):
        super().__init__(code=5004, msg=f"Batch not found: {batch_id}", http_status=404)


# ── System ──


class SystemError(AppException):
    def __init__(self, detail: str = "Internal server error"):
        super().__init__(code=9999, msg=detail, http_status=500)


# ── Auth errors (6000~6999) ──


class AuthError(AppException):
    def __init__(self, detail: str = "Authentication failed"):
        super().__init__(code=6001, msg=detail, http_status=401)


class AuthExpiredError(AppException):
    def __init__(self, detail: str = "API key expired"):
        super().__init__(code=6002, msg=detail, http_status=401)
