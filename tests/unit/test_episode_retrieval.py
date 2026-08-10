"""Tests for EpisodeStore semantic retrieval (P2-16)."""

import pytest
from app.memory.episode_store import (
    _tokenize,
    _jaccard_similarity,
    _tfidf_vector,
    _cosine_similarity,
    _compute_idf,
)


class TestTokenization:
    def test_tokenize_english(self):
        tokens = _tokenize("Build a REST API with FastAPI")
        assert "build" in tokens
        assert "rest" in tokens
        assert "api" in tokens
        assert "fastapi" in tokens

    def test_tokenize_chinese(self):
        tokens = _tokenize("构建一个用户管理系统")
        # CJK characters are tokenized individually by the regex
        assert "构" in tokens
        assert "建" in tokens
        assert "用" in tokens or "户" in tokens
        assert "管" in tokens or "理" in tokens

    def test_tokenize_empty(self):
        assert _tokenize("") == set()

    def test_tokenize_single_chars_ignored(self):
        tokens = _tokenize("a b c")
        # Single chars filtered out by len(t) > 1
        assert tokens == set()

    def test_tokenize_mixed(self):
        tokens = _tokenize("构建 FastAPI 应用")
        # Should have both English and Chinese tokens
        assert len(tokens) > 0


class TestJaccardSimilarity:
    def test_identical(self):
        a = {"build", "api", "fastapi"}
        b = {"build", "api", "fastapi"}
        assert _jaccard_similarity(a, b) == 1.0

    def test_disjoint(self):
        a = {"build", "api"}
        b = {"test", "deploy"}
        assert _jaccard_similarity(a, b) == 0.0

    def test_partial_overlap(self):
        a = {"build", "api", "fastapi"}
        b = {"build", "api", "django"}
        sim = _jaccard_similarity(a, b)
        assert 0.4 < sim < 0.6  # 2/4 = 0.5

    def test_empty_sets(self):
        assert _jaccard_similarity(set(), {"a", "b"}) == 0.0
        assert _jaccard_similarity({"a"}, set()) == 0.0
        assert _jaccard_similarity(set(), set()) == 0.0


class TestTFIDF:
    def test_idf_computation(self):
        docs = [
            {"build", "api", "fastapi"},
            {"build", "api", "django"},
            {"test", "deploy", "ci"},
        ]
        idf = _compute_idf(docs)
        # Terms appearing in more docs should have lower IDF
        assert idf["build"] < idf["django"]
        assert idf["api"] < idf["test"]

    def test_idf_empty_corpus(self):
        assert _compute_idf([]) == {}

    def test_tfidf_vector(self):
        idf = {"build": 1.5, "api": 1.2, "django": 2.0}
        tokens = {"build", "api"}
        vec = _tfidf_vector(tokens, idf)
        assert vec == {"build": 1.5, "api": 1.2}

    def test_tfidf_missing_term_uses_default(self):
        idf = {"build": 1.5}
        tokens = {"build", "unknown"}
        vec = _tfidf_vector(tokens, idf)
        assert vec["build"] == 1.5
        assert vec["unknown"] == 1.0  # default IDF


class TestCosineSimilarity:
    def test_identical_vectors(self):
        a = {"build": 1.5, "api": 1.2}
        b = {"build": 1.5, "api": 1.2}
        assert _cosine_similarity(a, b) == pytest.approx(1.0)

    def test_orthogonal_vectors(self):
        a = {"build": 1.0}
        b = {"test": 1.0}
        assert _cosine_similarity(a, b) == 0.0

    def test_empty_vectors(self):
        assert _cosine_similarity({}, {"a": 1.0}) == 0.0
        assert _cosine_similarity({"a": 1.0}, {}) == 0.0
        assert _cosine_similarity({}, {}) == 0.0


class TestEpisodeStoreSimilarity:
    """Integration-style tests with in-memory episodes."""

    def test_find_similar_empty_store(self):
        import asyncio
        from app.memory.episode_store import EpisodeStore

        store = EpisodeStore(session_factory=None)  # no DB
        results = asyncio.run(store.find_similar("Build an API"))
        assert results == []

    def test_get_successful_patterns_empty(self):
        import asyncio
        from app.memory.episode_store import EpisodeStore

        store = EpisodeStore(session_factory=None)
        patterns = asyncio.run(store.get_successful_patterns("Build an API"))
        assert patterns == ""
