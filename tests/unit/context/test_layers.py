from __future__ import annotations

from app.context.layers import LayerGlobal, LayerInstant, LayerLong, LayerShort


class TestLayerInstant:
    def test_add_and_clear(self):
        layer = LayerInstant()
        layer.add("user", "hello")
        assert layer.token_count > 0
        layer.clear()
        assert layer.token_count == 0
        assert layer.text == ""

    def test_to_from_dict(self):
        layer = LayerInstant()
        layer.add("user", "test message")
        d = layer.to_dict()
        restored = LayerInstant.from_dict(d)
        assert restored.token_count == layer.token_count

    def test_from_dict_empty(self):
        layer = LayerInstant.from_dict({})
        assert layer.text == ""


class TestLayerShort:
    def test_append_and_is_over_limit(self):
        layer = LayerShort()
        layer.MAX_TOKENS = 10
        layer.append("short")
        assert not layer.is_over_limit()
        layer.append("x" * 200)  # ~50 tokens
        assert layer.is_over_limit()

    def test_compressed_flag(self):
        layer = LayerShort()
        assert not layer.is_compressed
        layer.is_compressed = True
        layer.compressed_text = "summary"
        d = layer.to_dict()
        assert d["is_compressed"] is True
        assert d["compressed_text"] == "summary"

    def test_to_from_dict(self):
        layer = LayerShort()
        layer.append("task result 1", source="code_dev")
        layer.append("test output 2", source="unit_test")
        d = layer.to_dict()
        restored = LayerShort.from_dict(d)
        assert restored.token_count == layer.token_count
        assert len(restored.entries) == 0  # entries NOT serialized — only text

    def test_append_with_metadata(self):
        layer = LayerShort()
        layer.append("content", source="test", metadata={"key": "val"})
        assert len(layer.entries) == 1
        assert layer.entries[0]["metadata"] == {"key": "val"}


class TestLayerLong:
    def test_add_chunks(self):
        layer = LayerLong()
        chunks = [
            {"chunk_id": "c1", "chunk_content": "code snippet A"},
            {"chunk_id": "c2", "chunk_content": "code snippet B"},
        ]
        layer.add_chunks(chunks)
        assert "c1" in layer.ref_chunk_ids
        assert "c2" in layer.chunk_texts
        assert layer.token_count > 0

    def test_to_from_dict(self):
        layer = LayerLong()
        layer.add_chunks([{"chunk_id": "c1", "chunk_content": "content"}])
        layer.set_spec("project spec")
        d = layer.to_dict()
        restored = LayerLong.from_dict(d)
        assert "c1" in restored.ref_chunk_ids
        assert restored.spec_text == "project spec"


class TestLayerGlobal:
    def test_load_config(self):
        layer = LayerGlobal()
        layer.load_config("PEP8", "Python 3.11+", "")
        assert layer.code_standards == "PEP8"
        assert layer.tech_constraints == "Python 3.11+"
        assert layer.token_count > 0

    def test_to_from_dict(self):
        layer = LayerGlobal()
        layer.load_config("std", "const", "prompt")
        d = layer.to_dict()
        restored = LayerGlobal.from_dict(d)
        assert restored.fixed_prompt == "prompt"
