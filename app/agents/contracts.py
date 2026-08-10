from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class PlanningTask(ContractModel):
    task_id: str = ""
    phase: str = ""
    description: str = ""
    acceptance: str = ""
    files_to_create: list[str] = Field(default_factory=list)
    files_to_modify: list[str] = Field(default_factory=list)
    key_symbols: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    order: int = 0


class PlanningOutput(ContractModel):
    sub_tasks: list[PlanningTask] = Field(default_factory=list)
    tech_stack_guess: str = ""
    architecture_notes: str = ""
    data_models: list[str] = Field(default_factory=list)
    api_endpoints: list[str] = Field(default_factory=list)
    risk_notes: str = ""
    test_plan: list[str] = Field(default_factory=list)
    doc_plan: list[str] = Field(default_factory=list)
    confidence: float = 0.7

    @field_validator("data_models", "api_endpoints", "test_plan", "doc_plan", mode="before")
    @classmethod
    def _coerce_string_list(cls, value: Any) -> list[str]:
        return _coerce_list_of_strings(value)


class GeneratedFile(ContractModel):
    path: str = ""
    content: str = ""

    @field_validator("path", mode="before")
    @classmethod
    def _normalize_path(cls, value: Any) -> str:
        return normalize_generated_path(str(value or ""))


