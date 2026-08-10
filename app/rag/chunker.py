from __future__ import annotations

import ast
import hashlib
import logging
import re
import time
from dataclasses import dataclass, field

from app.core.config import get_settings

logger = logging.getLogger(__name__)


@dataclass
class CodeChunk:
    chunk_id: str
    source_file: str
    chunk_content: str
    code_type: str = "python"
    func_name: str = ""
    context_long_id: str = ""
    create_time: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "chunk_id": self.chunk_id,
            "source_file": self.source_file,
            "chunk_content": self.chunk_content,
            "code_type": self.code_type,
            "func_name": self.func_name,
            "context_long_id": self.context_long_id,
            "create_time": self.create_time,
        }


class CodeChunker:
    """Split code and docs into token-bounded chunks, preferring structural boundaries."""

    def __init__(self):
        s = get_settings()
        self.max_tokens: int = s.rag.chunk_max_tokens  # 800
        self.overlap_tokens: int = s.rag.chunk_overlap_tokens  # 150
        self.max_chars: int = self.max_tokens * 4   # 3200
        self.overlap_chars: int = self.overlap_tokens * 4  # 600

    def chunk_file(self, source_file: str, content: str, code_type: str = "python") -> list[CodeChunk]:
        if code_type == "python":
            return self._chunk_python(source_file, content)
        elif code_type in ("doc", "markdown", "md"):
            return self._chunk_markdown(source_file, content)
        else:
            return self._chunk_plain(source_file, content, code_type)

    # ── Python chunker: AST primary, regex fallback ──

    _FUNC_RE = re.compile(r"^(async\s+def\s+|def\s+|class\s+)", re.MULTILINE)

    def _chunk_python(self, source_file: str, content: str) -> list[CodeChunk]:
        if not content.strip():
            return []
        lines = content.split("\n")

        boundaries = self._ast_boundaries(content) or self._regex_boundaries(lines)
        if not boundaries:
            return []

        chunks: list[CodeChunk] = []
        for i, start in enumerate(boundaries):
            end = boundaries[i + 1] if i + 1 < len(boundaries) else len(lines)
            block = "\n".join(lines[start:end])

            if self._is_empty_or_comment_only(block):
                continue

            func_name = self._extract_func_name(block)
            if len(block) <= self.max_chars:
                chunks.append(self._make_chunk(source_file, block, func_name))
            else:
                sub_chunks = self._split_long_block(source_file, block, func_name)
                chunks.extend(sub_chunks)

        if not chunks and content.strip() and not self._is_empty_or_comment_only(content):
            chunks.append(self._make_chunk(source_file, content, ""))
        return chunks

    @staticmethod
    def _ast_boundaries(content: str) -> list[int] | None:
        """Use ast.parse to find exact top-level FunctionDef/ClassDef line boundaries.

        Returns None on SyntaxError or when no structural boundaries are found."""
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return None

        boundaries: list[int] = [0]
        has_any = False
        for node in ast.iter_child_nodes(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                line_no = node.lineno - 1
                boundaries.append(line_no)
                has_any = True
                for decorator in node.decorator_list:
                    boundaries.append(decorator.lineno - 1)

        if not has_any:
            return None
        return sorted(boundaries)

    @staticmethod
    def _regex_boundaries(lines: list[str]) -> list[int]:
        """Regex-based boundary detection — fallback when AST parse fails."""
        boundaries: list[int] = [0]
        for i, line in enumerate(lines):
            if CodeChunker._FUNC_RE.match(line):
                boundaries.append(i)
        return boundaries

    def _extract_func_name(self, block: str) -> str:
        m = re.search(r"^(?:async\s+)?(?:def|class)\s+(\w+)", block, re.MULTILINE)
        return m.group(1) if m else ""

    def _is_empty_or_comment_only(self, block: str) -> bool:
        stripped = block.strip()
        if not stripped:
            return True
        lines = stripped.split("\n")
        comment_lines = sum(1 for l in lines if l.strip().startswith("#") or not l.strip())
        return comment_lines / max(1, len(lines)) > 0.7

    # ── Markdown chunker: heading boundaries ──

    _HEADING_RE = re.compile(r"^(#{1,4})\s+", re.MULTILINE)

    def _chunk_markdown(self, source_file: str, content: str) -> list[CodeChunk]:
        sections = self._HEADING_RE.split(content)
        chunks: list[CodeChunk] = []
        current = ""

        for part in sections:
            candidate = current + "\n" + part if current else part
            if len(candidate) <= self.max_chars:
                current = candidate
            else:
                if current.strip():
                    chunks.append(self._make_chunk(source_file, current, code_type="doc"))
                current = part

        if current.strip():
            chunks.append(self._make_chunk(source_file, current, code_type="doc"))
        return chunks or [self._make_chunk(source_file, content, code_type="doc")]

    # ── Plain text chunker ──

    def _chunk_plain(self, source_file: str, content: str, code_type: str) -> list[CodeChunk]:
        chunks: list[CodeChunk] = []
        start = 0
        while start < len(content):
            end = start + self.max_chars
            segment = content[start:end]
            chunks.append(self._make_chunk(source_file, segment, "", code_type))
            step = max(1, self.max_chars - self.overlap_chars)
            start += step
        return chunks or [self._make_chunk(source_file, content, "", code_type)]

    # ── Helpers ──

    def _make_chunk(self, source_file: str, content: str, func_name: str = "", code_type: str = "python") -> CodeChunk:
        # Use full content hash to prevent collisions when files share long
        # common prefixes (e.g. generated test functions with boilerplate headers).
        chunk_id = hashlib.sha256(
            f"{source_file}:{content}".encode()
        ).hexdigest()[:24]
        return CodeChunk(
            chunk_id=chunk_id,
            source_file=source_file,
            chunk_content=content.strip(),
            code_type=code_type,
            func_name=func_name,
        )

    def _split_long_block(self, source_file: str, block: str, func_name: str) -> list[CodeChunk]:
        chunks: list[CodeChunk] = []
        start = 0
        while start < len(block):
            end = start + self.max_chars
            segment = block[start:end]
            label = f" [{start//self.max_chars + 1}]" if len(block) > self.max_chars * 1.5 else ""
            chunks.append(self._make_chunk(source_file, segment, func_name + label))
            step = max(1, self.max_chars - self.overlap_chars)
            start += step
        return chunks
