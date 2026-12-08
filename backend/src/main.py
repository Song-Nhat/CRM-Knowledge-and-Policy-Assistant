"""FastAPI application entrypoint mounting all 13 SRS modules & fail-closed handlers [CKPA-17].

Gate: G1 | SRS: Mục 4.3, Mục 7.2, SRS-FR-06.1 | RFP: ANS03, ANS04, DEL02
Responsible: P1..P5 (Platform & Policy Engineering), S1..S5 (Service & Retrieval Engineering)
"""

import asyncio
import errno
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import redis
from fastapi import APIRouter, FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from src.config import settings
from src.db import AsyncSessionLocal
from src.modules.answer.router import router as answer_router
from src.modules.answer.router import service as answer_service
from src.modules.answer.validation.router import router as validation_router
from src.modules.audit.evaluation.router import router as evaluation_router
from src.modules.audit.router import router as audit_router
from src.modules.collaboration.feedback.router import router as feedback_router
from src.modules.collaboration.referral.router import router as referral_router
from src.modules.identity.router import router as identity_router
from src.modules.knowledge.ingestion.router import router as ingestion_router
from src.modules.knowledge.retrieval.router import router as retrieval_router
from src.modules.knowledge.router import router as knowledge_router
from src.modules.policy.admin.router import router as admin_router
from src.modules.policy.router import router as policy_router
from src.modules.policy.selection.router import router as selection_router
from src.shared.exceptions import (
    AccessDenied,
    AuthorityUnavailable,
    CitationValidationFailed,
    CriticalFieldMissing,
    InsufficientEvidence,
    PolicyNotFound,
    PolicyWithdrawn,
    QuotaExceeded,
    SourceConflict,
    StaleAnswerBlocked,
)


@asynccontextmanager
async def lifespan(_application: FastAPI) -> AsyncIterator[None]:
    """Verify SEC 06 Test/Prod isolation and SEC 04 training locks at startup."""
    settings.verify_sec06_test_prod_isolation()
    try:
        yield
    finally:
        llm_generator = getattr(answer_service, "_llm_generator", None)
        aclose = getattr(llm_generator, "aclose", None)
        if callable(aclose):
            try:
                await aclose()
            except Exception:
                pass


_HARDENED_ENVS = frozenset({"staging", "production"})
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_NETWORK_ERRNOS: frozenset[int] = frozenset(
    code
    for code in (
        getattr(errno, "ECONNREFUSED", None),
        getattr(errno, "ECONNRESET", None),
        getattr(errno, "EHOSTUNREACH", None),
        getattr(errno, "ENETUNREACH", None),
        getattr(errno, "ETIMEDOUT", None),
        1225,  # WinError 1225: remote computer refused network connection
    )
    if code is not None
)
logger = logging.getLogger("ckpa.http")


def _is_authority_connectivity_error(exc: BaseException) -> bool:
    """Detect DB/network connectivity errors including dual-stack asyncio OSError."""
    if isinstance(exc, (SQLAlchemyError, ConnectionError, TimeoutError)):
        return True
    if isinstance(exc, OSError):
        if exc.errno in _NETWORK_ERRNOS or getattr(exc, "winerror", None) == 1225:
            return True
        msg = str(exc).lower()
        return "multiple exceptions" in msg or "connection refused" in msg
    return False


def _resolve_request_id(raw: str | None) -> str:
    """Return a sanitized caller X-Request-ID or generate a compact correlation ID."""
    if raw:
        candidate = raw.strip()
        if _REQUEST_ID_RE.match(candidate):
            return candidate
    return uuid.uuid4().hex[:16]


