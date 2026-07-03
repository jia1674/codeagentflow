"""pipeline_episode_and_semantic_memory

Revision ID: 1604c68ec661
Revises: d8353b8d0a46
Create Date: 2026-06-30 09:59:42.057775

- Creates pipeline_episodes table (L2 episodic memory)
- Creates semantic_memories table (L3 semantic memory with pgvector)
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "1604c68ec661"
down_revision: Union[str, None] = "d8353b8d0a46"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "pipeline_episodes",
        sa.Column("episode_id", sa.String(48), primary_key=True),
        sa.Column("task_id", sa.String(24), index=True, nullable=False),
        sa.Column("project_id", sa.String(64), index=True, nullable=True),
        sa.Column("version", sa.Integer, default=1),
        sa.Column("parent_episode_id", sa.String(48), nullable=True),
        sa.Column("requirement", sa.Text, nullable=True),
        sa.Column("mock_mode", sa.String(10), nullable=True),
        sa.Column("config_snapshot", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("stage_results", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("quality_score", sa.Integer, nullable=True),
        sa.Column("delivered", sa.Boolean, default=False),
        sa.Column("package_version", sa.Integer, nullable=True),
        sa.Column("correction_history", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("agent_confidence_scores", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("trust_score_deltas", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("context_before", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("context_after", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("rag_chunks_used", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("total_tokens", sa.Integer, nullable=True),
        sa.Column("wall_time_ms", sa.Integer, nullable=True),
        sa.Column("status", sa.String(20), default="running"),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("error_info", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "semantic_memories",
        sa.Column("memory_id", sa.String(24), primary_key=True),
        sa.Column("source_episode_id", sa.String(48), index=True, nullable=True),
        sa.Column("project_id", sa.String(64), index=True, nullable=True),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("content_type", sa.String(20), nullable=True),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("embedding", Vector(1024), nullable=True),
        sa.Column("task_keywords", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("success", sa.Boolean, default=True),
        sa.Column("quality_score", sa.Integer, nullable=True),
        sa.Column("reuse_count", sa.Integer, default=0),
        sa.Column("expires_at", sa.String(24), nullable=True),
        sa.Column("related_memories", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("chunk_ids", sa.dialects.postgresql.JSONB, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("semantic_memories")
    op.drop_table("pipeline_episodes")
