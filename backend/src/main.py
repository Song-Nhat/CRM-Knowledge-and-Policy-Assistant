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
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any

import redis
from fastapi import APIRouter, FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import (
    DataError,
    DBAPIError,
    DisconnectionError,
    IntegrityError,
    InterfaceError,
    OperationalError,
)
from sqlalchemy.exc import TimeoutError as SATimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.ai_gateway.local_onnx import CudaProbeError, ModelIntegrityError
from src.bootstrap import register_default_ports
from src.config import settings
from src.db import AsyncSessionLocal
from src.modules.answer.router import router as answer_router
from src.modules.answer.router import service as answer_service
from src.modules.answer.validation.router import router as validation_router
from src.modules.audit.router import router as audit_router
from src.modules.collaboration.feedback.router import router as feedback_router
from src.modules.collaboration.referral.router import router as referral_router
from src.modules.evaluation.router import router as evaluation_router
from src.modules.identity.router import router as identity_router
from src.modules.knowledge.ingestion.router import router as ingestion_router
from src.modules.knowledge.retrieval.router import router as retrieval_router
from src.modules.knowledge.retrieval.service import RetrievalService
from src.modules.knowledge.router import router as knowledge_router
from src.modules.policy.admin.router import router as admin_router
from src.modules.policy.router import router as policy_router
from src.modules.policy.selection.router import router as selection_router
from src.shared.exceptions import (
    AccessDenied,
    AuthorityUnavailable,
    CitationValidationFailed,
    CKPAError,
    ConfigurationError,
    CorpusCeilingExceeded,
    CriticalFieldMissing,
    DataConflictError,
    ExternalServiceError,
    IdempotencyKeyConflict,
    InsufficientEvidence,
    InvalidInputError,
    O1OptionDisabledError,
    PolicyNotFound,
    PolicyWithdrawn,
    QuotaExceeded,
    SourceConflict,
    StaleAnswerBlocked,
    StaleBatchRejected,
)

_ONNX_PREWARM_STATE: dict[str, object] = {"status": "not_started", "prewarmed": 0}


@asynccontextmanager
async def lifespan(_application: FastAPI) -> AsyncIterator[None]:
    """Verify SEC 06/04 locks and pre-warm offline ONNX retrieval before readiness."""
    global _ONNX_PREWARM_STATE
    _configure_logging()
    settings.verify_sec06_test_prod_isolation()
    _ONNX_PREWARM_STATE = {"status": "disabled", "prewarmed": 0}
    if settings.LOCAL_ONNX_RETRIEVAL_ENABLED:
        svc = RetrievalService()
        try:
            async with AsyncSessionLocal() as session:
                _ONNX_PREWARM_STATE = await svc.prewarm_corpus_embeddings(session)
        except (ModelIntegrityError, CudaProbeError):
            _ONNX_PREWARM_STATE = {"status": "error", "prewarmed": 0}
            raise
        except Exception as exc:
            # DB may not be migrated/running in isolated unit tests; verify models without DB.
            logging.getLogger(__name__).warning(
                "onnx_prewarm_db_unavailable error=%s", type(exc).__name__
            )
            _ONNX_PREWARM_STATE = await svc.prewarm_corpus_embeddings(None)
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
_CANONICAL_ERROR_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
_DETAIL_CODE_PREFIX_RE = re.compile(r"^([A-Z][A-Z0-9]*_[A-Z0-9_]{1,61})(?::|\s|$)")
_HTTP_STATUS_ERROR_CODES: dict[int, str] = {
    status.HTTP_400_BAD_REQUEST: "BAD_REQUEST",
    status.HTTP_401_UNAUTHORIZED: "UNAUTHORIZED",
    status.HTTP_403_FORBIDDEN: "FORBIDDEN",
    status.HTTP_404_NOT_FOUND: "NOT_FOUND",
    status.HTTP_405_METHOD_NOT_ALLOWED: "METHOD_NOT_ALLOWED",
    status.HTTP_409_CONFLICT: "CONFLICT",
    status.HTTP_413_CONTENT_TOO_LARGE: "PAYLOAD_TOO_LARGE",
    status.HTTP_422_UNPROCESSABLE_CONTENT: "VALIDATION_ERROR",
    status.HTTP_429_TOO_MANY_REQUESTS: "TOO_MANY_REQUESTS",
    status.HTTP_500_INTERNAL_SERVER_ERROR: "INTERNAL_SERVER_ERROR",
    status.HTTP_501_NOT_IMPLEMENTED: "NOT_IMPLEMENTED",
    status.HTTP_503_SERVICE_UNAVAILABLE: "SERVICE_UNAVAILABLE",
}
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
_HEALTH_200_LOG_RE = re.compile(r'"?GET /health(?:\?[^"\s]*)?(?:\s+HTTP/[^"\s]+)?"?\s+200\b')


