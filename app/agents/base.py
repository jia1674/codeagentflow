from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from app.agents.contracts import validate_agent_output
from app.agents.prompts import (
    ARBITRATION_SYSTEM,
    CLARIFY_SYSTEM,
    CODE_DEV_SYSTEM,
    CODE_REVIEW_SYSTEM,
    DOC_GEN_SYSTEM,
    PLANNING_SYSTEM,
    STATIC_SCAN_SYSTEM,
    UNIT_TEST_SYSTEM,
    load_prompt,
)

logger = logging.getLogger(__name__)



@dataclass
class AgentOutput:
    """Standardized agent output — all agents produce this structure."""
    agent_role: str
    output_content: Any
    confidence: float
    raw_json: dict = field(default_factory=dict)
    duration_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0


class AgentBase:
    """Base class for all agents — provides LLM call + JSON parsing."""

    def __init__(
        self,
        role: str,
        system_prompt: str,
        llm_manager=None,
        observer=None,
        prompt_version: str | None = None,
    ):
        prompt_template = load_prompt(role, system_prompt, prompt_version)
        self.role = role
        self.system_prompt = prompt_template.system_prompt
        self.prompt_version = prompt_template.version
        self.prompt_source = prompt_template.source_path
        self.llm = llm_manager
        self.obs = observer

    async def execute(
        self,
        task_id: str,
        task_requirement: str,
        prompt: str,
        provider: str | None = None,
    ) -> AgentOutput:
        """Call LLM with system prompt + context + task, return structured output."""
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": prompt},
        ]

        start = time.time()
        content, usage = await self.llm.chat(
            messages=messages,
            provider=provider,
            temperature=0.2,
            max_tokens=4096,
            task_id=task_id,
            agent_role=self.role,
        )
        elapsed = (time.time() - start) * 1000

        return self._parse_output_and_log(content, usage, elapsed, task_id, prompt)

    async def execute_stream(
        self,
        task_id: str,
        task_requirement: str,
        prompt: str,
        provider: str | None = None,
        event_bus=None,
    ) -> AgentOutput:
        """Execute agent with token-level streaming via EventBus side-band.

        Publishes ``agent_started`` / ``agent_token`` / ``agent_finished`` events
        while the LLM streams.  JSON extraction happens on the accumulated text
        — identical to the non-streaming path.
        """
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": prompt},
        ]

        start = time.time()

        # Publish start event
        if event_bus:
            try:
                await event_bus.publish(task_id, {
                    "event": "agent_started",
                    "agent_role": self.role,
                    "node": task_requirement[:80],
                })
            except Exception:
                logger.warning("%s: EventBus agent_started publish failed", self.role, exc_info=True)

        q = await self.llm.chat_stream(
            messages=messages,
            provider=provider,
            temperature=0.2,
            max_tokens=4096,
        )

        accumulated = ""
        token_count = 0
        usage = {}
        stream_error = None

        while True:
            try:
                item = await q.get()
            except Exception:
                break

            if "error" in item:
                stream_error = item["error"]
                break

            if "done" in item:
                accumulated = item.get("accumulated", accumulated)
                usage = item.get("usage", {})
                break

            if "token" in item:
                token = item["token"]
                accumulated += token
                token_count += 1
                if event_bus:
                    try:
                        await event_bus.publish(task_id, {
                            "event": "agent_token",
                            "agent_role": self.role,
                            "token_delta": token,
                            "token_count": token_count,
                            "is_final": False,
                        })
                    except Exception:
                        logger.warning("%s: EventBus token event publish failed", self.role, exc_info=True)

        if stream_error:
            raise RuntimeError(f"Streaming error for {self.role}: {stream_error}")

        elapsed = (time.time() - start) * 1000

        # Publish final token event
        if event_bus:
            try:
                await event_bus.publish(task_id, {
                    "event": "agent_token",
                    "agent_role": self.role,
                    "token_delta": "",
                    "token_count": token_count,
                    "is_final": True,
                })
            except Exception:
                logger.warning("%s: EventBus final token event publish failed", self.role, exc_info=True)

        # JSON extraction from accumulated text — shared with execute()
        return self._parse_output_and_log(accumulated, usage, elapsed, task_id, prompt)

    def _parse_output_and_log(
        self, raw_text: str, usage: dict, elapsed_ms: float, task_id: str, prompt: str,
    ) -> AgentOutput:
        """Shared output parsing: JSON extraction + contract validation + observer log.

        Called by both ``execute()`` and ``execute_stream()`` to avoid the 60%
        duplicated code that previously existed between them.
        """
        # ── JSON extraction + contract validation ──
        try:
            parsed = self._extract_json(raw_text)
            parsed, contract_errors = validate_agent_output(self.role, parsed)
            if contract_errors:
                logger.warning("%s contract errors: %s", self.role, "; ".join(contract_errors))
            confidence = float(parsed.get("confidence", 0.7))
        except Exception:
            logger.warning("%s: JSON parse failed, using raw text", self.role)
            parsed = {"raw": raw_text}
            confidence = 0.5

        # ── Observer log (best-effort) ──
        if self.obs:
            try:
                self.obs.log_agent_call(
                    task_id=task_id,
                    agent_role=self.role,
                    status="completed",
                    prompt=prompt,
                    output=raw_text,
                    duration_ms=elapsed_ms,
                    input_tokens=usage.get("input_tokens", 0),
                    output_tokens=usage.get("output_tokens", 0),
                )
            except Exception:
                logger.warning("%s: observer log_agent_call failed", self.role, exc_info=True)

        return AgentOutput(
            agent_role=self.role,
            output_content=parsed,
            confidence=min(1.0, max(0.0, confidence)),
            raw_json=parsed,
            duration_ms=elapsed_ms,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
        )

    @staticmethod
    def _extract_json(text: str) -> dict:
        """Robust JSON extraction from LLM output — handles markdown code fences."""
        # Try direct parse first
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # Try ```json block
        m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
        if m:
            try:
                return json.loads(m.group(1))
            except json.JSONDecodeError:
                pass

        # Try { ... } block with brace counting for nested objects
        start = text.find("{")
        if start >= 0:
            depth = 0
            for i in range(start, len(text)):
                ch = text[i]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(text[start:i + 1])
                        except json.JSONDecodeError:
                            pass
                        break

        # P3-3: log malformed JSON so operators can diagnose LLM output quality
        logger = logging.getLogger(__name__)
        logger.warning(
            "Agent output could not be parsed as JSON (first 200 chars): %s",
            text[:200],
        )
        return {"raw": text}


