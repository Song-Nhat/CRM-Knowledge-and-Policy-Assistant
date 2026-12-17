"""Widen local_referrals.hold_reason from VARCHAR(64) to VARCHAR(512) for UX-BUG-01.

Revision ID: 20261217_01
Revises: 20261211_01
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20261217_01"
down_revision = "20261211_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "local_referrals",
        "hold_reason",
        existing_type=sa.String(length=64),
        type_=sa.String(length=512),
        existing_nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "local_referrals",
        "hold_reason",
        existing_type=sa.String(length=512),
        type_=sa.String(length=64),
        existing_nullable=True,
        postgresql_using="LEFT(hold_reason, 64)",
    )
