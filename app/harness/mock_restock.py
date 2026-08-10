"""Mock response restocking for resume_pipeline.

Extracted from ``resume_pipeline()`` (N19) so the response-building chain
doesn't live inline in the endpoint handler.  New mock scenarios can be
added here without touching the route layer.
"""

from __future__ import annotations


def _restock_mock_responses(
    *,
    confirmed: bool = False,
    target_node: str = "",
    fix_scope_value: str = "",
) -> list[str]:
    """Return ordered LLM response strings for the mock resume leg.

    Parameters
    ----------
    confirmed:
        Whether the user confirmed (accepts) the arbitration result.
    target_node:
        The LangGraph node the correction plan routes to first
        (``"unit_test"``, ``"static_scan"``, ``"code_review"``, ``"code_dev"``).
    fix_scope_value:
        Raw ``FixScope`` value from the request (``"doc_only"`` / ``"config"``
        skip the full pipeline).
    """
    try:
        from tests.fakes.agent_responses import (
            code_dev_pass_t1,
            code_dev_pass_t2,
            code_dev_pass_t3,
            code_dev_pass_t4,
            code_review_pass,
            doc_gen_pass,
            static_scan_clean,
            unit_test_pass,
        )
    except ImportError:
        raise ImportError(
            "Mock mode requires the tests/ package to be installed."
        )

    pass_arbitration = (
        '{"conflicts": [], "total_severity": 0.0,'
        ' "level": "pass", "next_action": "pass", "confidence": 0.9}'
    )

    # ── Short-circuit paths ──
    if confirmed or fix_scope_value in ("doc_only", "config"):
        return [doc_gen_pass()]

    # ── Node-targeted paths ──
    if target_node == "unit_test":
        return [
            unit_test_pass(),
            static_scan_clean(),
            code_review_pass(),
            pass_arbitration,
        ]
    if target_node == "static_scan":
        return [static_scan_clean(), pass_arbitration]
    if target_node == "code_review":
        return [code_review_pass(), pass_arbitration]
    if target_node == "code_dev":
        return [
            code_dev_pass_t1(),
            code_dev_pass_t2(),
            code_dev_pass_t3(),
            code_dev_pass_t4(),
            unit_test_pass(),
            static_scan_clean(),
            code_review_pass(),
            pass_arbitration,
        ]

    # ── Default: full correction ──
    return [
        unit_test_pass(),
        static_scan_clean(),
        code_review_pass(),
        pass_arbitration,
    ]
