"""Authentication, 4-role IAM & RBAC enforcement (SEC 01, SEC 06, SRS-FR-02)."""

import asyncio
import re
import time
import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import redis
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from redis.exceptions import RedisError

from src.config import settings
from src.shared.enums import EvalPartition, UserRole
from src.shared.exceptions import AccessDenied

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/identity/token")
REVOKED_JTI_KEY_PREFIX = "ckpa:iam:revoked_jti:"
USER_REVOKED_AFTER_KEY_PREFIX = "ckpa:iam:user_revoked_after:"
_REVOKED_JTIS: dict[str, int] = {}
_USER_REVOKED_AFTER: dict[str, tuple[int, int]] = {}

# Four core software system roles defined in RFP Section 2 (p.4) / SYS-01..SYS-04
SECTION2_CORE_SYSTEM_ROLES: frozenset[UserRole] = frozenset(
    {
        UserRole.READER,
        UserRole.POLICY_OWNER,
        UserRole.STEWARD,
        UserRole.ADMINISTRATOR,
    }
)

# Compatible combined roles approved by Privacy & Security Owner [P5] per RULE-11-04
COMPATIBLE_COMBINED_ROLE_SETS: tuple[frozenset[UserRole], ...] = (
    frozenset({UserRole.READER, UserRole.POLICY_OWNER}),
    frozenset({UserRole.READER, UserRole.STEWARD}),
    frozenset({UserRole.POLICY_OWNER, UserRole.REFERRAL_HANDLER}),
    frozenset({UserRole.STEWARD, UserRole.REFERRAL_HANDLER}),
    frozenset({UserRole.ADMINISTRATOR, UserRole.PRIVACY_SECURITY_OWNER}),
)


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """Verified organizational identity and least-privilege authorization context."""

    user_id: str
    email: str
    roles: frozenset[UserRole]
    company: str = "SN"
    branch: str = "all"
    allowed_audiences: frozenset[str] = field(default_factory=lambda: frozenset({"reader"}))
    jti: str = ""
    exp: int | None = None


_IAM_REDIS_CLIENTS: dict[str, Any] = {}


def _is_production_env() -> bool:
    return settings.APP_ENV.strip().lower() in {"production", "staging"}


def get_iam_redis_client() -> Any:
    """Return a cached short-timeout Redis client/pool for IAM session cap & JWT revocation."""
    url = settings.REDIS_URL
    client = _IAM_REDIS_CLIENTS.get(url)
    if client is None:
        client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=0.2,
            socket_timeout=0.2,
        )
        _IAM_REDIS_CLIENTS[url] = client
    return client


def _prune_revoked_jtis(now_ts: int) -> None:
    expired = [k for k, exp_ts in _REVOKED_JTIS.items() if exp_ts <= now_ts]
    for k in expired:
        del _REVOKED_JTIS[k]


def revoke_access_token(jti: str, exp_ts: int | None) -> None:
    """Revoke a JWT ID until expiry in Redis (fail-closed 503 in prod, memory fallback in dev)."""
    if not jti:
        return
    now_ts = int(datetime.now(UTC).timestamp())
    ttl = max(
        1,
        (exp_ts - now_ts)
        if exp_ts is not None
        else settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )
    try:
        client = get_iam_redis_client()
        client.set(f"{REVOKED_JTI_KEY_PREFIX}{jti}", "1", ex=ttl)
        return
    except (RedisError, OSError, ValueError) as exc:
        if _is_production_env():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="IAM revocation store (Redis) unavailable (fail-closed SEC 01).",
            ) from exc
    _prune_revoked_jtis(now_ts)
    _REVOKED_JTIS[jti] = now_ts + ttl


def is_token_revoked(jti: str) -> bool:
    """Check whether a JWT ID has been revoked (fail-closed 503 in prod if Redis unavailable)."""
    if not jti:
        return False
    try:
        client = get_iam_redis_client()
        return bool(client.exists(f"{REVOKED_JTI_KEY_PREFIX}{jti}"))
    except (RedisError, OSError, ValueError) as exc:
        if _is_production_env():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="IAM revocation store (Redis) unavailable (fail-closed SEC 01).",
            ) from exc
    now_ts = int(datetime.now(UTC).timestamp())
    _prune_revoked_jtis(now_ts)
    return jti in _REVOKED_JTIS


