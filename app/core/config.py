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
    sandbox_network_mode: str = Field(default="none", alias="HARNESS_SANDBOX_NETWORK_MODE")
    io_max_input_chars: int = Field(default=100_000, alias="HARNESS_IO_MAX_INPUT_CHARS")
    io_max_output_chars: int = Field(default=500_000, alias="HARNESS_IO_MAX_OUTPUT_CHARS")
    rate_limit_window_seconds: int = Field(default=60, alias="HARNESS_RATE_LIMIT_WINDOW_SECONDS")
    coverage_enabled: bool = Field(default=True, alias="HARNESS_COVERAGE_ENABLED")
    coverage_threshold: float = Field(default=0.8, alias="HARNESS_COVERAGE_THRESHOLD")
    rate_limit_rps: int = Field(default=10, alias="HARNESS_RATE_LIMIT_RPS")
    checkpoint_max_entries: int = Field(default=500, alias="HARNESS_CHECKPOINT_MAX_ENTRIES")


class RAGSettings(BaseSettings):
    chunk_max_tokens: int = Field(default=800, alias="RAG_CHUNK_MAX_TOKENS")
    chunk_overlap_tokens: int = Field(default=150, alias="RAG_CHUNK_OVERLAP_TOKENS")
    top_k: int = Field(default=4, alias="RAG_TOP_K")
    llm_rerank_threshold: float = Field(default=0.3, alias="RAG_LLM_RERANK_THRESHOLD")
    embedding_provider: str = Field(default="auto", alias="RAG_EMBEDDING_PROVIDER")
    embedding_model: str = Field(default="text-embedding-v3", alias="RAG_EMBEDDING_MODEL")
    embedding_dim: int = Field(default=1024, alias="RAG_EMBEDDING_DIM")
    reranker: str = Field(default="rrf", alias="RAG_RERANKER")
    index_quality_threshold: int = Field(default=50, alias="RAG_INDEX_QUALITY_THRESHOLD")
    query_expand: bool = Field(default=True, alias="RAG_QUERY_EXPAND")


class DeliverySettings(BaseSettings):
    quality_mode: str = Field(default="warn", alias="DELIVERY_QUALITY_MODE")  # warn | block

    # ── Quality scoring thresholds (migrated from delivery/quality.py) ──
    doc_missing_readme_penalty: int = Field(default=30, alias="DELIVERY_DOC_MISSING_README_PENALTY")
    doc_missing_api_penalty: int = Field(default=25, alias="DELIVERY_DOC_MISSING_API_PENALTY")
    doc_missing_advanced_penalty: int = Field(default=15, alias="DELIVERY_DOC_MISSING_ADVANCED_PENALTY")
    doc_short_content_penalty: int = Field(default=10, alias="DELIVERY_DOC_SHORT_CONTENT_PENALTY")
    doc_min_readme_chars: int = Field(default=200, alias="DELIVERY_DOC_MIN_README_CHARS")
    doc_min_api_chars: int = Field(default=100, alias="DELIVERY_DOC_MIN_API_CHARS")
    doc_min_advanced_chars: int = Field(default=100, alias="DELIVERY_DOC_MIN_ADVANCED_CHARS")
    dep_missing_penalty: int = Field(default=30, alias="DELIVERY_DEP_MISSING_PENALTY")
    code_no_dev_penalty: int = Field(default=30, alias="DELIVERY_CODE_NO_DEV_PENALTY")
    code_no_test_penalty: int = Field(default=20, alias="DELIVERY_CODE_NO_TEST_PENALTY")
    code_no_scan_penalty: int = Field(default=10, alias="DELIVERY_CODE_NO_SCAN_PENALTY")
    sec_per_high_penalty: int = Field(default=15, alias="DELIVERY_SEC_PER_HIGH_PENALTY")
    sec_per_issue_penalty: int = Field(default=5, alias="DELIVERY_SEC_PER_ISSUE_PENALTY")
    self_check_passed_score: int = Field(default=100, alias="DELIVERY_SELF_CHECK_PASSED_SCORE")
    self_check_warning_score: int = Field(default=75, alias="DELIVERY_SELF_CHECK_WARNING_SCORE")
    self_check_failed_score: int = Field(default=40, alias="DELIVERY_SELF_CHECK_FAILED_SCORE")
    self_check_skipped_score: int = Field(default=70, alias="DELIVERY_SELF_CHECK_SKIPPED_SCORE")
    overall_excellent_threshold: int = Field(default=85, alias="DELIVERY_OVERALL_EXCELLENT_THRESHOLD")
    overall_good_threshold: int = Field(default=70, alias="DELIVERY_OVERALL_GOOD_THRESHOLD")
    overall_warn_threshold: int = Field(default=50, alias="DELIVERY_OVERALL_WARN_THRESHOLD")


