"""Identity, 4-role IAM, session concurrency cap, and SEC 08 audit trail service."""

import asyncio
import inspect
import json
import logging
import re
import threading
import uuid
from collections import deque
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from jose import JWTError, jwt
from redis.exceptions import RedisError
from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.modules.identity.models import User, UserRoleAssignment
from src.modules.identity.schemas import (
    DevUserItem,
    IamEnvironmentStatusResponse,
    IdentityUserCreateRequest,
    IdentityUserItem,
    IdentityUserListResponse,
    IdentityUserRolesUpdateRequest,
    IdentityUserStatusRequest,
    IdentityUserUpdateRequest,
    PermissionCheckResponse,
    TokenResponse,
    UserProfileResponse,
)
from src.shared.auth import (
    DEV_ROLE_USERS_DIRECTORY,
    G1_NAMED_USERS_DIRECTORY,
    SECTION2_CORE_SYSTEM_ROLES,
    AuthenticatedUser,
    check_policy_audience,
    create_access_token,
    get_iam_redis_client,
    revoke_access_token,
    revoke_user_tokens_after,
    validate_compatible_roles,
)
from src.shared.contracts import AuditMeterPort, get_default_audit_meter_port
from src.shared.enums import UserRole

logger = logging.getLogger(__name__)

SSO_ASSERTION_PREFIX = "sso:songnhat:"
ACTIVE_SESSIONS_REDIS_KEY = "ckpa:iam:active_sessions"
MAX_SESSIONS_PER_USER = 5