def _prune_revoked_users(now_ts: int) -> None:
    expired = [uid for uid, (_rev_us, exp_ts) in _USER_REVOKED_AFTER.items() if exp_ts <= now_ts]
    for uid in expired:
        del _USER_REVOKED_AFTER[uid]


def _normalize_epoch_us(raw_ts: int) -> int:
    """Normalize seconds/ms/us timestamps into microseconds."""
    if raw_ts < 10_000_000_000:  # seconds
        return raw_ts * 1_000_000
    if raw_ts < 10_000_000_000_000:  # milliseconds
        return raw_ts * 1_000
    return raw_ts


def revoke_user_tokens_after(user_id: str, revoked_at_epoch: int | None = None) -> int:
    """Invalidate all tokens issued for ``user_id`` at or before ``revoked_at_epoch``."""
    clean_uid = user_id.strip()
    if not clean_uid:
        return 0
    now_ts = int(datetime.now(UTC).timestamp())
    revoked_us = (
        _normalize_epoch_us(int(revoked_at_epoch))
        if revoked_at_epoch is not None
        else time.time_ns() // 1_000
    )
    ttl = max(60, settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60)
    try:
        client = get_iam_redis_client()
        client.set(f"{USER_REVOKED_AFTER_KEY_PREFIX}{clean_uid}", str(revoked_us), ex=ttl)
        return revoked_us
    except (RedisError, OSError, ValueError) as exc:
        if _is_production_env():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="IAM revocation store (Redis) unavailable (fail-closed SEC 01).",
            ) from exc
    _prune_revoked_users(now_ts)
    _USER_REVOKED_AFTER[clean_uid] = (revoked_us, now_ts + ttl)
    return revoked_us


def is_user_token_revoked(
    user_id: str,
    issued_at_epoch: int | None,
    *,
    issued_at_us: int | None = None,
) -> bool:
    """Check whether a user's token was issued at/before their per-user revocation cutoff."""
    clean_uid = user_id.strip()
    if not clean_uid:
        return False
    raw_cutoff: str | None = None
    try:
        client = get_iam_redis_client()
        redis_key = f"{USER_REVOKED_AFTER_KEY_PREFIX}{clean_uid}"
        if hasattr(client, "get"):
            val = client.get(redis_key)
            raw_cutoff = str(val) if val is not None else None
        elif hasattr(client, "kv") and isinstance(client.kv, dict):
            val = client.kv.get(redis_key)
            raw_cutoff = str(val) if val is not None else None
    except (RedisError, OSError, ValueError) as exc:
        if _is_production_env():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="IAM revocation store (Redis) unavailable (fail-closed SEC 01).",
            ) from exc
        now_ts = int(datetime.now(UTC).timestamp())
        _prune_revoked_users(now_ts)
        entry = _USER_REVOKED_AFTER.get(clean_uid)
        raw_cutoff = str(entry[0]) if entry is not None else None

    if raw_cutoff is None:
        return False
    try:
        cutoff_us = _normalize_epoch_us(int(raw_cutoff))
    except ValueError:
        return True
    token_us = (
        int(issued_at_us)
        if issued_at_us is not None
        else (_normalize_epoch_us(int(issued_at_epoch)) if issued_at_epoch is not None else None)
    )
    if token_us is None:
        return True
    return token_us <= cutoff_us


def reset_revoked_tokens() -> None:
    """Clear revoked JWT state in memory and Redis for deterministic testing."""
    _REVOKED_JTIS.clear()
    _USER_REVOKED_AFTER.clear()
    try:
        client = get_iam_redis_client()
        keys = list(client.scan_iter(match=f"{REVOKED_JTI_KEY_PREFIX}*"))
        keys.extend(client.scan_iter(match=f"{USER_REVOKED_AFTER_KEY_PREFIX}*"))
        if keys:
            client.delete(*keys)
    except (RedisError, OSError, ValueError):
        pass


def validate_compatible_roles(roles: frozenset[UserRole]) -> bool:
    """Enforce RFP Section 2 & RULE-11-04/05 role combination & SoD boundaries."""
    if not roles:
        return False
    # RULE-11-05: Independent evaluator (S4) must remain strictly isolated from build/curation
    if UserRole.INDEPENDENT_EVALUATOR in roles and len(roles) > 1:
        return False
    if len(roles) == 1:
        return True
    return roles in COMPATIBLE_COMBINED_ROLE_SETS


