"""Helper functions extracted from ``agent.py`` to keep the route handlers focused.

These are pure functions that don't depend on the FastAPI router or request context.
"""

from __future__ import annotations

from app.orchestration.state import CorrectionRecord as _CorrectionRecord


def ok(data: dict | list) -> dict:
    """Wrap response data in a unified ``{code, msg, data}`` envelope."""
    return {"code": 0, "msg": "success", "data": data}


def serialize_correction_history(state) -> list[dict]:
    """Serialize correction_history with proper model_dump for CorrectionRecord entries."""
    return [
        r.model_dump() if isinstance(r, _CorrectionRecord) else r
        for r in state.correction_history
    ]


def state_summary(state) -> dict:
    """Small payload for fast frontend polling."""
    if state is None:
        return {"completed": False, "error": "State not found"}
    return {
        "task_id": state.task_id,
        "requirement": state.requirement,
        "current_stage": state.current_stage,
        "completed": state.completed,
        "clarification_active": state.clarification_active,
        "clarification_questions": state.clarification_questions,
        "correction_active": state.correction_active,
        "hitl_active": state.hitl_active,
        "fix_count": state.fix_count,
        "agent_confidences": state.agent_confidences,
        "arbitration_report": state.arbitration_report,
        "correction_history": serialize_correction_history(state),
        "node_timings": state.node_timings,
        "token_usage": state.token_usage,
        "test_results": state.test_results,
        "delivery_self_check": state.delivery_self_check,
        "package_manifest": state.package_manifest,
        "package_verification": state.package_verification,
        "error": state.error,
        "error_info": state.error_info,
        "package_zip_path": state.package_zip_path,
        "package_version": state.package_version,
    }


def inject_mock_responses(mock_mode: str) -> list:
    """Build a pre-scripted response queue for demo mode."""
    try:
        from tests.fakes.agent_responses import (
            code_dev_pass_t1,
            code_dev_pass_t2,
            code_dev_pass_t3,
            code_dev_pass_t4,
            code_review_must_fix,
            code_review_pass,
            planning_pass,
            static_scan_clean,
            static_scan_vulns,
            unit_test_low_coverage,
            unit_test_pass,
        )
    except ImportError:
        raise ImportError(
            "Mock mode requires the tests/ package to be installed. "
            "Run with mock='off' or ensure tests/ is on PYTHONPATH."
        )

    cd = [code_dev_pass_t1, code_dev_pass_t2, code_dev_pass_t3, code_dev_pass_t4]

    if mock_mode == "hitl":
        return [
            planning_pass(), *(f() for f in cd),
            unit_test_low_coverage(), static_scan_vulns(), code_review_must_fix(),
            '{"conflicts": [], "total_severity": 0.75, "level": "heavy", "next_action": "hitl", "confidence": 0.9}',
        ]
    if mock_mode == "fix":
        scan_or_review_vulns = static_scan_vulns()
        return [
            planning_pass(), *(f() for f in cd),
            unit_test_pass(), scan_or_review_vulns, scan_or_review_vulns,
            '{"conflicts": [{"type": "high_severity_vuln", "severity": 0.7, "involved_roles": ["static_scan_agent"], "detail": "多个critical安全漏洞"}], "total_severity": 0.45, "level": "mild", "next_action": "fix_once", "confidence": 0.8}',
        ]
    # Default: golden path
    return [
        planning_pass(), *(f() for f in cd),
        unit_test_pass(), static_scan_clean(), code_review_pass(),
        '{"conflicts": [], "total_severity": 0.0, "level": "pass", "next_action": "pass", "confidence": 0.9}',
    ]
