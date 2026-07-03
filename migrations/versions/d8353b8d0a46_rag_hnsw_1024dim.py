"""rag_hnsw_1024dim

Revision ID: d8353b8d0a46
Revises:
Create Date: 2026-06-30 09:19:19.493528

- Alters rag_chunks.embedding column from 768 to 1024 (no data to preserve)
- Creates HNSW cosine index for vector similarity search
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d8353b8d0a46"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Recreate the embedding column with new dimension.
    # pgvector requires dropping and re-adding to change dim.
    op.execute(sa.text("ALTER TABLE rag_chunks ALTER COLUMN embedding TYPE vector(1024)"))

    # HNSW index for fast approximate nearest neighbor search via cosine distance
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS idx_rag_chunks_embedding_hnsw "
        "ON rag_chunks USING hnsw (embedding vector_cosine_ops) "
        "WITH (m = 16, ef_construction = 64)"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS idx_rag_chunks_embedding_hnsw"))
    op.execute(sa.text("ALTER TABLE rag_chunks ALTER COLUMN embedding TYPE vector(768)"))