def _apply_security_headers(
    response: Response,
    *,
    path: str,
    effective_env: str,
    request_id: str,
) -> Response:
    """Attach mandatory SEC 06 security headers and correlation ID to every response."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers["X-Request-ID"] = request_id
    if path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    if effective_env in _HARDENED_ENVS:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


def _build_app_docs_urls(env: str) -> dict[str, str | None]:
    """Disable OpenAPI/Swagger endpoints in staging and production (SEC 06)."""
    if env.strip().lower() in _HARDENED_ENVS:
        return {"docs_url": None, "redoc_url": None, "openapi_url": None}
    return {"docs_url": "/docs", "redoc_url": "/redoc", "openapi_url": "/openapi.json"}


_EXCEPTION_STATUS_MAP: tuple[tuple[type[Exception], int, str], ...] = (
    (PolicyNotFound, status.HTTP_404_NOT_FOUND, "POLICY_NOT_FOUND"),
    (AccessDenied, status.HTTP_403_FORBIDDEN, "ACCESS_DENIED"),
    (PolicyWithdrawn, status.HTTP_409_CONFLICT, "POLICY_WITHDRAWN"),
    (StaleAnswerBlocked, status.HTTP_409_CONFLICT, "STALE_ANSWER_BLOCKED"),
    (SourceConflict, status.HTTP_409_CONFLICT, "SOURCE_CONFLICT"),
    (InsufficientEvidence, status.HTTP_422_UNPROCESSABLE_CONTENT, "INSUFFICIENT_EVIDENCE"),
    (CitationValidationFailed, status.HTTP_422_UNPROCESSABLE_CONTENT, "CITATION_INVALID"),
    (CriticalFieldMissing, status.HTTP_422_UNPROCESSABLE_CONTENT, "CRITICAL_FIELD_MISSING"),
    (QuotaExceeded, status.HTTP_429_TOO_MANY_REQUESTS, "QUOTA_EXCEEDED"),
    (AuthorityUnavailable, status.HTTP_503_SERVICE_UNAVAILABLE, "AUTHORITY_UNAVAILABLE"),
)


def _register_exception_handlers(application: FastAPI) -> None:
    for exc_cls, http_status, code in _EXCEPTION_STATUS_MAP:

        async def _handler(
            request: Request,
            exc: Exception,
            *,
            _status: int = http_status,
            _code: str = code,
        ) -> JSONResponse:
            request.state.error_code = _code
            request_id = getattr(request.state, "request_id", "")
            body: dict[str, str] = {"error_code": _code, "detail": str(exc)}
            if request_id:
                body["request_id"] = request_id
            return JSONResponse(status_code=_status, content=body)

        application.add_exception_handler(exc_cls, _handler)


API = "/api/v1"
_MOUNTED_ROUTERS: tuple[tuple[APIRouter, str, str], ...] = (
    (identity_router, f"{API}/identity", "Identity"),
    (knowledge_router, f"{API}/knowledge", "Knowledge"),
    (ingestion_router, f"{API}/ingestion", "Ingestion"),
    (policy_router, f"{API}/policy", "Policy"),
    (retrieval_router, f"{API}/retrieval", "Retrieval"),
    (answer_router, f"{API}/answer", "Answer"),
    (validation_router, f"{API}/validation", "Validation"),
    (referral_router, f"{API}/referral", "Referral"),
    (feedback_router, f"{API}/feedback", "Feedback"),
    (audit_router, f"{API}/audit", "Audit"),
    (evaluation_router, f"{API}/evaluation", "Evaluation"),
    (selection_router, f"{API}/selection", "Selection"),
    (admin_router, f"{API}/admin", "Admin"),
)


async def _probe_runtime_dependencies() -> dict[str, str]:
    """Probe database (SELECT 1) and Redis (PING) concurrently with bounded timeouts."""

    async def _probe_db() -> str:
        try:
            async with AsyncSessionLocal() as session:
                await asyncio.wait_for(session.execute(text("SELECT 1")), timeout=1.0)
            return "ok"
        except Exception:
            return "unavailable"

    def _ping_redis() -> str:
        client = redis.from_url(
            settings.REDIS_URL, socket_connect_timeout=0.5, socket_timeout=0.5
        )
        try:
            return "ok" if client.ping() else "unavailable"
        except Exception:
            return "unavailable"
        finally:
            try:
                client.close()
            except Exception:
                pass

    db_status, redis_status = await asyncio.gather(
        _probe_db(),
        asyncio.to_thread(_ping_redis),
    )
    return {"database": db_status, "redis": redis_status}


def create_app(app_env: str | None = None) -> FastAPI:
    """Build the FastAPI application with SEC 06 runtime headers and docs controls."""
    docs_urls = _build_app_docs_urls(app_env if app_env is not None else settings.APP_ENV)
    application = FastAPI(
        title="SongNhat CRM Knowledge & Policy Assistant API",
        version="0.1.0",
        description="Grounded Vietnamese CRM policy assistant strictly scoped to SongNhat RFP.",
        lifespan=lifespan,
        docs_url=docs_urls["docs_url"],
        redoc_url=docs_urls["redoc_url"],
        openapi_url=docs_urls["openapi_url"],
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @application.middleware("http")
    async def add_security_headers(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        started = time.perf_counter()
        request_id = _resolve_request_id(request.headers.get("X-Request-ID"))
        request.state.request_id = request_id
        effective_env = (app_env if app_env is not None else settings.APP_ENV).strip().lower()
        error_code = ""
        try:
            response = await call_next(request)
        except Exception as exc:
            if _is_authority_connectivity_error(exc):
                error_code = "AUTHORITY_UNAVAILABLE"
                logger.warning(
                    "http_authority_unavailable request_id=%s method=%s path=%s error_type=%s",
                    request_id,
                    request.method,
                    request.url.path,
                    type(exc).__name__,
                )
                response = JSONResponse(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    content={
                        "error_code": error_code,
                        "detail": (
                            "Authoritative database service is temporarily unavailable; "
                            "fail-closed enforced (INV-02)."
                        ),
                        "request_id": request_id,
                    },
                )
            else:
                error_code = "INTERNAL_SERVER_ERROR"
                logger.exception(
                    "http_unhandled_error request_id=%s method=%s path=%s",
                    request_id,
                    request.method,
                    request.url.path,
                )
                response = JSONResponse(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    content={
                        "error_code": error_code,
                        "detail": "An unexpected internal error occurred.",
                        "request_id": request_id,
                    },
                )

        _apply_security_headers(
            response,
            path=request.url.path,
            effective_env=effective_env,
            request_id=request_id,
        )
        logged_error_code = error_code or getattr(request.state, "error_code", "") or "none"
        duration_ms = (time.perf_counter() - started) * 1000.0
        level = (
            logging.ERROR
            if response.status_code >= 500
            else (logging.WARNING if response.status_code >= 400 else logging.INFO)
        )
        logger.log(
            level,
            "http_request request_id=%s method=%s path=%s status=%d duration_ms=%.1f error_code=%s",
            request_id,
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            logged_error_code,
        )
        return response

    _register_exception_handlers(application)
    for _router, _prefix, _tag in _MOUNTED_ROUTERS:
        application.include_router(_router, prefix=_prefix, tags=[_tag])

    @application.get("/health", tags=["Health"])
    async def health() -> JSONResponse:
        """Liveness and dependency-status telemetry endpoint."""
        dependencies = await _probe_runtime_dependencies()
        all_ok = all(val == "ok" for val in dependencies.values())
        is_hardened = settings.APP_ENV.strip().lower() in _HARDENED_ENVS
        healthy = all_ok or not is_hardened
        payload: dict[str, object] = {
            "status": "ok" if healthy else "degraded",
            "version": "0.1.0",
            "timezone": settings.APP_TIMEZONE,
            "streaming_enabled": settings.ENABLE_ANSWER_STREAMING,
            "mounted_modules": len(_MOUNTED_ROUTERS),
            "dependencies": dependencies,
        }
        return JSONResponse(
            status_code=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload,
        )

    @application.get("/ready", tags=["Health"])
    async def ready() -> JSONResponse:
        """Readiness probe verifying live database (SELECT 1) and Redis (PING)."""
        dependencies = await _probe_runtime_dependencies()
        all_ok = all(val == "ok" for val in dependencies.values())
        return JSONResponse(
            status_code=status.HTTP_200_OK if all_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "ready" if all_ok else "degraded",
                "dependencies": dependencies,
            },
        )

    return application


app = create_app()
