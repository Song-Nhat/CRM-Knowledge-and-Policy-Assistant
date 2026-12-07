"""Provision PostgreSQL retrieval extensions (unaccent, pg_trgm) and GIN/HNSW indexes.

Revision ID: 20261208_01
Revises: 20261207_01
"""

from alembic import op

revision = "20261208_01"
down_revision = "20261207_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_passages_title_trgm "
        "ON passages USING gin (title gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_passages_content_trgm "
        "ON passages USING gin (content gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_passage_embeddings_embedding_hnsw "
        "ON passage_embeddings USING hnsw (embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return

    op.execute("DROP INDEX IF EXISTS ix_passage_embeddings_embedding_hnsw")
    op.execute("DROP INDEX IF EXISTS ix_passages_content_trgm")
    op.execute("DROP INDEX IF EXISTS ix_passages_title_trgm")