class _HealthAccessLogFilter(logging.Filter):
    """Drop successful GET /health 200 access records while keeping errors and /ready."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not bool(_HEALTH_200_LOG_RE.search(record.getMessage()))


def _resolve_log_level(raw_level: object) -> int:
    """Resolve a logging level from config with safe fallback to INFO."""
    name = str(raw_level or "INFO").strip().upper()
    candidate = getattr(logging, name, None)
    return candidate if isinstance(candidate, int) else logging.INFO


def _configure_logging() -> None:
    """Configure root/ckpa logging and health access-log filtering idempotently."""
    level = _resolve_log_level(getattr(settings, "LOG_LEVEL", "INFO"))
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
        )
        root.addHandler(handler)
    root.setLevel(level)
    logging.getLogger("ckpa").setLevel(level)

    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _HealthAccessLogFilter) for f in access_logger.filters):
        access_logger.addFilter(_HealthAccessLogFilter())


def _is_authority_connectivity_error(exc: BaseException) -> bool:
    """Detect genuine DB/network connectivity outages (never IntegrityError/DataError)."""
    if isinstance(exc, IntegrityError | DataError):
        return False
    if isinstance(
        exc,
        OperationalError
        | InterfaceError
        | DisconnectionError
        | SATimeoutError
        | ConnectionError
        | TimeoutError,
    ):
        return True
    if isinstance(exc, DBAPIError) and getattr(exc, "connection_invalidated", False):
        return True
    if isinstance(exc, OSError):
        if exc.errno in _NETWORK_ERRNOS or getattr(exc, "winerror", None) == 1225:
            return True
        msg = str(exc).lower()
        return "multiple exceptions" in msg or "connection refused" in msg
    return False


def _extract_error_code(detail: object, fallback_code: str) -> str:
    """Extract an explicit canonical error_code from detail or fall back to status map."""
    if isinstance(detail, dict):
        raw_code = detail.get("error_code")
        if isinstance(raw_code, str) and _CANONICAL_ERROR_CODE_RE.match(raw_code.strip()):
            return raw_code.strip()
    if isinstance(detail, str):
        match = _DETAIL_CODE_PREFIX_RE.match(detail.strip())
        if match:
            return match.group(1)
    return fallback_code


def _sanitize_validation_errors(errors: Sequence[Any]) -> list[dict[str, Any]]:
    """Return PII-safe validation error entries preserving loc, msg, and type."""
    sanitized: list[dict[str, Any]] = []
    for item in errors:
        if isinstance(item, dict):
            loc = item.get("loc", ())
            sanitized.append(
                {
                    "loc": list(loc) if isinstance(loc, list | tuple) else [str(loc)],
                    "msg": str(item.get("msg", "Invalid value")),
                    "type": str(item.get("type", "value_error")),
                }
            )
        else:
            sanitized.append({"loc": [], "msg": str(item), "type": "value_error"})
    return sanitized


def _build_error_response(
    request: Request,
    *,
    status_code: int,
    error_code: str,
    detail: Any,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Construct a uniform StandardErrorEnvelope and record error_code on request state."""
    request.state.error_code = error_code
    request_id = getattr(request.state, "request_id", "")
    body: dict[str, Any] = {"error_code": error_code, "detail": detail}
    if request_id:
        body["request_id"] = request_id
    return JSONResponse(status_code=status_code, content=body, headers=headers)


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


