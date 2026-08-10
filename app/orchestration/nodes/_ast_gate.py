"""Shared AST syntax gate — used by code_dev and unit_test nodes.

Validates generated Python files with ``ast.parse()`` and attempts LLM
self-repair on SyntaxError.  Extracted from the 4 duplicate copies that
previously existed across ``code_dev.py`` and ``unit_test.py``.
"""

from __future__ import annotations

import ast
import logging
from typing import Any

from app.orchestration.nodes.base import NodeContext, execute_agent_with_retry

logger = logging.getLogger(__name__)

_MAX_ATTEMPTS = 2


async def apply_ast_gate(
    files: list[dict],
    nctx: NodeContext,
    task_id: str,
    agent_role: str = "code_dev_agent",
    file_kind: str = "code",
    *,
    repair: bool = True,
) -> list[dict]:
    """Validate every ``.py`` file in *files* with ``ast.parse()``.

    When *repair* is True (default), the gate calls the LLM for a one-shot fix
    on the first SyntaxError.  A second failure annotates the file content with
    a ``# SYNTAX ERROR`` marker so downstream nodes can still observe the
    broken state.

    When *repair* is False, errors are annotated immediately without LLM retry.

    Returns the same list (mutated in place) for convenience.
    """
    max_attempts = _MAX_ATTEMPTS if repair else 1
    agent = None
    if repair:
        agent = nctx.agents.get(agent_role) or nctx.agents.get("code_dev_agent")
        if agent is None:
            logger.warning("ast_gate: no agent available for role=%s — skipping repair", agent_role)

    for f in files:
        content = f.get("content", "")
        path = f.get("path", "untitled.py")
        if not str(path).endswith(".py"):
            continue  # skip non-Python files (e.g. JSON config)

        for attempt in range(max_attempts):
            try:
                ast.parse(content)
                break  # syntax is clean
            except SyntaxError as exc:
                logger.warning(
                    "ast_gate: syntax error in %s (attempt %d/%d): %s",
                    path, attempt + 1, max_attempts, exc,
                )
                if repair and attempt < max_attempts - 1 and agent is not None:
                    fixed = await _self_debug(nctx, content, str(exc), task_id, agent, file_kind)
                    if fixed:
                        f["content"] = fixed
                        content = fixed  # re-parse on next attempt
                else:
                    f["content"] = (
                        f"# SYNTAX ERROR (unrecovered): {exc}\n"
                        f"# Original content was:\n{content}"
                    )

    return files


async def _self_debug(
    nctx: NodeContext,
    content: str,
    error_msg: str,
    task_id: str,
    agent: Any,
    file_kind: str = "code",
) -> str | None:
    """One-shot LLM repair of a file with a syntax error."""
    kind_label = "测试代码" if file_kind == "test" else "代码"
    try:
        prompt = (
            f"以下 Python {kind_label}有语法错误，请修复后只输出修复后的完整代码。\n\n"
            f"语法错误：{error_msg}\n\n"
            f"原始{kind_label}：\n```python\n{content}\n```\n\n"
            "只输出修复后的 Python 代码，不要包含任何解释。"
        )
        output = await execute_agent_with_retry(
            agent, task_id, "fix syntax error", prompt, "self_debug", max_retries=1,
        )
        if output and output.raw_json:
            files = output.raw_json.get("files", [])
            if files:
                return files[0].get("content", None)
            raw = output.raw_json.get("raw", "")
            if raw:
                return raw
    except Exception:
        logger.warning("ast_gate: self-debug repair failed for %s", file_kind, exc_info=True)
    return None
