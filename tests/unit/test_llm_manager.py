from __future__ import annotations

import pytest

from app.llm.fallback import FallbackEngine, FallbackEvent, ProviderStatus
from app.llm.token_counter import TokenCounter


class TestTokenCounter:
    def test_char_estimate_deepseek(self):
        tokens = TokenCounter.count("hello world", "deepseek-chat")
        assert tokens == 2  # 11 chars // 4

    def test_char_estimate_ollama(self):
        tokens = TokenCounter.count("hello world" * 100, "qwen2.5-coder:7b")
        assert tokens > 0

    def test_tiktoken_fallback_on_unknown_model(self):
        tokens = TokenCounter.count("hello", "gpt-99-unknown")
        assert tokens > 0

    def test_count_messages(self):
        messages = [
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "Hello"},
        ]
        tokens = TokenCounter.count_messages(messages, "deepseek-chat")
        assert tokens > 5


class TestProviderStatus:
    def test_initial_state(self):
        ps = ProviderStatus(provider="openai")
        assert ps.consecutive_failures == 0
        assert not ps.is_open

    def test_circuit_break_after_three_failures(self):
        ps = ProviderStatus(provider="openai")
        assert not ps.record_failure()
        assert not ps.record_failure()
        triggered = ps.record_failure()
        assert triggered
        assert ps.is_open
        assert ps.consecutive_failures == 3

    def test_cooldown_blocks_half_open(self):
        ps = ProviderStatus(provider="openai")
        ps.record_failure()
        ps.record_failure()
        ps.record_failure()
        assert not ps.try_half_open()

    def test_success_resets_consecutive(self):
        ps = ProviderStatus(provider="openai")
        ps.record_failure()
        ps.record_success()
        assert ps.consecutive_failures == 0

    def test_half_open_after_manual_cooldown(self):
        ps = ProviderStatus(provider="openai")
        ps.cooldown_until = 0
        ps.is_open = True
        assert ps.try_half_open()
        assert not ps.is_open


class TestFallbackEngine:
    def test_can_call_default(self):
        engine = FallbackEngine(
            providers=["openai", "ollama"],
            default="openai",
            fallback="ollama",
        )
        assert engine.can_call("openai")

    def test_fallback_chain_normal(self):
        engine = FallbackEngine(
            providers=["openai", "ollama"],
            default="openai",
            fallback="ollama",
        )
        chain = engine.get_fallback_chain("openai")
        assert chain == ["openai", "ollama"]

    def test_fallback_chain_when_primary_open(self):
        engine = FallbackEngine(
            providers=["openai", "ollama"],
            default="openai",
            fallback="ollama",
        )
        engine.record_failure("openai")
        engine.record_failure("openai")
        engine.record_failure("openai")
        chain = engine.get_fallback_chain("openai")
        assert "openai" not in chain
        assert "ollama" in chain

    def test_record_failure_returns_trigger(self):
        engine = FallbackEngine(
            providers=["openai", "ollama"],
            default="openai",
            fallback="ollama",
        )
        for _ in range(3):
            engine.record_failure("openai")
        assert engine.providers["openai"].is_open

    def test_get_status(self):
        engine = FallbackEngine(
            providers=["openai", "ollama"],
            default="openai",
            fallback="ollama",
        )
        status = engine.get_status("openai")
        assert status is not None
        assert status.provider == "openai"


class TestLLMManager:
    def test_singleton(self):
        from app.llm.manager import LLMManager

        a = LLMManager.get_instance()
        b = LLMManager.get_instance()
        assert a is b
        LLMManager.reset_instance()

    def test_build_client_openai(self):
        from app.llm.manager import LLMManager

        mgr = LLMManager.get_instance()
        client = mgr._build_client("openai")
        assert client.provider == "openai"
        assert client.model_name == "gpt-4o"
        LLMManager.reset_instance()

    def test_build_client_ollama(self):
        from app.llm.manager import LLMManager

        mgr = LLMManager.get_instance()
        client = mgr._build_client("ollama")
        assert client.provider == "ollama"
        LLMManager.reset_instance()

    def test_build_unknown_provider(self):
        from app.llm.manager import LLMManager

        mgr = LLMManager.get_instance()
        with pytest.raises(ValueError):
            mgr._build_client("unknown")
        LLMManager.reset_instance()

    def test_token_budget_check(self):
        from app.llm.manager import LLMManager

        mgr = LLMManager.get_instance()
        msgs = [{"role": "user", "content": "short"}]
        ok = mgr.token_budget_check(msgs, "openai")
        assert ok
        LLMManager.reset_instance()

    def test_replay_mode(self):
        from app.llm.manager import LLMManager

        mgr = LLMManager.get_instance()
        mgr.enable_replay_mode()
        assert mgr._replay_mode
        key = mgr._replay_chat
        LLMManager.reset_instance()