def _build_g1_named_users_directory() -> dict[str, AuthenticatedUser]:
    """Construct the 20 named users directory for SongNhat G1 isolated test environment."""
    users: list[AuthenticatedUser] = [
        # P1..P5 Purchaser & S1..S5 Supplier Team (10 core RFP Section 11 members)
        AuthenticatedUser(
            user_id="p1-my-van",
            email="my.van@songnhat.vn",
            roles=frozenset({UserRole.READER, UserRole.POLICY_OWNER}),
            allowed_audiences=frozenset({"reader", "policy_owner", "sponsor"}),
        ),
        AuthenticatedUser(
            user_id="p2-huu-tai",
            email="huu.tai@songnhat.vn",
            roles=frozenset({UserRole.POLICY_OWNER}),
            allowed_audiences=frozenset({"reader", "policy_owner"}),
        ),
        AuthenticatedUser(
            user_id="p3-chi-kha",
            email="chi.kha@songnhat.vn",
            roles=frozenset({UserRole.STEWARD}),
            allowed_audiences=frozenset({"reader", "steward"}),
        ),
        AuthenticatedUser(
            user_id="p4-tra-my",
            email="tra.my@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            allowed_audiences=frozenset({"reader", "sales", "cs", "warranty"}),
        ),
        AuthenticatedUser(
            user_id="p5-anh-khoa",
            email="anh.khoa@songnhat.vn",
            roles=frozenset({UserRole.ADMINISTRATOR, UserRole.PRIVACY_SECURITY_OWNER}),
            allowed_audiences=frozenset({"reader", "administrator", "privacy_security_owner"}),
        ),
        AuthenticatedUser(
            user_id="s1-hoang-tien",
            email="hoang.tien@supplier.songnhat.vn",
            roles=frozenset({UserRole.READER}),
            allowed_audiences=frozenset({"reader"}),
        ),
        AuthenticatedUser(
            user_id="s2-quoc-hung",
            email="quoc.hung@supplier.songnhat.vn",
            roles=frozenset({UserRole.STEWARD}),
            allowed_audiences=frozenset({"reader", "steward"}),
        ),
        AuthenticatedUser(
            user_id="s3-yen-nhi",
            email="yen.nhi@supplier.songnhat.vn",
            roles=frozenset({UserRole.READER}),
            allowed_audiences=frozenset({"reader"}),
        ),
        AuthenticatedUser(
            user_id="s4-quy-hai",
            email="quy.hai@supplier.songnhat.vn",
            roles=frozenset({UserRole.INDEPENDENT_EVALUATOR}),
            allowed_audiences=frozenset({"reader", "independent_evaluator"}),
        ),
        AuthenticatedUser(
            user_id="s5-ngoc-duy",
            email="ngoc.duy@supplier.songnhat.vn",
            roles=frozenset({UserRole.ADMINISTRATOR}),
            allowed_audiences=frozenset({"reader", "administrator"}),
        ),
        # 3 Policy Owner Substitutes (P2-SUB for the 3 policy families - VN 04)
        AuthenticatedUser(
            user_id="p2-sub-quoting",
            email="sub.quoting@songnhat.vn",
            roles=frozenset({UserRole.POLICY_OWNER}),
            allowed_audiences=frozenset({"reader", "policy_owner", "sales"}),
        ),
        AuthenticatedUser(
            user_id="p2-sub-custinfo",
            email="sub.custinfo@songnhat.vn",
            roles=frozenset({UserRole.POLICY_OWNER}),
            allowed_audiences=frozenset({"reader", "policy_owner", "cs"}),
        ),
        AuthenticatedUser(
            user_id="p2-sub-warranty",
            email="sub.warranty@songnhat.vn",
            roles=frozenset({UserRole.POLICY_OWNER}),
            allowed_audiences=frozenset({"reader", "policy_owner", "warranty"}),
        ),
        # 2 Data Reconciliation / Steward backups (P3-REC)
        AuthenticatedUser(
            user_id="p3-rec-steward-01",
            email="steward.rec01@songnhat.vn",
            roles=frozenset({UserRole.STEWARD, UserRole.REFERRAL_HANDLER}),
            allowed_audiences=frozenset({"reader", "steward", "referral_handler"}),
        ),
        AuthenticatedUser(
            user_id="p3-rec-steward-02",
            email="steward.rec02@songnhat.vn",
            roles=frozenset({UserRole.READER, UserRole.STEWARD}),
            allowed_audiences=frozenset({"reader", "steward"}),
        ),
        # 5 Additional SongNhat Representative Staff Users (P4 readers -> total 20 named users)
        AuthenticatedUser(
            user_id="p4-staff-sales-01",
            email="staff.sales01@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            branch="HCM",
            allowed_audiences=frozenset({"reader", "sales"}),
        ),
        AuthenticatedUser(
            user_id="p4-staff-sales-02",
            email="staff.sales02@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            branch="HN",
            allowed_audiences=frozenset({"reader", "sales"}),
        ),
        AuthenticatedUser(
            user_id="p4-staff-cs-01",
            email="staff.cs01@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            branch="HCM",
            allowed_audiences=frozenset({"reader", "cs"}),
        ),
        AuthenticatedUser(
            user_id="p4-staff-warranty-01",
            email="staff.warranty01@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            branch="DN",
            allowed_audiences=frozenset({"reader", "warranty"}),
        ),
        AuthenticatedUser(
            user_id="p4-staff-warranty-02",
            email="staff.warranty02@songnhat.vn",
            roles=frozenset({UserRole.READER}),
            branch="HCM",
            allowed_audiences=frozenset({"reader", "warranty"}),
        ),
    ]
    return {u.user_id: u for u in users}


