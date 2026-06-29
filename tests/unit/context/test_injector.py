from __future__ import annotations

from app.context.injector import PromptInjector


class TestPromptInjector:
    def test_build_all_layers(self):
        inj = PromptInjector()
        layers = {
            "global": {"text": "Code standards: PEP8", "token_count": 10},
            "long": {"text": "Reference: chunk_001", "token_count": 8},
            "short": {"full_text": "Previous code generated: ...", "token_count": 20},
            "instant": {"text": "Fix the pagination bug", "token_count": 6},
        }
        prompt = inj.build(layers, "Implement pagination")
        assert "【全局静态配置】" in prompt
        assert "【长期知识库上下文】" in prompt
        assert "【短期任务历史】" in prompt
        assert "【当前瞬时会话】" in prompt
        assert "【任务指令】" in prompt
        assert "Implement pagination" in prompt

    def test_build_disabled_layers(self):
        inj = PromptInjector()
        layers = {
            "global": {"text": "standards"},
            "long": {"text": "knowledge"},
            "short": {"full_text": "history"},
            "instant": {"text": "current"},
        }
        prompt = inj.build(layers, "task", disabled_layers={"short", "long"})
        assert "【短期任务历史】" not in prompt
        assert "【长期知识库上下文】" not in prompt
        assert "【全局静态配置】" in prompt

    def test_build_empty_layers_skipped(self):
        inj = PromptInjector()
        layers = {
            "global": {"text": ""},
            "long": {},
            "short": {"full_text": "  "},
            "instant": {},
        }
        prompt = inj.build(layers, "only task")
        assert "only task" in prompt
        assert "【全局静态配置】" not in prompt

    def test_build_with_layer_dicts(self):
        inj = PromptInjector()
        from app.context.layers import LayerGlobal, LayerInstant, LayerShort

        g = LayerGlobal()
        g.load_config("PEP8", "Python 3.11", "")
        s = LayerShort()
        s.append("history entry")
        i = LayerInstant()
        i.add("user", "current context")

        layers = {
            "global": g.to_dict(),
            "short": s.to_dict(),
            "instant": i.to_dict(),
            "long": {},
        }
        prompt = inj.build(layers, "task instruction")
        assert "PEP8" in prompt
        assert "history entry" in prompt
        assert "current context" in prompt
        assert "task instruction" in prompt

    def test_order_matches_spec(self):
        inj = PromptInjector()
        layers = {
            "global": {"text": "G"},
            "long": {"text": "L"},
            "short": {"full_text": "S"},
            "instant": {"text": "I"},
        }
        prompt = inj.build(layers, "TASK")
        g_idx = prompt.index("【全局静态配置】")
        l_idx = prompt.index("【长期知识库上下文】")
        s_idx = prompt.index("【短期任务历史】")
        i_idx = prompt.index("【当前瞬时会话】")
        t_idx = prompt.index("【任务指令】")
        assert g_idx < l_idx < s_idx < i_idx < t_idx
