"""Pydantic schemas for organizational authentication, 7-role RBAC, and DB user governance."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.shared.enums import UserRole


class TokenRequest(BaseModel):
    """Organization-managed OIDC/SSO assertion exchange payload (SEC 01)."""

    id_token: str = Field(..., min_length=16, max_length=4096)


class TokenResponse(BaseModel):
    """Issued bearer session metadata."""

    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int = 3600


class UserProfileResponse(BaseModel):
    """Authenticated user profile with least-privilege scopes."""

    user_id: str
    email: str
    roles: list[UserRole]
    company: str
    branch: str
    allowed_audiences: list[str]


class PermissionCheckRequest(BaseModel):
    """Request to verify organizational permission against policy audience tags."""

    required_audiences: list[str] = Field(default_factory=list)


class PermissionCheckResponse(BaseModel):
    """Result of policy audience & role verification."""

    allowed: bool
    user_id: str
    effective_roles: list[UserRole]


class IamEnvironmentStatusResponse(BaseModel):
    """Gate G1 isolated Test vs Prod (VPC/DB/Storage/Keys) & 4-role IAM telemetry."""

    app_env: str
    isolated_from_production: bool
    isolation_layers: dict[str, bool]
    llm_allow_training: bool
    llm_zero_data_retention: bool
    llm_telemetry_enabled: bool
    core_system_roles: list[UserRole]
    named_users_count: int
    max_named_users: int
    active_sessions_count: int
    max_concurrent_sessions: int
    audit_events_count: int


class IdentityUserItem(BaseModel):
    """Canonical PostgreSQL-backed named user + RBAC grants (no credentials stored)."""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    email: str
    full_name: str
    company: str
    branch: str
    department: str
    is_active: bool
    roles: list[UserRole]
    allowed_audiences: list[str]
    created_at: datetime | None = None
    updated_at: datetime | None = None


class IdentityUserListResponse(BaseModel):
    """Paginated/filtered named user directory paired with Pilot 20-user cap telemetry."""

    model_config = ConfigDict(extra="forbid")

    items: list[IdentityUserItem]
    total: int
    active_count: int
    max_named_users: int


class IdentityUserCreateRequest(BaseModel):
    """Admin payload to provision a named user + RBAC roles (SEC 01: zero passwords)."""

    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    email: str = Field(..., min_length=3, max_length=255)
    full_name: str = Field(..., min_length=1, max_length=255)
    company: str = Field(default="SN", min_length=1, max_length=64)
    branch: str = Field(default="all", min_length=1, max_length=64)
    department: str = Field(default="crm", min_length=1, max_length=64)
    roles: list[UserRole] = Field(..., min_length=1)
    allowed_audiences: list[str] = Field(default_factory=lambda: ["reader"])
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("email")
    @classmethod
    def _validate_email_format(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if "@" not in cleaned or cleaned.startswith("@") or cleaned.endswith("@"):
            raise ValueError("Invalid organizational email address.")
        return cleaned


class IdentityUserUpdateRequest(BaseModel):
    """Admin payload to update organizational metadata for an existing user."""

    model_config = ConfigDict(extra="forbid")

    email: str | None = Field(default=None, min_length=3, max_length=255)
    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    company: str | None = Field(default=None, min_length=1, max_length=64)
    branch: str | None = Field(default=None, min_length=1, max_length=64)
    department: str | None = Field(default=None, min_length=1, max_length=64)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("email")
    @classmethod
    def _validate_optional_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if "@" not in cleaned or cleaned.startswith("@") or cleaned.endswith("@"):
            raise ValueError("Invalid organizational email address.")
        return cleaned


class IdentityUserRolesUpdateRequest(BaseModel):
    """Admin payload to replace RBAC roles & policy audiences for a user (triggers revocation)."""

    model_config = ConfigDict(extra="forbid")

    roles: list[UserRole] = Field(..., min_length=1)
    allowed_audiences: list[str] | None = Field(default=None)
    reason: str | None = Field(default=None, max_length=500)


class IdentityUserStatusRequest(BaseModel):
    """Admin payload to soft-deactivate or reactivate a named user (SEC 08: no hard delete)."""

    model_config = ConfigDict(extra="forbid")

    is_active: bool
    reason: str = Field(..., min_length=5, max_length=500)


class DevUserItem(BaseModel):
    """Non-secret active DB user item returned by dev/test quick-login selector."""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    email: str
    full_name: str
    roles: list[UserRole]
