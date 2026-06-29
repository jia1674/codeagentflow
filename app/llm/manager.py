from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx

from app.core.config import get_settings, load_yaml_config
from app.llm.fallback import FallbackEngine, FallbackEvent
from app.llm.providers import BaseLLMProvider
from app.llm.token_counter import TokenCounter

logger = logging.getLogger(__name__)


class OpenAIProvider(BaseLLMProvider):
    """OpenAI-compatible API provider — covers GPT-4o, DeepSeek, Ollama."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(self.timeout),
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
            )
        return self._client

    async def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[str, dict]:
        client = await self._get_client()
        temp = temperature if temperature is not None else self.temperature
        mt = max_tokens if max_tokens is not None else self.max_tokens

        payload = {
            "model": self.model_name,
            "messages": messages,
            "temperature": temp,
            "max_tokens": mt,
        }

        for attempt in range(self.max_retries + 1):
            try:
                resp = await client.post("/chat/completions", json=payload)
                if resp.status_code == 200:
                    data = resp.json()
                    choice = data["choices"][0]
                    content = choice["message"]["content"]
                    usage = {
                        "input_tokens": data.get("usage", {}).get("prompt_tokens", 0),
                        "output_tokens": data.get("usage", {}).get("completion_tokens", 0),
                    }
                    return content, usage
                if resp.status_code in (429, 502, 503):
                    if attempt < self.max_retries:
                        await asyncio.sleep(2**attempt)
                        continue
                raise RuntimeError(f"LLM API error {resp.status_code}: {resp.text[:500]}")
            except httpx.TimeoutException:
                if attempt < self.max_retries:
                    await asyncio.sleep(2**attempt)
                    continue
                raise RuntimeError(f"LLM call timed out after {self.timeout}s")

        raise RuntimeError("LLM call failed after all retries")

    def count_tokens(self, text: str) -> int:
        return TokenCounter.count(text, self.model_name)

    async def close(self):
        if self._client:
            await self._client.aclose()
            self._client = None


class OllamaProvider(OpenAIProvider):
    """Ollama local model provider — OpenAI-compatible but with ReAct fallback."""

    async def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[str, dict]:
        try:
            return await super().chat(messages, temperature, max_tokens)
        except Exception:
            pass
        return await self._react_chat(messages, temperature, max_tokens)

    async def _react_chat(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[str, dict]:
        """Fallback ReAct-style text parsing when function calling unsupported."""
        client = await self._get_client()
        temp = temperature if temperature is not None else self.temperature
        mt = max_tokens if max_tokens is not None else self.max_tokens
        combined = "\n\n".join(f"{m['role']}: {m['content']}" for m in messages)
        combined += "\nassistant: "

        payload = {
            "model": self.model_name,
            "prompt": combined,
            "temperature": temp,
            "max_tokens": mt,
            "stream": False,
        }
        resp = await client.post("/completions", json=payload)
        if resp.status_code != 200:
            raise RuntimeError(f"Ollama ReAct fallback failed: {resp.status_code}")
        data = resp.json()
        content = data.get("response", data.get("choices", [{}])[0].get("text", ""))
        usage = {
            "input_tokens": data.get("usage", {}).get("prompt_tokens", 0),
            "output_tokens": data.get("usage", {}).get("completion_tokens", 0),
        }
        return content, usage


# ── Provider registry: known models, base URLs, defaults ──

PROVIDER_REGISTRY = {
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4o", "gpt-4o-mini", "gpt-4-turbo", "gpt-4", "gpt-3.5-turbo"],
        "default_model": "gpt-4o",
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-coder"],
        "default_model": "deepseek-chat",
    },
    "qwen": {
        "label": "通义千问 (DashScope)",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-max", "qwen-plus", "qwen-turbo"],
        "default_model": "qwen-plus",
    },
    "zhipu": {
        "label": "智谱AI (GLM)",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-4-plus", "glm-4-flash", "glm-4"],
        "default_model": "glm-4-flash",
    },
    "moonshot": {
        "label": "月之暗面 (Moonshot)",
        "base_url": "https://api.moonshot.cn/v1",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"],
        "default_model": "moonshot-v1-8k",
    },
    "ollama": {
        "label": "Ollama (本地)",
        "base_url": "http://localhost:11434/v1",
        "models": ["qwen2.5-coder:7b", "llama3:8b", "deepseek-coder:6.7b", "codellama:7b"],
        "default_model": "qwen2.5-coder:7b",
    },
}

# Providers that use the OllamaProvider class (ReAct fallback)
OLLAMA_PROVIDERS = {"ollama"}


class LLMManager:
    """
    Unified LLM call manager — singleton.
    Routes calls across providers, handles fallback, counts tokens, records observations.
    Supports runtime API key / model override via set_dynamic_config().
    """

    _instance: LLMManager | None = None

    def __init__(self):
        self.settings = get_settings()
        self._clients: dict[str, BaseLLMProvider] = {}
        self._fallback_engine = FallbackEngine(
            providers=["openai", "deepseek", "ollama"],
            default="openai",
            fallback="ollama",
        )
        self._observer = None
        self._replay_mode = False
        self._replay_store: dict[str, list[dict]] = {}
        self._dynamic_configs: dict[str, dict] = {}
        self._default_provider: str = "openai"
        self._mock_provider: BaseLLMProvider | None = None

    def reset_fallback(self):
        """Reset circuit breakers — call before each new pipeline run."""
        self._fallback_engine = FallbackEngine(
            providers=["openai", "deepseek", "ollama"],
            default="openai",
            fallback="ollama",
        )

    def set_mock_provider(self, provider):
        """Set a mock provider for all LLM calls — does not pollute _clients cache."""
        self._mock_provider = provider

    def clear_mock_provider(self):
        """Revert to real providers after mock run."""
        self._mock_provider = None

    def set_dynamic_config(self, provider: str, api_key: str = "", model_name: str = "", base_url: str = ""):
        """Override env-based config at runtime — clears cached client for this provider."""
        self._dynamic_configs[provider] = {
            "api_key": api_key,
            "model_name": model_name,
            "base_url": base_url,
        }
        self._clients.pop(provider, None)
        self._default_provider = provider

    def clear_dynamic_config(self, provider: str | None = None):
        if provider:
            self._dynamic_configs.pop(provider, None)
            self._clients.pop(provider, None)
        else:
            self._dynamic_configs.clear()
            self._clients.clear()
            self._default_provider = "openai"

    @classmethod
    def get_instance(cls) -> LLMManager:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def set_observer(self, observer):
        self._observer = observer

    def enable_replay_mode(self):
        self._replay_mode = True

    def preload_replay(self, records: list[dict]):
        """Preload prerecorded LLM responses keyed by a hash of the messages."""
        for r in records:
            key = r.get("key", "")
            self._replay_store.setdefault(key, []).append(r)

    def _get_client(self, provider: str | None = None) -> BaseLLMProvider:
        if self._mock_provider is not None:
            return self._mock_provider
        provider = provider or self._default_provider
        if provider not in self._clients:
            self._clients[provider] = self._build_client(provider)
        return self._clients[provider]

    def _build_client(self, provider: str) -> BaseLLMProvider:
        registry = PROVIDER_REGISTRY.get(provider)
        if registry is None:
            raise ValueError(f"Unknown provider: {provider}")
        dyn = self._dynamic_configs.get(provider, {})

        # Resolve: dynamic config > env config > registry default
        api_key = dyn.get("api_key") or getattr(self.settings, f"{provider}_api_key", "")
        model_name = dyn.get("model_name") or getattr(self.settings, f"{provider}_model", None)
        if not model_name:
            model_name = registry.get("default_model", "")

        base_url = dyn.get("base_url") or registry.get("base_url", "")
        # Env override for base_url (existing patterns)
        env_base = getattr(self.settings, f"{provider}_base_url", None)
        if env_base:
            base_url = env_base

        is_ollama = provider in OLLAMA_PROVIDERS
        cls = OllamaProvider if is_ollama else OpenAIProvider

        return cls(
            provider=provider,
            model_name=model_name,
            api_key=api_key or "",
            base_url=base_url,
            temperature=0.3 if is_ollama else 0.2,
            timeout=120 if is_ollama else 60,
            max_retries=1 if is_ollama else 2,
        )

    async def chat(
        self,
        messages: list[dict[str, str]],
        provider: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        task_id: str | None = None,
        agent_role: str | None = None,
    ) -> tuple[str, dict]:
        """Main chat entry — returns (content, usage)."""

        provider = provider or self._default_provider

        if self._replay_mode:
            return self._replay_chat(messages, provider)

        chain = self._fallback_engine.get_fallback_chain(provider)
        last_error = None

        for p in chain:
            try:
                client = self._get_client(p)
                content, usage = await client.chat(messages, temperature, max_tokens)
                self._fallback_engine.record_success(p)
                await self._record_observation(
                    task_id=task_id,
                    agent_role=agent_role,
                    provider=p,
                    model=client.model_name,
                    status="success",
                    usage=usage,
                )
                return content, usage
            except Exception as exc:
                last_error = exc
                triggered = self._fallback_engine.record_failure(p)
                await self._record_observation(
                    task_id=task_id,
                    agent_role=agent_role,
                    provider=p,
                    model="",
                    status="failed",
                    error=str(exc)[:500],
                )
                if triggered:
                    logger.warning(f"Provider {p} circuit breaker open, falling back")
                    if self._observer:
                        self._observer.log_model_fallback(
                            task_id=task_id or "",
                            from_provider=p,
                            to_provider=chain[-1] if len(chain) > 1 else "none",
                            reason=str(exc)[:200],
                        )

        raise RuntimeError(f"All providers exhausted. Last error: {last_error}")

    def _replay_chat(self, messages: list[dict[str, str]], provider: str) -> tuple[str, dict]:
        key = _hash_messages(messages)
        records = self._replay_store.get(key, [])
        if not records:
            raise RuntimeError(f"No replay record for messages (provider={provider})")
        record = records.pop(0)
        return record["content"], record.get("usage", {})

    async def _record_observation(self, **kwargs):
        if self._observer:
            try:
                self._observer.log_llm_call(**kwargs)
            except Exception:
                pass

    def token_budget_check(self, messages: list[dict], provider: str, output_reserve: int = 500) -> bool:
        """Returns True if total tokens are within model limits."""
        client = self._get_client(provider)
        total = client.count_message_tokens(messages)
        limit = 128000 if provider in ("openai",) else 65536
        return (total + output_reserve) <= limit

    async def close(self):
        for client in self._clients.values():
            if hasattr(client, "close"):
                await client.close()
        self._clients.clear()

    @classmethod
    def reset_instance(cls):
        cls._instance = None


def _hash_messages(messages: list[dict]) -> str:
    import hashlib

    raw = "||".join(f"{m.get('role','')}:{m.get('content','')[:200]}" for m in messages)
    return hashlib.md5(raw.encode()).hexdigest()[:16]
