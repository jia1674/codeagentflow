from __future__ import annotations

from enum import Enum
from typing import Annotated, Any

from langgraph.graph.message import add_messages
from pydantic import BaseModel, ConfigDict, Field


def _merge_dicts(a: dict | None, b: dict | None) -> dict:
    """Reducer: merge two dicts, keys in b override a.  Type-safe — guards against non-dict values."""
    a = a if isinstance(a, dict) else {}
    b = b if isinstance(b, dict) else {}
    return {**a, **b}


class FixType(str, Enum):
    SECURITY = "security"
    COVERAGE = "coverage"
    LOGIC = "logic"
    STYLE = "style"
    PERFORMANCE = "performance"
    GENERAL = "general"


class FixAction(str, Enum):
    REPLACE = "replace"
    ADD = "add"
    REMOVE = "remove"


class FixScope(str, Enum):
    FULL = "full"           # 全链路：unit_test → scan‖review → arbitration
    TEST_ONLY = "test_only" # 仅重测：直达 unit_test（prompt 限定范围）
    DOC_ONLY = "doc_only"   # 仅文档：直达 doc_package
    CONFIG = "config"       # 仅配置：直达 doc_package
    TARGETED = "targeted"   # 精准修正：仅路由到指定的 agent，跳过其他阶段


# Map fix_type → agent roles that should receive correction injection
FIX_TYPE_INJECTION_TARGETS: dict[FixType, list[str]] = {
    FixType.SECURITY: ["static_scan_agent", "code_review_agent"],
    FixType.COVERAGE: ["unit_test_agent"],
    FixType.LOGIC: ["code_dev_agent", "unit_test_agent"],
    FixType.STYLE: ["code_review_agent"],
    FixType.PERFORMANCE: ["code_dev_agent", "static_scan_agent"],
    FixType.GENERAL: ["planning_agent", "code_dev_agent", "unit_test_agent",
                       "static_scan_agent", "code_review_agent"],
}

# Map fix_type → which node to jump to in targeted mode
FIX_TYPE_TARGET_NODE: dict[FixType, str] = {
    FixType.SECURITY: "static_scan",
    FixType.COVERAGE: "unit_test",
    FixType.LOGIC: "code_dev",
    FixType.STYLE: "code_review",
    FixType.PERFORMANCE: "static_scan",
    FixType.GENERAL: "unit_test",
}


class CorrectionInstruction(BaseModel):
    """Structured correction parsed from human input."""
    fix_type: FixType = FixType.GENERAL
    target_file: str | None = None
    target_line: int | None = None
    action: FixAction = FixAction.REPLACE
    instruction: str = ""
    priority: str = "medium"  # high | medium | low
    fix_scope: FixScope = FixScope.FULL
    # Targeted-scope fields (only meaningful when fix_scope == TARGETED)
    skip_agents: list[str] = Field(default_factory=list)  # agent roles to skip
    target_files: list[str] = Field(default_factory=list)  # specific files to fix


class CorrectionRecord(BaseModel):
    """A single correction round in history."""
    round_index: int = 0
    input_text: str = ""
    instruction: CorrectionInstruction = Field(default_factory=CorrectionInstruction)
    timestamp: str = ""
    applied: bool = True
    correction_snapshot_before: dict[str, Any] = Field(default_factory=dict)
    correction_snapshot_after: dict[str, Any] = Field(default_factory=dict)
    diff_summary: str = ""


# ── Valid pipeline stages (N31: catches routing bugs) ──
_VALID_STAGES: frozenset[str] = frozenset({
    "planning", "code_dev", "unit_test", "static_scan",
    "code_review", "arbitration", "doc_gen",
    "clarification_waiting", "correction_waiting",
    "planning_done", "code_dev_done", "unit_test_done",
    "static_scan_done", "code_review_done", "arbitration_done",
    "doc_package", "completed", "clarification_failed",
})


class GlobalState(BaseModel):
    """LangGraph global state — serializable for snapshot/restore."""

    # ── Identity ──
    task_id: str = ""
    requirement: str = ""

    # ── Agent outputs ──
    planning_output: dict | None = None
    code_dev_output: dict | None = None
    code_dev_output_prev: dict | None = None  # for delta scan comparison
    unit_test_output: dict | None = None
    test_results: dict | None = None  # sandbox pytest execution results
    static_scan_output: dict | None = None
    code_review_output: dict | None = None
    doc_gen_output: dict | None = None
    package_zip_path: str | None = None
    package_version: int = 1
    delivery_self_check: dict | None = None
    package_manifest: dict | None = None
    package_verification: dict | None = None

    # ── Agent confidence values ──
    agent_confidences: Annotated[dict[str, float], _merge_dicts] = Field(default_factory=dict)

    # ── Arbitration ──
    arbitration_report: dict | None = None
    fix_count: int = 0

    # ── Clarification (pre-planning HITL) ──
    clarification_questions: list[str] | None = None  # LLM-generated questions
    clarification_input: str | None = None             # user's answers (set via update_state)
    clarification_active: bool = False                 # True = waiting for user
    clarification_confirmed: bool = False              # True = proceed to planning
    clarify_error: str | None = None                    # non-empty → clarify LLM failed, auto-proceeding

    # ── Correction (human-in-the-loop) ──
    correction_input: str | None = None
    correction_confirmed: bool = False
    correction_active: bool = False
    correction_instruction: CorrectionInstruction = Field(default_factory=CorrectionInstruction)
    correction_history: list[CorrectionRecord] = Field(default_factory=list)
    correction_snapshot: dict[str, Any] = Field(default_factory=dict)  # pre-correction outputs
    fix_scope: FixScope = FixScope.FULL

    # ── Legacy HITL fields (kept for backward compat) ──
    hitl_input: str | None = None
    hitl_active: bool = False

    # ── Messages (LangGraph native) ──
    messages: Annotated[list, add_messages] = Field(default_factory=list)

    # ── Lifecycle ──
    current_stage: str = "planning"
    error: str | None = None
    error_info: dict | None = None  # {"code": "LLM_API_ERROR", "type": "llm", "message": "...", "stage": "code_dev"}
    quality_score: int = 0
    completed: bool = False

    # ── Execution modes ──
    tdd_mode: bool = False  # TDD: generate tests from acceptance before code
    stream_enabled: bool = False  # real-time token-level SSE output
    enable_harness: bool = True  # harness gate: tool auth, rate limit, sandbox safety

    # ── Metadata ──
    context_snapshot_id: str | None = None
    harness_batch_id: str | None = None
    model_config_override: dict | None = None
    mock_mode: str = "off"  # "off" | "golden" | "fix" | "hitl"
    mcp_messages: list[dict] = Field(default_factory=list)
    token_usage: dict[str, int] = Field(default_factory=dict)
    node_timings: Annotated[dict[str, float], _merge_dicts] = Field(default_factory=dict)

    model_config = ConfigDict(arbitrary_types_allowed=True)