# ── Role → system prompt mapping (replaces 7 boilerplate subclasses) ──
#
# IMPORTANT: when adding a new agent role, update ALL THREE registries:
#   1. _ROLE_SYSTEM_PROMPTS  (this file)   — role → system prompt
#   2. CONTRACTS             (contracts.py) — role → Output schema (Pydantic)
#   3. ROLE_CHECKERS         (self_check.py) — role → self-check function
#
# The clarify_agent is intentionally absent from CONTRACTS + ROLE_CHECKERS
# because it produces free-form Q&A output that doesn't fit a fixed schema.

_ROLE_SYSTEM_PROMPTS: dict[str, str] = {
    "clarify_agent": CLARIFY_SYSTEM,
    "planning_agent": PLANNING_SYSTEM,
    "code_dev_agent": CODE_DEV_SYSTEM,
    "unit_test_agent": UNIT_TEST_SYSTEM,
    "static_scan_agent": STATIC_SCAN_SYSTEM,
    "code_review_agent": CODE_REVIEW_SYSTEM,
    "doc_gen_agent": DOC_GEN_SYSTEM,
    # arbitration_agent intentionally excluded — ArbitrationAgent is a full
    # subclass with extra methods (arbitrate, record_arbitration_result, etc.)
    # so create_agent("arbitration_agent") returns None.
}


# ── Agent factory ──


def create_agent(role: str, llm_manager=None, observer=None, prompt_version: str | None = None) -> AgentBase | None:
    """Create an agent by role name.  Returns None for unknown or excluded roles.

    Uses the unified ``AgentDescriptor`` registry so that system prompts,
    output schemas, and self-checkers are guaranteed in sync.
    """
    from app.agents.registry import get_agent_registry
    desc = get_agent_registry().get(role)
    if desc is None or not desc.system_prompt:
        return None
    if role == "arbitration_agent":
        from app.agents.arbitration import ArbitrationAgent
        return ArbitrationAgent(llm_manager=llm_manager, observer=observer, prompt_version=prompt_version or "v1")
    return AgentBase(role, desc.system_prompt, llm_manager, observer, prompt_version)
