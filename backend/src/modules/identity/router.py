"""Identity, 7-Role RBAC & DB User Governance HTTP router (/api/v1/identity/*)."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import get_db
from src.modules.identity.schemas import (
    DevUserItem,
    IamEnvironmentStatusResponse,
    IdentityUserCreateRequest,
    IdentityUserItem,
    IdentityUserListResponse,
    IdentityUserRolesUpdateRequest,
    IdentityUserStatusRequest,
    IdentityUserUpdateRequest,
    PermissionCheckRequest,
    PermissionCheckResponse,
    TokenRequest,
    TokenResponse,
    UserProfileResponse,
)
from src.modules.identity.service import IdentityService
from src.shared.auth import AuthenticatedUser, get_current_user, require_roles
from src.shared.enums import UserRole

router = APIRouter()
service = IdentityService()


@router.post("/token", response_model=TokenResponse)
async def issue_token(
    payload: TokenRequest,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    """Authenticate Gate G1 prefix (dev/test) or signed OIDC JWT and issue env-bound JWT."""
    return await service.exchange_token_async(payload.id_token, db=db)


@router.get("/dev-users", response_model=list[DevUserItem])
async def list_dev_quick_login_users(
    db: AsyncSession = Depends(get_db),
) -> list[DevUserItem]:
    """List active DB users for dev/test quick-login; returns 404 in staging/production."""
    return await service.list_dev_users_async(db)


@router.post("/logout")
async def logout_session(
    current_user: AuthenticatedUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Release the authenticated user's active session slot and record SEC 08 audit."""
    return await service.logout_async(current_user, db=db)


@router.get("/me", response_model=UserProfileResponse)
async def get_my_profile(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> UserProfileResponse:
    """Return the signed-in user's organizational identity and scopes."""
    return service.get_profile(current_user)


@router.post("/check-permission", response_model=PermissionCheckResponse)
async def verify_audience_permission(
    payload: PermissionCheckRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> PermissionCheckResponse:
    """Verify whether the authenticated user may access a policy audience tag list."""
    return service.check_audience(current_user, payload.required_audiences)


@router.get("/iam-status", response_model=IamEnvironmentStatusResponse)
async def get_iam_and_environment_isolation_status(
    current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.ADMINISTRATOR, UserRole.PRIVACY_SECURITY_OWNER)
    ),
    db: AsyncSession = Depends(get_db),
) -> IamEnvironmentStatusResponse:
    """Inspect SEC 06 Test/Prod isolation, SEC 04 training lock, and IAM telemetry."""
    return await service.get_iam_environment_status_async(current_user, db=db)


@router.get("/users", response_model=IdentityUserListResponse)
async def list_identity_users(
    include_inactive: bool = Query(default=True),
    search: str | None = Query(default=None),
    role: UserRole | None = Query(default=None),
    _current_user: AuthenticatedUser = Depends(
        require_roles(UserRole.ADMINISTRATOR, UserRole.PRIVACY_SECURITY_OWNER)
    ),
    db: AsyncSession = Depends(get_db),
) -> IdentityUserListResponse:
    """List DB-backed named users and RBAC grants for admin & privacy governance."""
    return await service.list_users_async(
        db,
        include_inactive=include_inactive,
        search=search,
        role=role,
    )


@router.post("/users", response_model=IdentityUserItem, status_code=201)
async def create_identity_user(
    payload: IdentityUserCreateRequest,
    current_user: AuthenticatedUser = Depends(require_roles(UserRole.ADMINISTRATOR)),
    db: AsyncSession = Depends(get_db),
) -> IdentityUserItem:
    """Provision a named user & least-privilege RBAC grants (administrator only)."""
    return await service.create_user_async(db, current_user, payload)


@router.patch("/users/{user_id}", response_model=IdentityUserItem)
async def update_identity_user(
    user_id: str,
    payload: IdentityUserUpdateRequest,
    current_user: AuthenticatedUser = Depends(require_roles(UserRole.ADMINISTRATOR)),
    db: AsyncSession = Depends(get_db),
) -> IdentityUserItem:
    """Update organizational profile fields of a named user (administrator only)."""
    return await service.update_user_async(db, current_user, user_id, payload)


@router.put("/users/{user_id}/roles", response_model=IdentityUserItem)
async def update_identity_user_roles(
    user_id: str,
    payload: IdentityUserRolesUpdateRequest,
    current_user: AuthenticatedUser = Depends(require_roles(UserRole.ADMINISTRATOR)),
    db: AsyncSession = Depends(get_db),
) -> IdentityUserItem:
    """Replace RBAC roles/audiences with SoD/anti-lockout checks and immediate revocation."""
    return await service.update_user_roles_async(db, current_user, user_id, payload)


@router.post("/users/{user_id}/status", response_model=IdentityUserItem)
async def set_identity_user_status(
    user_id: str,
    payload: IdentityUserStatusRequest,
    current_user: AuthenticatedUser = Depends(require_roles(UserRole.ADMINISTRATOR)),
    db: AsyncSession = Depends(get_db),
) -> IdentityUserItem:
    """Soft-deactivate or reactivate a named user without deleting audit history."""
    return await service.set_user_status_async(db, current_user, user_id, payload)