G1_NAMED_USERS_DIRECTORY: dict[str, AuthenticatedUser] = _build_g1_named_users_directory()


def _build_dev_role_users_directory() -> dict[str, AuthenticatedUser]:
    """Build dev/test SSO accounts mapped 1-to-1 to each system UserRole."""
    role_specs: list[tuple[UserRole, frozenset[str]]] = [
        (UserRole.READER, frozenset({"reader", "sales", "cs", "warranty"})),
        (UserRole.POLICY_OWNER, frozenset({"reader", "policy_owner"})),
        (UserRole.STEWARD, frozenset({"reader", "steward"})),
        (UserRole.REFERRAL_HANDLER, frozenset({"reader", "referral_handler"})),
        (UserRole.ADMINISTRATOR, frozenset({"reader", "administrator"})),
        (UserRole.PRIVACY_SECURITY_OWNER, frozenset({"reader", "privacy_security_owner"})),
        (UserRole.INDEPENDENT_EVALUATOR, frozenset({"reader", "independent_evaluator"})),
    ]
    return {
        role.value: AuthenticatedUser(
            user_id=role.value,
            email=f"{role.value}@songnhat.vn",
            roles=frozenset({role}),
            allowed_audiences=audiences,
        )
        for role, audiences in role_specs
    }


# shortcut: dev/test-only lookup kept separate from 20-user cap; remove when real OIDC is universal
DEV_ROLE_USERS_DIRECTORY: dict[str, AuthenticatedUser] = _build_dev_role_users_directory()