_EXCEPTION_STATUS_MAP: tuple[tuple[type[CKPAError], int, str], ...] = (
    (PolicyNotFound, status.HTTP_404_NOT_FOUND, "POLICY_NOT_FOUND"),
    (O1OptionDisabledError, status.HTTP_403_FORBIDDEN, "O1_OPTION_DISABLED_IN_BASE_SCOPE"),
    (AccessDenied, status.HTTP_403_FORBIDDEN, "ACCESS_DENIED"),
    (PolicyWithdrawn, status.HTTP_409_CONFLICT, "POLICY_WITHDRAWN"),
    (StaleAnswerBlocked, status.HTTP_409_CONFLICT, "STALE_ANSWER_BLOCKED"),
    (SourceConflict, status.HTTP_409_CONFLICT, "SOURCE_CONFLICT"),
    (DataConflictError, status.HTTP_409_CONFLICT, "DATA_CONFLICT"),
    (IdempotencyKeyConflict, status.HTTP_409_CONFLICT, "IDEMPOTENCY_CONFLICT"),
    (StaleBatchRejected, status.HTTP_409_CONFLICT, "STALE_BATCH_REJECTED"),
    (InsufficientEvidence, status.HTTP_422_UNPROCESSABLE_CONTENT, "INSUFFICIENT_EVIDENCE"),
    (CitationValidationFailed, status.HTTP_422_UNPROCESSABLE_CONTENT, "CITATION_INVALID"),
    (CriticalFieldMissing, status.HTTP_422_UNPROCESSABLE_CONTENT, "CRITICAL_FIELD_MISSING"),
    (CorpusCeilingExceeded, status.HTTP_422_UNPROCESSABLE_CONTENT, "CORPUS_CEILING_EXCEEDED"),
    (InvalidInputError, status.HTTP_422_UNPROCESSABLE_CONTENT, "INVALID_INPUT"),
    (QuotaExceeded, status.HTTP_429_TOO_MANY_REQUESTS, "QUOTA_EXCEEDED"),
    (AuthorityUnavailable, status.HTTP_503_SERVICE_UNAVAILABLE, "AUTHORITY_UNAVAILABLE"),
    (ExternalServiceError, status.HTTP_503_SERVICE_UNAVAILABLE, "EXTERNAL_SERVICE_UNAVAILABLE"),
    (ConfigurationError, status.HTTP_500_INTERNAL_SERVER_ERROR, "CONFIGURATION_ERROR"),
)


