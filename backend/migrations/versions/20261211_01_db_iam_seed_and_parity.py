"""Seed 20 baseline SongNhat named users into PostgreSQL IAM tables when empty (T010).

Revision ID: 20261211_01
Revises: 20261208_02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from src.modules.identity.baseline_users import get_baseline_named_users_seed

revision = "20261211_01"
down_revision = "20261208_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "users" not in tables or "user_roles" not in tables:
        return

    existing_count = int(bind.execute(sa.text("SELECT count(*) FROM users")).scalar_one() or 0)
    if existing_count > 0:
        return

    for spec in get_baseline_named_users_seed():
        if bind.dialect.name == "postgresql":
            bind.execute(
                sa.text(
                    "INSERT INTO users (id, email, full_name, company, branch, "
                    "department, is_active, created_at, updated_at) "
                    "VALUES (:id, :email, :full_name, :company, :branch, "
                    ":department, true, now(), now()) "
                    "ON CONFLICT (id) DO NOTHING"
                ),
                {
                    "id": spec["user_id"],
                    "email": spec["email"],
                    "full_name": spec["full_name"],
                    "company": spec["company"],
                    "branch": spec["branch"],
                    "department": spec["department"],
                },
            )
            for role_name in spec["roles"]:
                bind.execute(
                    sa.text(
                        "INSERT INTO user_roles (user_id, role_name, allowed_audiences, "
                        "created_at, updated_at) "
                        "VALUES (:user_id, :role_name, :allowed_audiences, now(), now()) "
                        "ON CONFLICT ON CONSTRAINT uq_user_role DO NOTHING"
                    ),
                    {
                        "user_id": spec["user_id"],
                        "role_name": role_name,
                        "allowed_audiences": spec["allowed_audiences"],
                    },
                )
        else:
            bind.execute(
                sa.text(
                    "INSERT INTO users (id, email, full_name, company, branch, "
                    "department, is_active, created_at, updated_at) "
                    "VALUES (:id, :email, :full_name, :company, :branch, "
                    ":department, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {
                    "id": spec["user_id"],
                    "email": spec["email"],
                    "full_name": spec["full_name"],
                    "company": spec["company"],
                    "branch": spec["branch"],
                    "department": spec["department"],
                },
            )
            for role_name in spec["roles"]:
                bind.execute(
                    sa.text(
                        "INSERT INTO user_roles (user_id, role_name, allowed_audiences, "
                        "created_at, updated_at) "
                        "VALUES (:user_id, :role_name, :allowed_audiences, "
                        "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    ),
                    {
                        "user_id": spec["user_id"],
                        "role_name": role_name,
                        "allowed_audiences": spec["allowed_audiences"],
                    },
                )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "users" not in tables:
        return
    # Safe no-op if real/custom accounts have been provisioned beyond baseline seed.
    baseline_ids = {spec["user_id"] for spec in get_baseline_named_users_seed()}
    rows = bind.execute(sa.text("SELECT id FROM users")).scalars().all()
    if set(rows) <= baseline_ids:
        if bind.dialect.name == "postgresql":
            bind.execute(
                sa.text("DELETE FROM user_roles WHERE user_id = ANY(:ids)"),
                {"ids": list(baseline_ids)},
            )
            bind.execute(
                sa.text("DELETE FROM users WHERE id = ANY(:ids)"),
                {"ids": list(baseline_ids)},
            )
        else:
            bind.execute(sa.text("DELETE FROM user_roles"))
            bind.execute(sa.text("DELETE FROM users"))
