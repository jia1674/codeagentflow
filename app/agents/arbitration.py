from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum

from app.agents.base import ARBITRATION_SYSTEM, AgentBase

logger = logging.getLogger(__name__)

HEAVY_THRESHOLD = 0.7
MILD_THRESHOLD = 0.3
TRUST_WINDOW = 5
DEFAULT_TRUST = 0.7

# Domain-specific initial trust scores
AGENT_INITIAL_TRUST = {
    "planning_agent": 0.60,
    "code_dev_agent": 0.65,
    "unit_test_agent": 0.65,
    "static_scan_agent": 0.85,
    "code_review_agent": 0.65,
    "doc_package_agent": 0.75,
}


class ConflictType(str, Enum):
    REQUIREMENT_MISMATCH = "requirement_mismatch"
    TEST_FAILURE = "test_failure"
    MUST_FIX_UNRESOLVED = "must_fix_unresolved"
    HIGH_SEVERITY_VULN = "high_severity_vuln"
    SANDBOX_ERROR = "sandbox_error"
    DEADLOCK = "deadlock"
    EMPTY_OUTPUT = "empty_output"


class RouteAction(str, Enum):
    PASS = "pass"
    FIX_ONCE = "fix_once"
    HITL = "hitl"


@dataclass
class TrustScore:
    agent_role: str
    recent_success_rate: float = DEFAULT_TRUST
    total_executions: int = 0
    decay_factor: float = 1.0

    def __post_init__(self):
        if self.agent_role in AGENT_INITIAL_TRUST and self.total_executions == 0 and self.recent_success_rate == DEFAULT_TRUST:
            self.recent_success_rate = AGENT_INITIAL_TRUST[self.agent_role]

    def record_result(self, success: bool):
        n = min(self.total_executions, TRUST_WINDOW - 1)
        old_weight = n / (n + 1)
        new_weight = 1 / (n + 1)
        delta = 1.0 if success else 0.0
        self.recent_success_rate = round(
            self.recent_success_rate * old_weight + delta * new_weight, 4
        )
        self.total_executions += 1
        # age-based decay
        if self.total_executions > TRUST_WINDOW:
            self.decay_factor = round(self.decay_factor * 0.95, 4)

    def effective_trust(self) -> float:
        return round(self.recent_success_rate * self.decay_factor, 4)


@dataclass
class Conflict:
    type: str
    severity: float
    involved_roles: list[str] = field(default_factory=list)
    weighted_score: float = 0.0
    detail: str = ""
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "type": self.type,
            "severity": self.severity,
            "involved_roles": self.involved_roles,
            "weighted_score": self.weighted_score,
            "detail": self.detail,
            "evidence": self.evidence,
        }


@dataclass
class ConflictReport:
    task_id: str = ""
    conflicts: list[Conflict] = field(default_factory=list)
    total_severity: float = 0.0
    level: str = "pass"
    next_action: str = "pass"
    agent_trust_snapshot: dict = field(default_factory=dict)
    confidence: float = 0.8
    suggested_fix: str = ""

    @property
    def is_pass(self) -> bool:
        return self.next_action == RouteAction.PASS

    @property
    def is_fix_once(self) -> bool:
        return self.next_action == RouteAction.FIX_ONCE

    @property
    def is_hitl(self) -> bool:
        return self.next_action == RouteAction.HITL

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "conflicts": [c.to_dict() for c in self.conflicts],
            "total_severity": self.total_severity,
            "level": self.level,
            "next_action": self.next_action,
            "agent_trust_snapshot": self.agent_trust_snapshot,
            "confidence": self.confidence,
            "suggested_fix": self.suggested_fix,
        }


