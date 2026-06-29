from __future__ import annotations

import pytest

from app.rag.chunker import CodeChunk, CodeChunker


class TestCodeChunker:
    @pytest.fixture
    def chunker(self):
        return CodeChunker()

    def test_empty_content(self, chunker):
        chunks = chunker.chunk_file("test.py", "", "python")
        assert len(chunks) == 0

    def test_simple_python(self, chunker):
        code = "def hello():\n    return 'world'\n"
        chunks = chunker.chunk_file("test.py", code, "python")
        assert len(chunks) == 1
        assert chunks[0].func_name == "hello"
        assert "def hello" in chunks[0].chunk_content

    def test_multiple_functions(self, chunker):
        code = (
            "def foo():\n    return 1\n\n"
            "def bar():\n    return 2\n\n"
            "class Baz:\n    pass\n"
        )
        chunks = chunker.chunk_file("test.py", code, "python")
        assert 1 <= len(chunks) <= 3

    def test_async_function(self, chunker):
        code = "async def fetch():\n    return await get()\n"
        chunks = chunker.chunk_file("test.py", code, "python")
        assert len(chunks) == 1
        assert chunks[0].func_name == "fetch"

    def test_filter_comment_only(self, chunker):
        code = "# just a comment\n# nothing else\n"
        chunks = chunker.chunk_file("test.py", code, "python")
        assert len(chunks) == 0

    def test_markdown_chunking(self, chunker):
        md = "# Title\n\nSome content\n\n## Section\n\nMore here.\n"
        chunks = chunker.chunk_file("doc.md", md, "markdown")
        assert len(chunks) >= 1
        assert chunks[0].code_type == "doc"

    def test_plain_text(self, chunker):
        long_text = "word " * 2000
        chunks = chunker.chunk_file("log.txt", long_text, "text")
        assert len(chunks) > 1

    def test_chunk_dict(self, chunker):
        code = "def x():\n    pass\n"
        chunks = chunker.chunk_file("f.py", code, "python")
        d = chunks[0].to_dict()
        assert "chunk_id" in d
        assert d["source_file"] == "f.py"

    def test_large_function_splits(self, chunker):
        chunker.max_chars = 50
        code = "def big():\n" + "    x = 1\n" * 150
        chunks = chunker.chunk_file("big.py", code, "python")
        assert len(chunks) > 1

    def test_chunk_ids_unique(self, chunker):
        code = "def a():\n    pass\n\ndef b():\n    pass\n"
        chunks = chunker.chunk_file("f.py", code, "python")
        ids = {c.chunk_id for c in chunks}
        assert len(ids) == len(chunks)
