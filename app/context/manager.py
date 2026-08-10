from __future__ import annotations

import logging
import threading
from typing import Any

from app.context.compression import ContextCompressor
from app.context.injector import PromptInjector
from app.context.layers import LayerGlobal, LayerInstant, LayerLong, LayerShort
from app.context.permissions import ContextPermissions
from app.context.snapshot import SnapshotManager
from app.core.config import get_settings
from app.observability.logger import ObservationLogger

logger = logging.getLogger(__name__)


class ContextManager:
    """
    Central orchestrator for the four-layer context system.
    Manages all four partitions, compression, permissions, snapshots, and prompt injection.
    """

    _instance: ContextManager | None = None
    _instance_lock = threading.Lock()

    def __init__(self):
        self.settings = get_settings()
        self.instant = LayerInstant()
        self.short = LayerShort()
        self.long = LayerLong()
        self.global_ctx = LayerGlobal()
        self.permissions = ContextPermissions()
        self.snapshot = SnapshotManager()
        self.injector = PromptInjector()
        self.compressor: ContextCompressor | None = None
        self._observer: Any = None

    @classmethod
    def get_instance(cls) -> ContextManager:
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls):
        with cls._instance_lock:
            cls._instance = None

    def set_observer(self, observer):
        self._observer = observer

    def set_llm_manager(self, llm_manager):
        self.compressor = ContextCompressor(llm_manager)

    def set_db_factory(self, factory):
        self.snapshot.set_db_factory(factory)

    # ── Layer access with permission enforcement ──

    def read_instant(self, agent_role: str) -> str:
        if self.permissions.validate(agent_role, "layer_instant", "read"):
            return self.instant.text
        return ""

    def write_instant(self, agent_role: str, content: str):
        if self.permissions.validate(agent_role, "layer_instant", "write"):
            self.instant.add("user", content)

    def read_short(self, agent_role: str) -> str:
        if self.permissions.validate(agent_role, "layer_short", "read"):
            return self.short.compressed_text if self.short.is_compressed else self.short.full_text
        return ""

    def write_short(self, agent_role: str, content: str, source: str = ""):
        if self.permissions.validate(agent_role, "layer_short", "write"):
            self.short.append(content, source=source or agent_role)

    def get_long_chunks(self, agent_role: str) -> list[str]:
        if self.permissions.validate(agent_role, "layer_long", "read"):
            return self.long.ref_chunk_ids
        return []

    def set_long_chunks(self, agent_role: str, chunks: list[dict]):
        if self.permissions.validate(agent_role, "layer_long", "write"):
            self.long.add_chunks(chunks)

    def get_global_config(self, agent_role: str) -> str:
        if self.permissions.validate(agent_role, "layer_global", "read"):
            return self.global_ctx.fixed_prompt
        return ""

    def set_global_config(self, agent_role: str, standards: str, constraints: str, prompt: str):
        if self.permissions.validate(agent_role, "layer_global", "write"):
            self.global_ctx.load_config(standards, constraints, prompt)

    # ── Compression ──

    async def compress_if_needed(self) -> bool:
        """Check and compress short layer. Returns True if compression occurred."""
        if self.short.is_over_limit() and self.compressor:
            before = self.short.token_count
            try:
                await self.compressor.compress_short_layer(self.short, self.short.MAX_TOKENS)
            except Exception:
                logger.warning("Context compression failed, proceeding uncompressed", exc_info=True)
                return False
            after = self.short.token_count
            if self._observer:
                self._observer.log_context_compression(
                    task_id="",
                    snapshot_id="",
                    before_tokens=before,
                    after_tokens=after,
                    method="four_step_pipeline",
                )
            return True
        return False

    # ── Snapshot ──

    async def save_snapshot(self, task_id: str, db=None) -> str:
        layers = {
            "instant": self.instant.to_dict(),
            "short": self.short.to_dict(),
            "long": self.long.to_dict(),
            "global": self.global_ctx.to_dict(),
        }
        total = self.get_total_tokens()
        snap_id = await self.snapshot.save(task_id, layers, total, db)
        if self._observer:
            self._observer.log_context_snapshot(task_id, snap_id, "save", total)
        return snap_id

    async def load_snapshot(self, task_id: str, db=None) -> bool:
        data = await self.snapshot.load(task_id, db)
        if data is None:
            return False
        self.instant = LayerInstant.from_dict(data.get("instant", {}))
        self.short = LayerShort.from_dict(data.get("short", {}))
        self.long = LayerLong.from_dict(data.get("long", {}))
        self.global_ctx = LayerGlobal.from_dict(data.get("global", {}))
        if self._observer:
            self._observer.log_context_snapshot(task_id, data["snapshot_id"], "load", data["total_token"])
        return True

    # ── Prompt building ──

    def build_prompt(self, agent_role: str, task_instruction: str, disabled_layers: set[str] | None = None) -> str:
        layers = {
            "global": self._filter_global_for_role(agent_role),
            "long": self._filter_long_for_role(agent_role),
            "short": self._filter_short_for_role(agent_role),
            "instant": self._filter_instant_for_role(agent_role),
        }
        return self.injector.build(layers, task_instruction, disabled_layers)

    # ── Token stats ──

    def get_total_tokens(self) -> int:
        return (
            self.instant.token_count
            + self.short.token_count
            + self.long.token_count
            + self.global_ctx.token_count
        )

    def get_layer_token_counts(self) -> dict[str, int]:
        return {
            "instant": self.instant.token_count,
            "short": self.short.token_count,
            "long": self.long.token_count,
            "global": self.global_ctx.token_count,
        }

    # ── Permission filtering helpers ──

    def _filter_global_for_role(self, role: str) -> dict:
        if self.permissions.can_read(role, "layer_global"):
            return self.global_ctx.to_dict()
        return {}

    def _filter_long_for_role(self, role: str) -> dict:
        if self.permissions.can_read(role, "layer_long"):
            return self.long.to_dict()
        return {}

    def _filter_short_for_role(self, role: str) -> dict:
        if self.permissions.can_read(role, "layer_short"):
            return self.short.to_dict()
        return {}

    def _filter_instant_for_role(self, role: str) -> dict:
        if self.permissions.can_read(role, "layer_instant"):
            return self.instant.to_dict()
        return {}