class IdentityService:
    """Handles organizational authentication, 4-role IAM, 5-session cap, and SEC 08 audit."""

    def __init__(self, audit_meter: AuditMeterPort | None = None) -> None:
        self._active_sessions: dict[str, datetime] = {}
        self._sessions_lock = threading.Lock()
        self._audit_events: deque[dict[str, object]] = deque(maxlen=1000)
        self._audit_meter: AuditMeterPort | None = audit_meter

    @staticmethod
    def _is_production() -> bool:
        return settings.APP_ENV.strip().lower() in {"staging", "production"}

    def _prune_expired_sessions(self) -> None:
        """Remove in-memory sessions whose JWT expiry timestamp has elapsed."""
        now = datetime.now(UTC)
        expired = [uid for uid, expires_at in self._active_sessions.items() if expires_at <= now]
        for uid in expired:
            del self._active_sessions[uid]

    def _record_sec08_audit(
        self,
        *,
        actor_id: str,
        actor_role: str,
        action: str,
        resource_id: str,
        outcome: str,
        detail: str,
    ) -> None:
        tz = ZoneInfo(settings.APP_TIMEZONE)
        event: dict[str, object] = {
            "actor_id": actor_id,
            "actor_role": actor_role,
            "action": action,
            "resource_type": "iam_environment",
            "resource_id": resource_id,
            "outcome": outcome,
            "detail": detail,
            "app_env": settings.APP_ENV,
            "created_at": datetime.now(tz).isoformat(),
        }
        with self._sessions_lock:
            self._audit_events.append(event)

    def get_recent_audit_events(self) -> list[dict[str, object]]:
        """Return recorded SEC 08 IAM and environment isolation audit events."""
        with self._sessions_lock:
            return list(self._audit_events)

    async def _persist_sec08_audit(
        self,
        db: AsyncSession | None,
        *,
        actor_id: str,
        actor_role: str,
        action: str,
        resource_id: str,
        outcome: str,
        detail: str,
    ) -> None:
        """Persist SEC 08 IAM audit event via AuditMeterPort when a real DB session is available."""
        if db is None or not hasattr(db, "add") or not hasattr(db, "commit"):
            return
        meter = self._audit_meter or get_default_audit_meter_port()
        if meter is None:
            logger.warning("iam_audit_port_unregistered action=%s", action)
            return
        try:
            await asyncio.wait_for(
                meter.record_audit_event(
                    db,
                    actor_id=actor_id[:64],
                    actor_role=actor_role[:64],
                    action=action[:128],
                    resource_type="iam_environment",
                    resource_id=resource_id[:64],
                    outcome=outcome[:32],
                    detail=detail,
                    metadata={"app_env": settings.APP_ENV},
                ),
                timeout=1.5,
            )
        except Exception as exc:
            logger.warning(
                "iam_audit_persist_failed action=%s error_type=%s",
                action,
                type(exc).__name__,
            )
            rollback = getattr(db, "rollback", None)
            if callable(rollback):
                try:
                    rollback_result = rollback()
                    if asyncio.iscoroutine(rollback_result):
                        await asyncio.wait_for(rollback_result, timeout=1.0)
                except Exception:
                    pass

    def reset_sessions(self) -> None:
        """Clear active session tracker in memory and Redis for deterministic testing."""
        with self._sessions_lock:
            self._active_sessions.clear()
        try:
            client = get_iam_redis_client()
            client.delete(ACTIVE_SESSIONS_REDIS_KEY)
        except (RedisError, OSError, ValueError):
            pass

    @staticmethod
    def _session_member_key(user: AuthenticatedUser) -> str:
        """Key active-session ZSET members by user_id::jti (fallback user_id if jti empty)."""
        return f"{user.user_id}::{user.jti}" if user.jti else user.user_id

    @staticmethod
    def _member_user_id(member: str) -> str:
        """Extract canonical user_id from a ZSET session member key."""
        return member.split("::", 1)[0]

    @staticmethod
    def _redis_zset_members(client: object) -> list[str]:
        if hasattr(client, "zrange"):
            return [str(m) for m in client.zrange(ACTIVE_SESSIONS_REDIS_KEY, 0, -1)]
        if hasattr(client, "zscan_iter"):
            return [
                str(entry[0] if isinstance(entry, tuple) else entry)
                for entry in client.zscan_iter(ACTIVE_SESSIONS_REDIS_KEY)
            ]
        if hasattr(client, "zsets"):
            zset_map = client.zsets.get(ACTIVE_SESSIONS_REDIS_KEY, {})
            return [str(k) for k, _ in sorted(zset_map.items(), key=lambda item: item[1])]
        return []

    def release_session(self, identifier: str) -> None:
        """Release an active session slot (or all user_id::* slots when given bare user_id)."""
        prefix = f"{identifier}::"
        try:
            client = get_iam_redis_client()
            removed = int(client.zrem(ACTIVE_SESSIONS_REDIS_KEY, identifier) or 0)
            if removed == 0 or "::" not in identifier:
                for member in self._redis_zset_members(client):
                    if member.startswith(prefix):
                        client.zrem(ACTIVE_SESSIONS_REDIS_KEY, member)
            return
        except (RedisError, OSError, ValueError) as exc:
            if self._is_production():
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="IAM session store (Redis) unavailable (fail-closed SEC 01).",
                ) from exc
        with self._sessions_lock:
            popped = self._active_sessions.pop(identifier, None)
            if popped is None or "::" not in identifier:
                for key in [k for k in list(self._active_sessions.keys()) if k.startswith(prefix)]:
                    self._active_sessions.pop(key, None)

    def _get_active_sessions_count(self) -> int:
        """Return active distinct-user session count from Redis ZSET or dev/test memory."""
        now_ts = datetime.now(UTC).timestamp()
        try:
            client = get_iam_redis_client()
            client.zremrangebyscore(ACTIVE_SESSIONS_REDIS_KEY, "-inf", now_ts)
            members = self._redis_zset_members(client)
            if members or not hasattr(client, "zcard"):
                return len({self._member_user_id(m) for m in members})
            return int(client.zcard(ACTIVE_SESSIONS_REDIS_KEY))
        except (RedisError, OSError, ValueError) as exc:
            if self._is_production():
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="IAM session store (Redis) unavailable (fail-closed SEC 01).",
                ) from exc
        with self._sessions_lock:
            self._prune_expired_sessions()
            return len({self._member_user_id(k) for k in self._active_sessions})

    def _raise_session_cap_reached(self, user: AuthenticatedUser) -> NoReturn:
        self._record_sec08_audit(
            actor_id=user.user_id,
            actor_role=",".join(sorted(r.value for r in user.roles)),
            action="iam.concurrent_session_check",
            resource_id="identity/token",
            outcome="hold",
            detail=(
                f"Concurrent session cap ({settings.PILOT_MAX_CONCURRENT_SESSIONS}) reached."
            ),
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Maximum concurrent sessions ({settings.PILOT_MAX_CONCURRENT_SESSIONS}) "
                "reached for Base Scope pilot."
            ),
        )

    _ACQUIRE_SESSION_LUA = (
        "redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', tonumber(ARGV[1])) "
        "local members = redis.call('ZRANGE', KEYS[1], 0, -1) "
        "local users = {} "
        "local count = 0 "
        "local user_members = {} "
        "for _, m in ipairs(members) do "
        "  local idx = string.find(m, '::', 1, true) "
        "  local uid = idx and string.sub(m, 1, idx - 1) or m "
        "  if not users[uid] then users[uid] = true; count = count + 1 end "
        "  if uid == ARGV[5] and m ~= ARGV[2] then table.insert(user_members, m) end "
        "end "
        "if not users[ARGV[5]] and count >= tonumber(ARGV[3]) then return 0 end "
        "local max_per_user = tonumber(ARGV[6]) or 5 "
        "local excess = #user_members - max_per_user + 1 "
        "for i = 1, excess do redis.call('ZREM', KEYS[1], user_members[i]) end "
        "redis.call('ZADD', KEYS[1], tonumber(ARGV[4]), ARGV[2]) "
        "return 1"
    )

    def _acquire_session_slot(self, user: AuthenticatedUser) -> None:
        """Atomically enforce 5-concurrent-user cap via Redis Lua (fail-closed 503 in prod)."""
        now = datetime.now(UTC)
        now_ts = now.timestamp()
        expiry = now + timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
        expiry_ts = expiry.timestamp()
        member_key = self._session_member_key(user)

        try:
            client = get_iam_redis_client()
            if hasattr(client, "eval"):
                acquired = int(
                    client.eval(
                        self._ACQUIRE_SESSION_LUA,
                        1,
                        ACTIVE_SESSIONS_REDIS_KEY,
                        str(now_ts),
                        member_key,
                        str(settings.PILOT_MAX_CONCURRENT_SESSIONS),
                        str(expiry_ts),
                        user.user_id,
                        str(MAX_SESSIONS_PER_USER),
                    )
                )
                if not acquired:
                    self._raise_session_cap_reached(user)
                return
            client.zremrangebyscore(ACTIVE_SESSIONS_REDIS_KEY, "-inf", now_ts)
            members = self._redis_zset_members(client)
            active_users = {self._member_user_id(m) for m in members}
            if (
                user.user_id not in active_users
                and len(active_users) >= settings.PILOT_MAX_CONCURRENT_SESSIONS
            ):
                self._raise_session_cap_reached(user)
            user_members = [
                m for m in members if self._member_user_id(m) == user.user_id and m != member_key
            ]
            excess = len(user_members) - MAX_SESSIONS_PER_USER + 1
            for old_member in user_members[: max(0, excess)]:
                client.zrem(ACTIVE_SESSIONS_REDIS_KEY, old_member)
            client.zadd(ACTIVE_SESSIONS_REDIS_KEY, {member_key: expiry_ts})
            return
        except (RedisError, OSError, ValueError) as exc:
            if self._is_production():
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="IAM session store (Redis) unavailable (fail-closed SEC 01).",
                ) from exc

        # Release lock before raising so _record_sec08_audit cannot deadlock on _sessions_lock.
        cap_reached = False
        with self._sessions_lock:
            self._prune_expired_sessions()
            active_users = {self._member_user_id(k) for k in self._active_sessions}
            if (
                user.user_id not in active_users
                and len(active_users) >= settings.PILOT_MAX_CONCURRENT_SESSIONS
            ):
                cap_reached = True
            else:
                local_user_members = sorted(
                    (
                        (k, exp)
                        for k, exp in self._active_sessions.items()
                        if self._member_user_id(k) == user.user_id and k != member_key
                    ),
                    key=lambda item: item[1],
                )
                excess = len(local_user_members) - MAX_SESSIONS_PER_USER + 1
                for old_key, _ in local_user_members[: max(0, excess)]:
                    self._active_sessions.pop(old_key, None)
                self._active_sessions[member_key] = expiry
        if cap_reached:
            self._raise_session_cap_reached(user)

    def logout(self, user: AuthenticatedUser) -> dict[str, object]:
        """Revoke JWT first (fail-closed), then release active session slot and record audit."""
        if user.jti:
            revoke_access_token(user.jti, user.exp)
        self.release_session(self._session_member_key(user))
        role_str = ",".join(sorted(r.value for r in user.roles))
        self._record_sec08_audit(
            actor_id=user.user_id,
            actor_role=role_str,
            action="iam.logout",
            resource_id=user.user_id,
            outcome="success",
            detail="Released active session slot and revoked JWT via logout.",
        )
        return {"status": "logged_out", "user_id": user.user_id}

    async def logout_async(
        self, user: AuthenticatedUser, db: AsyncSession | None = None
    ) -> dict[str, object]:
        """Revoke JWT, release active session slot, and persist SEC 08 logout audit to DB."""
        result = await asyncio.to_thread(self.logout, user)
        await self._persist_sec08_audit(
            db,
            actor_id=user.user_id,
            actor_role=",".join(sorted(r.value for r in user.roles)),
            action="iam.logout",
            resource_id=user.user_id,
            outcome="success",
            detail="Released active session slot and revoked JWT via logout.",
        )
        return result

    def _resolve_g1_prefix_user(self, cleaned: str) -> AuthenticatedUser:
        """Resolve static Gate G1 SSO prefix assertion (allowed only in development/test)."""
        env_norm = settings.APP_ENV.strip().lower()
        if env_norm in {"staging", "production"}:
            detail = (
                "Static G1 SSO assertion prefix is forbidden in production."
                if env_norm == "production"
                else "Static G1 SSO assertion prefix is forbidden in staging."
            )
            self._record_sec08_audit(
                actor_id="anonymous",
                actor_role="unauthenticated",
                action="iam.token_exchange",
                resource_id="identity/token",
                outcome="denied",
                detail=detail,
            )
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)

        user_id = cleaned.removeprefix(SSO_ASSERTION_PREFIX).strip()
        if len(G1_NAMED_USERS_DIRECTORY) > settings.PILOT_MAX_NAMED_USERS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Named user directory exceeds PILOT_MAX_NAMED_USERS cap (20).",
            )

        user = G1_NAMED_USERS_DIRECTORY.get(user_id) or DEV_ROLE_USERS_DIRECTORY.get(user_id)
        if user is None:
            self._record_sec08_audit(
                actor_id=user_id or "unknown",
                actor_role="unassigned",
                action="iam.token_exchange",
                resource_id="identity/token",
                outcome="denied",
                detail="User ID not present in the 20 named users directory.",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User is not registered in the 20 authorized named users directory.",
            )

        if not validate_compatible_roles(user.roles):
            self._record_sec08_audit(
                actor_id=user.user_id,
                actor_role=",".join(sorted(r.value for r in user.roles)),
                action="iam.role_compatibility_check",
                resource_id=user.user_id,
                outcome="denied",
                detail="Incompatible or SoD-forbidden role combination.",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Assigned roles violate RULE-11-04/05 compatibility matrix.",
            )
        return user

    def _verify_oidc_id_token(self, id_token: str) -> dict[str, Any]:
        """Verify an OIDC/SSO JWT id_token using configured JWKS or shared secret (SEC 01)."""
        key: Any
        raw_algs = list(settings.OIDC_ALGORITHMS)
        if settings.OIDC_JWKS_JSON.strip():
            try:
                key = json.loads(settings.OIDC_JWKS_JSON)
            except json.JSONDecodeError as exc:
                self._record_sec08_audit(
                    actor_id="anonymous",
                    actor_role="unauthenticated",
                    action="iam.token_exchange",
                    resource_id="identity/token",
                    outcome="denied",
                    detail="Invalid OIDC_JWKS_JSON configuration (fail-closed SEC 01).",
                )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="OIDC JWKS configuration is invalid (fail-closed SEC 01).",
                ) from exc
            candidates = raw_algs if raw_algs else ["RS256"]
            algorithms = [
                alg
                for alg in candidates
                if not alg.strip().upper().startswith("HS")
                and alg.strip().upper() != "NONE"
            ]
            if not algorithms:
                self._record_sec08_audit(
                    actor_id="anonymous",
                    actor_role="unauthenticated",
                    action="iam.token_exchange",
                    resource_id="identity/token",
                    outcome="denied",
                    detail="No asymmetric OIDC algorithm configured for JWKS verification.",
                )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="No asymmetric OIDC algorithm allowed for JWKS (fail-closed SEC 01).",
                )
        elif settings.OIDC_SHARED_SECRET.strip():
            key = settings.OIDC_SHARED_SECRET
            candidates = raw_algs if raw_algs else ["HS256"]
            algorithms = [alg for alg in candidates if alg.strip().upper().startswith("HS")]
            if not algorithms:
                self._record_sec08_audit(
                    actor_id="anonymous",
                    actor_role="unauthenticated",
                    action="iam.token_exchange",
                    resource_id="identity/token",
                    outcome="denied",
                    detail="No HMAC OIDC algorithm configured for shared-secret verification.",
                )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="No HMAC OIDC algorithm allowed for shared secret (fail-closed SEC 01).",
                )
        else:
            self._record_sec08_audit(
                actor_id="anonymous",
                actor_role="unauthenticated",
                action="iam.token_exchange",
                resource_id="identity/token",
                outcome="denied",
                detail="Rejected assertion without valid SongNhat SSO prefix or OIDC verifier.",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid organizational SSO assertion format (fail-closed SEC 01).",
            )

        is_hardened = self._is_production()
        aud = settings.OIDC_AUDIENCE.strip()
        iss = settings.OIDC_ISSUER.strip()
        if is_hardened and (not aud or not iss):
            self._record_sec08_audit(
                actor_id="anonymous",
                actor_role="unauthenticated",
                action="iam.token_exchange",
                resource_id="identity/token",
                outcome="denied",
                detail="OIDC_ISSUER and OIDC_AUDIENCE are required in staging/production.",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="OIDC issuer/audience configuration missing (fail-closed SEC 01).",
            )

        decode_kwargs: dict[str, Any] = {
            "algorithms": algorithms,
            "options": {
                "verify_exp": True,
                "require_exp": True,
                "verify_aud": True if is_hardened else bool(aud),
                "verify_iss": True if is_hardened else bool(iss),
            },
        }
        if aud:
            decode_kwargs["audience"] = aud
        if iss:
            decode_kwargs["issuer"] = iss

        try:
            claims: dict[str, Any] = jwt.decode(id_token, key, **decode_kwargs)
        except JWTError as exc:
            self._record_sec08_audit(
                actor_id="anonymous",
                actor_role="unauthenticated",
                action="iam.token_exchange",
                resource_id="identity/token",
                outcome="denied",
                detail="OIDC id_token signature/claims verification failed.",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired OIDC id_token (fail-closed SEC 01).",
            ) from exc
        return claims

    async def _resolve_oidc_user(
        self, id_token: str, db: AsyncSession | None
    ) -> AuthenticatedUser:
        """Verify OIDC JWT and resolve active DB User + UserRoleAssignment with SoD checks."""
        claims = self._verify_oidc_id_token(id_token)
        sub = str(claims.get("sub") or "").strip()
        email = str(claims.get("email") or "").strip().lower()
        if not sub and not email:
            self._record_sec08_audit(
                actor_id="anonymous",
                actor_role="unauthenticated",
                action="iam.token_exchange",
                resource_id="identity/token",
                outcome="denied",
                detail="OIDC id_token missing sub and email claims.",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="OIDC id_token missing identity subject/email claims (SEC 01).",
            )

        if db is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Identity database session unavailable (fail-closed SEC 01).",
            )

        return await self._load_active_db_user_with_sod(
            db,
            sub=sub,
            email=email,
            require_verified_email_fallback=True,
        )

    async def _load_active_db_user_with_sod(
        self,
        db: AsyncSession,
        *,
        sub: str | None,
        email: str | None,
        require_verified_email_fallback: bool = True,
    ) -> AuthenticatedUser:
        """Resolve active DB User + roles with SoD validation (2 queries when sub hits)."""
        from sqlalchemy.exc import MultipleResultsFound

        db_user: User | None = None
        try:
            if sub:
                user_result = await db.execute(
                    select(User).where(User.is_active.is_(True), User.id == sub)
                )
                db_user = user_result.scalar_one_or_none()
            if db_user is None and email and not require_verified_email_fallback:
                email_result = await db.execute(
                    select(User).where(User.is_active.is_(True), func.lower(User.email) == email)
                )
                db_user = email_result.scalar_one_or_none()
            elif db_user is None and email and require_verified_email_fallback:
                # _resolve_oidc_user verified email fallback already handled above
                pass
        except MultipleResultsFound as exc:
            self._record_sec08_audit(
                actor_id=sub or email or "unknown",
                actor_role="unassigned",
                action="iam.token_exchange",
                resource_id="identity/token",
                outcome="denied",
                detail="Ambiguous identity directory match (MultipleResultsFound).",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Ambiguous user match in identity directory (fail-closed SEC 01).",
            ) from exc
        if db_user is None or not db_user.is_active:
            self._record_sec08_audit(
                actor_id=sub or email or "unknown",
                actor_role="unassigned",
                action="iam.token_exchange",
                resource_id="identity/token",
                outcome="denied",
                detail="Principal not found or inactive in identity directory.",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User is not registered or inactive in identity directory.",
            )

        roles_result = await db.execute(
            select(UserRoleAssignment).where(UserRoleAssignment.user_id == db_user.id)
        )
        assignments = list(roles_result.scalars().all())
        if not assignments:
            self._record_sec08_audit(
                actor_id=db_user.id,
                actor_role="unassigned",
                action="iam.token_exchange",
                resource_id=db_user.id,
                outcome="denied",
                detail="Active user has no assigned IAM roles.",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User has no assigned roles in identity directory.",
            )

        parsed_roles_set: set[UserRole] = set()
        audiences_set: set[str] = set()
        for assignment in assignments:
            try:
                parsed_roles_set.add(UserRole(assignment.role_name.strip()))
            except ValueError as exc:
                self._record_sec08_audit(
                    actor_id=db_user.id,
                    actor_role=assignment.role_name,
                    action="iam.role_compatibility_check",
                    resource_id=db_user.id,
                    outcome="denied",
                    detail=f"Unrecognized IAM role {assignment.role_name!r}.",
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="User has an unrecognized role assignment.",
                ) from exc
            for part in re.split(r"[,;]", assignment.allowed_audiences or ""):
                cleaned_part = part.strip().lower()
                if cleaned_part:
                    audiences_set.add(cleaned_part)

        parsed_roles = frozenset(parsed_roles_set)
        if not validate_compatible_roles(parsed_roles):
            self._record_sec08_audit(
                actor_id=db_user.id,
                actor_role=",".join(sorted(r.value for r in parsed_roles)),
                action="iam.role_compatibility_check",
                resource_id=db_user.id,
                outcome="denied",
                detail="Incompatible or SoD-forbidden role combination.",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Assigned roles violate RULE-11-04/05 compatibility matrix.",
            )

        audiences = frozenset(audiences_set) if audiences_set else frozenset({"reader"})
        return AuthenticatedUser(
            user_id=db_user.id,
            email=db_user.email,
            roles=parsed_roles,
            company=db_user.company,
            branch=db_user.branch,
            allowed_audiences=audiences,
        )

    def _finalize_jwt_for_user(
        self, user: AuthenticatedUser, iso: dict[str, object]
    ) -> TokenResponse:
        token = create_access_token(user)
        role_str = ",".join(sorted(r.value for r in user.roles))
        self._record_sec08_audit(
            actor_id=user.user_id,
            actor_role=role_str,
            action="iam.token_exchange",
            resource_id=user.user_id,
            outcome="success",
            detail=f"Issued JWT in env={iso['app_env']} (training_locked=True).",
        )
        return TokenResponse(
            access_token=token,
            token_type="bearer",
            expires_in_seconds=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        )

    def _issue_jwt_for_user(
        self, user: AuthenticatedUser, iso: dict[str, object]
    ) -> TokenResponse:
        if not user.jti:
            user = replace(user, jti=uuid.uuid4().hex)
        self._acquire_session_slot(user)
        return self._finalize_jwt_for_user(user, iso)

    def exchange_token(self, id_token: str) -> TokenResponse:
        """Exchange a Gate G1 organizational assertion for an environment-bound JWT (SEC 01)."""
        iso = settings.verify_sec06_test_prod_isolation()
        cleaned = id_token.strip()
        if cleaned.startswith(SSO_ASSERTION_PREFIX):
            user = self._resolve_g1_prefix_user(cleaned)
            return self._issue_jwt_for_user(user, iso)

        self._record_sec08_audit(
            actor_id="anonymous",
            actor_role="unauthenticated",
            action="iam.token_exchange",
            resource_id="identity/token",
            outcome="denied",
            detail="Rejected assertion without valid SongNhat SSO prefix.",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid organizational SSO assertion format (fail-closed SEC 01).",
        )

    async def _resolve_g1_prefix_user_async(
        self, cleaned: str, db: AsyncSession | None
    ) -> AuthenticatedUser:
        """Resolve dev/test SSO prefix via DB ``users`` + ``user_roles`` when populated."""
        env_norm = settings.APP_ENV.strip().lower()
        if env_norm in {"staging", "production"}:
            return self._resolve_g1_prefix_user(cleaned)

        user_id = cleaned.removeprefix(SSO_ASSERTION_PREFIX).strip()
        if db is not None and hasattr(db, "execute"):
            db_count = 0
            try:
                maybe_res = db.execute(select(func.count(User.id)))
                if inspect.isawaitable(maybe_res):
                    count_res = await maybe_res
                    db_count = int(count_res.scalar_one() or 0)
            except (SQLAlchemyError, OSError, TimeoutError, ValueError, TypeError):
                db_count = 0

            if db_count > 0:
                return await self._load_active_db_user_with_sod(
                    db,
                    sub=user_id,
                    email=None,
                    require_verified_email_fallback=True,
                )

        return self._resolve_g1_prefix_user(cleaned)

    async def exchange_token_async(
        self, id_token: str, db: AsyncSession | None = None
    ) -> TokenResponse:
        """Exchange a Gate G1 prefix (dev/test) or signed OIDC JWT (DB-backed) for a CKPA JWT."""
        iso = settings.verify_sec06_test_prod_isolation()
        cleaned = id_token.strip()
        if cleaned.startswith(SSO_ASSERTION_PREFIX):
            user = await self._resolve_g1_prefix_user_async(cleaned, db)
        else:
            user = await self._resolve_oidc_user(cleaned, db)
        if not user.jti:
            user = replace(user, jti=uuid.uuid4().hex)
        try:
            await asyncio.to_thread(self._acquire_session_slot, user)
        except HTTPException as exc:
            if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
                await self._persist_sec08_audit(
                    db,
                    actor_id=user.user_id,
                    actor_role=",".join(sorted(r.value for r in user.roles)),
                    action="iam.session_cap_exceeded",
                    resource_id="identity/token",
                    outcome="denied",
                    detail=(
                        "Concurrent session cap "
                        f"({settings.PILOT_MAX_CONCURRENT_SESSIONS}) reached."
                    ),
                )
            raise
        response = self._finalize_jwt_for_user(user, iso)
        await self._persist_sec08_audit(
            db,
            actor_id=user.user_id,
            actor_role=",".join(sorted(r.value for r in user.roles)),
            action="iam.token_exchange",
            resource_id=user.user_id,
            outcome="success",
            detail=f"Issued JWT in env={iso['app_env']} (training_locked=True).",
        )
        return response

    def get_profile(self, user: AuthenticatedUser) -> UserProfileResponse:
        """Serialize effective organizational identity and least-privilege grants."""
        role_str = ",".join(sorted(r.value for r in user.roles))
        self._record_sec08_audit(
            actor_id=user.user_id,
            actor_role=role_str,
            action="iam.get_profile",
            resource_id=user.user_id,
            outcome="success",
            detail="Inspected authenticated profile.",
        )
        return UserProfileResponse(
            user_id=user.user_id,
            email=user.email,
            roles=sorted(user.roles, key=lambda r: r.value),
            company=user.company,
            branch=user.branch,
            allowed_audiences=sorted(user.allowed_audiences),
        )

    def check_audience(
        self, user: AuthenticatedUser, required_audiences: list[str]
    ) -> PermissionCheckResponse:
        """Enforce uniform least-privilege audience matching with SEC 08 audit logging."""
        allowed = check_policy_audience(user, required_audiences)
        role_str = ",".join(sorted(r.value for r in user.roles))
        self._record_sec08_audit(
            actor_id=user.user_id,
            actor_role=role_str,
            action="iam.check_audience",
            resource_id=",".join(required_audiences) or "default",
            outcome="allowed" if allowed else "denied",
            detail=f"Audience permission check evaluated to allowed={allowed}.",
        )
        return PermissionCheckResponse(
            allowed=allowed,
            user_id=user.user_id,
            effective_roles=sorted(user.roles, key=lambda r: r.value),
        )

    def get_iam_environment_status(
        self, user: AuthenticatedUser
    ) -> IamEnvironmentStatusResponse:
        """Verify SEC 06 Test/Prod isolation, SEC 04 training lock, and 4-role IAM status."""
        active_sessions_count = self._get_active_sessions_count()
        iso = settings.verify_sec06_test_prod_isolation()
        role_str = ",".join(sorted(r.value for r in user.roles))
        self._record_sec08_audit(
            actor_id=user.user_id,
            actor_role=role_str,
            action="sec08.verify_iam_and_env_isolation",
            resource_id=str(iso["app_env"]),
            outcome="verified",
            detail="Verified Dev/Test isolation from Prod, SEC 04 training lock, and 4 IAM roles.",
        )
        layers_raw = iso.get("isolation_layers")
        layers = (
            {str(k): bool(v) for k, v in layers_raw.items()}
            if isinstance(layers_raw, dict)
            else {"vpc": True, "db": True, "storage": True, "keys": True}
        )
        with self._sessions_lock:
            audit_events_count = len(self._audit_events)
        return IamEnvironmentStatusResponse(
            app_env=str(iso["app_env"]),
            isolated_from_production=bool(iso["isolated_from_production"]),
            isolation_layers=layers,
            llm_allow_training=bool(iso["llm_allow_training"]),
            llm_zero_data_retention=bool(iso["llm_zero_data_retention"]),
            llm_telemetry_enabled=bool(iso["llm_telemetry_enabled"]),
            core_system_roles=sorted(SECTION2_CORE_SYSTEM_ROLES, key=lambda r: r.value),
            named_users_count=len(G1_NAMED_USERS_DIRECTORY),
            max_named_users=settings.PILOT_MAX_NAMED_USERS,
            active_sessions_count=active_sessions_count,
            max_concurrent_sessions=settings.PILOT_MAX_CONCURRENT_SESSIONS,
            audit_events_count=audit_events_count,
        )

    async def get_iam_environment_status_async(
        self, user: AuthenticatedUser, db: AsyncSession | None = None
    ) -> IamEnvironmentStatusResponse:
        """Verify SEC 06 Test/Prod isolation and report DB-backed active named user count."""
        resp = await asyncio.to_thread(self.get_iam_environment_status, user)
        if db is not None and hasattr(db, "execute"):
            try:
                active_db_users = int(
                    (
                        await db.execute(
                            select(func.count(User.id)).where(User.is_active.is_(True))
                        )
                    ).scalar_one()
                    or 0
                )
                if active_db_users > 0:
                    resp = resp.model_copy(update={"named_users_count": active_db_users})
            except (SQLAlchemyError, OSError, TimeoutError, ValueError):
                pass
        return resp

    @staticmethod
    def _serialize_db_user(
        user: User, assignments: list[UserRoleAssignment]
    ) -> IdentityUserItem:
        roles = sorted(
            {UserRole(a.role_name.strip()) for a in assignments},
            key=lambda r: r.value,
        )
        audiences = sorted(
            {
                part.strip().lower()
                for a in assignments
                for part in re.split(r"[,;]", a.allowed_audiences or "")
                if part.strip()
            }
            or {"reader"}
        )
        return IdentityUserItem(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            company=user.company,
            branch=user.branch,
            department=user.department,
            is_active=bool(user.is_active),
            roles=roles,
            allowed_audiences=audiences,
            created_at=user.created_at,
            updated_at=user.updated_at,
        )

    @staticmethod
    def _normalize_audiences(
        raw_audiences: list[str] | None, roles: list[UserRole]
    ) -> str:
        tokens = {
            part.strip().lower()
            for item in (raw_audiences or [])
            for part in re.split(r"[,;]", item or "")
            if part.strip()
        }
        tokens.add("reader")
        for role in roles:
            tokens.add(role.value)
        return ",".join(sorted(tokens))

    async def _count_active_users(self, db: AsyncSession) -> int:
        return int(
            (
                await db.execute(select(func.count(User.id)).where(User.is_active.is_(True)))
            ).scalar_one()
            or 0
        )

    async def _count_other_active_admins(
        self, db: AsyncSession, exclude_user_id: str
    ) -> int:
        stmt = (
            select(func.count(func.distinct(User.id)))
            .join(UserRoleAssignment, UserRoleAssignment.user_id == User.id)
            .where(
                User.is_active.is_(True),
                User.id != exclude_user_id,
                UserRoleAssignment.role_name == UserRole.ADMINISTRATOR.value,
            )
        )
        return int((await db.execute(stmt)).scalar_one() or 0)

    async def list_users_async(
        self,
        db: AsyncSession,
        *,
        include_inactive: bool = True,
        search: str | None = None,
        role: UserRole | None = None,
    ) -> IdentityUserListResponse:
        """List PostgreSQL-backed named users and RBAC grants for governance GUI."""
        users = list(
            (await db.execute(select(User).order_by(User.created_at.asc(), User.id.asc())))
            .scalars()
            .all()
        )
        assignments = list((await db.execute(select(UserRoleAssignment))).scalars().all())
        by_uid: dict[str, list[UserRoleAssignment]] = {}
        for row in assignments:
            by_uid.setdefault(row.user_id, []).append(row)

        active_count = sum(1 for u in users if u.is_active)
        needle = (search or "").strip().lower()
        items: list[IdentityUserItem] = []
        for user in users:
            if not include_inactive and not user.is_active:
                continue
            item = self._serialize_db_user(user, by_uid.get(user.id, []))
            if role is not None and role not in item.roles:
                continue
            if needle and (
                needle not in item.user_id.lower()
                and needle not in item.email.lower()
                and needle not in item.full_name.lower()
            ):
                continue
            items.append(item)

        return IdentityUserListResponse(
            items=items,
            total=len(items),
            active_count=active_count,
            max_named_users=settings.PILOT_MAX_NAMED_USERS,
        )

    async def create_user_async(
        self,
        db: AsyncSession,
        actor: AuthenticatedUser,
        payload: IdentityUserCreateRequest,
    ) -> IdentityUserItem:
        """Create a named user + RBAC grants enforcing SoD, uniqueness, 20-user cap, and audit."""
        dedup_roles = frozenset(payload.roles)
        if not validate_compatible_roles(dedup_roles):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "error_code": "ROLE_SOD_VIOLATION",
                    "message": "Role combination violates RULE-11-04/05 SoD matrix.",
                },
            )

        existing_uid = (
            await db.execute(select(User).where(User.id == payload.user_id))
        ).scalar_one_or_none()
        existing_email = (
            await db.execute(select(User).where(func.lower(User.email) == payload.email))
        ).scalar_one_or_none()
        if existing_uid is not None or existing_email is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error_code": "DATA_CONFLICT",
                    "message": "user_id hoặc email đã tồn tại trong danh bạ IAM.",
                },
            )

        active_count = await self._count_active_users(db)
        if active_count >= settings.PILOT_MAX_NAMED_USERS:
            cap_msg = (
                f"Đã đạt giới hạn {settings.PILOT_MAX_NAMED_USERS} "
                "tài khoản hoạt động."
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"error_code": "NAMED_USER_CAP_EXCEEDED", "message": cap_msg},
            )

        aud_csv = self._normalize_audiences(payload.allowed_audiences, list(dedup_roles))
        new_user = User(
            id=payload.user_id,
            email=payload.email,
            full_name=payload.full_name.strip(),
            company=payload.company.strip(),
            branch=payload.branch.strip(),
            department=payload.department.strip(),
            is_active=True,
        )
        db.add(new_user)
        new_assignments: list[UserRoleAssignment] = []
        for r in sorted(dedup_roles, key=lambda item: item.value):
            assignment = UserRoleAssignment(
                user_id=new_user.id,
                role_name=r.value,
                allowed_audiences=aud_csv,
            )
            db.add(assignment)
            new_assignments.append(assignment)
        await db.commit()
        await db.refresh(new_user)

        role_names = [r.value for r in sorted(dedup_roles, key=lambda x: x.value)]
        detail = (
            f"Provisioned IAM user {new_user.id} roles={role_names}. "
            f"reason={payload.reason or 'n/a'}"
        )
        actor_roles = ",".join(sorted(r.value for r in actor.roles))
        self._record_sec08_audit(
            actor_id=actor.user_id,
            actor_role=actor_roles,
            action="iam.user_created",
            resource_id=new_user.id,
            outcome="success",
            detail=detail,
        )
        await self._persist_sec08_audit(
            db,
            actor_id=actor.user_id,
            actor_role=actor_roles,
            action="iam.user_created",
            resource_id=new_user.id,
            outcome="success",
            detail=detail,
        )
        return self._serialize_db_user(new_user, new_assignments)

    async def update_user_async(
        self,
        db: AsyncSession,
        actor: AuthenticatedUser,
        user_id: str,
        payload: IdentityUserUpdateRequest,
    ) -> IdentityUserItem:
        """Update organizational profile fields (email, full_name, company, branch, department)."""
        db_user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if db_user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error_code": "USER_NOT_FOUND", "message": f"User {user_id!r} not found."},
            )

        if payload.email is not None and payload.email != db_user.email.lower():
            dup = (
                await db.execute(
                    select(User).where(
                        func.lower(User.email) == payload.email,
                        User.id != user_id,
                    )
                )
            ).scalar_one_or_none()
            if dup is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "error_code": "DATA_CONFLICT",
                        "message": "Email đã được gắn cho tài khoản khác.",
                    },
                )
            db_user.email = payload.email

        if payload.full_name is not None:
            db_user.full_name = payload.full_name.strip()
        if payload.company is not None:
            db_user.company = payload.company.strip()
        if payload.branch is not None:
            db_user.branch = payload.branch.strip()
        if payload.department is not None:
            db_user.department = payload.department.strip()

        await db.commit()
        await db.refresh(db_user)
        assignments = list(
            (
                await db.execute(
                    select(UserRoleAssignment).where(UserRoleAssignment.user_id == db_user.id)
                )
            )
            .scalars()
            .all()
        )
        actor_roles = ",".join(sorted(r.value for r in actor.roles))
        detail = f"Updated IAM metadata for {db_user.id}. reason={payload.reason or 'n/a'}"
        self._record_sec08_audit(
            actor_id=actor.user_id,
            actor_role=actor_roles,
            action="iam.user_updated",
            resource_id=db_user.id,
            outcome="success",
            detail=detail,
        )
        await self._persist_sec08_audit(
            db,
            actor_id=actor.user_id,
            actor_role=actor_roles,
            action="iam.user_updated",
            resource_id=db_user.id,
            outcome="success",
            detail=detail,
        )
        return self._serialize_db_user(db_user, assignments)

    async def update_user_roles_async(
        self,
        db: AsyncSession,
        actor: AuthenticatedUser,
        user_id: str,
        payload: IdentityUserRolesUpdateRequest,
    ) -> IdentityUserItem:
        """Replace roles & audiences with SoD + anti-lockout checks and immediate revocation."""
        db_user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if db_user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error_code": "USER_NOT_FOUND", "message": f"User {user_id!r} not found."},
            )

        target_roles = frozenset(payload.roles)
        if not validate_compatible_roles(target_roles):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "error_code": "ROLE_SOD_VIOLATION",
                    "message": "Role combination violates RULE-11-04/05 SoD matrix.",
                },
            )

        existing_assignments = list(
            (
                await db.execute(
                    select(UserRoleAssignment).where(UserRoleAssignment.user_id == user_id)
                )
            )
            .scalars()
            .all()
        )
        current_role_names = {a.role_name for a in existing_assignments}
        was_admin = UserRole.ADMINISTRATOR.value in current_role_names
        remains_admin = UserRole.ADMINISTRATOR in target_roles
        if was_admin and not remains_admin:
            if user_id == actor.user_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "error_code": "SELF_ADMIN_LOCKOUT",
                        "message": "Không thể tự gỡ vai trò administrator khỏi chính mình.",
                    },
                )
            if db_user.is_active and await self._count_other_active_admins(db, user_id) == 0:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "error_code": "SELF_ADMIN_LOCKOUT",
                        "message": "Không thể gỡ administrator khỏi tài khoản quản trị cuối cùng.",
                    },
                )

        if payload.allowed_audiences is not None:
            aud_csv = self._normalize_audiences(payload.allowed_audiences, list(target_roles))
        else:
            existing_aud = [
                part.strip()
                for a in existing_assignments
                for part in re.split(r"[,;]", a.allowed_audiences or "")
                if part.strip()
            ]
            aud_csv = self._normalize_audiences(existing_aud, list(target_roles))

        await db.execute(
            delete(UserRoleAssignment).where(UserRoleAssignment.user_id == user_id)
        )
        new_assignments: list[UserRoleAssignment] = []
        for role in sorted(target_roles, key=lambda item: item.value):
            assignment = UserRoleAssignment(
                user_id=user_id,
                role_name=role.value,
                allowed_audiences=aud_csv,
            )
            db.add(assignment)
            new_assignments.append(assignment)
        await db.commit()
        await db.refresh(db_user)

        await asyncio.to_thread(revoke_user_tokens_after, user_id)
        await asyncio.to_thread(self.release_session, user_id)

        actor_roles = ",".join(sorted(r.value for r in actor.roles))
        role_names = [r.value for r in sorted(target_roles, key=lambda x: x.value)]
        detail = f"Updated roles for {user_id} -> {role_names}. reason={payload.reason or 'n/a'}"
        self._record_sec08_audit(
            actor_id=actor.user_id,
            actor_role=actor_roles,
            action="iam.user_roles_updated",
            resource_id=user_id,
            outcome="success",
            detail=detail,
        )
        await self._persist_sec08_audit(
            db,
            actor_id=actor.user_id,
            actor_role=actor_roles,
            action="iam.user_roles_updated",
            resource_id=user_id,
            outcome="success",
            detail=detail,
        )
        return self._serialize_db_user(db_user, new_assignments)

    async def set_user_status_async(
        self,
        db: AsyncSession,
        actor: AuthenticatedUser,
        user_id: str,
        payload: IdentityUserStatusRequest,
    ) -> IdentityUserItem:
        """Soft-deactivate or reactivate a user with anti-lockout, 20-cap, and revocation."""
        db_user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if db_user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error_code": "USER_NOT_FOUND", "message": f"User {user_id!r} not found."},
            )

        assignments = list(
            (
                await db.execute(
                    select(UserRoleAssignment).where(UserRoleAssignment.user_id == user_id)
                )
            )
            .scalars()
            .all()
        )

        if payload.is_active and not db_user.is_active:
            active_count = await self._count_active_users(db)
            if active_count >= settings.PILOT_MAX_NAMED_USERS:
                cap_msg = (
                    f"Đã đạt giới hạn {settings.PILOT_MAX_NAMED_USERS} "
                    "tài khoản hoạt động."
                )
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"error_code": "NAMED_USER_CAP_EXCEEDED", "message": cap_msg},
                )
        elif not payload.is_active and db_user.is_active:
            if user_id == actor.user_id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "error_code": "SELF_ADMIN_LOCKOUT",
                        "message": "Không thể tự vô hiệu hóa chính tài khoản đang đăng nhập.",
                    },
                )
            if any(a.role_name == UserRole.ADMINISTRATOR.value for a in assignments):
                if await self._count_other_active_admins(db, user_id) == 0:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={
                            "error_code": "SELF_ADMIN_LOCKOUT",
                            "message": "Không thể vô hiệu hóa tài khoản administrator cuối cùng.",
                        },
                    )

        db_user.is_active = payload.is_active
        await db.commit()
        await db.refresh(db_user)

        if not payload.is_active:
            await asyncio.to_thread(revoke_user_tokens_after, user_id)
            await asyncio.to_thread(self.release_session, user_id)

        action = "iam.user_reactivated" if payload.is_active else "iam.user_deactivated"
        actor_roles = ",".join(sorted(r.value for r in actor.roles))
        detail = f"Set is_active={payload.is_active} for {user_id}. reason={payload.reason}"
        self._record_sec08_audit(
            actor_id=actor.user_id,
            actor_role=actor_roles,
            action=action,
            resource_id=user_id,
            outcome="success",
            detail=detail,
        )
        await self._persist_sec08_audit(
            db,
            actor_id=actor.user_id,
            actor_role=actor_roles,
            action=action,
            resource_id=user_id,
            outcome="success",
            detail=detail,
        )
        return self._serialize_db_user(db_user, assignments)

    async def list_dev_users_async(self, db: AsyncSession | None) -> list[DevUserItem]:
        """Return active DB users for dev/test quick-login selector; 404 in staging/production."""
        if self._is_production():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Not Found",
            )
        if db is not None and hasattr(db, "execute"):
            try:
                active_users = list(
                    (
                        await db.execute(
                            select(User)
                            .where(User.is_active.is_(True))
                            .order_by(User.created_at.asc(), User.id.asc())
                            .limit(settings.PILOT_MAX_NAMED_USERS)
                        )
                    )
                    .scalars()
                    .all()
                )
                if active_users:
                    uids = [u.id for u in active_users]
                    assignments = list(
                        (
                            await db.execute(
                                select(UserRoleAssignment).where(
                                    UserRoleAssignment.user_id.in_(uids)
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    by_uid: dict[str, list[UserRole]] = {}
                    for a in assignments:
                        try:
                            by_uid.setdefault(a.user_id, []).append(UserRole(a.role_name.strip()))
                        except ValueError:
                            continue
                    return [
                        DevUserItem(
                            user_id=u.id,
                            email=u.email,
                            full_name=u.full_name,
                            roles=sorted(set(by_uid.get(u.id, [])), key=lambda r: r.value),
                        )
                        for u in active_users
                        if by_uid.get(u.id)
                    ]
            except (SQLAlchemyError, OSError, TimeoutError, ValueError):
                pass

        return [
            DevUserItem(
                user_id=u.user_id,
                email=u.email,
                full_name=u.user_id,
                roles=sorted(u.roles, key=lambda r: r.value),
            )
            for u in list(G1_NAMED_USERS_DIRECTORY.values())[: settings.PILOT_MAX_NAMED_USERS]
        ]

    def exchange_token_not_configured(self) -> NoReturn:
        """Legacy fail-closed helper retained for backward compatibility."""
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Organizational SSO/OIDC token exchange not configured (Gate G1).",
        )
