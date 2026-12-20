"""
Batch-embeds CodeChunk rows for a repo, then builds the pgvector HNSW
index. Called from ingestion.py after parsing completes. The index is
deliberately created AFTER embeddings are populated -- building it
against an empty/partial column is wasted work that gets redone as
rows fill in, per the project's ingestion-order constraint.
"""
from __future__ import annotations

import logging

import sqlalchemy
from sqlalchemy.orm import Session

from app.models.code_chunk import CodeChunk
from app.services import nvidia

logger = logging.getLogger(__name__)

# NVIDIA's hosted embedding endpoint caps batch size well below Gemini's;
# 50 stays comfortably under it.
BATCH_SIZE = 50


def embed_repo_chunks(db: Session, repo_id) -> None:
    """
    Embeds every CodeChunk row for repo_id where embedding IS NULL, in
    batches of BATCH_SIZE, committing after each batch so partial
    progress survives a mid-run crash. Then (re)builds the HNSW index.
    """
    pending = (
        db.query(CodeChunk)
        .filter(CodeChunk.repo_id == repo_id, CodeChunk.embedding.is_(None))
        .all()
    )
    if not pending:
        return

    for i in range(0, len(pending), BATCH_SIZE):
        batch = pending[i : i + BATCH_SIZE]
        try:
            vectors = _embed_batch([c.content for c in batch])
        except Exception:
            logger.exception(
                "Embedding batch failed (chunks %d-%d of repo %s); skipping batch",
                i, i + len(batch), repo_id,
            )
            continue
        for chunk, vector in zip(batch, vectors):
            chunk.embedding = vector
        db.commit()

    _create_hnsw_index(db)


def _embed_batch(texts: list[str]) -> list[list[float]]:
    # Indexed code is the "passage" side of NVIDIA's asymmetric retrieval
    # embedder; questions are embedded as "query" (see llm.embed_text).
    return nvidia.embed(texts, input_type="passage")


def _create_hnsw_index(db: Session) -> None:
    db.execute(
        sqlalchemy.text(
            "CREATE INDEX IF NOT EXISTS idx_code_chunks_embedding "
            "ON code_chunks USING hnsw (embedding vector_cosine_ops)"
        )
    )
    db.commit()
