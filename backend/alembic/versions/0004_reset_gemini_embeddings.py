"""reset embeddings after the Gemini -> NVIDIA provider switch

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-13

Vectors produced by Gemini's embedding model live in a different vector
space than NVIDIA's, even though both are 768-dim -- comparing a NVIDIA
query vector against them returns confidently wrong matches. Clear them
(and the HNSW index built over them) so search fails loudly instead;
owners re-index from the Team page (POST /api/repos/{id}/reindex), which
re-embeds with the NVIDIA model and rebuilds the index.

Downgrade is a no-op: the old vectors can't be recovered, only re-created.
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_code_chunks_embedding")
    op.execute("UPDATE code_chunks SET embedding = NULL")


def downgrade() -> None:
    pass
