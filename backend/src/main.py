"""FastAPI application entrypoint mounting all 13 SRS modules & fail-closed handlers [CKPA-17].

Gate: G1 | SRS: Mục 4.3, Mục 7.2, SRS-FR-06.1 | RFP: ANS03, ANS04, DEL02
Responsible: P1..P5 (Platform & Policy Engineering), S1..S5 (Service & Retrieval Engineering)
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import redis
from fastapi import APIRouter, FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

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
            _ = request
            return JSONResponse(
                status_code=_status,
                content={"error_code": _code, "detail": str(exc)},
            )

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
    """Probe database (SELECT 1) and Redis (PING) dependencies with short timeouts."""
    db_status = "unavailable"
    try:
        async with AsyncSessionLocal() as session:
            await asyncio.wait_for(session.execute(text("SELECT 1")), timeout=1.5)
        db_status = "ok"
    except Exception:
        db_status = "unavailable"

    def _ping_redis() -> str:
        client = redis.from_url(settings.REDIS_URL, socket_connect_timeout=1, socket_timeout=1)
        try:
            return "ok" if client.ping() else "unavailable"
        except Exception:
            return "unavailable"
        finally:
            try:
                client.close()
            except Exception:
                pass

    redis_status = await asyncio.to_thread(_ping_redis)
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
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        effective_env = (app_env if app_env is not None else settings.APP_ENV).strip().lower()
        if effective_env in _HARDENED_ENVS:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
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
