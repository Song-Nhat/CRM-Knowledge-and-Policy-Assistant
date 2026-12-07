"""Create pilot_effort_logs table for Gate G3 pilot effort and lost-effort telemetry.

Revision ID: 20261207_01
Revises: 20261130_01
"""

import sqlalchemy as sa
from alembic import op

revision = "20261207_01"
down_revision = "20261130_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pilot_effort_logs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("answer_package_id", sa.String(length=64), nullable=True),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("pilot_arm", sa.String(length=32), nullable=False, server_default="arm_b_ckpa"),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("lookup_seconds", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("verify_seconds", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("manual_rework_seconds", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_seconds", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_lost_effort", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_pilot_effort_logs_task_id", "pilot_effort_logs", ["task_id"])
    op.create_index(
        "ix_pilot_effort_logs_answer_package_id",
        "pilot_effort_logs",
        ["answer_package_id"],
    )
    op.create_index("ix_pilot_effort_logs_actor_id", "pilot_effort_logs", ["actor_id"])
    op.create_index("ix_pilot_effort_logs_outcome", "pilot_effort_logs", ["outcome"])
    op.create_index("ix_pilot_effort_logs_is_lost_effort", "pilot_effort_logs", ["is_lost_effort"])


def downgrade() -> None:
    op.drop_index("ix_pilot_effort_logs_is_lost_effort", table_name="pilot_effort_logs")
    op.drop_index("ix_pilot_effort_logs_outcome", table_name="pilot_effort_logs")
    op.drop_index("ix_pilot_effort_logs_actor_id", table_name="pilot_effort_logs")
    op.drop_index("ix_pilot_effort_logs_answer_package_id", table_name="pilot_effort_logs")
    op.drop_index("ix_pilot_effort_logs_task_id", table_name="pilot_effort_logs")
    op.drop_table("pilot_effort_logs")
