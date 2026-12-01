"""Link stored citations to policy versions and repair imported version aliases.

Revision ID: 20261130_01
Revises: 20261128_01
"""

import sqlalchemy as sa
from alembic import op

revision = "20261130_01"
down_revision = "20261128_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "answer_citations",
        sa.Column("policy_version_id", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "ix_answer_citations_policy_version_id",
        "answer_citations",
        ["policy_version_id"],
    )

    op.execute(
        sa.text(
            """
            WITH candidates AS (
                SELECT pv.id AS policy_version_id, MIN(dv.id) AS document_version_id
                FROM policy_versions AS pv
                JOIN document_versions AS dv
                  ON dv.id = split_part(pv.document_version_id, ':', 2)
                  OR dv.id LIKE '%:' || split_part(pv.document_version_id, ':', 2)
                GROUP BY pv.id
                HAVING COUNT(DISTINCT dv.id) = 1
            )
            UPDATE policy_versions AS pv
            SET document_version_id = candidates.document_version_id
            FROM candidates
            WHERE pv.id = candidates.policy_version_id
              AND pv.document_version_id <> candidates.document_version_id
            """
        )
    )
    op.execute(
        sa.text(
            """
            WITH candidates AS (
                SELECT cf.id AS critical_field_id, MIN(dv.id) AS document_version_id
                FROM critical_fields AS cf
                JOIN document_versions AS dv
                  ON dv.id = split_part(cf.document_version_id, ':', 2)
                  OR dv.id LIKE '%:' || split_part(cf.document_version_id, ':', 2)
                GROUP BY cf.id
                HAVING COUNT(DISTINCT dv.id) = 1
            )
            UPDATE critical_fields AS cf
            SET document_version_id = candidates.document_version_id
            FROM candidates
            WHERE cf.id = candidates.critical_field_id
              AND cf.document_version_id <> candidates.document_version_id
            """
        )
    )
    op.execute(
        sa.text(
            """
            WITH candidates AS (
                SELECT ac.id AS citation_id, MIN(cf.policy_version_id) AS policy_version_id
                FROM answer_citations AS ac
                JOIN critical_fields AS cf
                  ON cf.document_version_id = ac.document_version_id
                GROUP BY ac.id
                HAVING COUNT(DISTINCT cf.policy_version_id) = 1
            )
            UPDATE answer_citations AS ac
            SET policy_version_id = candidates.policy_version_id
            FROM candidates
            WHERE ac.id = candidates.citation_id
            """
        )
    )


def downgrade() -> None:
    op.drop_index(
        "ix_answer_citations_policy_version_id",
        table_name="answer_citations",
    )
    op.drop_column("answer_citations", "policy_version_id")