class ArbitrationSettings(BaseSettings):
    """Arbitration engine thresholds — migrated from agents/arbitration.py module constants."""
    heavy_threshold: float = Field(default=0.7, alias="ARBITRATION_HEAVY_THRESHOLD")
    mild_threshold: float = Field(default=0.3, alias="ARBITRATION_MILD_THRESHOLD")
    trust_window: int = Field(default=5, alias="ARBITRATION_TRUST_WINDOW")
    default_trust: float = Field(default=0.7, alias="ARBITRATION_DEFAULT_TRUST")
    agent_initial_trust: dict = Field(
        default={
            "planning_agent": 0.60,
            "code_dev_agent": 0.65,
            "unit_test_agent": 0.65,
            "static_scan_agent": 0.85,
            "code_review_agent": 0.65,
            "doc_package_agent": 0.75,
        },
        alias="ARBITRATION_AGENT_INITIAL_TRUST",
    )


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
        default="",
        alias="DATABASE_URL",
    )
    database_url_sync: str = Field(
        default="",
        alias="DATABASE_URL_SYNC",
    )

    secret_key: str = Field(default="", alias="SECRET_KEY")
    api_key: str = Field(default="", alias="API_KEY")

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
    delivery: DeliverySettings = Field(default_factory=DeliverySettings)
    arbitration: ArbitrationSettings = Field(default_factory=ArbitrationSettings)

    config_dir: str = "config"

    def model_post_init(self, __context) -> None:
        import logging
        _log = logging.getLogger(__name__)

        # Resolve DB URL defaults with env-var substitution
        _db_user = os.getenv("DB_USER", "postgres")
        _db_pass = os.getenv("DB_PASSWORD", "postgres")
        _db_host = os.getenv("DB_HOST", "localhost")
        _db_port = os.getenv("DB_PORT", "5432")
        _db_name = os.getenv("DB_NAME", "codeagent_db")

        if not self.database_url:
            self.database_url = (
                f"postgresql+asyncpg://{_db_user}:{_db_pass}@{_db_host}:{_db_port}/{_db_name}"
            )
        if not self.database_url_sync:
            self.database_url_sync = (
                f"postgresql://{_db_user}:{_db_pass}@{_db_host}:{_db_port}/{_db_name}"
            )

        if self.app_env == "production" and not self.secret_key:
            raise ValueError(
                "SECRET_KEY must be set in production mode. "
                "Generate one with: python -c 'import secrets; print(secrets.token_hex(32))'"
            )
        if self.app_env == "production" and not self.api_key:
            raise ValueError(
                "API_KEY must be set in production mode. "
                "Generate one with: python -c 'import secrets; print(secrets.token_hex(32))'"
            )
        if not self.secret_key:
            import secrets
            self.secret_key = secrets.token_hex(32)
            _log.warning(
                "SECRET_KEY not set — generated random key for this session. "
                "Set SECRET_KEY in .env for persistence across restarts."
            )
        if not self.api_key:
            _log.warning(
                "API_KEY not set — API endpoints are unprotected. "
                "Set API_KEY in .env to enable authentication."
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()


def load_yaml_config(path: str) -> dict:
    """Load a YAML config file with environment-variable substitution.

    Raises FileNotFoundError with a clear message if the file is missing.
    Raises yaml.YAMLError with the file path if the YAML is malformed.
    """
    import logging

    _log = logging.getLogger(__name__)

    if not os.path.isfile(path):
        raise FileNotFoundError(f"配置文件不存在: {path}")

    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    except OSError as exc:
        raise OSError(f"无法读取配置文件 {path}: {exc}") from exc

    # Replace all ${ENV_VAR} patterns with their environment values
    import re
    def _sub_env(match: re.Match) -> str:
        return os.getenv(match.group(1), "")
    raw = re.sub(r"\$\{(\w+)\}", _sub_env, raw)

    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        _log.error(f"YAML 解析失败: {path}")
        raise yaml.YAMLError(f"配置文件 YAML 格式错误: {path}\n{exc}") from exc
