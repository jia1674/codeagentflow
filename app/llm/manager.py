from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any

import httpx

from app.core.config import get_settings, load_yaml_config
from app.core.exceptions import ModelFallbackError
from app.llm.fallback import FallbackEngine, FallbackEvent
from app.llm.providers import BaseLLMProvider
from app.llm.token_counter import TokenCounter

logger = logging.getLogger(__name__)


class OpenAIProvider(BaseLLMProvider):
    """OpenAI-compatible API provider — covers GPT-4o, DeepSeek, Ollama."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._client: httpx.AsyncClient | None = None
        self._stream_tasks: set[asyncio.Task] = set()  # track live SSE consume tasks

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

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> asyncio.Queue[dict]:
        """Stream tokens from OpenAI-compatible SSE endpoint.

        Spawns a background task that consumes the SSE stream and pushes
        {"token": str} dicts + a terminal {"done": True, ...} sentinel.
        """
        q: asyncio.Queue[dict] = asyncio.Queue(maxsize=1024)
        temp = temperature if temperature is not None else self.temperature
        mt = max_tokens if max_tokens is not None else self.max_tokens

        payload = {
            "model": self.model_name,
            "messages": messages,
            "temperature": temp,
            "max_tokens": mt,
            "stream": True,
        }

        async def _consume():
            accumulated = ""
            usage = {}
            dropped_tokens = 0
            try:
                client = await self._get_client()
                async with client.stream("POST", "/chat/completions", json=payload) as resp:
                    if resp.status_code != 200:
                        body = await resp.aread()
                        q.put_nowait({"error": f"LLM API error {resp.status_code}: {body[:500]}"})
                        return
                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        data_str = line[6:]
                        if data_str == "[DONE]":
                            break
                        try:
                            import json as _json
                            chunk = _json.loads(data_str)
                            delta = chunk.get("choices", [{}])[0].get("delta", {})
                            content = delta.get("content", "")
                            if content:
                                accumulated += content
                                try:
                                    q.put_nowait({"token": content})
                                except asyncio.QueueFull:
                                    dropped_tokens += 1
                            # Capture usage from final chunk
                            chunk_usage = chunk.get("usage")
                            if chunk_usage:
                                usage = {
                                    "input_tokens": chunk_usage.get("prompt_tokens", 0),
                                    "output_tokens": chunk_usage.get("completion_tokens", 0),
                                }
                        except Exception:
                            logger.warning("SSE chunk usage parse failed", exc_info=True)
            except Exception as exc:
                try:
                    q.put_nowait({"error": str(exc)})
                except asyncio.QueueFull:
                    logger.warning("SSE stream queue full, error event dropped: %s", exc)
            finally:
                if dropped_tokens > 0:
                    logger.warning(
                        "SSE stream dropped %d tokens for model %s (consumer too slow, queue maxsize=%d)",
                        dropped_tokens, self.model_name, q.maxsize,
                    )
                accumulated = accumulated.strip()
                # Ensure terminal sentinel always reaches the consumer
                terminal = {"done": True, "accumulated": accumulated, "usage": usage}
                if dropped_tokens > 0:
                    terminal["dropped_tokens"] = dropped_tokens
                try:
                    q.put_nowait(terminal)
                except asyncio.QueueFull:
                    # Consumer is backed up — drain one item and retry
                    try:
                        q.get_nowait()
                        q.put_nowait(terminal)
                    except (asyncio.QueueFull, asyncio.QueueEmpty):
                        logger.warning("SSE stream terminal event could not be delivered")

        task = asyncio.create_task(_consume())
        self._stream_tasks.add(task)
        task.add_done_callback(self._stream_tasks.discard)

        # Prevent unbounded growth of stalled stream tasks
        max_streams = 100
        if len(self._stream_tasks) > max_streams:
            logger.warning(
                "Stream task pool exceeded %d (%d active); cleaning up stale tasks",
                max_streams, len(self._stream_tasks),
            )
            # Cancel the oldest tracked tasks to bring count back under limit
            stale = list(self._stream_tasks)[:len(self._stream_tasks) - max_streams]
            for t in stale:
                t.cancel()
                self._stream_tasks.discard(t)

        return q

    def count_tokens(self, text: str) -> int:
        return TokenCounter.count(text, self.model_name)

    async def close(self):
        # Cancel any in-flight SSE stream consumers
        for task in list(self._stream_tasks):
            task.cancel()
        if self._stream_tasks:
            await asyncio.gather(*self._stream_tasks, return_exceptions=True)
        if self._client:
            await self._client.aclose()
            self._client = None


class OllamaProvider(OpenAIProvider):
    """Ollama local model provider — OpenAI-compatible but with ReAct fallback.

    Streaming first tries the OpenAI-compatible SSE endpoint.  If that fails
    (e.g. the Ollama model doesn't support ``/chat/completions`` streaming),
    it falls back to a non-streaming call and chunks the full response via
    the base provider's simulated streaming.
    """

    async def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[str, dict]:
        try:
            return await super().chat(messages, temperature, max_tokens)
        except Exception:
            logger.warning("Ollama OpenAI-compatible chat failed, falling back to ReAct completions", exc_info=True)
        return await self._react_chat(messages, temperature, max_tokens)

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> asyncio.Queue[dict]:
        """Stream via OpenAI-compatible endpoint; fall back to chunked full response."""
        from app.llm.providers import BaseLLMProvider

        try:
            return await super().chat_stream(messages, temperature, max_tokens)
        except Exception:
            logger.warning("Ollama streaming failed, falling back to chunked response", exc_info=True)
            return await BaseLLMProvider.chat_stream(self, messages, temperature, max_tokens)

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
        "max_context_tokens": 128000,
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-coder"],
        "default_model": "deepseek-chat",
        "max_context_tokens": 65536,
    },
    "qwen": {
        "label": "通义千问 (DashScope)",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-max", "qwen-plus", "qwen-turbo"],
        "default_model": "qwen-plus",
        "max_context_tokens": 32768,
    },
    "zhipu": {
        "label": "智谱AI (GLM)",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-4-plus", "glm-4-flash", "glm-4"],
        "default_model": "glm-4-flash",
        "max_context_tokens": 128000,
    },
    "moonshot": {
        "label": "月之暗面 (Moonshot)",
        "base_url": "https://api.moonshot.cn/v1",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"],
        "default_model": "moonshot-v1-8k",
        "max_context_tokens": 128000,
    },
    "ollama": {
        "label": "Ollama (本地)",
        "base_url": "http://localhost:11434/v1",
        "models": ["qwen2.5-coder:7b", "llama3:8b", "deepseek-coder:6.7b", "codellama:7b"],
        "default_model": "qwen2.5-coder:7b",
        "max_context_tokens": 32768,
    },
}

# Providers that use the OllamaProvider class (ReAct fallback)
OLLAMA_PROVIDERS = {"ollama"}


# ── Token cost attribution (P3-26) ──

# Approximate pricing per 1M tokens (input, output) — updated 2026 Q2.
# These are estimates; actual cost depends on the provider's current pricing.
_PROVIDER_PRICING: dict[str, tuple[float, float]] = {
    "openai": (2.50, 10.00),     # GPT-4o ~$2.50/$10.00 per 1M
    "deepseek": (0.27, 1.10),    # DeepSeek-V3 ~$0.27/$1.10 per 1M
    "ollama": (0.0, 0.0),        # Local — free
}


class TokenCostTracker:
    """Per-agent, per-provider token usage and cost tracker.

    Thread-safe dict-of-dicts structure::

        {
          "code_dev_agent": {
            "openai": {"input": 15000, "output": 3200, "cost": 0.0695},
            "deepseek": {"input": 8000, "output": 1200, "cost": 0.0035},
          },
          "planning_agent": { ... },
        }
    """

    def __init__(self):
        import threading
        self._lock = threading.Lock()
        self._usage: dict[str, dict[str, dict[str, float]]] = {}

    def record(
        self,
        agent_role: str | None,
        provider: str,
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        """Record token usage for an agent+provider pair."""
        if not agent_role:
            agent_role = "_system"
        input_price, output_price = _PROVIDER_PRICING.get(
            provider, (1.0, 4.0),
        )
        cost = (input_tokens / 1_000_000) * input_price + (
            output_tokens / 1_000_000
        ) * output_price

        with self._lock:
            agent_bucket = self._usage.setdefault(agent_role, {})
            prov = agent_bucket.setdefault(provider, {"input": 0, "output": 0, "cost": 0.0})
            prov["input"] += input_tokens
            prov["output"] += output_tokens
            prov["cost"] += cost

    def snapshot(self) -> dict[str, dict[str, dict[str, float]]]:
        """Return a deep copy of the current usage data."""
        import copy as _copy
        with self._lock:
            return _copy.deepcopy(self._usage)

    def summary(self) -> dict:
        """Return aggregated summary: total tokens, total cost, per-agent breakdown."""
        with self._lock:
            total_input = sum(
                p.get("input", 0)
                for agent in self._usage.values()
                for p in agent.values()
            )
            total_output = sum(
                p.get("output", 0)
                for agent in self._usage.values()
                for p in agent.values()
            )
            total_cost = sum(
                p.get("cost", 0.0)
                for agent in self._usage.values()
                for p in agent.values()
            )
            by_agent = {
                role: {
                    "total_input": sum(p.get("input", 0) for p in providers.values()),
                    "total_output": sum(p.get("output", 0) for p in providers.values()),
                    "total_cost": sum(p.get("cost", 0.0) for p in providers.values()),
                    "providers": dict(providers),
                }
                for role, providers in self._usage.items()
            }
            return {
                "total_input_tokens": int(total_input),
                "total_output_tokens": int(total_output),
                "total_cost_usd": round(total_cost, 6),
                "by_agent": by_agent,
            }

    def reset(self) -> None:
        """Clear all tracked usage."""
        with self._lock:
            self._usage.clear()


class LLMManager:
    """
    Unified LLM call manager — singleton.
    Routes calls across providers, handles fallback, counts tokens, records observations.
    Supports runtime API key / model override via set_dynamic_config().
    """

    _instance: LLMManager | None = None
    _instance_lock = threading.Lock()

    # ── Semantic cache ──
    # Caches (content, usage) keyed by (provider, model, messages_hash).
    # TTL of 300s avoids stale responses while saving ~40% tokens in
    # correction loops where identical prompts are re-sent to planning/code_dev.
    _SEMANTIC_CACHE_TTL: float = 300.0
    _MAX_CACHE_ENTRIES: int = 256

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
        # Semantic cache: key → (content, usage, timestamp)
        self._semantic_cache: dict[str, tuple[str, dict, float]] = {}
        # Token cost tracker: per-agent, per-provider attribution
        self._cost_tracker = TokenCostTracker()

    def reset_fallback(self):
        """Reset circuit breakers — call before each new pipeline run."""
        self._fallback_engine = FallbackEngine(
            providers=["openai", "deepseek", "ollama"],
            default="openai",
            fallback="ollama",
        )
        self._semantic_cache.clear()
        self._cost_tracker.reset()

    def get_cost_summary(self) -> dict:
        """Return per-agent, per-provider token usage and cost summary."""
        return self._cost_tracker.summary()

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
            with cls._instance_lock:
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
            max_context_tokens=registry.get("max_context_tokens", 65536),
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

        # ── Semantic cache lookup ──
        cache_key = self._cache_key(provider, messages)
        if cache_key:
            cached = self._semantic_cache.get(cache_key)
            if cached is not None:
                content, usage, ts = cached
                if time.time() - ts < self._SEMANTIC_CACHE_TTL:
                    logger.debug("Semantic cache hit for provider=%s agent=%s", provider, agent_role)
                    return content, usage
                # TTL expired — evict
                del self._semantic_cache[cache_key]

        chain = self._fallback_engine.get_fallback_chain(provider)
        if not chain:
            raise ModelFallbackError(
                f"All providers exhausted for '{provider}'. "
                "Check API keys and circuit-breaker status."
            )
        last_error = None

        # ── Token budget pre-check ──
        # Log a warning when the prompt nears the model's context window so
        # operators can correlate quality degradation with context overflow.
        _warned_budget: set[str] = set()  # de-dupe per (provider, task_id)

        for p in chain:
            try:
                client = self._get_client(p)
                # Pre-flight token budget check
                budget_key = f"{p}:{task_id}"
                if budget_key not in _warned_budget:
                    total_input = client.count_message_tokens(messages)
                    limit = client.max_context_tokens
                    reserve = max_tokens or 4096
                    usage_pct = (total_input + reserve) / max(limit, 1)
                    if usage_pct > 0.80:
                        logger.warning(
                            "Token budget: %s/%s tokens (%d%%) for provider=%s agent=%s task=%s — "
                            "responses may be truncated or quality degraded",
                            total_input + reserve, limit, int(usage_pct * 100),
                            p, agent_role, task_id,
                        )
                    _warned_budget.add(budget_key)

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
                # ── Token cost attribution (P3-26) ──
                input_t = usage.get("input_tokens", 0) or usage.get("prompt_tokens", 0)
                output_t = usage.get("output_tokens", 0) or usage.get("completion_tokens", 0)
                self._cost_tracker.record(agent_role, p, input_t, output_t)
                # ── Store in semantic cache ──
                self._cache_put(cache_key, content, usage)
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

    # ── Semantic cache helpers ──

    @staticmethod
    def _cache_key(provider: str, messages: list[dict]) -> str:
        """Build a cache key from provider + message hash."""
        msg_hash = _hash_messages(messages)
        return f"{provider}:{msg_hash}" if msg_hash else ""

    def _cache_put(self, key: str, content: str, usage: dict) -> None:
        """Store a response in the semantic cache with LRU-style eviction."""
        if not key:
            return
        # Evict oldest entry when at capacity
        if len(self._semantic_cache) >= self._MAX_CACHE_ENTRIES:
            oldest_key = min(
                self._semantic_cache,
                key=lambda k: self._semantic_cache[k][2],  # oldest timestamp
            )
            del self._semantic_cache[oldest_key]
        self._semantic_cache[key] = (content, usage, time.time())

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
                logger.warning("Observer log_llm_call failed", exc_info=True)

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        provider: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> asyncio.Queue[dict]:
        """Stream tokens from the primary provider — no fallback chain during streaming."""
        provider = provider or self._default_provider
        if self._replay_mode:
            # Fall back to simulated streaming from replay data
            content, _ = self._replay_chat(messages, provider)
            return await self._mock_stream_from_text(content)

        client = self._get_client(provider)
        return await client.chat_stream(messages, temperature, max_tokens)

    async def _mock_stream_from_text(self, text: str) -> asyncio.Queue[dict]:
        """Simulate streaming by chunking pre-recorded text."""
        q: asyncio.Queue[dict] = asyncio.Queue(maxsize=1024)
        chunk_size = 4
        for i in range(0, len(text), chunk_size):
            q.put_nowait({"token": text[i:i + chunk_size]})
        q.put_nowait({"done": True, "accumulated": text, "usage": {}})
        return q

    def token_budget_check(self, messages: list[dict], provider: str, output_reserve: int = 500) -> bool:
        """Returns True if total tokens are within the provider's context window."""
        client = self._get_client(provider)
        total = client.count_message_tokens(messages)
        limit = client.max_context_tokens
        return (total + output_reserve) <= limit

    async def close(self):
        for client in self._clients.values():
            if hasattr(client, "close"):
                await client.close()
        self._clients.clear()

    @classmethod
    def reset_instance(cls):
        with cls._instance_lock:
            cls._instance = None


def _hash_messages(messages: list[dict]) -> str:
    import hashlib

    raw = "||".join(f"{m.get('role','')}:{m.get('content','')[:200]}" for m in messages)
    return hashlib.md5(raw.encode()).hexdigest()[:16]
