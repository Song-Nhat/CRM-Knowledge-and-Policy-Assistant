"""Add content_sha256 delta fingerprint to passage_embeddings and clause_ref trigram index.

Revision ID: 20261208_02
Revises: 20261208_01
"""

import sqlalchemy as sa
from alembic import op

revision = "20261208_02"
down_revision = "20261208_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "passage_embeddings" in inspector.get_table_names():
        existing_cols = {col["name"] for col in inspector.get_columns("passage_embeddings")}
        if "content_sha256" not in existing_cols:
            op.add_column(
                "passage_embeddings",
                sa.Column("content_sha256", sa.String(length=64), nullable=True),
            )
            op.create_index(
                "ix_passage_embeddings_content_sha256",
                "passage_embeddings",
                ["content_sha256"],
                unique=False,
            )

    if bind.dialect.name == "postgresql":
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_passages_clause_ref_trgm "
            "ON passages USING gin (clause_ref gin_trgm_ops)"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_passages_clause_ref_trgm")

    inspector = sa.inspect(bind)
    if "passage_embeddings" in inspector.get_table_names():
        existing_cols = {col["name"] for col in inspector.get_columns("passage_embeddings")}
        if "content_sha256" in existing_cols:
            existing_indexes = {
                idx["name"] for idx in inspector.get_indexes("passage_embeddings")
            }
            if "ix_passage_embeddings_content_sha256" in existing_indexes:
                op.drop_index(
                    "ix_passage_embeddings_content_sha256",
                    table_name="passage_embeddings",
                )
            op.drop_column("passage_embeddings", "content_sha256")