class ArbitrationEngine:
    """Rule-engine portion of arbitration — four-dimension conflict detection + weighted scoring."""

    def __init__(self):
        self._deadlock_history: dict[str, int] = {}

    def detect(
        self,
        agent_outputs: list,
        trust_scores: dict[str, TrustScore],
        original_requirement: str,
        task_id: str,
        acceptance_text: str = "",
    ) -> ConflictReport:
        conflicts: list[Conflict] = []

        # Dimension 0: empty output detection — flag agents that produced no data
        conflicts.extend(self._check_empty_outputs(agent_outputs))

        # Dimension 1: requirement match — flag if LLM-based code review found must-fix items
        conflicts.extend(self._check_requirement_match(agent_outputs, original_requirement))

        # Dimension 1.5: acceptance coverage — verify planning acceptance criteria
        if acceptance_text and acceptance_text != "（无验收标准）":
            conflicts.extend(self._check_acceptance_coverage(agent_outputs, acceptance_text))

        # Dimension 2: output consistency — rule engine
        conflicts.extend(self._check_output_consistency(agent_outputs))

        # Dimension 3: runtime validation — sandbox errors
        conflicts.extend(self._check_runtime(agent_outputs))

        # Dimension 4: deadlock — same conflict type ≥ 2 consecutive times
        conflicts.extend(self._check_deadlock(conflicts, task_id))

        # Weighted scoring
        for c in conflicts:
            involved = [a for a in agent_outputs if a.agent_role in c.involved_roles]
            if involved:
                c.weighted_score = sum(
                    a.confidence * trust_scores.get(a.agent_role, TrustScore(a.agent_role)).effective_trust()
                    for a in involved
                ) / len(involved)
            else:
                c.weighted_score = c.severity

        total_severity = sum(c.weighted_score * c.severity for c in conflicts)

        # Route
        if total_severity >= HEAVY_THRESHOLD:
            level, action = "heavy", RouteAction.HITL
        elif total_severity >= MILD_THRESHOLD:
            level, action = "mild", RouteAction.FIX_ONCE
        else:
            level, action = "pass", RouteAction.PASS

        trust_snapshot = {
            role: {
                "recent_success_rate": ts.recent_success_rate,
                "decay_factor": ts.decay_factor,
                "effective_trust": ts.effective_trust(),
            }
            for role, ts in trust_scores.items()
        }

        # Generate rule-based suggested_fix from top conflicts
        suggested = ""
        if conflicts:
            top = conflicts[0]
            ctype = top.type
            evidence = top.evidence or {}
            if ctype == "high_severity_vuln":
                issues = evidence.get("issues", [])
                if issues:
                    first = issues[0]
                    suggested = f"修复 {first.get('file', '?')} 第{first.get('line', '?')}行的安全问题: {first.get('message', '')[:100]}"
            elif ctype == "test_failure":
                suggested = "补充通过率不足的测试用例，优先覆盖验收标准中的核心场景"
            elif ctype == "requirement_mismatch":
                must_fix = evidence.get("must_fix", [])
                if must_fix:
                    first = must_fix[0]
                    suggested = f"修复 {first.get('file', '?')}: {first.get('reason', '')[:100]}"
                else:
                    suggested = "对照原始需求，补充缺失的功能实现"
            elif ctype == "empty_output":
                suggested = f"检查 {', '.join(top.involved_roles[:2])} 的输入上下文是否完整，确保 LLM 正常响应"
            else:
                suggested = top.detail[:200] if top.detail else "查看仲裁报告详情进行针对性修复"

        return ConflictReport(
            task_id=task_id,
            conflicts=conflicts,
            total_severity=round(total_severity, 4),
            level=level,
            next_action=action.value,
            agent_trust_snapshot=trust_snapshot,
            suggested_fix=suggested,
        )

    CRITICAL_ROLES = ["code_dev_agent", "unit_test_agent", "static_scan_agent", "code_review_agent"]

    def _check_empty_outputs(self, agent_outputs: list) -> list[Conflict]:
        """Detect agents that produced truly empty output ({} or None) — not clean-but-valid."""
        conflicts = []
        empty_roles = []
        for role in self.CRITICAL_ROLES:
            a = next((o for o in agent_outputs if o.agent_role == role), None)
            if a is None:
                empty_roles.append(role)
                continue
            content = a.output_content or {}
            # Only flag truly empty dicts — a dict with keys like {"issues": []} is valid
            if not content or content == {}:
                empty_roles.append(role)
        if empty_roles:
            if len(empty_roles) >= 3:
                sev, detail = 0.95, f"严重错误：{len(empty_roles)} 个核心 Agent（{', '.join(empty_roles)}）输出为空，流水线可能未正常执行"
            elif len(empty_roles) == 2:
                sev, detail = 0.8, f"两个核心 Agent（{', '.join(empty_roles)}）输出为空"
            else:
                sev, detail = 0.5, f"Agent {empty_roles[0]} 输出为空"
            conflicts.append(Conflict(
                type=ConflictType.EMPTY_OUTPUT,
                severity=sev,
                involved_roles=empty_roles,
                detail=detail,
                evidence={"empty_roles": empty_roles, "total_critical": len(self.CRITICAL_ROLES)},
            ))
        return conflicts

    def _check_requirement_match(self, agent_outputs: list, requirement: str) -> list[Conflict]:
        conflicts = []
        for a in agent_outputs:
            if a.agent_role == "code_review_agent":
                content = a.output_content or {}
                must_fix = content.get("must_fix", [])
                if must_fix:
                    reasons = ", ".join(m.get("reason", "") for m in must_fix[:5])
                    conflicts.append(Conflict(
                        type=ConflictType.REQUIREMENT_MISMATCH,
                        severity=min(0.8, 0.3 + 0.1 * len(must_fix)),
                        involved_roles=["code_review_agent", "code_dev_agent"],
                        detail=f"评审发现 {len(must_fix)} 个必须修复项：{reasons}",
                        evidence={"must_fix": must_fix},
                    ))
            if a.agent_role == "code_dev_agent":
                if a.confidence < 0.5:
                    conflicts.append(Conflict(
                        type=ConflictType.REQUIREMENT_MISMATCH,
                        severity=0.6,
                        involved_roles=["code_dev_agent"],
                        detail=f"代码开发 Agent 自信度偏低 ({a.confidence})",
                    ))
        return conflicts

    def _check_acceptance_coverage(self, agent_outputs: list, acceptance_text: str) -> list[Conflict]:
        """Compare planning acceptance criteria against code_dev output coverage."""
        conflicts = []
        cd = next((a for a in agent_outputs if a.agent_role == "code_dev_agent"), None)
        if not cd:
            return conflicts

        files = (cd.output_content or {}).get("files", [])
        if not files:
            return conflicts

        # Collect all defined symbols from generated code
        import re
        generated_symbols = set()
        for f in files:
            content = f.get("content", "")
            # Extract class and function definitions
            for m in re.finditer(r"^\s*(?:async\s+)?def\s+(\w+)", content, re.MULTILINE):
                generated_symbols.add(m.group(1))
            for m in re.finditer(r"^\s*class\s+(\w+)", content, re.MULTILINE):
                generated_symbols.add(m.group(1))

        # Parse acceptance lines: format "- [T<N>] <phase>: <criteria>"
        uncovered = []
        for line in acceptance_text.split("\n"):
            line = line.strip()
            if not line.startswith("- [T"):
                continue
            # Check if any key terms from acceptance appear in generated symbols
            # Simple heuristic: extract quoted identifiers or CamelCase words
            quoted = re.findall(r"`([^`]+)`", line)
            accept_terms = set(quoted)
            if accept_terms and not (accept_terms & generated_symbols):
                uncovered.append(line)

        if uncovered:
            conflicts.append(Conflict(
                type=ConflictType.REQUIREMENT_MISMATCH,
                severity=min(0.6, 0.2 + 0.1 * len(uncovered)),
                involved_roles=["planning_agent", "code_dev_agent"],
                detail=f"验收标准未覆盖：{len(uncovered)} 项验收条件在代码中未发现对应实现 ({'; '.join(u[:80] for u in uncovered[:3])}{'...' if len(uncovered) > 3 else ''})",
                evidence={"uncovered_count": len(uncovered), "samples": uncovered[:5]},
            ))

        return conflicts

    def _check_output_consistency(self, agent_outputs: list) -> list[Conflict]:
        conflicts = []
        ut = next((a for a in agent_outputs if a.agent_role == "unit_test_agent"), None)
        if ut:
            content = ut.output_content or {}
            coverage = content.get("coverage_estimate", 1.0)
            if isinstance(coverage, (int, float)) and coverage < 0.6:
                conflicts.append(Conflict(
                    type=ConflictType.TEST_FAILURE,
                    severity=0.5 + (0.6 - coverage),
                    involved_roles=["unit_test_agent", "code_dev_agent"],
                    detail=f"单测覆盖估计仅 {coverage:.0%}，低于 60% 阈值",
                    evidence={"coverage_estimate": coverage},
                ))

        ss = next((a for a in agent_outputs if a.agent_role == "static_scan_agent"), None)
        if ss:
            content = ss.output_content or {}
            issues = content.get("issues", [])
            high_count = content.get("high_severity_count", 0)
            if isinstance(high_count, (int, float)) and high_count > 0:
                high_issues = [i for i in issues if i.get("severity") == "high"]
                issue_details = []
                for i in high_issues[:10]:
                    issue_details.append({
                        "file": i.get("file", ""),
                        "line": i.get("line", ""),
                        "rule": i.get("rule", ""),
                        "message": i.get("message", ""),
                        "severity": i.get("severity", "high"),
                    })
                conflicts.append(Conflict(
                    type=ConflictType.HIGH_SEVERITY_VULN,
                    severity=min(0.9, 0.4 + 0.15 * high_count),
                    involved_roles=["static_scan_agent", "code_dev_agent"],
                    detail=f"静态扫描发现 {high_count} 个高危问题：{'; '.join(i['rule'] for i in issue_details[:5])}",
                    evidence={"high_count": high_count, "issues": issue_details},
                ))
            elif issues:
                med_high = [i for i in issues if i.get("severity") in ("high", "medium")]
                if len(med_high) >= 3:
                    issue_details = []
                    for i in med_high[:10]:
                        issue_details.append({
                            "file": i.get("file", ""),
                            "line": i.get("line", ""),
                            "rule": i.get("rule", ""),
                            "message": i.get("message", ""),
                            "severity": i.get("severity", ""),
                        })
                    conflicts.append(Conflict(
                        type=ConflictType.MUST_FIX_UNRESOLVED,
                        severity=0.35,
                        involved_roles=["static_scan_agent", "code_dev_agent"],
                        detail=f"存在 {len(med_high)} 个中高危扫描问题：{'; '.join(i['rule'] for i in issue_details[:5])}",
                        evidence={"scan_issues": issue_details},
                    ))

        cr = next((a for a in agent_outputs if a.agent_role == "code_review_agent"), None)
        if cr:
            content = cr.output_content or {}
            must_fix = content.get("must_fix", [])
            if must_fix:
                reasons = ", ".join(m.get("reason", "") for m in must_fix[:5])
                conflicts.append(Conflict(
                    type=ConflictType.MUST_FIX_UNRESOLVED,
                    severity=min(0.7, 0.3 + 0.15 * len(must_fix)),
                    involved_roles=["code_review_agent", "code_dev_agent"],
                    detail=f"评审标记 {len(must_fix)} 个必须修复项未处理：{reasons}",
                    evidence={"must_fix": must_fix},
                ))

        return conflicts

    def _check_runtime(self, agent_outputs: list) -> list[Conflict]:
        conflicts = []
        for a in agent_outputs:
            content = a.output_content or {}
            sandbox_error = content.get("sandbox_error") or content.get("runtime_error")
            if sandbox_error:
                conflicts.append(Conflict(
                    type=ConflictType.SANDBOX_ERROR,
                    severity=0.75,
                    involved_roles=[a.agent_role],
                    detail=str(sandbox_error)[:500],
                    evidence={"sandbox_error": str(sandbox_error)[:500]},
                ))
        return conflicts

    def _check_deadlock(self, current_conflicts: list[Conflict], task_id: str) -> list[Conflict]:
        conflicts = []
        for c in current_conflicts:
            # Granular key: task_id + type + first file + first rule (if evidence present)
            file_tag = ""
            if c.evidence:
                issues = c.evidence.get("issues", []) or c.evidence.get("must_fix", []) or c.evidence.get("uncovered", [])
                if issues and isinstance(issues, list) and len(issues) > 0:
                    first = issues[0]
                    if isinstance(first, dict):
                        file_tag = f":{first.get('file', first.get('rule', ''))}"
                        rule_tag = first.get("rule", "")
                        if rule_tag:
                            file_tag = f":{file_tag}:{rule_tag}"
            key = f"{task_id}:{c.type}{file_tag}"
            self._deadlock_history[key] = self._deadlock_history.get(key, 0) + 1
            if self._deadlock_history[key] >= 2:
                conflicts.append(Conflict(
                    type=ConflictType.DEADLOCK,
                    severity=0.85,
                    involved_roles=c.involved_roles,
                    detail=f"冲突类型 '{c.type}'（{file_tag.lstrip(':') or '无文件信息'}）连续出现 {self._deadlock_history[key]} 次，触发死锁保护",
                    evidence={"consecutive_count": self._deadlock_history[key], "deadlock_key": key, "original_conflict": c.to_dict()},
                ))
        return conflicts

    def clear_deadlock_history(self, task_id: str | None = None):
        if task_id:
            keys = [k for k in self._deadlock_history if k.startswith(task_id)]
            for k in keys:
                del self._deadlock_history[k]
        else:
            self._deadlock_history.clear()


