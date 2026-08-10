from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.llm.token_counter import TokenCounter


@dataclass
class LayerInstant:
    """瞬时会话上下文 — 单次 LLM 调用生命周期，不持久化原文，仅摘要留存"""

    text: str = ""
    token_count: int = 0
    messages: list[dict[str, str]] = field(default_factory=list)

    def add(self, role: str, content: str):
        self.messages.append({"role": role, "content": content})
        self.text = "\n".join(m["content"] for m in self.messages)
        self.token_count = TokenCounter.estimate(self.text)

    def clear(self):
        self.text = ""
        self.token_count = 0
        self.messages.clear()

    def to_dict(self) -> dict:
        return {
            "text": self.text[-2000:],
            "token_count": self.token_count,
        }

    @classmethod
    def from_dict(cls, data: dict) -> LayerInstant:
        layer = cls()
        if data:
            layer.text = data.get("text", "")
            layer.token_count = data.get("token_count", 0)
        return layer


@dataclass
class LayerShort:
    """短期任务上下文 — 当前 task_id 全流程，滑动窗口 3000 token"""

    full_text: str = ""
    entries: list[dict] = field(default_factory=list)
    token_count: int = 0
    is_compressed: bool = False
    compressed_text: str = ""

    MAX_TOKENS = 3000

    def append(self, content: str, source: str = "", metadata: dict | None = None):
        entry = {
            "content": content,
            "source": source,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "metadata": metadata or {},
        }
        self.entries.append(entry)
        self._rebuild()

    def _rebuild(self):
        self.full_text = "\n".join(e["content"] for e in self.entries)
        self.token_count = TokenCounter.estimate(self.full_text)

    def is_over_limit(self) -> bool:
        return self.token_count > self.MAX_TOKENS

    def to_dict(self) -> dict:
        return {
            "full_text": self.full_text,
            "token_count": self.token_count,
            "is_compressed": self.is_compressed,
            "compressed_text": self.compressed_text,
            "entry_count": len(self.entries),
        }

    @classmethod
    def from_dict(cls, data: dict) -> LayerShort:
        layer = cls()
        if data:
            layer.full_text = data.get("full_text", "")
            layer.token_count = data.get("token_count", 0)
            layer.is_compressed = data.get("is_compressed", False)
            layer.compressed_text = data.get("compressed_text", "")
        return layer


@dataclass
class LayerLong:
    """长期知识库上下文 — 系统运行周期，RAG 分片引用 + 规范文档"""

    ref_chunk_ids: list[str] = field(default_factory=list)
    spec_text: str = ""
    chunk_texts: dict[str, str] = field(default_factory=dict)
    token_count: int = 0

    MAX_TOKENS = 1200

    def add_chunks(self, chunks: list[dict]):
        for c in chunks:
            cid = c.get("chunk_id", "")
            content = c.get("chunk_content", "")
            self.ref_chunk_ids.append(cid)
            self.chunk_texts[cid] = content
        self._rebuild()

    def set_spec(self, text: str):
        self.spec_text = text
        self._rebuild()

    def _rebuild(self):
        combined = self.spec_text + "\n".join(self.chunk_texts.values())
        self.token_count = TokenCounter.estimate(combined)

    def to_dict(self) -> dict:
        return {
            "ref_chunk_ids": self.ref_chunk_ids,
            "spec_text": self.spec_text,
            "token_count": self.token_count,
        }

    @classmethod
    def from_dict(cls, data: dict) -> LayerLong:
        layer = cls()
        if data:
            layer.ref_chunk_ids = data.get("ref_chunk_ids", [])
            layer.spec_text = data.get("spec_text", "")
            layer.token_count = data.get("token_count", 0)
        return layer


@dataclass
class LayerGlobal:
    """全局静态配置上下文 — 系统启动加载后只读"""

    fixed_prompt: str = ""
    code_standards: str = ""
    tech_constraints: str = ""
    token_count: int = 0

    MAX_TOKENS = 500

    def load_config(self, standards: str = "", constraints: str = "", agent_prompt: str = ""):
        self.code_standards = standards
        self.tech_constraints = constraints
        self.fixed_prompt = agent_prompt
        self._rebuild()

    def _rebuild(self):
        combined = f"{self.fixed_prompt}\n{self.code_standards}\n{self.tech_constraints}"
        self.token_count = TokenCounter.estimate(combined)

    def to_dict(self) -> dict:
        return {
            "fixed_prompt": self.fixed_prompt,
            "code_standards": self.code_standards,
            "tech_constraints": self.tech_constraints,
            "token_count": self.token_count,
        }

    @classmethod
    def from_dict(cls, data: dict) -> LayerGlobal:
        layer = cls()
        if data:
            layer.fixed_prompt = data.get("fixed_prompt", "")
            layer.code_standards = data.get("code_standards", "")
            layer.tech_constraints = data.get("tech_constraints", "")
            layer.token_count = data.get("token_count", 0)
        return layer