def _register_exception_handlers(application: FastAPI) -> None:
    async def _ckpa_error_handler(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, CKPAError)
        request_id = getattr(request.state, "request_id", "")
        if isinstance(exc, ConfigurationError) or exc.http_status >= 500:
            if exc.http_status == status.HTTP_500_INTERNAL_SERVER_ERROR:
                logger.error(
                    "http_configuration_error request_id=%s method=%s path=%s error_code=%s",
                    request_id,
                    request.method,
                    request.url.path,
                    exc.error_code,
                )
                return _build_error_response(
                    request,
                    status_code=exc.http_status,
                    error_code=exc.error_code,
                    detail="Service configuration error; contact administrator.",
                )
        return _build_error_response(
            request,
            status_code=exc.http_status,
            error_code=exc.error_code,
            detail=exc.detail,
        )

    async def _validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, RequestValidationError)
        return _build_error_response(
            request,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code="VALIDATION_ERROR",
            detail=_sanitize_validation_errors(exc.errors()),
        )

    async def _http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, StarletteHTTPException)
        fallback_code = _HTTP_STATUS_ERROR_CODES.get(exc.status_code, f"HTTP_{exc.status_code}")
        code = _extract_error_code(exc.detail, fallback_code)
        headers = dict(exc.headers) if exc.headers else None
        return _build_error_response(
            request,
            status_code=exc.status_code,
            error_code=code,
            detail=exc.detail,
            headers=headers,
        )

    async def _permission_error_handler(request: Request, exc: Exception) -> JSONResponse:
        detail = str(exc) or "Access denied."
        code = _extract_error_code(detail, "ACCESS_DENIED")
        return _build_error_response(
            request,
            status_code=status.HTTP_403_FORBIDDEN,
            error_code=code,
            detail=detail,
        )

    async def _integrity_error_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "")
        logger.warning(
            "http_data_conflict request_id=%s method=%s path=%s error_type=%s",
            request_id,
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        return _build_error_response(
            request,
            status_code=status.HTTP_409_CONFLICT,
            error_code="DATA_CONFLICT",
            detail="Data conflict: the request violates a uniqueness or referential constraint.",
        )

    async def _data_error_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "")
        logger.warning(
            "http_invalid_data request_id=%s method=%s path=%s error_type=%s",
            request_id,
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        return _build_error_response(
            request,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code="INVALID_INPUT",
            detail="Invalid input data format or value range.",
        )

    application.add_exception_handler(CKPAError, _ckpa_error_handler)
    application.add_exception_handler(RequestValidationError, _validation_error_handler)
    application.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    application.add_exception_handler(PermissionError, _permission_error_handler)
    application.add_exception_handler(IntegrityError, _integrity_error_handler)
    application.add_exception_handler(DataError, _data_error_handler)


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
    register_default_ports()
    _configure_logging()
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
        expose_headers=[
            "X-CKPA-Input-Tokens",
            "X-CKPA-Output-Tokens",
            "X-CKPA-Stage-Timings-Ms",
            "X-CKPA-Silent-Truncation",
            "X-CKPA-Prompt-Version",
            "X-CKPA-Dropped-Passages",
            "X-CKPA-Guidance-Length-Status",
            "X-CKPA-Repair-Attempted",
            "X-CKPA-Estimated-Cost-Vnd",
            "X-Request-ID",
            "X-CKPA-Export-SHA256",
        ],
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
            if isinstance(exc, IntegrityError):
                error_code = "DATA_CONFLICT"
                logger.warning(
                    "http_data_conflict request_id=%s method=%s path=%s error_type=%s",
                    request_id,
                    request.method,
                    request.url.path,
                    type(exc).__name__,
                )
                response = JSONResponse(
                    status_code=status.HTTP_409_CONFLICT,
                    content={
                        "error_code": error_code,
                        "detail": (
                            "Data conflict: the request violates a uniqueness or "
                            "referential constraint."
                        ),
                        "request_id": request_id,
                    },
                )
            elif isinstance(exc, DataError):
                error_code = "INVALID_INPUT"
                logger.warning(
                    "http_invalid_data request_id=%s method=%s path=%s error_type=%s",
                    request_id,
                    request.method,
                    request.url.path,
                    type(exc).__name__,
                )
                response = JSONResponse(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    content={
                        "error_code": error_code,
                        "detail": "Invalid input data format or value range.",
                        "request_id": request_id,
                    },
                )
            elif _is_authority_connectivity_error(exc):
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
        if not (
            request.method == "GET"
            and request.url.path == "/health"
            and response.status_code == status.HTTP_200_OK
        ):
            logged_error_code = error_code or getattr(request.state, "error_code", "") or "none"
            duration_ms = (time.perf_counter() - started) * 1000.0
            level = (
                logging.ERROR
                if response.status_code >= 500
                else (logging.WARNING if response.status_code >= 400 else logging.INFO)
            )
            logger.log(
                level,
                "http_request request_id=%s method=%s path=%s status=%d duration_ms=%.1f "
                "error_code=%s",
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
    async def health(request: Request) -> JSONResponse:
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
        if not healthy:
            unavailable = ", ".join(k for k, v in dependencies.items() if v != "ok") or "unknown"
            request.state.error_code = "AUTHORITY_UNAVAILABLE"
            payload["error_code"] = "AUTHORITY_UNAVAILABLE"
            payload["detail"] = f"Runtime dependencies unavailable: {unavailable}."
            payload["request_id"] = getattr(request.state, "request_id", "")
        return JSONResponse(
            status_code=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload,
        )

    @application.get("/ready", tags=["Health"])
    @application.get("/health/ready", tags=["Health"])
    async def ready(request: Request) -> JSONResponse:
        """Readiness probe verifying database (SELECT 1), Redis (PING), and strict ONNX prewarm."""
        dependencies = await _probe_runtime_dependencies()
        onnx_status = str(_ONNX_PREWARM_STATE.get("status", "ok"))
        strict_onnx_bad = settings.LOCAL_ONNX_STRICT_STARTUP and onnx_status not in {
            "ok",
            "disabled",
        }
        all_ok = all(val == "ok" for val in dependencies.values()) and not strict_onnx_bad
        content: dict[str, object] = {
            "status": "ready" if all_ok else "degraded",
            "dependencies": dependencies,
            "onnx_prewarm": onnx_status,
        }
        if not all_ok:
            bad = [k for k, v in dependencies.items() if v != "ok"]
            if strict_onnx_bad:
                bad.append("onnx_prewarm")
            unavailable = ", ".join(bad) or "unknown"
            request.state.error_code = "AUTHORITY_UNAVAILABLE"
            content["error_code"] = "AUTHORITY_UNAVAILABLE"
            content["detail"] = f"Runtime dependencies unavailable: {unavailable}."
            content["request_id"] = getattr(request.state, "request_id", "")
        return JSONResponse(
            status_code=status.HTTP_200_OK if all_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
            content=content,
        )

    return application


app = create_app()