def create_access_token(
    user: AuthenticatedUser,
    *,
    expires_minutes: int | None = None,
    app_env: str | None = None,
) -> str:
    """Mint an environment-bound JWT bearer token for a verified named user (SEC 01, SEC 06)."""
    if not validate_compatible_roles(user.roles):
        raise ValueError("Incompatible or SoD-forbidden role combination (RULE-11-04/05).")

    ttl_minutes = (
        expires_minutes
        if expires_minutes is not None
        else settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES
    )
    now = datetime.now(UTC)
    target_env = (app_env if app_env is not None else settings.APP_ENV).strip().lower()
    claims: dict[str, object] = {
        "sub": user.user_id,
        "email": user.email,
        "roles": sorted(r.value for r in user.roles),
        "company": user.company,
        "branch": user.branch,
        "allowed_audiences": sorted(user.allowed_audiences),
        "env": target_env,
        "jti": user.jti or uuid.uuid4().hex,
        "iat": int(now.timestamp()),
        "iat_us": time.time_ns() // 1_000,
        "exp": int((now + timedelta(minutes=ttl_minutes)).timestamp()),
    }
    return str(
        jwt.encode(claims, settings.APP_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    )


def verify_access_token(token: str) -> AuthenticatedUser:
    """Verify JWT signature, expiry, SEC 06 environment boundary, and RULE-11-04 roles."""
    try:
        payload = jwt.decode(
            token,
            settings.APP_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except JWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired bearer token (fail-closed SEC 01).",
        ) from exc

    token_env = str(payload.get("env") or "").strip().lower()
    current_env = settings.APP_ENV.strip().lower()
    if token_env != current_env:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=(
                f"SEC 06 environment boundary violation: token issued for {token_env!r} "
                f"rejected in {current_env!r}."
            ),
        )

    user_id = str(payload.get("sub") or "").strip()
    email = str(payload.get("email") or "").strip()
    raw_roles = payload.get("roles")
    if not user_id or not email or not isinstance(raw_roles, list) or not raw_roles:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed identity claims in bearer token.",
        )

    try:
        parsed_roles = frozenset(UserRole(str(r)) for r in raw_roles)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unrecognized role claim in bearer token.",
        ) from exc

    if not validate_compatible_roles(parsed_roles):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Role combination violates least-privilege or SoD policy (RULE-11-04/05).",
        )

    jti = str(payload.get("jti") or "").strip()
    raw_exp = payload.get("exp")
    exp = int(raw_exp) if isinstance(raw_exp, int | float) else None
    if _is_production_env() and not jti:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Bearer token missing required jti claim in {current_env} (SEC 01).",
        )
    if jti and is_token_revoked(jti):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token has been revoked (SEC 01).",
        )
    raw_iat = payload.get("iat")
    iat = int(raw_iat) if isinstance(raw_iat, int | float) else None
    raw_iat_us = payload.get("iat_us")
    iat_us = int(raw_iat_us) if isinstance(raw_iat_us, int | float) else None
    if is_user_token_revoked(user_id, iat, issued_at_us=iat_us):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User session invalidated due to role or status change (SEC 01).",
        )

    raw_aud = payload.get("allowed_audiences")
    audiences = (
        frozenset(str(a).strip().lower() for a in raw_aud if str(a).strip())
        if isinstance(raw_aud, list) and raw_aud
        else frozenset({"reader"})
    )
    return AuthenticatedUser(
        user_id=user_id,
        email=email,
        roles=parsed_roles,
        company=str(payload.get("company") or "SN"),
        branch=str(payload.get("branch") or "all"),
        allowed_audiences=audiences,
        jti=jti,
        exp=exp,
    )


async def get_current_user(token: str = Depends(oauth2_scheme)) -> AuthenticatedUser:
    """Authenticate organizational bearer token and fail closed on any anomaly (SEC 01)."""
    return await asyncio.to_thread(verify_access_token, token)


def require_roles(
    *allowed_roles: UserRole,
) -> Callable[..., Coroutine[Any, Any, AuthenticatedUser]]:
    """Dependency factory enforcing least-privilege endpoint access (SEC 01)."""
    allowed = frozenset(allowed_roles)

    async def _role_checker(
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> AuthenticatedUser:
        if not (current_user.roles & allowed):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient role privilege for this operation.",
            )
        return current_user

    return _role_checker


def check_policy_audience(user: AuthenticatedUser, record_audiences: list[str]) -> bool:
    """Enforce consistent audience filtering across pre-retrieval, generation, and display (SEC 01)."""  # noqa: E501
    normalized: set[str] = set()
    for item in record_audiences:
        if not item:
            continue
        for part in re.split(r"[,;]", item):
            part_clean = part.strip().lower()
            if part_clean:
                normalized.add(part_clean)
    if not normalized:
        return False
    if "all" in normalized or "public" in normalized:
        return True
    user_scopes = (
        {role.value.lower() for role in user.roles}
        | {aud.lower() for aud in user.allowed_audiences}
    )
    return bool(normalized & user_scopes)


def ensure_partition_access(user: AuthenticatedUser, partition: EvalPartition) -> None:
    """Enforce Chinese Wall isolation on the 100 Sealed evaluation partition."""
    if partition == EvalPartition.SEALED_100 and not (
        user.roles & {UserRole.INDEPENDENT_EVALUATOR}
    ):
        raise AccessDenied(
            "Chinese Wall violation: sealed_100 restricted to independent_evaluator."
        )
