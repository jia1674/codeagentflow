from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PROMPT_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config" / "prompts"
PROMPT_VERSION_ENV = "CODEAGENTFLOW_PROMPT_VERSION"


@dataclass(frozen=True)
class PromptTemplate:
    role: str
    version: str
    system_prompt: str
    source_path: str = ""


def load_prompt(role: str, fallback: str, version: str | None = None) -> PromptTemplate:
    """Load a versioned system prompt from config/prompts, falling back to code defaults."""
    prompt_version = version or os.getenv(PROMPT_VERSION_ENV, "v1")
    path = PROMPT_CONFIG_DIR / f"{role}.{prompt_version}.yaml"
    if not path.exists():
        return PromptTemplate(role=role, version="builtin", system_prompt=fallback)

    data = _read_yaml(path)
    loaded_role = str(data.get("role") or role)
    loaded_version = str(data.get("version") or prompt_version)
    system_prompt = str(data.get("system_prompt") or fallback)
    return PromptTemplate(
        role=loaded_role,
        version=loaded_version,
        system_prompt=system_prompt,
        source_path=str(path),
    )


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Prompt file must contain a YAML mapping: {path}")
    return data