class ArbitrationAgent(AgentBase):
    """Arbitration Agent V2 — confidence-weighted voting + trust decay + 4-dimension detection + 3-level routing."""

    def __init__(self, llm_manager=None, observer=None, prompt_version: str | None = None):
        super().__init__("arbitration_agent", ARBITRATION_SYSTEM, llm_manager, observer, prompt_version)
        self.engine = ArbitrationEngine()

    async def arbitrate(
        self,
        task_id: str,
        agent_outputs: list,
        trust_scores: dict[str, TrustScore],
        original_requirement: str,
        acceptance_context: str = "",
        scan_context: str = "",
        review_context: str = "",
    ) -> ConflictReport:
        # Rule-engine phase: four-dimension detection + weighted scoring
        report = self.engine.detect(
            agent_outputs=agent_outputs,
            trust_scores=trust_scores,
            original_requirement=original_requirement,
            task_id=task_id,
            acceptance_text=acceptance_context,
        )

        # LLM phase: semantic check on requirement-mismatch conflicts only
        if report.total_severity >= MILD_THRESHOLD and self.llm:
            try:
                llm_report = await self._llm_semantic_check(
                    task_id, agent_outputs, original_requirement, report,
                    acceptance_context, scan_context, review_context,
                )
                if llm_report:
                    report = self._merge_reports(report, llm_report)
            except Exception:
                logger.exception("LLM semantic check failed, using rule-engine report only")

        return report

    async def _llm_semantic_check(
        self,
        task_id: str,
        agent_outputs: list,
        requirement: str,
        rule_report: ConflictReport,
        acceptance_context: str = "",
        scan_context: str = "",
        review_context: str = "",
    ) -> ConflictReport | None:
        output_summaries = []
        for a in agent_outputs:
            content = a.output_content or {}
            role = a.agent_role
            # Use richer summaries for each agent
            if role == "static_scan_agent":
                high = content.get("high_severity_count", 0)
                issues = content.get("issues", [])
                summary = content.get("summary", f"{len(issues)} issues, {high} critical/high")
            elif role == "unit_test_agent":
                cov = content.get("coverage_estimate", "N/A")
                tests = content.get("tests", [])
                summary = f"coverage={cov}, {len(tests)} test file(s)"
            elif role == "code_review_agent":
                score = content.get("overall_score", "N/A")
                must_fix_count = len(content.get("must_fix", []))
                reviews_count = len(content.get("reviews", []))
                summary = f"score={score}, {reviews_count} reviews, {must_fix_count} must_fix"
            elif role == "planning_agent":
                subs = content.get("sub_tasks", [])
                summary = content.get("architecture_notes", str(content)[:200])
            elif role == "code_dev_agent":
                files = content.get("files", [])
                summary = content.get("summary", f"{len(files)} file(s) generated")
            else:
                summary = content.get("summary") or content.get("overall_score") or str(content)[:300]
            output_summaries.append(f"[{role}] confidence={a.confidence:.2f}: {summary}")

        conflicts_text = "\n".join(
            f"- [{c.type}] severity={c.severity:.2f}: {c.detail}" for c in rule_report.conflicts
        ) if rule_report.conflicts else "（规则引擎未检测到冲突）"

        prompt = (
            f"## 原始需求\n{requirement[:2000]}\n\n"
            f"## 验收标准\n{acceptance_context or '（无验收标准）'}\n\n"
            f"## Agent 输出摘要\n{chr(10).join(output_summaries)}\n\n"
            f"## 规则引擎初步结果\n"
            f"total_severity={rule_report.total_severity:.3f}, level={rule_report.level}, next_action={rule_report.next_action}\n"
            f"{conflicts_text}\n\n"
            f"请执行语义层面的需求匹配度检查，对照验收标准逐条比对。\n"
            f"同时生成 suggested_fix 字段：用中文给出1-3条可操作的修复建议，格式如'修复xx文件第xx行的xx问题'。\n"
            f"输出 JSON 格式，包含 conflicts、total_severity、level、next_action、suggested_fix 字段。"
        )

        output = await self.execute(
            task_id=task_id,
            task_requirement=requirement[:500],
            prompt=prompt,
        )

        content = output.output_content or {}
        if not content or "raw" in content:
            return None

        conflicts_data = content.get("conflicts", [])
        extra_conflicts = []
        for cdata in conflicts_data:
            extra_conflicts.append(Conflict(
                type=cdata.get("type", ConflictType.REQUIREMENT_MISMATCH),
                severity=float(cdata.get("severity", 0.5)),
                involved_roles=cdata.get("involved_roles", []),
                detail=cdata.get("detail", ""),
                evidence=cdata.get("evidence", {}),
            ))

        return ConflictReport(
            task_id=task_id,
            conflicts=extra_conflicts,
            total_severity=float(content.get("total_severity", 0)),
            level=content.get("level", "pass"),
            next_action=content.get("next_action", "pass"),
            confidence=output.confidence,
            suggested_fix=content.get("suggested_fix", ""),
        )

    def _merge_reports(self, rule: ConflictReport, llm: ConflictReport) -> ConflictReport:
        # Build index of rule-engine conflicts by type
        rule_by_type: dict[str, Conflict] = {c.type: c for c in rule.conflicts}

        for c in llm.conflicts:
            if c.type in rule_by_type:
                existing = rule_by_type[c.type]
                # LLM can upgrade severity but not downgrade below rule engine's
                if c.severity > existing.severity:
                    existing.severity = c.severity
                    existing.detail = c.detail or existing.detail
                    existing.evidence = {**existing.evidence, **c.evidence}
                # LLM can suggest different involved_roles
                if c.involved_roles and set(c.involved_roles) - set(existing.involved_roles):
                    existing.involved_roles = list(set(existing.involved_roles) | set(c.involved_roles))
            else:
                # New conflict type from LLM
                rule.conflicts.append(c)

        # Recalculate total severity
        all_sev = sum(c.weighted_score * c.severity for c in rule.conflicts)
        rule.total_severity = round(max(rule.total_severity, all_sev, llm.total_severity), 4)

        # LLM may suggest a different routing
        if llm.total_severity > rule.total_severity and llm.next_action:
            rule.level = llm.level
            rule.next_action = llm.next_action
        else:
            # Re-evaluate routing based on merged total
            if rule.total_severity >= HEAVY_THRESHOLD:
                rule.level, rule.next_action = "heavy", RouteAction.HITL.value
            elif rule.total_severity >= MILD_THRESHOLD:
                rule.level, rule.next_action = "mild", RouteAction.FIX_ONCE.value
            else:
                rule.level, rule.next_action = "pass", RouteAction.PASS.value

        rule.confidence = round((rule.confidence + llm.confidence) / 2, 4)
        if llm.suggested_fix:
            rule.suggested_fix = llm.suggested_fix
        return rule

    def record_arbitration_result(
        self,
        trust_scores: dict[str, TrustScore],
        report: ConflictReport,
    ):
        """Update trust scores based on arbitration outcome."""
        for role, ts in trust_scores.items():
            if report.is_pass:
                ts.record_result(True)
            elif report.is_hitl:
                involved = any(
                    role in c.involved_roles for c in report.conflicts
                )
                ts.record_result(not involved)
            # fix_once: neutral, don't update

    def clear_history(self, task_id: str | None = None):
        self.engine.clear_deadlock_history(task_id)
