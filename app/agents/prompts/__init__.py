from __future__ import annotations

# ── Re-export all prompt constants ──
from app.agents.prompts.arbitration import ARBITRATION_SYSTEM
from app.agents.prompts.clarify import CLARIFY_SYSTEM
from app.agents.prompts.code_dev import CODE_DEV_SYSTEM
from app.agents.prompts.code_review import CODE_REVIEW_SYSTEM
from app.agents.prompts.doc_gen import DOC_GEN_SYSTEM
from app.agents.prompts.planning import PLANNING_SYSTEM
from app.agents.prompts.static_scan import STATIC_SCAN_SYSTEM
from app.agents.prompts.unit_test import UNIT_TEST_SYSTEM

# ── Re-export the prompt loader API ──
from app.agents.prompt_loader import PromptTemplate, load_prompt

__all__ = [
    "ARBITRATION_SYSTEM",
    "CLARIFY_SYSTEM",
    "CODE_DEV_SYSTEM",
    "CODE_REVIEW_SYSTEM",
    "DOC_GEN_SYSTEM",
    "PLANNING_SYSTEM",
    "STATIC_SCAN_SYSTEM",
    "UNIT_TEST_SYSTEM",
    "PromptTemplate",
    "load_prompt",
]
