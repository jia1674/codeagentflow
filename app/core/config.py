from __future__ import annotations

import os
from functools import lru_cache

import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ContextSettings(BaseSettings):
    short_max_tokens: int = Field(default=3000, alias="CONTEXT_SHORT_MAX_TOKENS")
    global_max_tokens: int = Field(default=500, alias="CONTEXT_GLOBAL_MAX_TOKENS")
    instant_max_tokens: int = Field(default=300, alias="CONTEXT_INSTANT_MAX_TOKENS")


class HarnessSettings(BaseSettings):
    tool_timeout: int = Field(default=60, alias="HARNESS_TOOL_TIMEOUT")
    max_tool_calls_per_agent: int = Field(default=10, alias="HARNESS_MAX_TOOL_CALLS_PER_AGENT")
    fuse_threshold: int = Field(default=3, alias="HARNESS_FUSE_THRESHOLD")
    sandbox_memory_limit_mb: int = Field(default=512, alias="HARNESS_SANDBOX_MEMORY_LIMIT_MB")
    sandbox_cpu_limit: float = Field(default=1.0, alias="HARNESS_SANDBOX_CPU_LIMIT")


class RAGSettings(BaseSettings):
    chunk_max_tokens: int = Field(default=800, alias="RAG_CHUNK_MAX_TOKENS")
    chunk_overlap_tokens: int = Field(default=150, alias="RAG_CHUNK_OVERLAP_TOKENS")
    top_k: int = Field(default=4, alias="RAG_TOP_K")
    llm_rerank_threshold: float = Field(default=0.3, alias="RAG_LLM_RERANK_THRESHOLD")
    embedding_provider: str = Field(default="dashscope", alias="RAG_EMBEDDING_PROVIDER")
    embedding_model: str = Field(default="text-embedding-v3", alias="RAG_EMBEDDING_MODEL")
    embedding_dim: int = Field(default=1024, alias="RAG_EMBEDDING_DIM")
    reranker: str = Field(default="rrf", alias="RAG_RERANKER")
    index_quality_threshold: int = Field(default=50, alias="RAG_INDEX_QUALITY_THRESHOLD")
    query_expand: bool = Field(default=True, alias="RAG_QUERY_EXPAND")


class LLMProviderConfig(BaseSettings):
    provider: str
    api_key: str = ""
    base_url: str = ""
    model_name: str
    temperature: float = 0.2
    max_tokens: int = 4096
    timeout: int = 60
    max_retries: int = 2


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="development", alias="APP_ENV")
    app_port: int = Field(default=8000, alias="APP_PORT")
    streamlit_port: int = Field(default=8501, alias="STREAMLIT_PORT")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    database_url: str = Field(
        default="postgresql+asyncpg://codeagent:codeagent@postgres:5432/codeagent_db",
        alias="DATABASE_URL",
    )
    database_url_sync: str = Field(
        default="postgresql://codeagent:codeagent@postgres:5432/codeagent_db",
        alias="DATABASE_URL_SYNC",
    )

    secret_key: str = Field(default="change-me-in-production", alias="SECRET_KEY")

    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_base_url: str = Field(default="https://api.openai.com/v1", alias="OPENAI_BASE_URL")
    deepseek_api_key: str = Field(default="", alias="DEEPSEEK_API_KEY")
    deepseek_base_url: str = Field(default="https://api.deepseek.com/v1", alias="DEEPSEEK_BASE_URL")
    dashscope_api_key: str = Field(default="", alias="DASHSCOPE_API_KEY")
    dashscope_base_url: str = Field(default="https://dashscope.aliyuncs.com/compatible-mode/v1", alias="DASHSCOPE_BASE_URL")
    ollama_base_url: str = Field(default="http://ollama:11434/v1", alias="OLLAMA_BASE_URL")
    ollama_model: str = Field(default="qwen2.5-coder:7b", alias="OLLAMA_MODEL")

    context: ContextSettings = Field(default_factory=ContextSettings)
    harness: HarnessSettings = Field(default_factory=HarnessSettings)
    rag: RAGSettings = Field(default_factory=RAGSettings)

    config_dir: str = "config"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def load_yaml_config(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    for key, default in [
        ("OPENAI_API_KEY", ""),
        ("DEEPSEEK_API_KEY", ""),
    ]:
        raw = raw.replace(f"${{{key}}}", os.getenv(key, default))
    return yaml.safe_load(raw)