class CodeDevOutput(ContractModel):
    files: list[GeneratedFile] = Field(default_factory=list)
    summary: str = ""
    changed_symbols: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    confidence: float = 0.7

    @model_validator(mode="before")
    @classmethod
    def _coerce_file_variants(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        files = data.get("files")
        if files:
            if isinstance(files, dict):
                return {**data, "files": _files_from_mapping(files)}
            return data

        for key in ("generated_files", "created_files", "modified_files", "outputs"):
            value = data.get(key)
            if value:
                if isinstance(value, dict):
                    return {**data, "files": _files_from_mapping(value)}
                if isinstance(value, list):
                    return {**data, "files": value}

        single = data.get("file")
        if isinstance(single, dict):
            return {**data, "files": [single]}

        path = data.get("path") or data.get("filename") or data.get("file_path")
        content = data.get("content") or data.get("code") or data.get("source_code")
        if path and content is not None:
            return {**data, "files": [{"path": path, "content": content}]}

        code_map = data.get("code")
        if isinstance(code_map, dict):
            return {**data, "files": _files_from_mapping(code_map)}

        return data


class UnitTestOutput(ContractModel):
    tests: list[GeneratedFile] = Field(default_factory=list)
    coverage_estimate: float = 0.0
    test_strategy: str = ""
    confidence: float = 0.7


class ScanIssue(ContractModel):
    file: str = ""
    line: int = 0
    severity: Literal["critical", "high", "medium", "low", "info"] = "info"
    rule: str = ""
    message: str = ""
    fix_hint: str = ""


class StaticScanOutput(ContractModel):
    issues: list[ScanIssue] = Field(default_factory=list)
    summary: str = ""
    high_severity_count: int = 0
    confidence: float = 0.7

    @field_validator("high_severity_count", mode="before")
    @classmethod
    def _default_high_count(cls, value: Any) -> int:
        if value in (None, ""):
            return 0
        return int(value)


class ReviewItem(ContractModel):
    file: str = ""
    line: int = 0
    dimension: str = ""
    level: Literal["critical", "high", "medium", "low", "info"] = "info"
    comment: str = ""
    suggestion: str = ""


class MustFixItem(ContractModel):
    file: str = ""
    line: int | None = None
    level: Literal["critical", "high", "medium", "low", "info"] = "high"
    reason: str = ""


class CodeReviewOutput(ContractModel):
    reviews: list[ReviewItem] = Field(default_factory=list)
    must_fix: list[MustFixItem] = Field(default_factory=list)
    overall_score: float = 0.0
    confidence: float = 0.7


class DocSection(ContractModel):
    title: str = ""
    content: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce_heading(cls, data: Any) -> Any:
        if isinstance(data, dict) and not data.get("title") and data.get("heading"):
            data = {**data, "title": data.get("heading")}
        return data


class DocGenOutput(ContractModel):
    title: str = ""
    project_type: str = ""
    dependencies: list[str] = Field(default_factory=list)
    sections: list[DocSection] = Field(default_factory=list)
    confidence: float = 0.7


class ArbitrationConflict(ContractModel):
    type: str = ""
    severity: float = 0.0
    involved_roles: list[str] = Field(default_factory=list)
    detail: str = ""
    evidence: dict[str, Any] = Field(default_factory=dict)


class ArbitrationOutput(ContractModel):
    conflicts: list[ArbitrationConflict] = Field(default_factory=list)
    total_severity: float = 0.0
    level: Literal["pass", "mild", "heavy"] = "pass"
    next_action: Literal["pass", "fix_once", "hitl"] = "pass"
    suggested_fix: str = ""
    fix_plan: dict[str, Any] | None = None
    confidence: float = 0.7

    @field_validator("suggested_fix", mode="before")
    @classmethod
    def _coerce_suggested_fix(cls, value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            return value
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return str(value)


# ── Input contracts (P2-18: SEMAP protocol-driven engineering) ──


class InputContract(BaseModel):
    """Base class for agent input contracts.

    Each agent defines an ``InputContract`` that validates the state fields
    it depends on BEFORE execution.  If validation fails, the agent is
    skipped with a structured error rather than crashing mid-execution.
    """

    model_config = ConfigDict(extra="allow")

    def validate_dependencies(self, state: dict) -> list[str]:
        """Check that required upstream outputs exist in state.

        Returns a list of missing dependency descriptions (empty = OK).
        Subclasses override ``required_fields`` instead of this method.
        """
        missing: list[str] = []
        for field in self.required_fields():
            if not state.get(field):
                missing.append(f"缺少上游输出: {field}")
        return missing

    @staticmethod
    def required_fields() -> list[str]:
        """Return the list of state field names this agent requires."""
        return []


class PlanningInputContract(InputContract):
    @staticmethod
    def required_fields() -> list[str]:
        return []  # planning is the first node — only needs requirement


class CodeDevInputContract(InputContract):
    @staticmethod
    def required_fields() -> list[str]:
        return ["planning_output"]


class UnitTestInputContract(InputContract):
    @staticmethod
    def required_fields() -> list[str]:
        return ["code_dev_output"]


class StaticScanInputContract(InputContract):
    @staticmethod
    def required_fields() -> list[str]:
        return ["code_dev_output"]


class CodeReviewInputContract(InputContract):
    @staticmethod
    def required_fields() -> list[str]:
        return ["code_dev_output"]


class DocGenInputContract(InputContract):
    @staticmethod
    def required_fields() -> list[str]:
        return ["planning_output"]


class ArbitrationInputContract(InputContract):
    @staticmethod
    def required_fields() -> list[str]:
        return ["unit_test_output", "static_scan_output", "code_review_output"]


# ── Lifecycle hooks (P2-18) ──


class LifecycleHooks(BaseModel):
    """Per-agent lifecycle hooks for SEMAP protocol enforcement.

    Hooks run at node boundaries:
      - ``on_enter``: called BEFORE the agent executes (input validation)
      - ``on_exit``:  called AFTER the agent produces output (output validation)

    Each hook returns ``(ok: bool, issues: list[str])``.
    Both are best-effort — a failing hook logs a warning but does NOT abort
    the pipeline (the arbitration node handles routing).
    """

    model_config = ConfigDict(extra="allow")

    agent_role: str = ""
    input_contract: type[InputContract] | None = None
    output_contract: type[ContractModel] | None = None

    def on_enter(self, state: dict) -> tuple[bool, list[str]]:
        """Validate input state before agent execution."""
        issues: list[str] = []
        if self.input_contract is not None:
            issues = self.input_contract().validate_dependencies(state)
        return not issues, issues

    def on_exit(self, output: dict) -> tuple[bool, list[str]]:
        """Validate agent output after execution."""
        issues: list[str] = []
        if self.output_contract is not None:
            try:
                self.output_contract.model_validate(output)
            except ValidationError as exc:
                issues = [
                    f"{'.'.join(str(p) for p in e.get('loc', ()))}: {e.get('msg', '')}"
                    for e in exc.errors()
                ]
        return not issues, issues


# Per-role lifecycle hooks registry
LIFECYCLE_HOOKS: dict[str, LifecycleHooks] = {
    "planning_agent": LifecycleHooks(
        agent_role="planning_agent",
        input_contract=PlanningInputContract,
        output_contract=PlanningOutput,
    ),
    "code_dev_agent": LifecycleHooks(
        agent_role="code_dev_agent",
        input_contract=CodeDevInputContract,
        output_contract=CodeDevOutput,
    ),
    "unit_test_agent": LifecycleHooks(
        agent_role="unit_test_agent",
        input_contract=UnitTestInputContract,
        output_contract=UnitTestOutput,
    ),
    "static_scan_agent": LifecycleHooks(
        agent_role="static_scan_agent",
        input_contract=StaticScanInputContract,
        output_contract=StaticScanOutput,
    ),
    "code_review_agent": LifecycleHooks(
        agent_role="code_review_agent",
        input_contract=CodeReviewInputContract,
        output_contract=CodeReviewOutput,
    ),
    "doc_gen_agent": LifecycleHooks(
        agent_role="doc_gen_agent",
        input_contract=DocGenInputContract,
        output_contract=DocGenOutput,
    ),
    "arbitration_agent": LifecycleHooks(
        agent_role="arbitration_agent",
        input_contract=ArbitrationInputContract,
        output_contract=ArbitrationOutput,
    ),
}


def check_node_enter(agent_role: str, state: dict) -> tuple[bool, list[str]]:
    """Run the on_enter lifecycle hook for an agent role.

    Called by the orchestrator before dispatching to an agent node.
    Returns ``(ok, issues)``.
    """
    hooks = LIFECYCLE_HOOKS.get(agent_role)
    if hooks is None:
        return True, []
    return hooks.on_enter(state)


def check_node_exit(agent_role: str, output: dict) -> tuple[bool, list[str]]:
    """Run the on_exit lifecycle hook for an agent role.

    Called by the orchestrator after an agent produces output.
    Returns ``(ok, issues)``.
    """
    hooks = LIFECYCLE_HOOKS.get(agent_role)
    if hooks is None:
        return True, []
    return hooks.on_exit(output)


CONTRACTS: dict[str, type[ContractModel]] = {
    "planning_agent": PlanningOutput,
    "code_dev_agent": CodeDevOutput,
    "unit_test_agent": UnitTestOutput,
    "static_scan_agent": StaticScanOutput,
    "code_review_agent": CodeReviewOutput,
    "doc_gen_agent": DocGenOutput,
    "arbitration_agent": ArbitrationOutput,
}


def validate_agent_output(role: str, payload: Any) -> tuple[dict, list[str]]:
    """Validate and normalize an agent JSON payload for downstream consumers.

    Uses the unified ``AgentDescriptor`` registry so the output schema is
    guaranteed to match the role's system prompt and self-checker.
    """
    if not isinstance(payload, dict):
        return {"raw": payload}, [f"{role}: output must be a JSON object"]

    from app.agents.registry import get_agent_registry
    desc = get_agent_registry().get(role)
    if desc is None or desc.output_schema is None:
        # No contract for this role (e.g. clarify_agent) — pass through as-is
        return payload, []

    try:
        normalized = desc.output_schema.model_validate(payload).model_dump(mode="json")
    except ValidationError as exc:
        return {
            "raw": payload,
            "contract_errors": [
                f"{'.'.join(str(part) for part in err.get('loc', ()))}: {err.get('msg', '')}"
                for err in exc.errors()
            ],
        }, [f"{role}: contract validation failed"]

    return normalized, []


def _coerce_list_of_strings(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        value = [value]
    result = []
    for item in value:
        if isinstance(item, str):
            result.append(item)
        elif isinstance(item, dict):
            parts = [str(v) for v in item.values() if v not in (None, "", [], {})]
            result.append(", ".join(parts) if parts else str(item))
        else:
            result.append(str(item))
    return result


def _files_from_mapping(value: dict) -> list[dict[str, str]]:
    files = []
    for path, content in value.items():
        if isinstance(content, dict):
            item = {"path": str(content.get("path") or path), "content": str(content.get("content") or content.get("code") or "")}
        else:
            item = {"path": str(path), "content": str(content)}
        files.append(item)
    return files


def normalize_generated_path(path: str) -> str:
    """Convert common absolute LLM-generated paths to package-relative paths."""
    normalized = path.replace("\\", "/").strip()
    normalized = re.sub(r"^[A-Za-z]:", "", normalized)
    normalized = normalized.lstrip("/")
    for marker in (
        "workdir/",
        "backend/",
        "frontend/",
        "app/",
        "tests/",
        "config/",
        "docs/",
        "requirements.txt",
        "pyproject.toml",
        "README.md",
    ):
        idx = normalized.find(marker)
        if idx >= 0:
            if marker == "workdir/":
                return normalized[idx + len(marker):].lstrip("/")
            return normalized[idx:]
    return normalized
