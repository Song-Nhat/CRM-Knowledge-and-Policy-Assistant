"""Canonical 20 SongNhat Pilot named-user seed definitions & idempotent DB upserter."""

from __future__ import annotations

from typing import TypedDict

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.identity.models import User, UserRoleAssignment
from src.shared.auth import G1_NAMED_USERS_DIRECTORY


class BaselineUserSpec(TypedDict):
    user_id: str
    email: str
    full_name: str
    company: str
    branch: str
    department: str
    roles: tuple[str, ...]
    allowed_audiences: str


BASELINE_USER_DISPLAY: dict[str, tuple[str, str]] = {
    "p1-my-van": ("Vắn Mỹ Vân", "sponsor"),
    "p2-huu-tai": ("Trương Đình Hữu Tài", "policy_owner"),
    "p3-chi-kha": ("Trần Chí Kha", "steward"),
    "p4-tra-my": ("Ngô Thị Trà My", "sales"),
    "p5-anh-khoa": ("Nguyễn Anh Khoa", "security"),
    "s1-hoang-tien": ("Hoàng Tiến", "crm"),
    "s2-quoc-hung": ("Trần Quốc Hưng", "steward"),
    "s3-yen-nhi": ("Phạm Lương Yến Nhi", "crm"),
    "s4-quy-hai": ("Phạm Quý Hải", "evaluation"),
    "s5-ngoc-duy": ("Nguyễn Ngọc Duy", "ops"),
    "p2-sub-quoting": ("Đại diện Chính sách Báo giá", "sales"),
    "p2-sub-custinfo": ("Đại diện Chính sách Hồ sơ KH", "cs"),
    "p2-sub-warranty": ("Đại diện Chính sách Bảo hành", "warranty"),
    "p3-rec-steward-01": ("Quản lý Tri thức & Chuyển tuyến 01", "steward"),
    "p3-rec-steward-02": ("Quản lý Tri thức Đối soát 02", "steward"),
    "p4-staff-sales-01": ("Nhân viên Kinh doanh HCM 01", "sales"),
    "p4-staff-sales-02": ("Nhân viên Kinh doanh HN 02", "sales"),
    "p4-staff-cs-01": ("Nhân viên CSKH HCM 01", "cs"),
    "p4-staff-warranty-01": ("Kỹ thuật Bảo hành DN 01", "warranty"),
    "p4-staff-warranty-02": ("Kỹ thuật Bảo hành HCM 02", "warranty"),
}


def get_baseline_named_users_seed() -> list[BaselineUserSpec]:
    """Return the 20 SongNhat Pilot named-user records covering all 7 UserRole values."""
    specs: list[BaselineUserSpec] = []
    for uid, auth_user in G1_NAMED_USERS_DIRECTORY.items():
        full_name, department = BASELINE_USER_DISPLAY.get(uid, (uid, "crm"))
        roles = tuple(sorted(r.value for r in auth_user.roles))
        audiences = ",".join(sorted(auth_user.allowed_audiences)) or "reader"
        specs.append(
            BaselineUserSpec(
                user_id=auth_user.user_id,
                email=auth_user.email.strip().lower(),
                full_name=full_name,
                company=auth_user.company,
                branch=auth_user.branch,
                department=department,
                roles=roles,
                allowed_audiences=audiences,
            )
        )
    return specs


async def seed_baseline_identity_users_async(db: AsyncSession) -> dict[str, int]:
    """Idempotently seed the 20 SongNhat named users if they do not yet exist in PostgreSQL."""
    specs = get_baseline_named_users_seed()
    existing_count = int((await db.execute(select(func.count(User.id)))).scalar_one() or 0)
    if existing_count > 0:
        return {"existing_users": existing_count, "users_inserted": 0, "roles_inserted": 0}

    users_inserted = 0
    roles_inserted = 0
    for spec in specs:
        db.add(
            User(
                id=spec["user_id"],
                email=spec["email"],
                full_name=spec["full_name"],
                company=spec["company"],
                branch=spec["branch"],
                department=spec["department"],
                is_active=True,
            )
        )
        users_inserted += 1
        for role_name in spec["roles"]:
            db.add(
                UserRoleAssignment(
                    user_id=spec["user_id"],
                    role_name=role_name,
                    allowed_audiences=spec["allowed_audiences"],
                )
            )
            roles_inserted += 1
    await db.commit()
    return {
        "existing_users": existing_count,
        "users_inserted": users_inserted,
        "roles_inserted": roles_inserted,
    }
